"""One explicit, ephemeral LAB announcement via the supported local station path.

Do not infer a /playNotification contract or app credentials from a static
route name. A return selection returns to live radio, never a seek position.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import secrets
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import get_settings
from basswiesn.app.models import Device, Station
from basswiesn.app.services.announcement_clip import Clip, ClipOwner
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.lab_interruption import Baseline, SessionRadio
from basswiesn.app.services.orion import StationDescriptor, station_location
from basswiesn.app.services.xml import content_item_xml

_WINDOW = 45
_MAX_PENDING = 8
_CONNECTION_TIMEOUT = 6.0
_TRAIL = 4.0


class Preview(BaseModel):
    status: Literal["CHECKED"] = "CHECKED"
    revision: str
    seconds: float
    volume: int
    expires_in: int = _WINDOW
    playback_started: Literal[False] = False


class Receipt(BaseModel):
    status: Literal["RETURN_VERIFIED", "CLIP_UNCONFIRMED", "RECONCILE"]
    volume: int
    returned: bool
    clip_dispatched: bool
    audible_audio_verified: Literal[False] = False
    automatic_retry: Literal[False] = False
    backups: list[str]


@dataclass(frozen=True, repr=False)
class _Pending:
    before: Baseline
    clip: Clip
    deadline: float


_pending: dict[str, _Pending] = {}


def _client(ip_address: str, *, device_id: str, request_purpose: str, trigger: str) -> SoundTouchClient:
    return SoundTouchClient(ip_address, device_id=device_id, get_timeout=2, post_timeout=3,
                            request_purpose="announcement_lab", trigger="explicit_announcement")


def _enabled(db: Session, device: Device) -> None:
    if not get_settings().experimental_announcements:
        raise ValueError("PILOT_DISABLED")


async def prepare(db: Session, device: Device, clip: Clip) -> Preview:
    async with device_transaction([device.device_id]):
        radio = SessionRadio(db, device, _client, _enabled)
        before = await radio.baseline()
        # A newer checked file invalidates stale confirmations in another tab.
        for token, older in tuple(_pending.items()):
            if older.before.target[0] == before.target[0]:
                _pending.pop(token, None)
        if len(_pending) >= _MAX_PENDING:
            raise ValueError("PILOT_BUSY")
        revision = secrets.token_hex(24)
        loop = asyncio.get_running_loop()
        _pending[revision] = _Pending(before, clip, loop.time() + _WINDOW)
        loop.call_later(_WINDOW, _pending.pop, revision, None)
        return Preview(revision=revision, seconds=round(clip.duration, 3), volume=before.volume)


async def _deliver(owner: ClipOwner, radio: SessionRadio, before: Baseline, desired: Selection) -> bool:
    try:
        async with asyncio.timeout(_CONNECTION_TIMEOUT):
            await owner.ready.wait()
    except TimeoutError:
        return False
    if owner.closed.is_set():
        return False
    await radio.verify(before, desired)
    owner.release.set()
    # Do not let a response, a silent pre-roll or the expected duration of
    # a clip stand in for transfer and an independent player observation.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + owner.clip.duration + 5.0
    while not owner.delivered.is_set():
        if owner.closed.is_set() or loop.time() >= deadline:
            return False
        try:
            async with asyncio.timeout(2):
                await owner.delivered.wait()
        except TimeoutError:
            await radio.verify(before, desired)
    await asyncio.sleep(_TRAIL)
    return not owner.closed.is_set()


async def play(db: Session, device: Device, revision: str) -> Receipt:
    # Burning the one-use preview precedes the lock and any radio contact.
    pending = _pending.pop(revision, None)
    if pending is None or pending.deadline <= asyncio.get_running_loop().time():
        raise ValueError("PREVIEW_EXPIRED")
    before = pending.before
    radio = SessionRadio(db, device, _client, _enabled)
    if before.target != radio.target:
        raise ValueError("TARGET_CHANGED")
    owner = ClipOwner(pending.clip, device.device_id, device.ip_address)
    clip_url = f"{before.origin}/lab-notice/{owner.ticket}.mp3"
    location = station_location(StationDescriptor("BASSWIESN LAB", clip_url, stream_format="mp3"), db)
    xml = content_item_xml(Station(name="BASSWIESN LAB"), location, include_container_art=False)
    dispatched = returned = False
    async with device_transaction([device.device_id]):
        if pending.deadline <= asyncio.get_running_loop().time():
            raise ValueError("PREVIEW_EXPIRED")
        async with owner.serving():
            try:
                playing = await radio.switch(before, before.selection, xml)
                dispatched = await _deliver(owner, radio, before, playing)
                # If the clip transfer failed while our exact source is still
                # active, honour the user's return request. No blind retries.
                await radio.switch(before, playing, before.xml)
                returned = True
            except Exception:
                db.rollback()
                if not radio.backups:
                    raise
    return Receipt(status=("RETURN_VERIFIED" if dispatched else "CLIP_UNCONFIRMED") if returned else "RECONCILE",
                   volume=before.volume, returned=returned, clip_dispatched=dispatched, backups=radio.backups)
