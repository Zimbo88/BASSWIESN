"""Shared request preconditions used by web handlers and scheduled actions.

Keep the existing rejection responses for API and scheduler callers. These
checks do not replace the identity and read-back checks at dispatch time.
"""
import ipaddress
import re
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.models import Device, Setting
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.release_scope import require_lab


def parse_start_volume(
    db: Session, value: object, *, maximum: int, allow_ceiling: bool,
) -> tuple[int | None, int | None]:
    """Keep the original integer contract. Old servers reject a ceiling
    object rather than silently treating a maximum as a volume to set.
    """
    if value is None:
        return None, None
    if type(value) is int and 0 <= value <= maximum:
        return value, None
    if allow_ceiling and isinstance(value, dict) and value.keys() == {"ceiling"}:
        limit = value["ceiling"]
        if type(limit) is int and 0 <= limit <= 5:
            require_lab(db)
            return None, limit
    raise HTTPException(status_code=400, detail=f"invalid safe_volume (integer 0..{maximum} or LAB ceiling)")


class IpRule(NamedTuple):
    """Address allow-list only. Protected identity checks always take precedence."""
    enabled: bool
    allows_address: bool


def ip_rule(db: Session, device: Device) -> IpRule:
    # Keep session-local Setting objects (including pending edits), but do
    # not materialize unrelated settings on every single guarded read.
    rows = {row.key: row.value for row in db.query(Setting).filter(
        Setting.key.in_(("ip_write_guard", "ip_write_allowed_ips"))
    ).all()}
    if rows.get("ip_write_guard", "false").lower() not in {"true", "1", "yes", "on"}:
        return IpRule(enabled=False, allows_address=True)
    configured = re.split(r"[\s,;]+", rows.get("ip_write_allowed_ips", "").strip())
    allowed = {value for value in configured if value}
    allowed.update(get_settings().setup_write_radio_ips)
    allowed = {value for value in allowed if _valid_ip(value)}
    return IpRule(enabled=True, allows_address=device.ip_address in allowed)


def enforce_ip_write_guard(db: Session, device: Device) -> None:
    require_unprotected_device(device, action="radio_write", requester="ip_write_guard")
    if not ip_rule(db, device).allows_address:
        raise HTTPException(status_code=403, detail=f"IP Write Guard blockiert Schreibzugriff auf {device.ip_address}. In Einstellungen freigeben oder Guard deaktivieren.")


def _valid_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def device_or_404(db: Session, device_id: str) -> Device:
    device = db.query(Device).filter(Device.device_id == device_id).one_or_none()
    if device is None:
        raise HTTPException(status_code=404, detail="device not found")
    return device


def memory_check_plan(device: Device) -> dict[str, Any]:
    return {
        "required_before_write": True,
        "device_id": device.device_id,
        "ip_address": device.ip_address,
        "checks": [
            "GET /info reachable on port 8090",
            "GET /supportedURLs contains target endpoint",
            "backup of current /presets and relevant settings exists",
            "for SSH/config writes: read /mnt/nv state with old POSIX-safe commands only",
        ],
        "legacy_shell_note": "Radios are 2013-era embedded Linux. Prefer sh, cat, ls, df, du, grep, sed, awk, curl/wget; avoid modern bashisms and GNU-only options.",
    }


def require_memory_checked(device: Device, payload: dict[str, Any], *, write_only: bool = False) -> None:
    # Dedicated apply/rollback URLs never serve previews. Their callers do
    # not send dry_run, and an explicit preview must never reach a write.
    preview = payload.get("dry_run", not write_only)
    if type(preview) is not bool or (write_only and preview):
        raise HTTPException(status_code=400, detail="invalid preview mode for this operation")
    if preview:
        return
    if payload.get("memory_checked") is not True:
        raise HTTPException(status_code=409, detail={"error": "memory check required before radio write", "memory_check": memory_check_plan(device)})
