"""Two explicitly chosen rooms. Split audio is not a native group."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import secrets
import time
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Station
from basswiesn.app.services.announcements import _validate_target
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.lab_interruption import Baseline, SessionRadio
from basswiesn.app.services.orion import StationDescriptor, station_location
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.stereo_encoder import Programme
from basswiesn.app.services.stereo_relay import StereoRelay
from basswiesn.app.services.xml import content_item_xml

# Only digests are retained. The API never accepts arbitrary station XML,
# stream URLs, device addresses or an unattended schedule from the browser.
_pending: dict[str, tuple[float, str]] = {}


def _revision(pair: list[Baseline]) -> str:
    return sha256(json.dumps([asdict(s) for s in pair], sort_keys=True).encode()).hexdigest()


def approve(pair: list[Baseline]) -> str:
    now = time.monotonic()
    for key, (expiry, _) in list(_pending.items()):
        if expiry < now:
            del _pending[key]
    if len(_pending) >= 64:
        raise ValueError("PREVIEW_LIMIT")
    nonce = secrets.token_hex(24)
    _pending[nonce] = (now + 90, _revision(pair))
    return nonce


def consume(nonce: str, pair: list[Baseline]) -> None:
    expiry, revision = _pending.pop(nonce, (0, ""))
    if expiry < time.monotonic() or not secrets.compare_digest(_revision(pair), revision):
        raise ValueError("PREVIEW_CHANGED")


class StereoResult(BaseModel):
    status: Literal["COMPLETED", "ABORTED", "RECONCILE"]
    attempted: list[bool]
    returned: list[bool]
    both_requested: bool
    programme_sent: bool
    phase: Literal["SELECTING", "WAIT_STREAMS", "CHECKING", "STREAMING", "RETURN"]
    acoustic_sync_verified: Literal[False] = False
    automatic_retry: Literal[False] = False


@dataclass
class Output:
    radio: SessionRadio
    before: Baseline
    selection: Selection
    xml: str
    attempted: bool = False
    returned: bool = False

    async def restore(self) -> None:
        # A local user may have taken over even after an apparent timeout.
        # A different source, topology, level or identity forbids cleanup writes.
        try:
            async with asyncio.timeout(16):
                current = await self.radio.current(self.before)
                if self.attempted and current == self.selection:
                    await self.radio.switch(self.before, current, self.before.xml)
                await self.radio.verify(self.before, self.before.selection)
                self.returned = True
        except Exception:
            self.returned = False


def output(db: Session, radio: SessionRadio, before: Baseline, ticket: str, channel: str) -> Output:
    url = f"{before.origin}/lab-stereo/{ticket}.mp3"
    name = "BASSWIESN LAB " + channel
    location = station_location(StationDescriptor(name, url, stream_format="mp3"), db)
    xml = content_item_xml(Station(name=name, stream_url=url), location, include_container_art=False)
    return Output(radio, before, Selection("LOCAL_INTERNET_RADIO", "", location, "PLAY_STATE"), xml)


async def run_trial(
    db: Session,
    radios: list[SessionRadio],
    pair: list[Baseline],
    programme: Programme,
    disconnected: Callable[[], Awaitable[bool]],
) -> StereoResult:
    def guard(index: int) -> None:
        # A cloud request is a separate task, not the transaction's SQL session.
        with app_db.SessionLocal() as fresh:
            require_lab(fresh)
            identity = pair[index].target[0]
            _validate_target(fresh, identity)
            device = fresh.query(Device).filter_by(device_id=identity).one()
            if device_fingerprint(device) != pair[index].target:
                raise ValueError("ROOM_CHANGED")

    relay = StereoRelay(programme, (pair[0].target[1], pair[1].target[1]), guard)
    sides = [
        output(db, radio, start, token, channel)
        for radio, start, token, channel in zip(radios, pair, relay.tickets, ("L", "R"), strict=True)
    ]
    complete = False
    phase: Literal["SELECTING", "WAIT_STREAMS", "CHECKING", "STREAMING", "RETURN"] = "SELECTING"

    async def watch_browser() -> None:
        # A player observation can take multiple HTTP timeouts. Do not feed
        # the remaining clip while waiting for one of those calls to return.
        try:
            while not await disconnected():
                await asyncio.sleep(0.25)
        except Exception:
            pass
        relay.failure.set()
        relay.quiet()

    def connected() -> None:
        if relay.failure.is_set():
            raise ValueError("DISCONNECTED")

    async def monitor() -> None:
        connected()
        for side in sides:
            await side.radio.verify(side.before, side.selection)
            connected()

    async with relay.serve():
        if await disconnected():
            raise ValueError("DISCONNECTED")
        watcher = asyncio.create_task(watch_browser())
        try:
            async with asyncio.timeout(80):
                for side in sides:
                    connected()
                    side.attempted = True
                    selected = await side.radio.switch(side.before, side.before.selection, side.xml)
                    if selected != side.selection:
                        raise ValueError("SELECTION_MISMATCH")
                phase = "WAIT_STREAMS"
                async with asyncio.timeout(5):
                    await relay.connected.wait()
                phase = "CHECKING"
                await monitor()
                phase = "STREAMING"
                relay.start()
                # Allow time for the silent prefill to drain. Keep feeding
                # silence until the monitored return, never repeat the clip.
                while not relay.finished.is_set():
                    try:
                        await asyncio.wait_for(relay.finished.wait(), timeout=3)
                    except TimeoutError:
                        await monitor()
                try:
                    await asyncio.wait_for(relay.failure.wait(), timeout=3)
                except TimeoutError:
                    pass
                await monitor()
                complete = True
                phase = "RETURN"
        except Exception:
            complete = False
        finally:
            relay.quiet()
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            # Remain in the lock-owning task. On cancellation this finally
            # still executes; no new background command outlives the request.
            for side in reversed(sides):
                await side.restore()
    restored = [s.returned for s in sides]
    return StereoResult(
        status="RECONCILE" if not all(restored) else "COMPLETED" if complete else "ABORTED",
        phase=phase,
        attempted=[s.attempted for s in sides],
        returned=restored,
        both_requested=relay.connected.is_set(),
        programme_sent=relay.finished.is_set(),
    )
