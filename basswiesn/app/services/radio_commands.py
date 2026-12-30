"""Shared key and power requests for HTTP callers and local timers.

The participant list is an internal ownership scope, never a payload field.
Only the web adapter converts a pending power read-back into an HTTP 202.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Literal

from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core.setup_mode import is_yes_confirmation
from basswiesn.app.models import Device
from basswiesn.app.services.catalogs import KEY_COMMANDS
from basswiesn.app.services.device_policy import policy_for_device
from basswiesn.app.services.device_power import POWER_PATHS, PowerActionError, execute_power
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.key_actions import KeyActionError, execute_key
from basswiesn.app.services.radio_client_factory import radio_client_for
from basswiesn.app.services.write_guard import device_or_404, enforce_ip_write_guard, parse_start_volume


class ControlFailure(Exception):
    def __init__(
        self, reason: Literal["INVALID", "BLOCKED", "RETIRED", "UNVERIFIED"],
        detail: str | dict[str, Any],
    ) -> None:
        super().__init__(f"CONTROL_{reason}")
        self.reason = reason
        self.detail = detail


def _preview(payload: dict[str, Any], *, default: bool) -> bool:
    # Preserve the distinct defaults of the two existing APIs. Never
    # interpret null, 0 or an empty container as consent to a live write.
    value = payload.get("dry_run", default)
    if type(value) is not bool:
        raise ControlFailure("INVALID", "dry_run must be a JSON boolean")
    return value


async def key_command(
    device_id: str, payload: dict[str, Any], db: Session, *,
    participants: Sequence[Device] | None = None,
    expected_unmuted: tuple[Selection, int] | None = None,
    client: Callable[..., SoundTouchClient] = SoundTouchClient,
) -> dict[str, Any]:
    device = device_or_404(db, device_id)
    key = str(payload.get("key") or "").strip().upper()
    if key not in {item["key"] for item in KEY_COMMANDS}:
        raise ControlFailure("INVALID", "unsupported key command")
    safe_volume, ceiling = parse_start_volume(
        db, payload.get("safe_volume"), maximum=100,
        allow_ceiling=participants is None and key.startswith("PRESET_"),
    )
    if _preview(payload, default=False):
        return {"dry_run": True, "device_id": device.device_id, "target": device.ip_address, "path": "/key",
                "sequence": [f'<key state="{state}" sender="Gabbo">{key}</key>' for state in ("press", "release")]}
    enforce_ip_write_guard(db, device)
    policy = policy_for_device(device, db)
    if key == "POWER" and not policy.allow_automatic_power_key and not is_yes_confirmation(payload.get("confirmation")):
        raise ControlFailure("BLOCKED", {"error": "device policy confirmation required",
                                                    "device_id": device.device_id, "expected": "YES"})
    try:
        return await execute_key(
            db, device, key, safe_volume=safe_volume, participants=participants, volume_ceiling=ceiling,
            expected_unmuted=expected_unmuted,
            trigger=str(payload.get("trigger") or "api"),
            client_factory=lambda item: radio_client_for(item, factory=client, purpose="key_command",
                trigger=str(payload.get("trigger") or "api"), policy=policy_for_device(item, db)),
            guard=enforce_ip_write_guard,
        )
    except KeyActionError as exc:
        code = exc.detail["code"]
        unconfirmed = code in {"KEY_READBACK_MISMATCH", "KEY_OUTCOME_UNKNOWN", "KEY_RESULT_COMMIT_FAILED", "KEY_CEILING_EXCEEDED"}
        raise ControlFailure("UNVERIFIED" if unconfirmed else "BLOCKED", exc.detail) from None


async def power_command(
    device_id: str, action: str, payload: dict[str, Any], db: Session, *,
    expected_unmuted: tuple[Selection, int] | None = None,
    client: Callable[..., SoundTouchClient] = SoundTouchClient,
) -> dict[str, Any]:
    device = device_or_404(db, device_id)
    preview = _preview(payload, default=True)
    if action == "power_management":
        raise ControlFailure("RETIRED", "powerManagement/battery probing is not part of the regular BASSWIESN runtime")
    if action not in POWER_PATHS:
        raise ControlFailure("INVALID", "unsupported power action")
    path = POWER_PATHS[action]
    state_changing = action in {"standby", "low_power_standby"}
    confirmation_required = "YES" if state_changing else ""
    if preview:
        return {
            "dry_run": True,
            "device_id": device.device_id,
            "target": device.ip_address,
            "path": path,
            "http_method": "GET",
            "confirmation_required": confirmation_required,
            "danger": "lowPowerStandby can drop the network and require hardware wake" if action == "low_power_standby" else "standby stops playback" if action == "standby" else "read-only status",
        }
    if state_changing and not is_yes_confirmation(payload.get("confirmation")):
        raise ControlFailure("BLOCKED", {"error": "power action confirmation required", "expected": confirmation_required})
    try:
        result = await execute_power(db, device, action, client_factory=client, guard=enforce_ip_write_guard,
                                     expected_unmuted=expected_unmuted)
    except PowerActionError as exc:
        raise ControlFailure("UNVERIFIED" if exc.detail["reconciliation_required"] else "BLOCKED", exc.detail) from None
    return result
