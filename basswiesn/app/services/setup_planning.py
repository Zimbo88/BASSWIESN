"""Legacy wizard plans, cached state and local interface suggestions.

None of these functions can contact a radio. A plan or a local backup
summary is not permission to change device settings.
"""
from __future__ import annotations

import ipaddress
from pathlib import Path
import re
import socket
from typing import Any

from basswiesn.app.core import rejections as reject
from sqlalchemy.orm import Session

from basswiesn.app.config import is_safe_radio_host, scan_cidr_for_host
from basswiesn.app.core.lan_interfaces import interface_addresses, interface_owners, is_virtual_interface
from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.services.device_service import device_summary
from basswiesn.app.services.protected_devices import is_protected_ip

SETUP_HOST_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _validated_setup_host(host: object) -> str:
    value = str(host or "").strip()
    if not value:
        raise reject.InvalidInput("basswiesn LAN host is required")
    forbidden = [';', ' ', '\t', '\n', '\r', '"', "'", '$', '`', '\\', '/', '<', '>', '&', '|']
    if any(ch in value for ch in forbidden) or not SETUP_HOST_RE.match(value):
        raise reject.InvalidInput("host must be a plain LAN hostname or IPv4 address")
    if value in {"127.0.0.1", "localhost"}:
        raise reject.InvalidInput("use the LAN IP of the computer/Raspberry, not localhost")
    if value == "content.api.bose.io":
        raise reject.InvalidInput("content.api.bose.io is the Bose cloud host, not the BASSWIESN LAN host")
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError as exc:
        raise reject.InvalidInput("host must be a reachable LAN IPv4 address") from exc
    if not is_safe_radio_host(str(parsed)) or is_protected_ip(str(parsed)):
        raise reject.InvalidInput("host must be a reachable LAN IPv4 address, not localhost or Docker")
    if is_virtual_interface(interface_owners(interface_addresses()).get(value, "")):
        raise reject.InvalidInput("host must not be a virtual interface address")
    return value


def _cloud_route_targets(host: str, port: int) -> dict[str, Any]:
    base = f"http://{host}:{port}"
    return {
        "margeServerUrl": base,
        "statsServerUrl": base,
        "swUpdateUrl": f"{base}/updates/soundtouch",
        "bmxRegistryUrl": f"{base}/bmx/registry/v1/services",
        "dns_override": {"content.api.bose.io": host, "streaming.bose.com": host},
        "device_hosts_candidates": [
            f"{host} content.api.bose.io",
            f"{host} streaming.bose.com",
            f"{host} downloads.bose.com",
        ],
    }


def _is_bridge(row: dict[str, Any]) -> bool:
    return is_virtual_interface(str(row.get("source", "")).removeprefix("interface:"))


def _outbound_lan_ip() -> str:
    return next((str(row["ip"]) for row in _lan_ip_candidates() if not _is_bridge(row)), "")


def _lan_ip_candidates() -> list[dict[str, Any]]:
    # Keep excluded addresses here for host_hint: requests naming a known
    # bridge must not override its exclusion. Physical interfaces beat DNS.
    owners = interface_owners(interface_addresses())
    sources = {host: f"interface:{name}" for host, name in owners.items()}
    if not sources:
        try:
            sources = dict.fromkeys(socket.gethostbyname_ex(socket.gethostname())[2], "hostname")
        except OSError:
            return []
    candidates: list[dict[str, Any]] = []
    for ip, source in sources.items():
        if not is_safe_radio_host(ip) or is_protected_ip(ip):
            continue
        if source == "hostname" and Path("/.dockerenv").exists() and ipaddress.ip_address(ip) in ipaddress.ip_network("172.16.0.0/12"):
            continue
        candidates.append({"ip": ip, "source": source, "suggested_cidr": scan_cidr_for_host(ip),
                           "rank": int(ip.startswith(("10.", "172.")))})
    return sorted(candidates, key=lambda item: (item["rank"], item["ip"]))


