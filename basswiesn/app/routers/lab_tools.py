"""Device-bound LAB observations. No discovery, playback command or user-supplied URL."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import time
from typing import Annotated, Any
from xml.etree.ElementTree import ParseError

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field, StrictBool
from sqlalchemy.orm import Session

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.routers.lab_dependencies import (
    Consent, RoomBusy, RoomID, inspection_client as _client, lab_db, reserve_rooms, target,
)
from basswiesn.app.services import lab_echo, lab_link_trace, lab_observations
from basswiesn.app.services.lab_device_report import device_report
from basswiesn.app.services.lab_playback_reports import playback_reports
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable
from basswiesn.app.services.device_settings_writer import IdentityMismatch, verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.wireless_diagnostics import net_stats_observation
from basswiesn.app.services.zone_changes import Zone

router = APIRouter(prefix="/api/lab/tools", tags=["lab-tools"])


@router.get("/{device_id}/network")
def link_history(device_id: RoomID, response: Response, hours: int = Query(24, ge=1, le=744),
                 db: Session = Depends(lab_db), *, summary: bool = False,
                 around: Annotated[int | None, Query(ge=1, le=4102444800,
                     description="Summary only: requests within ±90 s of this Unix second.")] = None,
                 ) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    device = target(db, device_id)
    now = datetime.now(UTC)
    if around is not None and not summary:
        raise HTTPException(422, detail={"code": "NETWORK_SUMMARY_REQUIRED"})
    if summary:
        return lab_observations.network_summary(db, device, now, hours, around=around)
    return {**lab_observations.network(db, device, now, hours),
            "reports": playback_reports(db, device_id, now, hours),
            "trace": lab_link_trace.report(db, device_id, int(now.timestamp()), hours),
            "diagnostics": device_report(db, device)}


def _reported_role(zone: Zone, identity: str) -> str | None:
    if zone.standalone(identity):
        return "solo"
    if zone.master == identity.upper():
        return "master"
    if any(member == identity.upper() for member, _ in zone.members):
        return "member"
    # An unrelated coordinator alone is not evidence that this radio joined.
    return None


class ClearTrace(Consent):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.post("/{device_id}/network/clear")
def clear_trace(device_id: RoomID, body: ClearTrace, response: Response,
                db: Session = Depends(lab_db)) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    target(db, device_id)
    if not body.confirm or not lab_link_trace.clear(db, device_id, body.revision):
        raise HTTPException(409, detail={"code": "TRACE_CHANGED"})
    db.commit()
    return {"cleared": True}


class Read(Consent):
    diagnostics: StrictBool = False
    echo: StrictBool = False
    display_address: StrictBool = False
    save_reading: StrictBool = False
    trace_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.post("/{device_id}/observe")
async def observe_room(device_id: RoomID, body: Read, request: Request, response: Response,
                       db: Session = Depends(lab_db)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    if (not body.confirm or ((body.echo or body.display_address or body.save_reading) and not body.diagnostics)
            or (body.trace_revision is not None and not body.save_reading)):
        raise HTTPException(422, detail={"code": "CONFIRM_READ_REQUIRED"})
    with immediate_policy_reads():
        device = target(db, device_id)
        address = device.ip_address
        expected = device_fingerprint(device)
        if not is_safe_radio_host(address) or device.device_id != device_id:
            raise HTTPException(409, detail={"code": "INVALID_ROOM"})
        try:
            with reserve_rooms(address):
                async with asyncio.timeout(19 if body.echo else 14), device_transaction([device_id]):
                    async def check() -> None:
                        if await request.is_disconnected():
                            raise HTTPException(409, detail={"code": "STOPPED"})
                        db.rollback()
                        require_lab(db)
                        current = target(db, device_id)
                        if device_fingerprint(current) != expected:
                            raise IdentityMismatch("target changed")

                    await check()
                    # Check both sides of the radio round trip. A clear from a different
                    # tab invalidates the active watch, even with a pending radio read.
                    prior = lab_link_trace.revision(db, device_id) if body.save_reading else None
                    if body.trace_revision is not None and body.trace_revision != prior:
                        raise HTTPException(409, detail={"code": "TRACE_CHANGED"})
                    client = _client(address, device_id)

                    async def read(endpoint: str) -> str:
                        await check()
                        return await client.get_xml(endpoint)

                    verify_settings_identity(device, await read("/info"))
                    started = time.monotonic()
                    xml = await read("/now_playing")
                    elapsed = round(1000 * (time.monotonic() - started))
                    result = lab_observations.playback(db, device_id, xml, int(time.time()))
                    result.update(device_id=device_id, observed_ms=elapsed, wifi=None, group=None, radio_write=False)
                    if body.diagnostics:
                        if body.echo:
                            await check()
                            result["echo"] = await lab_echo.sample(device)
                        try:
                            result["wifi"] = net_stats_observation(await read("/netStats"), device_id)
                        except (httpx.HTTPError, OSError):
                            pass
                        try:
                            zone = Zone.parse(await read("/getZone"), device_id=device_id)
                            result["group"] = _reported_role(zone, device_id)
                        except (httpx.HTTPError, OSError):
                            pass
                    verify_settings_identity(device, await read("/info"))
                    await check()
                    from basswiesn.app.services.lab_diary import record_observation

                    if body.diagnostics:
                        result["display"] = lab_observations.status_display(db, device, result, device_report(db, device))
                        if body.display_address:
                            result["display"]["ip"] = address
                        if body.save_reading:
                            result["reading_saved"] = lab_link_trace.append(db, device_id, result, expected_revision=prior)
                            if result["reading_saved"]:
                                result["trace_revision"] = lab_link_trace.revision(db, device_id)
                    record_observation(db, device_id, observation=result, xml=xml)
                    db.commit()
                    return result
        except RoomBusy:
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except (DeviceBusy, DeviceLockUnavailable):
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except IdentityMismatch:
            raise HTTPException(409, detail={"code": "ROOM_CHANGED"}) from None
        except (TimeoutError, httpx.TimeoutException):
            raise HTTPException(504, detail={"code": "TIMEOUT"}) from None
        except (httpx.NetworkError, ConnectionError):
            raise HTTPException(502, detail={"code": "RADIO_CONNECTION_LOST"}) from None
        except (ValueError, ParseError, httpx.HTTPError, OSError):
            raise HTTPException(502, detail={"code": "UNCONFIRMED"}) from None
