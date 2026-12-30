"""Separate admin consent from the one-shot device-facing MP3 response."""
from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field, StrictBool
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from basswiesn.app.config import get_settings
from basswiesn.app.routers.lab_dependencies import (
    PrivateInput, RoomID, lab_db, reserve_rooms, target,
)
from basswiesn.app.services import announcement_lab as lab
from basswiesn.app.services.announcement_clip import Clip, connect_clip, relay_frames
from basswiesn.app.services.protected_devices import immediate_policy_reads

router = APIRouter(prefix="/api/lab/announcements", tags=["announcement-lab"])
relay_router = APIRouter(tags=["announcement-clip"])


class Check(PrivateInput):
    device_id: RoomID
    confirm: StrictBool
    clip: str = Field(min_length=1, max_length=213336, repr=False)


class Play(PrivateInput):
    device_id: RoomID
    confirmation: Literal["PLAY_ONCE_AND_RETURN"]
    revision: str = Field(pattern=r"^[a-f0-9]{48}$", repr=False)


def _problem(code: str, status: int = 409) -> HTTPException:
    return HTTPException(status, detail={"code": code}, headers={"Cache-Control": "no-store"})


@router.post("/check")
async def notice_check(body: Check, response: Response, db: Session = Depends(lab_db)) -> lab.Preview:
    response.headers["Cache-Control"] = "no-store"
    if not get_settings().experimental_announcements:
        raise _problem("PILOT_DISABLED")
    if not body.confirm:
        raise _problem("CONFIRM_READ_REQUIRED", 422)
    try:
        clip = await Clip.parse(body.clip)
    except ValueError:
        raise _problem("INVALID_MP3", 422) from None
    device_id = body.device_id
    try:
        with immediate_policy_reads():
            device = target(db, device_id)
            if device.device_id != device_id:
                raise _problem("TARGET_CHANGED")
            with reserve_rooms(device.ip_address):
                async with asyncio.timeout(15):
                    return await lab.prepare(db, device, clip)
    except HTTPException as error:
        raise _problem("TARGET_DENIED", error.status_code) from None
    except TimeoutError:
        raise _problem("READ_TIMEOUT", 504) from None
    except Exception as error:
        safe = {"SELECT_UNCONFIRMED", "STATION_CHANGED", "QUIET_VOLUME_REQUIRED", "LOCAL_STATION_REQUIRED",
                "SOLO_RADIO_REQUIRED", "PILOT_BUSY", "ROOM_BUSY"}
        raise _problem(str(error) if str(error) in safe else "CHECK_FAILED") from None


@router.post("/play")
async def notice_play(body: Play, response: Response, db: Session = Depends(lab_db)) -> lab.Receipt:
    response.headers["Cache-Control"] = "no-store"
    if not get_settings().experimental_announcements:
        raise _problem("PILOT_DISABLED")
    device_id = body.device_id
    try:
        with immediate_policy_reads():
            device = target(db, device_id)
            if device.device_id != device_id:
                raise _problem("TARGET_CHANGED")
            with reserve_rooms(device.ip_address):
                async with asyncio.timeout(50):
                    result = await lab.play(db, device, body.revision)
            if result.status != "RETURN_VERIFIED":
                response.status_code = 409
            return result
    except HTTPException as error:
        raise _problem("TARGET_DENIED", error.status_code) from None
    except TimeoutError:
        raise _problem("NOTICE_TIMEOUT_RECONCILE", 504) from None
    except Exception:
        raise _problem("CHECK_ROOM_BEFORE_RETRY") from None


@relay_router.get("/lab-notice/{ticket}.mp3")
async def deliver_notice(request: Request, ticket: str) -> StreamingResponse:
    # Browser-supplied forwarding headers never stand in for the socket peer.
    if (not get_settings().experimental_announcements or not request.client
            or request.url.query or request.headers.get("range") not in {None, "bytes=0-"}):
        raise _problem("NOT_FOUND", 404)
    try:
        reader, writer = await connect_clip(ticket, request.client.host)
    except (TimeoutError, EOFError, OSError, ValueError):
        raise _problem("NOT_FOUND", 404) from None

    async def close() -> None:
        writer.close()

    return StreamingResponse(relay_frames(reader, writer), media_type="audio/mpeg",
                             headers={"Cache-Control": "no-store", "Accept-Ranges": "none"},
                             background=BackgroundTask(close))