def _setup_backup_status(device: Device, db: Session) -> dict[str, Any]:
    paths = [row.path for row in db.query(ConfigBackup.path).filter(ConfigBackup.device_id == device.device_id)]
    # Radio logs also end with /info, /sources etc. A diagnostic capture
    # isn't a setup snapshot, even if its final segment looks identical.
    available = set(paths)
    route = "setup-route/before.json"
    required = ("http8090:/info", "http8090:/presets", "http8090:/sources", "http8090:/supportedURLs")
    found = {key: key in available for key in (route, *required)}
    return {
        "ready": found[route] or sum(found[key] for key in required) >= 3,
        "found": found,
        "saved_paths": sorted(paths)[-20:],
        "rule": "setup-route/before.json or at least three HTTP setup backups must exist before treating memory as checked",
    }


def _ssh_fallback_plan(host: str, port: int) -> dict[str, Any]:
    targets = _cloud_route_targets(host, port)
    b64_note = "Use SSH only if CLI 17000 is unavailable and a full backup exists. Write /mnt/nv/SoundTouchSdkPrivateCfg.xml or firmware-supported override, never require OverrideSdkPrivateCfg.xml to exist."
    hosts = "\n".join(f"{host} {domain}" for domain in ["content.api.bose.io", "streaming.bose.com", "bmx.bose.com", "events.api.bosecm.com", "worldwide.bose.com", "bose.vtuner.com", "bose2.vtuner.com"])
    return {
        "enabled": False,
        "reason": "Fallback plan only until SSH backup/restore is validated on this model.",
        "note": b64_note,
        "targets": targets,
        "read_first": ["cat /opt/Bose/etc/SoundTouchSdkPrivateCfg.xml 2>/dev/null", "cat /mnt/nv/SoundTouchSdkPrivateCfg.xml 2>/dev/null", "cat /mnt/nv/OverrideSdkPrivateCfg.xml 2>/dev/null", "cat /etc/hosts 2>/dev/null", "getpdo CurrentSystemConfiguration 2>/dev/null || true"],
        "write_plan": [
            "cp existing SDK config to /mnt/nv/SoundTouchSdkPrivateCfg.xml.basswiesn-backup before editing",
            "replace margeServerUrl/statsServerUrl/swUpdateUrl/bmxRegistryUrl with basswiesn HTTP URLs",
            "update /etc/hosts with a marked basswiesn block if DNS override is needed",
            "sync; reboot",
        ],
        "hosts_block_preview": hosts,
    }


def _setup_wizard_steps() -> list[dict[str, Any]]:
    return [
        {"key": "server", "title": "basswiesn server", "required": True, "detail": "Use the LAN IP reachable by the radio, never 127.0.0.1."},
        {"key": "radio", "title": "Find radio", "required": True, "detail": "Read /info on port 8090 and check CLI 17000 before writing."},
        {"key": "backup", "title": "Capture backup", "required": True, "detail": "Save /info, /supportedURLs, /presets, /sources, /now_playing and current route before changes."},
        {"key": "route", "title": "Write cloud route", "required": True, "detail": "Use the confirmed two-URL envswitch command; it writes the persistent SystemConfiguration PB store."},
        {"key": "reboot", "title": "Reboot and wait", "required": True, "detail": "envswitch persists the route but does not activate it immediately; an explicit reboot is required."},
        {"key": "verify", "title": "Verify", "required": True, "detail": "Read current values, radio endpoints and local BMX registry after reboot."},
        {"key": "rollback", "title": "Rollback ready", "required": True, "detail": "Keep setup-route/before.json so the previous route can be restored."},
    ]


