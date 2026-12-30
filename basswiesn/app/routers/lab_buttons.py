"""LAB browser shortcuts. Editing a binding is never a radio command."""
from __future__ import annotations

from typing import Any
from xml.etree.ElementTree import ParseError

from fastapi import APIRouter, Depends, HTTPException, Request, Response
import httpx
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.models import Device
from basswiesn.app.routers import station_requests
from basswiesn.app.routers.lab_dependencies import PrivateInput, RoomID, lab_db, target
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services import lab_buttons as bindings
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable
from basswiesn.app.services.device_settings_writer import SettingsOperationError, apply_settings, verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.firmware_lab import bound_observation, player_selection
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.room_favorites import Version
from basswiesn.app.services.settings_contract import plan_setting, read_actual_mute, read_actual_volume
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from basswiesn.app.services.zone_changes import Zone

router = APIRouter(prefix="/api/lab/buttons", tags=["lab-buttons"])


class PadRef(PrivateInput):
    device_id: RoomID


class KeyRef(PadRef):
    revision: Version
    gesture: bindings.Gesture


class Edit(KeyRef):
    choice: Version | None
    enabled: bool


class Activate(KeyRef):
    confirm: bool


@router.post("")
def read(body: PadRef, response: Response, db: Session = Depends(lab_db)) -> bindings.View:
    response.headers["Cache-Control"] = "no-store"
    try:
        return bindings.current(db, target(db, body.device_id)).view
    except ValueError:
        raise HTTPException(409, detail={"code": "BUTTONS_UNAVAILABLE"}) from None


@router.post("/save")
async def edit(body: Edit, response: Response, db: Session = Depends(lab_db)) -> bindings.View:
    response.headers["Cache-Control"] = "no-store"
    try:
        async with device_transaction([body.device_id]):
            device = target(db, body.device_id)
            current = bindings.current(db, device, body.revision)
            current.edit(body.gesture, body.choice, body.enabled)
            current.commit()
            return bindings.current(db, device).view
    except (ValueError, DeviceBusy, DeviceLockUnavailable):
        raise HTTPException(409, detail={"code": "BUTTONS_CHANGED"}) from None


async def _night(db: Session, device: Device) -> int:
    """Reduce this single playing radio once. Never increase, unmute or wake."""
    identity = device.device_id
    expected = device_fingerprint(device)

    def guard(session: Session, row: Device) -> None:
        session.refresh(row)
        require_lab(session)
        enforce_ip_write_guard(session, row)
        if expected != device_fingerprint(row) or load_audio_safety(session, identity).locked:
            raise ValueError("TARGET_CHANGED")

    guard(db, device)
    client = SoundTouchClient(device.ip_address, device_id=identity, request_purpose="firmware_lab",
                              trigger="manual", get_timeout=2)
    verify_settings_identity(device, await client.get_xml("/info"))
    selection, _ = player_selection(await client.get_xml("/now_playing"), identity)
    if selection.play_status != "PLAY_STATE" or selection.source == "STANDBY":
        raise ValueError("NOT_PLAYING")
    volume = bound_observation(await client.get_xml("/volume"), identity, "volume")
    before = read_actual_volume(volume, require_settled=True)
    if read_actual_mute(volume):
        raise ValueError("MUTED")
    if not Zone.parse(await client.get_xml("/getZone"), device_id=identity).standalone(identity):
        raise ValueError("GROUP_ACTIVE")
    guard(db, device)
    if before <= bindings.NIGHT_LIMIT:
        return before
    report = await apply_settings(
        db, device, [plan_setting("volume", bindings.NIGHT_LIMIT)], expected_previous={"volume": before},
        client_factory=SoundTouchClient, guard=guard,
    )
    if report.get("status") != "VERIFIED" or report.get("device_id") != identity:
        raise ValueError("UNVERIFIED")
    return bindings.NIGHT_LIMIT


@router.post("/apply")
async def apply(body: Activate, request: Request, response: Response,
                db: Session = Depends(lab_db)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    if not body.confirm:
        raise HTTPException(422, detail={"code": "CONFIRMATION_REQUIRED"})
    with immediate_policy_reads():
        try:
            async with device_transaction([body.device_id]):
                device = target(db, body.device_id)
                expected = device_fingerprint(device)
                if device.device_id != body.device_id or not is_safe_radio_host(device.ip_address):
                    raise ValueError("INVALID_TARGET")
                enforce_ip_write_guard(db, device)
                current = bindings.current(db, device, body.revision)
                choice = current.resolve(body.gesture)
                # Scenes have a separate, topology-bound preview and consent flow.
                if choice.action == "scene":
                    raise ValueError("PREVIEW_REQUIRED")
                current.commit()
                db.refresh(device)
                require_lab(db)
                enforce_ip_write_guard(db, device)
                if expected != device_fingerprint(device) or bindings.current(db, device).resolve(body.gesture) != choice:
                    raise ValueError("TARGET_CHANGED")
                verified = {"device_id": body.device_id, "action": choice.action, "verified": True}
                if choice.action == "night":
                    return {**verified, "volume": await _night(db, device)}
                if choice.action != "station" or choice.id is None:
                    raise ValueError("UNKNOWN_ACTION")


                result = await station_requests.start(
                    body.device_id, choice.id, {"dry_run": False, "trigger": "lab_buttons"}, request, db,
                )
                if (result.get("verified") is not True or result.get("device_id") != body.device_id
                        or result.get("station_id") != choice.id or result.get("status") != "VERIFIED"):
                    raise ValueError("UNVERIFIED")
                return {**verified, "station_id": choice.id}
        except (ValueError, DeviceBusy, DeviceLockUnavailable, SettingsOperationError,
                ParseError, OSError, httpx.HTTPError):
            raise HTTPException(409, detail={"code": "BUTTON_UNCONFIRMED"}) from None
