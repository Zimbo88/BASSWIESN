"""An explicitly requested two-stream LAB audition, not a stereo firmware command."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import sys
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.models import Device
from basswiesn.app.routers.lab_dependencies import (
    RoomID, ZoneConsent, lab_db, reserve_rooms, target,
)
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.announcements import _validate_target
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.lab_interruption import Baseline, SessionRadio
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.stereo_encoder import MAX_PCM, encode, encoder_available
from basswiesn.app.services.stereo_relay import connect
from basswiesn.app.services.stereo_trial import StereoResult, approve, consume, run_trial

router = APIRouter(prefix="/api/lab/stereo", tags=["stereo-lab"])
relay_router = APIRouter(tags=["stereo-stream"])
_encoding = asyncio.Semaphore(1)


class Pair(ZoneConsent):
    device_ids: list[RoomID] = Field(min_length=2, max_length=2)


class Trial(Pair):
    revision: str = Field(pattern=r"^[a-f0-9]{48}$")
    rate: Literal[44100, 48000]
    pcm: str = Field(max_length=MAX_PCM * 4 // 3)


class Preview(BaseModel):
    revision: str
    levels: list[int]
    expires_in: int = 90


def _client(ip_address: str, *, device_id: str, request_purpose: str, trigger: str) -> SoundTouchClient:
    return SoundTouchClient(
        ip_address,
        device_id=device_id,
        request_purpose="stereo_lab",
        trigger="manual",
        get_timeout=2,
        post_timeout=4,
    )


def _guard(db: Session, device: Device) -> None:
    enforce_ip_write_guard(db, device)


@asynccontextmanager
async def _owned(db: Session, pair: Pair) -> AsyncIterator[tuple[list[SessionRadio], list[Baseline]]]:
    if not pair.confirm:
        raise HTTPException(422, detail={"code": "CONFIRM_READ_REQUIRED"})
    if not sys.platform.startswith("linux") or not encoder_available():
        raise HTTPException(503, detail={"code": "STEREO_ENCODER_REQUIRED"})
    try:
        with immediate_policy_reads():
            devices = [target(db, key) for key in pair.device_ids]
            for key, device in zip(pair.device_ids, devices, strict=True):
                if key != device.device_id:
                    raise ValueError("ROOM_CHANGED")
                _validate_target(db, key)
                _guard(db, device)
            addresses = {canonical_peer(d.ip_address) for d in devices}
            if len(addresses) != 2 or not all(addresses):
                raise ValueError("ROOM_BUSY")
            with reserve_rooms(*addresses):
                radios = [SessionRadio(db, d, _client, _guard) for d in devices]
                db.rollback()
                async with device_transaction(pair.device_ids):
                    async with asyncio.timeout(22):
                        snapshots = [await radio.baseline() for radio in radios]
                    yield radios, snapshots
    except HTTPException as exc:
        raise HTTPException(exc.status_code, detail={"code": "ROOM_ACCESS_DENIED"}) from None
    except TimeoutError:
        raise HTTPException(504, detail={"code": "STEREO_TIMEOUT"}) from None
    except Exception as exc:
        code = str(exc)
        if code not in {
            "ROOM_BUSY",
            "PREVIEW_CHANGED",
            "QUIET_VOLUME_REQUIRED",
            "SOLO_RADIO_REQUIRED",
            "LOCAL_STATION_REQUIRED",
            "SELECT_UNCONFIRMED",
        }:
            code = "STEREO_UNCONFIRMED"
        raise HTTPException(409, detail={"code": code}) from None


@router.post("/check")
async def stereo_check(body: Pair, response: Response, db: Session = Depends(lab_db)) -> Preview:
    response.headers["Cache-Control"] = "no-store"
    async with _owned(db, body) as (_, snapshots):
        return Preview(revision=approve(snapshots), levels=[b.volume for b in snapshots])


@router.post("/run")
async def stereo_run(request: Request, response: Response, db: Session = Depends(lab_db)) -> StereoResult:
    response.headers["Cache-Control"] = "no-store"
    if request.headers.get("content-type", "").partition(";")[0] != "application/json":
        raise HTTPException(422, detail={"code": "JSON_REQUIRED"})
    if _encoding.locked():
        raise HTTPException(409, detail={"code": "ROOM_BUSY"})
    async with _encoding:
        data = bytearray()
        try:
            async with asyncio.timeout(12):
                async for block in request.stream():
                    if len(block) + len(data) > MAX_PCM * 4 // 3 + 1024:
                        raise HTTPException(413, detail={"code": "TOO_LARGE"})
                    data.extend(block)
            body = Trial.model_validate_json(data)
            pcm = base64.b64decode(body.pcm, validate=True)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(422, detail={"code": "INVALID_AUDIO"}) from None
        async with _owned(db, body) as (radios, snapshots):
            consume(body.revision, snapshots)
            programme = await encode(pcm, body.rate)
            return await run_trial(db, radios, snapshots, programme, request.is_disconnected)


async def _frames(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> AsyncIterator[bytes]:
    try:
        async with asyncio.timeout(120):
            while block := await asyncio.wait_for(reader.read(8192), 4):
                yield block
    except (TimeoutError, OSError):
        return
    finally:
        writer.close()


@relay_router.get("/lab-stereo/{ticket}.mp3")
async def deliver_channel(ticket: str, request: Request) -> StreamingResponse:
    peer = canonical_peer(request.client.host if request.client else "")
    if not peer or request.headers.get("range") not in {None, "bytes=0-"}:
        raise HTTPException(416)
    try:
        reader, writer = await connect(ticket, peer)
    except Exception:
        raise HTTPException(404) from None

    async def close() -> None:
        writer.close()

    return StreamingResponse(
        _frames(reader, writer),
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store", "Accept-Ranges": "none"},
        background=BackgroundTask(close),
    )