def _setup_cli17000_commands(targets: dict[str, Any], reboot: bool = False) -> list[str]:
    # Stage every field before envswitch snapshots the configuration. Otherwise
    # a reboot may restore the previous BMX and stats URLs.
    commands = [
        f'sys configuration bmxRegistryUrl {targets["bmxRegistryUrl"]}',
        f'sys configuration margeServerUrl {targets["margeServerUrl"]}',
        f'sys configuration swUpdateUrl {targets["swUpdateUrl"]}',
        f'sys configuration statsServerUrl {targets["statsServerUrl"]}',
        f'envswitch boseurls set "{targets["margeServerUrl"]}" "{targets["swUpdateUrl"]}"',
    ]
    if reboot:
        # Live test 2026-06-20: envswitch returns OK but does not reboot by
        # itself. The new route becomes visible only after an explicit reboot.
        commands.append("sys reboot")
    return commands


def _setup_cli17000_commands_from_values(values: dict[str, Any], reboot: bool = False) -> list[str]:
    required = {tag: values.get(tag, "") for tag in CLOUD_ROUTE_TAGS}
    commands = [
        f'sys configuration bmxRegistryUrl {required["bmxRegistryUrl"]}',
        f'sys configuration statsServerUrl {required["statsServerUrl"]}',
        f'envswitch boseurls set "{required["margeServerUrl"]}" "{required["swUpdateUrl"]}"',
    ]
    if reboot:
        commands.append("sys reboot")
    return commands


CLOUD_ROUTE_TAGS = ("bmxRegistryUrl", "margeServerUrl", "swUpdateUrl", "statsServerUrl")


def _extract_cloud_route_values(payload: str) -> dict[str, str]:
    values: dict[str, str] = {}
    if not payload:
        return values
    for tag in CLOUD_ROUTE_TAGS:
        tag_match = re.search(rf"<{tag}>\s*([^<]+?)\s*</{tag}>", payload, re.IGNORECASE)
        if tag_match:
            values[tag] = tag_match.group(1).strip()
            continue
        key_match = re.search(rf"\b{tag}\b\s*[:=]\s*([^\s<]+)", payload, re.IGNORECASE)
        if key_match:
            values[tag] = key_match.group(1).strip()
            continue
        cli_block_match = re.search(rf"\b{tag}\b\s*\{{\s*text:\s*\"([^\"]+)\"", payload, re.IGNORECASE)
        if cli_block_match:
            values[tag] = cli_block_match.group(1).strip()
    return values


def _cloud_route_diff(current: dict[str, Any], targets: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"tag": tag, "current": current.get(tag, ""), "target": targets.get(tag, ""), "changed": current.get(tag, "") != targets.get(tag, "")}
        for tag in CLOUD_ROUTE_TAGS
    ]


def _cloud_route_diff_text(diff: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for row in diff:
        lines.append(f"<{row['tag']}>")
        lines.append(f"  - {row['current'] or '(not found)'}")
        lines.append(f"  + {row['target'] or '(not set)'}")
    return "\n".join(lines)


def _guided_setup_steps(device: Device) -> list[dict[str, Any]]:
    summary = device_summary(device)
    return [
        {"key": "identify", "title": "Gerät identifizieren", "status": "ready" if summary["has_info"] else "pending", "action": "GET /info und /capabilities abrufen"},
        {"key": "backup", "title": "Backup erstellen", "status": "pending", "action": "Config und aktuelle Presets sichern, vor Writes Pflicht"},
        {"key": "cloud_route", "title": "Cloud-Route setzen", "status": "pending", "action": "Bose Hostnames auf basswiesn :1516 routen"},
        {"key": "settings", "title": "Geräteeinstellungen", "status": "pending", "action": "Name, Sprache, Bass, Clock, Power Saving setzen"},
        {"key": "presets", "title": "Preset-Profil anwenden", "status": "pending", "action": "Benanntes 6er-Profil auf Slots 1-6 schreiben"},
        {"key": "verify", "title": "Verify", "status": "pending", "action": "/info, /sources, /presets, /now_playing, /getZone prüfen"},
    ]
