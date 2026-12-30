"""Explicit legacy inspection. The cache explains a device, it never attests it."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import socket
import subprocess
from typing import Any
from xml.etree import ElementTree as ET

from basswiesn.app.core import rejections as reject
from sqlalchemy.orm import Session

from basswiesn.app.adapters.legacy_cli import send_cli17000 as _send_cli17000
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.adapters.ssh import build_legacy_ssh_command
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.services.network_security import validate_outbound_host
from basswiesn.app.services.protected_devices import (
    is_protected_ip, reject_protected_device_access, require_unprotected_device,
)
from basswiesn.app.services.setup_planning import _extract_cloud_route_values


def _tcp_port_open(host: str, port: int, timeout: float = 1.0) -> tuple[bool, str]:
    if is_protected_ip(host):
        return False, "protected device access blocked"
    validation = validate_outbound_host(host, port=port)
    if not validation.ok:
        return False, validation.reason
    target = validation.addresses[0]
    try:
        reject_protected_device_access(target, action="TCP port probe", requester="api", method="TCP", endpoint=str(port))
    except Exception:
        return False, "protected device access blocked"
    try:
        with socket.create_connection((target, port), timeout=timeout):
            return True, "open"
    except OSError as exc:
        return False, f"Connection failed ({type(exc).__name__})"


async def _run_ssh_readonly_command(ip_address: str, username: str, command: str, timeout: int = 12) -> dict[str, Any]:
    if is_protected_ip(ip_address):
        write_masterlog(
            "protected_device_write_blocked",
            radio_ip=ip_address,
            action="ssh_readonly",
            requester="api",
            method="SSH",
            endpoint="ssh",
        )
        return {
            "returncode": 126,
            "stdout": "",
            "stderr": "protected device: SSH is blocked by PROTECTED_DEVICE_IPS",
        }
    validation = validate_outbound_host(ip_address, port=22)
    if not validation.ok:
        return {"returncode": 126, "stdout": "", "stderr": validation.reason}
    target = validation.addresses[0]

    def run() -> dict[str, Any]:
        proc = subprocess.run(
            build_legacy_ssh_command(target, username, command),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
    return await asyncio.to_thread(run)


ReadCommand = Callable[[str, str, str], Awaitable[dict[str, Any]]]


async def _read_ssh_setup_override(
    ip_address: str, username: str = "root", *, runner: ReadCommand | None = None,
) -> dict[str, Any]:
    path = "/mnt/nv/OverrideSdkPrivateCfg.xml"
    stock_path = "/opt/Bose/etc/SoundTouchSdkPrivateCfg.xml"
    result = await (runner or _run_ssh_readonly_command)(
        ip_address,
        username,
        f'if test -s {path}; then echo __OVERRIDE__; cat {path}; elif test -s {stock_path}; then echo __STOCK__; cat {stock_path}; fi',
    )
    if result["returncode"] != 0:
        return {"present": False, "path": path, "error": result["stderr"].strip()}
    output = result["stdout"]
    source = "override" if output.startswith("__OVERRIDE__\n") else "stock" if output.startswith("__STOCK__\n") else ""
    content = output.split("\n", 1)[1] if source else ""
    return {"present": source == "override", "template_present": bool(source), "source": source, "path": path, "content": content}


async def _read_ssh_hosts(
    ip_address: str, username: str = "root", *, runner: ReadCommand | None = None,
) -> dict[str, Any]:
    path = "/etc/hosts"
    try:
        result = await (runner or _run_ssh_readonly_command)(ip_address, username, f"cat {path}")
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "path": path, "error": f"SSH_READ_FAILED ({type(exc).__name__})", "message": "CLI-only ist möglich. Full redirect benötigt SSH/remote_services."}
    if result["returncode"] != 0:
        return {"available": False, "path": path, "error": "SSH_READ_FAILED", "message": "CLI-only ist möglich. Full redirect benötigt SSH/remote_services."}
    return {"available": True, "path": path, "content": result["stdout"]}


def _xml_text(xml: str, path: str) -> str:
    if not xml:
        return ""
    try:
        root = parse_xml(xml)
    except (ET.ParseError, ValueError, LookupError):
        return ""
    found = root.find(path)
    return found.text.strip() if found is not None and found.text else ""


def _client(device: Device) -> SoundTouchClient:
    require_unprotected_device(device, action="setup_inspection", requester="setup")
    if not (device.device_id or "").strip() or not device.ip_address:
        raise reject.StateConflict({"code": "SETUP_TARGET_MISSING"})
    return SoundTouchClient(device.ip_address, device_id=device.device_id,
                            request_purpose="setup_inspection", trigger="manual")


def _checked_xml(xml: str, device: Device, *, info: bool) -> ET.Element:
    try:
        root = parse_xml(xml)
    except (ET.ParseError, ValueError, LookupError):
        raise reject.StateConflict({"code": "SETUP_INVALID_READBACK"}) from None
    # Only /info must declare the ID. A contradictory ID on any other
    # read still invalidates the entire pending snapshot.
    reported = root.get("deviceID")
    if (info and (root.tag != "info" or not reported)) or (
        reported is not None and reported.strip().upper() != device.device_id.strip().upper()
    ):
        raise reject.StateConflict({"code": "SETUP_IDENTITY_MISMATCH"})
    return root


def _route_fields(xml: str) -> dict[str, str]:
    fields = _extract_cloud_route_values(xml)
    marge = _xml_text(xml, "margeURL")
    if marge:
        fields.setdefault("margeServerUrl", marge)
    return fields


async def _read_current_cloud_route(device: Device) -> dict[str, Any]:
    client = _client(device)
    sources: dict[str, object] = {}
    if device.info_xml:
        sources["cached_info"] = {"ok": True, "values": _route_fields(device.info_xml)}
    try:
        info = await client.get_xml("/info")
    except Exception as exc:
        sources["http_info"] = {"ok": False, "error": type(exc).__name__}
        return {"values": {}, "sources": sources}
    _checked_xml(info, device, info=True)
    observed = _route_fields(info)
    sources["http_info"] = {"ok": True, "values": observed}
    current = dict(observed)
    require_unprotected_device(device, action="setup_route", requester="setup")
    try:
        output = await _send_cli17000(device.ip_address, ["getpdo CurrentSystemConfiguration"], timeout=5.0)
    except Exception as exc:
        sources["cli17000_getpdo"] = {"ok": False, "error": type(exc).__name__}
    else:
        values = _extract_cloud_route_values(output)
        current.update(values)
        # CurrentSystemConfiguration also contains unrelated private settings.
        sources["cli17000_getpdo"] = {"ok": True, "values": values}
    return {"values": current, "sources": sources}


async def _safe_http_setup_backups(device: Device, db: Session) -> dict[str, Any]:
    client = _client(device)
    saved: dict[str, str] = {}
    failed: list[dict[str, str]] = []
    for path, tag in (
        ("/info", "info"), ("/supportedURLs", "supportedURLs"), ("/presets", "presets"),
        ("/sources", "sources"), ("/now_playing", "nowPlaying"), ("/getZone", "zone"),
    ):
        try:
            xml = await client.get_xml(path)
        except Exception as exc:
            failed.append({"path": path, "error": type(exc).__name__})
            if path == "/info":
                break
            continue
        root = _checked_xml(xml, device, info=path == "/info")
        if root.tag != tag:
            failed.append({"path": path, "error": "UNEXPECTED_RESPONSE"})
            continue
        saved[path] = xml

    # Stage only after the whole read. A contradictory late reply must not
    # leave committed or pending rows, even when the caller reuses the session.
    if saved:
        require_unprotected_device(device, action="setup_backup", requester="setup")
        for path, xml in saved.items():
            db.add(ConfigBackup(device_id=device.device_id, path=f"http8090:{path}", content=xml))
        device.info_xml = saved["/info"]
        if "/supportedURLs" in saved:
            device.capabilities_xml = saved["/supportedURLs"]
    return {"saved": list(saved), "failed": failed}
