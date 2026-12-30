"""LAB: saved evidence and explicitly requested, device-bound observations."""
from __future__ import annotations

import asyncio
from typing import Any
from xml.etree.ElementTree import ParseError

from fastapi import APIRouter, Depends, HTTPException, Request, Response
import httpx
from pydantic import Field
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.routers import station_requests
from basswiesn.app.routers.lab_dependencies import PrivateInput, RoomID, lab_db, target
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services import smart_diagnostics, smart_profile, smart_timeline
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable
from basswiesn.app.services.device_settings_writer import verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.release_scope import require_lab

router = APIRouter(prefix="/api/lab/smart", tags=["smart-lab"])


class Sample(PrivateInput):
    xml: str = Field(min_length=1, max_length=smart_diagnostics.MAX_XML_BYTES)


class Capture(PrivateInput):
    text: str = Field(min_length=1, max_length=smart_timeline.MAX_BYTES)


class Consent(PrivateInput):
    confirm: bool


class RecallRequest(Consent):
    station_id: int = Field(ge=1, le=2**53-1)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    ceiling: int = Field(ge=0, le=1)


@router.post("/diagnostics", dependencies=[Depends(lab_db)])
def diagnostics(body: Sample, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return smart_diagnostics.inspect(body.xml)
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_DIAGNOSTIC_XML"}) from None


@router.post("/timeline", dependencies=[Depends(lab_db)])
def timeline(body: Capture, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return smart_timeline.inspect(body.text)
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_CAPTURE"}) from None


@router.post("/{device_id}/profile")
async def profile(device_id: RoomID, body: Consent, response: Response,
                  db: Session = Depends(lab_db)) -> smart_profile.Profile:
    response.headers["Cache-Control"] = "no-store"
    if not body.confirm:
        raise HTTPException(422, detail={"code": "CONFIRM_READ_REQUIRED"})
    with immediate_policy_reads():
        device = target(db, device_id)
        if not is_safe_radio_host(device.ip_address) or device.device_id != device_id:
            raise HTTPException(409, detail={"code": "INVALID_ROOM"})
        expected = device_fingerprint(device)

        def verify() -> None:
            db.refresh(device)
            require_lab(db)
            enforce_ip_write_guard(db, device)
            if expected != device_fingerprint(device):
                raise ValueError("ROOM_CHANGED")

        try:
            async with asyncio.timeout(12), device_transaction([device_id]):
                verify()
                client = SoundTouchClient(device.ip_address, device_id=device_id,
                                          request_purpose="firmware_lab", trigger="manual", get_timeout=2)
                verify_settings_identity(device, await client.get_xml("/info"))
                verify()
                result = await smart_profile.read_profile(db, client, device_id)
                verify()
                verify_settings_identity(device, await client.get_xml("/info"))
                verify()
                return result
        except (DeviceBusy, DeviceLockUnavailable):
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except (ValueError, ParseError, LookupError, OSError, httpx.HTTPError):
            raise HTTPException(409, detail={"code": "PROFILE_UNCONFIRMED"}) from None


@router.post("/{device_id}/recall")
async def recall(device_id: RoomID, body: RecallRequest, request: Request,
                 db: Session = Depends(lab_db)) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(422, detail={"code": "CONFIRMATION_REQUIRED"})
    target(db, device_id)


    return await station_requests.start(
        device_id, body.station_id, {"safe_volume": {"ceiling": body.ceiling}, "trigger": "lab_radio_recall"},
        request, db, recall_revision=body.revision,
    )
