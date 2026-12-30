"""LAB event catalogue and strictly bounded, user-started observations."""
from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from basswiesn.app.adapters.radio_notifications import listen
from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.routers.lab_dependencies import (
    Consent, RoomBusy, RoomID, inspection_client as _client, lab_db, reserve_rooms, target,
)
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.radio_error_catalog import CATALOG, CatalogEntry
from basswiesn.app.services.radio_watch import Sample, sample

router = APIRouter(prefix="/api/lab/radio-watch", tags=["radio-watch"])


@router.get("/catalog", dependencies=[Depends(lab_db)])
def error_catalog(response: Response) -> list[CatalogEntry]:
    response.headers["Cache-Control"] = "no-store"
    return list(CATALOG)


class WatchRequest(Consent):
    purpose: Literal["diagnostics", "library"] = "diagnostics"


@router.post("/{device_id}/sample")
async def watch_sample(
    device_id: RoomID, body: WatchRequest, request: Request, response: Response, db: Session = Depends(lab_db),
) -> Sample:
    response.headers["Cache-Control"] = "no-store"
    if not body.confirm:
        raise HTTPException(422, detail={"code": "CONFIRM_READ_REQUIRED"})
    with immediate_policy_reads():
        try:
            device = target(db, device_id)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
        address, saved_name = device.ip_address, device.name
        if device.device_id != device_id or not is_safe_radio_host(address):
            raise HTTPException(409, detail={"code": "INVALID_ROOM"})
        db.rollback()
        # Share the foreground inspection lock; never compete with a zone or firmware sample.
        try:
            with reserve_rooms(address):
                async with asyncio.timeout(12):
                    return await sample(
                        _client(address, device_id), device_id, saved_name,
                        lambda: listen(address, device_id), request.is_disconnected,
                        hints_only=body.purpose == "library",
                    )
        except RoomBusy:
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except HTTPException as exc:
            raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
        except TimeoutError:
            raise HTTPException(504, detail={"code": "TIMEOUT"}) from None
        except ValueError as exc:
            code = "IDENTITY_MISMATCH" if str(exc) == "IDENTITY_MISMATCH" else "INVALID_RADIO_RESPONSE"
            raise HTTPException(502, detail={"code": code}) from None
        except Exception:
            raise HTTPException(502, detail={"code": "RADIO_UNAVAILABLE"}) from None
