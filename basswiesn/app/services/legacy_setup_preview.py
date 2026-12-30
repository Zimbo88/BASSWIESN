"""Read-only evidence for pre-rebuild wizard clients. Never dispatch commands."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from math import isfinite
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from basswiesn.app.config import Settings, is_safe_radio_host, scan_cidr_for_host
from basswiesn.app.core.rejections import InvalidInput, OperationRejected
from basswiesn.app.models import Device
from basswiesn.app.services import setup_inspection as inspect, setup_planning as plan
from basswiesn.app.services.config_rewrite import verify_hosts_redirect
from basswiesn.app.services.protected_devices import is_protected_ip, require_unprotected_device
from basswiesn.app.services.xml import summarize_payload

Payload = dict[str, Any]


def _safe_host(host: str) -> bool:
    return is_safe_radio_host(host) and not is_protected_ip(host)


def host_hint(settings: Settings, saved: str, browser: str) -> Payload:
    """Prefer a safe browser address, but retain previous LAN choices in the UI."""
    configured = saved or settings.lan_host
    available = plan._lan_ip_candidates()
    bridges = {candidate.get("ip") for candidate in available if plan._is_bridge(candidate)}
    candidates = [
        item for item in available if item.get("ip") != configured
        and item.get("ip") not in bridges and _safe_host(str(item.get("ip", "")))
    ]
    if _safe_host(configured) and configured not in bridges:
        origin = "ui" if saved else "configuration" if settings.lan_host_configured else "auto-detection"
        candidates.insert(0, {"ip": configured, "suggested_cidr": scan_cidr_for_host(configured), "source": origin})
    detected = candidates[0]["ip"] if candidates else ""
    if browser not in bridges and _safe_host(browser):
        candidates = [item for item in candidates if item.get("ip") != browser]
        candidates.insert(0, {"ip": browser, "suggested_cidr": scan_cidr_for_host(browser), "source": "browser"})
        target, source = browser, "browser"
    elif saved or settings.lan_host_configured:
        target, source = configured, "ui" if saved else "environment"
    else:
        target, source = detected, "auto-detection" if detected else "unknown"
    safe = target not in bridges and _safe_host(target)
    return {
        "recommended_host": target, "host_source": source, "host_safe": safe,
        "detected_lan_ip": detected, "browser_host": browser, "ip_candidates": candidates,
        "suggested_scan_cidr": scan_cidr_for_host(target) if safe else "",
    }


@dataclass(frozen=True, slots=True)
class RoutePreview:
    device: Device
    host: str
    port: int
    targets: Payload
    current: Payload
    diff: list[Payload]

    @property
    def diff_text(self) -> str:
        return plan._cloud_route_diff_text(self.diff)

    @property
    def matches(self) -> bool:
        return bool(self.diff) and not any(row["changed"] for row in self.diff)

    def fields(self) -> Payload:
        return {
            "device_id": self.device.device_id, "radio_ip": self.device.ip_address,
            "current_radio_settings": self.current, "targets": self.targets,
            "diff": self.diff, "diff_text": self.diff_text,
        }

    def dry_apply(self, *, reboot: bool) -> Payload:
        return {
            "dry_run": True, **self.fields(), "confirmation_required_for_write": "yes",
            "cli17000_commands": plan._setup_cli17000_commands(self.targets, reboot=reboot),
        }


async def route_preview(device: Device, host: str, port: int, *, probe: bool) -> RoutePreview:
    current: Payload = {"values": {}, "sources": {}}
    if probe:
        require_unprotected_device(device, action="setup_route_preview", requester="legacy_setup")
        current = await inspect._read_current_cloud_route(device)
    targets = plan._cloud_route_targets(host, port)
    return RoutePreview(device, host, port, targets, current, plan._cloud_route_diff(current.get("values", {}), targets))


async def _connectivity(device: Device, host: str, port: int, timeout: float) -> list[Payload]:
    if not isfinite(timeout) or not 0 < timeout <= 10:
        raise InvalidInput("Invalid preflight timeout")
    checks: list[Payload] = [
        {"name": "basswiesn host", "ok": host not in {"127.0.0.1", "localhost"},
         "message": f"Target host: {host}", "details": {"host": host, "cloud_port": port}},
    ]
    for label, address, wait in (
        ("local cloud service", "127.0.0.1", 0.5), ("radio reachable cloud URL", host, 0.8),
    ):
        ok, message = await asyncio.to_thread(inspect._tcp_port_open, address, port, timeout=wait)
        checks.append({"name": label, "ok": ok, "message": message,
                       "details": {"url": f"http://{address}:{port}/bmx/registry/v1/services"}})
    if not device.ip_address:
        checks.append({"name": "radio IP", "ok": False, "message": "Device has no IP address", "details": {}})
    else:
        for label, radio_port in (("radio HTTP 8090", 8090), ("radio CLI 17000", 17000)):
            ok, message = await asyncio.to_thread(inspect._tcp_port_open, device.ip_address, radio_port, timeout=timeout)
            checks.append({"name": label, "ok": ok, "message": message, "details": {"radio_ip": device.ip_address}})
    return checks


async def preflight(
    db: Session, device: Device, host: str, port: int, *, timeout: float, probe: bool, capture: bool, reboot: bool,
) -> Payload:
    require_unprotected_device(device, action="setup_preflight", requester="legacy_setup")
    checks = await _connectivity(device, host, port, timeout)
    can_connect = all(check["ok"] for check in checks)
    cli_ok = any(check["name"] == "radio CLI 17000" and check["ok"] for check in checks)
    route = await route_preview(device, host, port, probe=probe and bool(device.ip_address))
    checks.append({
        "name": "cloud route values", "ok": route.matches,
        "message": "Already points to basswiesn" if route.matches else "Route not confirmed. Use Setup 2.0.",
        "details": {"diff_text": route.diff_text},
    })
    backup: Payload = {"saved": [], "failed": [], "preview": True}
    if capture and device.ip_address:
        backup = await inspect._safe_http_setup_backups(device, db)
        db.commit()
    return {
        **route.fields(), "host": host, "checks": checks, "backup": backup,
        "backup_status": plan._setup_backup_status(device, db),
        "commands": plan._setup_cli17000_commands(route.targets, reboot=reboot),
        "ssh_fallback_plan": plan._ssh_fallback_plan(host, port) if not cli_ok else None,
        "confirmation_required_for_write": "yes", "ready_for_apply": can_connect,
        "steps": plan._setup_wizard_steps(),
    }


def _failure(name: str, exc: Exception) -> Payload:
    return {"name": name, "ok": False, "error": f"VERIFICATION_FAILED ({type(exc).__name__})"}


async def _radio_checks(device: Device, checks: list[Payload]) -> bool:
    client = inspect._client(device)
    for endpoint, tag in (
        ("/info", "info"), ("/sources", "sources"), ("/presets", "presets"),
        ("/now_playing", "nowPlaying"), ("/getZone", "zone"),
    ):
        name = f"radio {endpoint}"
        try:
            xml = await client.get_xml(endpoint)
            root = inspect._checked_xml(xml, device, info=tag == "info")
            if root.tag != tag:
                raise ValueError("Unexpected response envelope")
            checks.append({"name": name, "ok": True, "summary": summarize_payload(xml)})
        except (HTTPException, OperationRejected):
            raise
        except Exception as exc:
            checks.append(_failure(name, exc))
            if tag == "info":
                return False
    return True


async def _registry_check(port: int) -> Payload:
    name = "basswiesn BMX registry"
    try:
        async with httpx.AsyncClient(timeout=4.0, trust_env=False, follow_redirects=False) as http:
            response = await http.get(f"http://127.0.0.1:{port}/bmx/registry/v1/services")
        return {"name": name, "ok": response.status_code == 200, "status_code": response.status_code}
    except Exception as exc:
        return _failure(name, exc)


async def verify(device: Device, host: str, port: int) -> Payload:
    route = await route_preview(device, host, port, probe=True)
    checks: list[Payload] = [
        {"name": "cloud route matches basswiesn target", "ok": route.matches, "diff_text": route.diff_text},
    ]
    # Cached route data or a port answering at a stale DHCP address is not
    # permission for further radio probes. Require current identity first.
    identified = route.current.get("sources", {}).get("http_info", {}).get("ok") is True
    if not identified:
        checks.append({"name": "radio /info", "ok": False, "error": "SETUP_IDENTITY_UNCONFIRMED"})
    elif await _radio_checks(device, checks):
        checks.append(await _registry_check(port))
        require_unprotected_device(device, action="setup_verification", requester="legacy_setup")
        ssh = await inspect._read_ssh_hosts(device.ip_address)
        hosts = verify_hosts_redirect(ssh.get("content", ""), host) if ssh.get("available") else {
            "ok": True, "mode": "cli-only", "message": ssh.get("message"), "error": ssh.get("error"),
        }
        checks.append({"name": "SSH /etc/hosts full redirect", **hosts})
    status = "ready" if all(item.get("ok") for item in checks) else "needs-attention"
    return {**route.fields(), "status": status, "checks": checks}
