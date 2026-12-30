"""One local track on an explicitly bound DLNA renderer. No queue URL minting."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Awaitable
from hashlib import sha256
import json
import secrets
from time import monotonic
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.services.action_journal import record_action
from basswiesn.app.services.announcements import _validate_target
from basswiesn.app.services.device_state import _status_ready
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.device_settings_writer import ClientFactory, verify_settings_identity
from basswiesn.app.services.firmware_lab import bound_observation
from basswiesn.app.services.lab_media_guard import media_snapshot, quiet_start_allowed
from basswiesn.app.services.live_radio_ledger import cancel, command_target
from basswiesn.app.services.radio_snapshot import RadioSnapshot
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from basswiesn.app.services.release_scope import require_lab
from .queue_player import LocalTrack, NotReady, QueuePlayer
from .contracts import ProviderError


class Receipt(BaseModel):
    status: Literal["PREVIEW", "PLAYING", "DIVERGED"]
    volume: int
    title: str
    approval: str | None = None
    job_id: str | None = None
    queue_verified: bool = False
    radio_verified: bool = False
    audible_verified: Literal[False] = False
    automatic_retry: Literal[False] = False


_previews: dict[str, tuple[float, bytes]] = {}


def _renderer_match(
    after: RadioSnapshot, identity: str, track: LocalTrack,
) -> Literal["pending", "match", "conflict"]:
    if after.selection.play_status != "PLAY_STATE":
        return "pending"
    if after.selection.source not in {"STORED_MUSIC_MEDIA_RENDERER", "UPNP"}:
        return "conflict"
    node = bound_observation(after.raw["/now_playing"], identity, "nowPlaying")
    titles, artists = node.findall("track"), node.findall("artist")
    if len(titles) > 1 or len(artists) > 1 or any(len(tag) for tag in titles + artists):
        return "conflict"
    artist = node.findtext("artist", "").strip()
    expected = track.item.artists
    if artist and expected and artist not in expected and artist != ", ".join(expected):
        return "conflict"
    # A player can become active before its first metadata update. A missing
    # title warrants another read, but a different song is not a transition.
    title = node.findtext("track", "").strip()
    if not title:
        return "pending"
    return "match" if title == track.item.name.strip() else "conflict"


def _preview(digest: bytes) -> str:
    now = monotonic()
    for key, (expires, _) in list(_previews.items()):
        if expires < now:
            del _previews[key]
    if len(_previews) >= 64:
        raise NotReady("PREVIEW_LIMIT")
    nonce = secrets.token_hex(24)
    _previews[nonce] = (now + 60, digest)
    return nonce


async def audition(
    db: Session,
    device: Device,
    player: QueuePlayer,
    uri: str,
    owner: str,
    approval: str | None,
    *,
    factory: ClientFactory,
    guard: Callable[[Session, Device], None],
    disconnected: Callable[[], Awaitable[bool]],
) -> Receipt:
    frozen = device_fingerprint(device)
    identity, address = frozen[:2]

    def protected() -> None:
        db.expire_all()
        require_lab(db)
        if device_fingerprint(device) != frozen or command_target(db, identity, address) != identity.upper():
            raise NotReady("TARGET_CHANGED")
        _validate_target(db, identity)
        guard(db, device)
        if load_playback_safety_gate(db, identity):
            raise NotReady("AUDIO_LOCKED")

    async with device_transaction([identity]):
        protected()
        client = factory(address, device_id=identity, request_purpose="ma_player", trigger="manual")

        async def snapshot(*, require_renderer: bool = True) -> RadioSnapshot:
            protected()
            raw = {"/info": await client.get_xml("/info")}
            verify_settings_identity(device, raw["/info"])
            if require_renderer:
                # The MA player can be visible while the radio explicitly
                # reports its renderer unavailable. A NAS source is not one.
                protected()
                sources = bound_observation(await client.get_xml("/sources"), identity, "sources")
                renderer = [
                    row
                    for row in sources
                    if row.tag in {"sourceItem", "source"}
                    and row.get("source") == "STORED_MUSIC_MEDIA_RENDERER"
                ]
                if len(renderer) != 1 or _status_ready(renderer[0].get("status", "")) is not True:
                    raise NotReady("RENDERER_NOT_READY")
            state = await media_snapshot(raw, device, client, protected)
            if not state.zone.standalone(identity):
                raise NotReady("SOLO_RADIO_REQUIRED")
            if not quiet_start_allowed(db, state, identity):
                raise NotReady("QUIET_VOLUME_REQUIRED")
            return state

        async with asyncio.timeout(25):
            track = await player.track(uri)
            await player.observe()
            before = await snapshot()
        if (
            before.selection.source
            not in {
                "STORED_MUSIC",
                "LOCAL_INTERNET_RADIO",
                "INTERNET_RADIO",
                "STORED_MUSIC_MEDIA_RENDERER",
                "UPNP",
                "AUX",
            }
            or before.selection.play_status != "STOP_STATE"
        ):
            raise NotReady("STOPPED_RADIO_REQUIRED")
        title = track.item.name
        level = before.volume[0]
        state_key = (
            owner,
            frozen,
            player.player,
            track,
            before.selection,
            before.volume,
            before.zone,
            before.presets,
        )
        digest = sha256(repr(state_key).encode()).digest()
        if approval is None:
            return Receipt(status="PREVIEW", title=title, volume=level, approval=_preview(digest))
        deadline, expected = _previews.pop(approval, (0.0, b""))
        if deadline < monotonic() or not secrets.compare_digest(expected, digest):
            raise NotReady("PREVIEW_CHANGED")

        job = "ma-" + secrets.token_hex(16)
        raw = json.dumps({"schema": 1, "http": before.raw}, sort_keys=True)
        backup = ConfigBackup(device_id=identity, path="http8090:ma-start", content=raw)
        db.add(backup)
        db.flush()
        backup_id = backup.id
        checksum = sha256(raw.encode()).hexdigest()
        ref = f"config-backup:{backup_id}:sha256:{checksum}"

        def journal(phase: str, *, queue: bool = False, radio: bool = False) -> None:
            record_action(
                db,
                job_id=job,
                device_id=identity,
                ip_address=address,
                action="ma_player",
                trigger="manual",
                phase=phase,
                result=phase,
                requested_state={"operation": "play_local_track"},
                before_state={"volume": level},
                backup_ref=ref,
                rollback_ref=ref,
                verified=queue and radio,
                readback={"queue": queue, "radio": radio},
            )
            db.commit()

        journal("PREPARED")
        dispatched = False

        async def authorize() -> None:
            nonlocal dispatched
            if dispatched or await disconnected() or deadline < monotonic():
                raise NotReady("PREVIEW_CHANGED")
            # The queue and MA version checks can be slow. Sample the radio
            # after both and inside the adapter's last pre-dispatch callback.
            if not before.same_state(await snapshot()) or await disconnected():
                raise NotReady("PREVIEW_CHANGED")
            protected()
            saved = db.get(ConfigBackup, backup_id, populate_existing=True)
            if (
                not saved
                or saved.device_id != identity
                or sha256(saved.content.encode()).hexdigest() != checksum
                or deadline < monotonic()
                or not quiet_start_allowed(db, before, identity)
            ):
                raise NotReady("PREVIEW_CHANGED")
            cancel(db, identity)
            journal("DISPATCHING")
            dispatched = True

        queue = radio = False
        try:
            # Even a timeout can follow successful playback. Observe the queue
            # and the receiver independently; never replay an uncertain write.
            try:
                async with asyncio.timeout(18):
                    protected()
                    await player.observe()
                async with asyncio.timeout(12):
                    await player.play(track, authorize)
            except Exception:
                if not dispatched:
                    journal("ABORTED")
                    raise
            async with asyncio.timeout(22):
                for attempt in range(5):
                    if attempt:
                        await asyncio.sleep(0.9)
                    queue = radio = False
                    protected()
                    failed = False
                    try:
                        async with asyncio.timeout(6):
                            queue = await player.observe(uri)
                    except (NotReady, ProviderError, TimeoutError):
                        # The radio may have started despite an unreachable
                        # or ambiguous provider. Still record its observation.
                        failed = True
                    after = await snapshot(require_renderer=False)
                    if (before.volume, before.zone, before.presets) != (
                        after.volume,
                        after.zone,
                        after.presets,
                    ):
                        break
                    match = _renderer_match(after, identity, track)
                    radio = match == "match"
                    if failed or match == "conflict" or (queue and radio):
                        break
        except asyncio.CancelledError:
            journal("DIVERGED" if dispatched else "ABORTED")
            raise
        except Exception:
            if not dispatched:
                raise
            radio = False
        status: Literal["PLAYING", "DIVERGED"] = "PLAYING" if queue and radio else "DIVERGED"
        journal(status, queue=queue, radio=radio)
        return Receipt(
            status=status, job_id=job, volume=level, title=title, queue_verified=queue, radio_verified=radio
        )
