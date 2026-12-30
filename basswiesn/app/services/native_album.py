"""One explicit native NAS container selection; never one write per track.

Only the radio supplies location and account. Its actual folder selection,
player state and a matching track are required, not just an HTTP reply.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
import secrets
from time import monotonic
from typing import Literal, Self
from xml.etree import ElementTree as ET

from pydantic import BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, ValidationError, model_validator
from sqlalchemy.orm import Session

from basswiesn.app.core.rejections import InvalidSelection
from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal
from basswiesn.app.services.action_journal import record_action, record_transport_attempt
from basswiesn.app.services.device_settings_writer import ClientFactory, IdentityMismatch, XmlClient, verify_settings_identity
from basswiesn.app.services.device_state import load_runtime_state, runtime_from_now_playing, save_runtime_state
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.firmware_lab import player_selection
from basswiesn.app.services.key_actions import KeyActionError, execute_key
from basswiesn.app.services.lab_media_guard import media_snapshot, quiet_start_allowed
from basswiesn.app.services.live_radio_ledger import cancel, command_target
from basswiesn.app.services.radio_snapshot import RadioSnapshot
from basswiesn.app.services.native_browse import (
    SOURCE, AlbumSelection, BrowseError, BrowseRequest, Crumb, _handle, _libraries, browse,
)
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety


class AlbumRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirm: bool
    path: list[Crumb] = Field(min_length=1, max_length=4)
    library_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    album_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    operation: Literal["preview", "play", "stop"]
    approval: str | None = Field(default=None, pattern=r"^[0-9]{1,14}\.[a-f0-9]{32}\.[a-f0-9]{64}$")

    @model_validator(mode="wrap")
    @classmethod
    def validate_request(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        try:
            item = handler(value)
        except ValidationError:
            raise InvalidSelection({"code": "INVALID_ALBUM_REQUEST"}) from None
        if not item.confirm or (item.operation == "preview") != (item.approval is None):
            raise InvalidSelection({"code": "INVALID_ALBUM_REQUEST"})
        return item


class AlbumResult(BaseModel):
    status: Literal["PREVIEW", "PLAYING", "STOPPED", "DIVERGED"]
    operation: Literal["play", "stop"]
    volume: int
    approval: str | None = None
    track_number: int | None = None
    audible_verified: Literal[False] = False


def _album_track(raw: str, identity: str, desired: Selection, selection: AlbumSelection) -> int | None:
    observed, root = player_selection(raw, identity)
    if observed != desired or len(root.findall("track")) != 1 or len(root.findall("track")[0]):
        return None
    track = root.findtext("track", "").strip()
    return selection.titles.index(track) + 1 if track in selection.titles else None


def _transition(raw: str, identity: str, desired: Selection, previous: Selection) -> bool:
    """Source first, content/status later. A partial reply only authorizes another GET."""
    root = bound_xml(raw, identity, "nowPlaying")
    if root.get("source") != SOURCE:
        return False
    contents, statuses = root.findall("ContentItem"), root.findall("playStatus")
    if len(contents) == len(statuses) == 1 and player_selection(raw, identity)[0] == previous:
        return True
    if (len(contents) > 1 or len(statuses) > 1
            or root.get("sourceAccount") not in {None, "", desired.source_account}):
        raise ValueError("ambiguous pending source")
    if contents:
        actual = Selection.content(contents[0])
        if (actual.source not in ("", SOURCE) or actual.location not in ("", desired.location)
                or actual.source_account not in ("", desired.source_account)):
            raise ValueError("different pending selection")
    return not statuses or not contents or not Selection.content(contents[0]).same_content(desired)


@dataclass(frozen=True, repr=False)
class _AlbumTarget:
    """One private library and one owned device. Never reconstruct from browser-supplied tokens."""

    device: Device
    identity: str
    client: XmlClient
    unchanged: Callable[[], None]
    library_key: str
    album: AlbumSelection
    desired: Selection

    async def identify(self) -> str:
        self.unchanged()
        xml = await self.client.get_xml("/info")
        bound_xml(xml, self.identity, "info")
        verify_settings_identity(self.device, xml)
        return xml

    async def snapshot(self) -> RadioSnapshot:
        raw = {"/info": await self.identify()}
        self.unchanged()
        raw["/sources"] = await self.client.get_xml("/sources")
        accounts = _libraries(bound_xml(raw["/sources"], self.identity, "sources"), self.identity)
        if accounts.get(self.library_key) != self.album.account:
            raise BrowseError("LIBRARY_CHANGED")
        state = await media_snapshot(raw, self.device, self.client, self.unchanged)
        if not state.zone.standalone(self.identity):
            raise BrowseError("ALBUM_ZONE")
        return state

    def verify_start(
        self, db: Session, before: RadioSnapshot, observed: RadioSnapshot, operation: Literal["play", "stop"],
    ) -> None:
        self.unchanged()
        if not before.same_state(observed):
            raise BrowseError("ALBUM_PREVIEW_CHANGED")
        # A lower ceiling must never block stopping this exact selection.
        if operation == "stop":
            return
        # The NAS source streams directly. A relay safety gate cannot hold back a loud wakeup.
        if load_audio_safety(db, self.identity).locked or load_playback_safety_gate(db, self.identity):
            raise BrowseError("ALBUM_SAFETY_LOCK")
        if (before.selection.source not in {SOURCE, "LOCAL_INTERNET_RADIO", "INTERNET_RADIO", "AUX"}
                or before.selection.play_status not in {"PLAY_STATE", "PAUSE_STATE", "STOP_STATE"}
                or not quiet_start_allowed(db, observed, self.identity)):
            raise BrowseError("ALBUM_AWAKE_REQUIRED")

    async def readback(self, before: RadioSnapshot) -> tuple[RadioSnapshot, int]:
        async with asyncio.timeout(14):
            for i in range(24):
                await self.identify()
                now = await self.client.get_xml("/now_playing")
                if not _transition(now, self.identity, self.desired, before.selection):
                    if _album_track(now, self.identity, self.desired, self.album):
                        break
                    state, _ = player_selection(now, self.identity)
                    if state != before.selection and not state.same_content(self.desired):
                        raise ValueError("another source selected")
                if i < 23:
                    await asyncio.sleep(0.5)
            # Even a correct track on the poll cannot prove final volume or topology.
            after = await self.snapshot()
        track = _album_track(after.raw["/now_playing"], self.identity, self.desired, self.album)
        if (not track or after.volume != before.volume or after.presets != before.presets
                or after.zone != before.zone):
            raise ValueError("native album not verified")
        return after, track


@dataclass(frozen=True, repr=False)
class _Approval:
    operation: Literal["play", "stop"]
    stamp: int
    job: str
    token: str

    def current(self) -> bool:
        return 0 <= monotonic() - self.stamp <= 60

    def check_request(self, db: Session, request: AlbumRequest) -> None:
        if (self.operation != request.operation or not hmac.compare_digest(self.token, request.approval or "")
                or not self.current() or db.query(DeviceActionJournal).filter_by(job_id=self.job).first()):
            raise BrowseError("ALBUM_PREVIEW_CHANGED")


def _approval(
    request: AlbumRequest, frozen: tuple[str, ...], operation: Literal["play", "stop"], before: RadioSnapshot,
) -> _Approval:
    stamp, nonce, _ = request.approval.split(".") if request.approval else (
        str(int(monotonic())), secrets.token_hex(16), "",
    )
    signature = _handle("native-album", stamp, nonce, *frozen, request.album_key, operation,
                        repr((before.selection, before.zone, before.volume, before.presets)))
    return _Approval(operation, int(stamp), "album-" + nonce, f"{stamp}.{nonce}.{signature}")


@dataclass(repr=False)
class _AlbumWrite:
    """Keep the attempted flag across dispatch, lost replies, cancellation and STOP release."""

    db: Session
    target: _AlbumTarget
    before: RadioSnapshot
    approval: _Approval
    backup_id: int
    digest: str
    attempted: bool = False

    async def run(self, address: str, guard: Callable[[Session, Device], None]) -> AlbumResult:
        db, identity = self.db, self.target.identity
        operation = self.approval.operation
        level, muted = self.before.volume
        reference = f"config-backup:{self.backup_id}:sha256:{self.digest}"

        def ledger(phase: str, verified: bool = False) -> None:
            record_action(db, job_id=self.approval.job, device_id=identity, ip_address=address, action="native_album",
                          trigger="manual", phase=phase, requested_state={"operation": operation},
                          before_state={"volume": level, "mute": muted}, backup_ref=reference,
                          rollback_ref=reference, result=phase, verified=verified)
            db.commit()

        ledger("PREPARED")
        track_index = None
        try:
            async with asyncio.timeout(10):
                await self.revalidate()
            cancel(db, identity)
            ledger("INTENT")
            if operation == "stop":
                await self.stop(guard)
            else:
                track_index = await self.play()
            ledger("VERIFIED", True)
            return AlbumResult(status="PLAYING" if operation == "play" else "STOPPED",
                               operation=operation, volume=level, track_number=track_index)
        except (Exception, asyncio.CancelledError) as exc:
            db.rollback()
            outcome_code = "DIVERGED" if self.attempted else "BLOCKED"
            record_transport_attempt(device_id=identity, ip_address=address, action="native_album",
                                     trigger="manual", phase=outcome_code, result=outcome_code, job_id=self.approval.job,
                                     backup_ref=reference, rollback_ref=reference, error_category="ALBUM_" + outcome_code)
            if isinstance(exc, asyncio.CancelledError):
                raise
            if self.attempted:
                return AlbumResult(status="DIVERGED", operation=operation, volume=level)
            if isinstance(exc, KeyActionError):
                raise BrowseError("ALBUM_PREVIEW_CHANGED") from None
            raise

    async def revalidate(self) -> None:
        self.target.verify_start(self.db, self.before, await self.target.snapshot(), self.approval.operation)
        stored = self.db.get(ConfigBackup, self.backup_id, populate_existing=True)
        if (not stored or stored.device_id != self.target.identity
                or sha256(stored.content.encode()).hexdigest() != self.digest or not self.approval.current()):
            raise BrowseError("ALBUM_PREVIEW_CHANGED")

    async def play(self) -> int:
        album = self.target.album
        item = ET.Element("ContentItem", source=SOURCE, sourceAccount=album.account,
                          location=album.location, type="dir")
        ET.SubElement(item, "itemName").text = album.name
        xml = ET.tostring(item, encoding="unicode")
        async with asyncio.timeout(10):
            await self.revalidate()
        self.attempted = True
        try:
            await self.target.client.post_xml("/select", xml)
        except Exception:
            pass  # Lost response: read back once as a bounded sequence. No retry.
        after, track = await self.target.readback(self.before)
        _, cache = load_runtime_state(self.db, self.target.identity)
        cache.update(runtime_from_now_playing(after.raw["/now_playing"]))
        cache["current_preset"] = None
        save_runtime_state(self.db, self.target.identity, cache, commit=False)
        return track

    async def stop(self, guard: Callable[[Session, Device], None]) -> None:
        outcome = await execute_key(
            self.db, self.target.device, "STOP", safe_volume=None, client_factory=lambda _: _TargetStop(self),
            guard=guard, trigger="manual_album",
        )
        if not outcome.get("verified"):
            raise ValueError("stop unconfirmed")


@dataclass(frozen=True, repr=False)
class _TargetStop:
    write: _AlbumWrite

    async def get_xml(self, path: str) -> str:
        target = self.write.target
        xml = await target.client.get_xml(path)
        if (path == "/now_playing" and not self.write.attempted
                and player_selection(xml, target.identity)[0] != target.desired):
            raise ValueError("album no longer playing")
        return xml

    async def post_xml(self, path: str, xml: str) -> str:
        # Never strand the key if approval expires between press and release.
        if not self.write.attempted:
            await self.write.revalidate()
            self.write.attempted = True
        return await self.write.target.client.post_xml(path, xml)


async def album_action(
    db: Session, device: Device, request: AlbumRequest, *, factory: ClientFactory,
    guard: Callable[[Session, Device], None],
) -> AlbumResult:
    frozen = device_fingerprint(device)
    identity, address = frozen[:2]

    def unchanged() -> None:
        db.expire_all()
        require_lab(db)
        if device_fingerprint(device) != frozen or command_target(db, identity, address) != identity.upper():
            raise IdentityMismatch("identity changed")
        guard(db, device)

    async with device_transaction([identity]):
        unchanged()
        query = BrowseRequest(confirm=True, resolve_album=True, library_key=request.library_key, path=request.path)
        async with asyncio.timeout(12):
            page = await browse(db, device, query, factory=factory, guard=guard)
        album = page._selection
        if album is None or page.album_key != request.album_key:
            raise BrowseError("ALBUM_CHANGED")
        desired = Selection(SOURCE, album.account, album.location, "PLAY_STATE")
        unchanged()
        client = factory(address, device_id=identity, request_purpose="native_album", trigger="manual")
        target = _AlbumTarget(device, identity, client, unchanged, request.library_key, album, desired)
        async with asyncio.timeout(10):
            before = await target.snapshot()
        level = before.volume[0]
        operation: Literal["play", "stop"] = "stop" if before.selection == desired else "play"
        target.verify_start(db, before, before, operation)
        approval = _approval(request, frozen, operation, before)
        if request.operation == "preview":
            return AlbumResult(status="PREVIEW", volume=level, operation=operation, approval=approval.token)
        approval.check_request(db, request)

        # Persist only the inbox state needed for manual reconciliation.
        # Neither the selection tokens nor titles belong in a public log.
        raw = json.dumps({"schema": 1, "http": before.raw}, sort_keys=True)
        digest = sha256(raw.encode()).hexdigest()
        backup = ConfigBackup(device_id=identity, path="http8090:native-album-start", content=raw)
        db.add(backup)
        db.flush()
        write = _AlbumWrite(db, target, before, approval, backup.id, digest)
        return await write.run(address, guard)
