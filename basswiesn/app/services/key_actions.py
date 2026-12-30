"""Explicit remote-key transactions; transport acceptance is not radio success.

Use the existing profile, ownership and complete HTTP-snapshot authorities.
Physical controllers cannot be locked, so precondition checks narrow but
cannot eliminate external races.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from hashlib import sha256
import json
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree as ET

from sqlalchemy.orm import Session

from basswiesn.app.models import ConfigBackup, Device, utc_now
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services.action_journal import record_action, record_transport_attempt
from basswiesn.app.services.device_policy import policy_for_device
from basswiesn.app.services.device_settings_writer import (
    IdentityMismatch,
    XmlClient,
    verify_settings_identity,
)
from basswiesn.app.services.device_state import (
    RUNTIME_FIELDS,
    load_runtime_state,
    runtime_from_now_playing,
    save_runtime_state,
)
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.direct_selection import Selection, _source_ready
from basswiesn.app.services.radio_snapshot import (
    CEILING_PATHS,
    PATHS,
    RadioSnapshot,
    snapshot_root,
    finish_ceiling_snapshot,
)
from basswiesn.app.services.network_security import validate_outbound_http_url
from basswiesn.app.services.playback_state import close_open_sessions
from basswiesn.app.services.remote_playback import mode, mode_field
from basswiesn.app.services.settings_contract import read_actual_volume
from basswiesn.app.services.smart_volume import unsafe_ceiling_wake, unmuted_above_ceiling, volume_observation
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from basswiesn.app.services.playback_safety_gate import (
    arm_playback_safety_gate,
    clear_playback_safety_gate,
    fail_playback_safety_gate,
    verify_playback_safety_gate,
)
from basswiesn.app.core.redaction import redact_text
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.services.zone_changes import require_selected_scope


class KeyActionError(Exception):
    def __init__(self, detail: dict[str, Any]) -> None:
        self.detail = detail
        super().__init__(str(detail["code"]))


# Source deactivation and activation each have an independently observed
# five-second firmware acknowledgement timer.  A preset key may therefore
# expose transitional INVALID_SOURCE for almost ten seconds without having
# failed.  These windows extend readback only; the key pair and optional
# /select fallback remain single-shot.
SOURCE_ACK_CONFIRMATION_SECONDS = 12.0
SOURCE_DEPARTURE_INTERVAL_SECONDS = 0.15
SOURCE_DEPARTURE_ATTEMPTS = int(SOURCE_ACK_CONFIRMATION_SECONDS / SOURCE_DEPARTURE_INTERVAL_SECONDS)
SOURCE_RESULT_INTERVAL_SECONDS = 0.3
SOURCE_RESULT_ATTEMPTS = int(SOURCE_ACK_CONFIRMATION_SECONDS / SOURCE_RESULT_INTERVAL_SECONDS)


def stopped(value: Selection) -> bool:
    return value.source == "STANDBY" or value.play_status in {"STOP_STATE", "PAUSE_STATE"}


def preset_item(snapshot: RadioSnapshot, key: str) -> ET.Element | None:
    if not key.startswith("PRESET_"):
        return None
    slot = key.removeprefix("PRESET_")
    root = snapshot_root(snapshot.raw["/presets"], "presets")
    nodes = [node for node in root.findall("preset") if node.get("id", node.get("buttonNumber", "")) == slot]
    if len(nodes) != 1 or len(nodes[0].findall("ContentItem")) != 1:
        raise ValueError("preset is missing or ambiguous")
    item = nodes[0].findall("ContentItem")[0]
    if not item.get("source") or not item.get("location"):
        raise ValueError("preset content identity is incomplete")
    return item


def matched(key: str, before: RadioSnapshot, after: RadioSnapshot, desired: Selection | None) -> bool:
    old, actual = before.selection, after.selection
    playing = actual.source != "STANDBY" and actual.play_status == "PLAY_STATE"
    if desired is not None:
        return playing and actual.same_content(desired)
    if key in {"STOP", "PAUSE"} or (key == "PLAY_PAUSE" and old.play_status == "PLAY_STATE"):
        return stopped(actual) and (actual.source == "STANDBY" or actual.same_content(old))
    if key in {"PLAY", "PLAY_PAUSE"}:
        return playing and (old.source == "STANDBY" or actual.same_content(old))
    if key == "POWER":
        return (actual.source != "STANDBY") if old.source == "STANDBY" else actual.source == "STANDBY"
    return _matched_control(key, before, after)


def _matched_control(key: str, before: RadioSnapshot, after: RadioSnapshot) -> bool:
    old, actual = before.selection, after.selection
    if key == "MUTE":
        return after.volume[1] != before.volume[1] and actual == old
    if key == "VOLUME_UP":
        return after.volume[0] > before.volume[0] or before.volume[0] == after.volume[0] == 100
    if key == "VOLUME_DOWN":
        return after.volume[0] < before.volume[0] or before.volume[0] == after.volume[0] == 0
    if key == "AUX_INPUT":
        return actual.source == "AUX"
    if field := mode_field(key):
        if old != actual or not old.location or old.source in {"STANDBY", "INVALID_SOURCE"}:
            return False
        previous = mode(snapshot_root(before.raw["/now_playing"], "nowPlaying"), field)
        observed = mode(snapshot_root(after.raw["/now_playing"], "nowPlaying"), field)
        return (
            old.play_status in {"PLAY_STATE", "PAUSE_STATE"}
            and previous not in (None, key)
            and observed == key
        )
    # A track change cannot prove skip *direction* or distinguish a user
    # action from the track's natural end. Never certify it from a new title.
    return False


_Snapshots = dict[str, RadioSnapshot]


async def execute_key(
    db: Session,
    device: Device,
    key: str,
    *,
    safe_volume: int | None,
    client_factory: Callable[[Device], XmlClient],
    guard: Callable[[Session, Device], None],
    participants: Sequence[Device] | None = None,
    trigger: str = "api",
    volume_ceiling: int | None = None,
    expected_unmuted: tuple[Selection, int] | None = None,
) -> dict[str, Any]:
    """Participants are server-selected zone transaction scope, never JSON input."""
    devices = list(participants) if participants is not None else [device]
    if device not in devices or len({item.device_id for item in devices}) != len(devices):
        raise ValueError("invalid internal key transaction scope")
    for item in devices:
        guard(db, item)  # protected targets fail before transport construction
    action = _KeyTransaction(db, device, key, devices, guard, trigger, safe_volume, volume_ceiling, expected_unmuted)
    async with device_transaction(action.targets):
        try:
            return await action.run(client_factory, scoped=participants is not None)
        except (Exception, asyncio.CancelledError) as exc:
            detail = action.record_failure(exc)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise KeyActionError(detail) from None


class _KeyTransaction:
    """One owned command, including its durable START and any safety corrections.

    Only execute_key constructs this object. All radio I/O occurs inside its device
    transaction. A successful press is not a verified outcome, and attempted
    remains true across the entire sequence, including subsequent failures.
    """

    def __init__(
        self,
        db: Session,
        device: Device,
        key: str,
        devices: list[Device],
        guard: Callable[[Session, Device], None],
        trigger: str,
        safe_volume: int | None,
        volume_ceiling: int | None,
        expected_unmuted: tuple[Selection, int] | None,
    ) -> None:
        self.db = db
        self.device = device
        self.key = key
        self.devices = devices
        self.guard = guard
        self.trigger = trigger
        self.safe_volume = safe_volume
        self.volume_ceiling = volume_ceiling
        self.expected_unmuted = expected_unmuted
        self.result: dict[str, Any] = {
            "device_id": device.device_id,
            "job_id": f"key-{uuid4().hex}",
            "key": key,
            "dry_run": False,
            "path": "/key",
            "safe_volume": safe_volume,
            "confirmed_volume": None,
            "verified": False,
            "automatic_retry": False,
            "automatic_rollback": False,
            "audible_audio_verified": False,
            "responses": [],
            "wake_sequence": [],
            "preset_rewrite": {"rewritten": False},
            "select_fallback": {"used": False},
            "reconciliation_required": False,
        }
        self.frozen = {item.device_id: device_fingerprint(item) for item in devices}
        self.targets = {item.device_id: item.ip_address for item in devices}
        self.identity = device.device_id
        self.profiles: dict[str, str] = {}
        self.activation: dict[str, tuple[int, bool]] = {}
        self.ceiling_excursion: int | None = None
        self.desired: Selection | None = None
        self.starts_audio = False  # POWER and PLAY_PAUSE depend on the first observation.
        self.attempted = False
        self.audio_sent = False
        self.armed = False
        self.backup_ref = ""
        self.code = "KEY_PREFLIGHT_FAILED"

    async def run(self, client_factory: Callable[[Device], XmlClient], *, scoped: bool) -> dict[str, Any]:
        audio_locked = self.preflight(client_factory, scoped=scoped)
        self.before = await self.snapshot()
        self.start = self.before[self.identity]
        if self.expected_unmuted is not None:
            # A physical key or another controller can intervene between
            # the sleep timer's last observation and this transaction.
            selection, level = self.expected_unmuted
            if self.key != "STOP" or scoped or self.start.selection != selection or self.start.volume != (level, False):
                self.code = "WRITE_PRECONDITION_FAILED"
                raise ValueError("scheduled stop no longer matches radio")
        content_item = self.plan_audio(audio_locked)
        await self.persist_start()
        await self.prepare_audio()
        policy = policy_for_device(self.device, self.db)
        await self.send_command()
        await self.confirm_activation()
        await self.await_result()
        await self.try_fallback(content_item, policy.allow_preset_restore)
        actual = await self.verify_result()
        observation = self.describe_volume(verified=True)
        return {**self.commit_result(actual), **observation}

    def unchanged(self) -> None:
        for item in self.devices:
            self.db.refresh(item)
            if device_fingerprint(item) != self.frozen[item.device_id]:
                raise IdentityMismatch("stored target changed")
            self.guard(self.db, item)

    def preflight(self, client_factory: Callable[[Device], XmlClient], *, scoped: bool) -> bool:
        volume_ceiling, key = self.volume_ceiling, self.key
        if volume_ceiling is not None and (
            type(volume_ceiling) is not int
            or not 0 <= volume_ceiling <= 5
            or self.safe_volume is not None
            or scoped
            or not key.startswith("PRESET_")
        ):
            raise ValueError("unsupported volume ceiling")
        self.unchanged()
        # A preset is another route to playback, not a way around a
        # failed setup audio check. For toggles only the radio can tell
        # us whether this action would release audio or silence it.
        starts_source = key.startswith("PRESET_") or key in {"PLAY", "AUX_INPUT"}
        audio_locked = (starts_source or key in {"POWER", "PLAY_PAUSE", "MUTE"}) and any(
            load_audio_safety(self.db, item.device_id).locked for item in self.devices
        )
        if audio_locked and starts_source:
            self.code = "audio_safety_locked"
            raise ValueError("explicit audio safety check required")
        for item in self.devices:
            snapshot_root(item.info_xml, "info", item.device_id)
            verify_settings_identity(item, item.info_xml)
        self.clients = {item.device_id: client_factory(item) for item in self.devices}
        return audio_locked

    async def snapshot(self, *, wait_for_state: bool = False) -> _Snapshots:
        observations = {}
        for item in self.devices:
            observations[item.device_id] = await self.observe(item, wait_for_state=wait_for_state)
        return observations

    async def observe(self, item: Device, *, wait_for_state: bool) -> RadioSnapshot:
        self.unchanged()
        client = self.clients[item.device_id]
        raw = {"/info": await client.get_xml("/info")}
        snapshot_root(raw["/info"], "info", item.device_id)
        self.profiles[item.device_id] = verify_settings_identity(item, raw["/info"])
        paths = CEILING_PATHS if self.volume_ceiling is not None else tuple(PATHS)
        for path in paths:
            raw[path] = await client.get_xml(path)
            self.unchanged()
        if wait_for_state and not self.audio_sent:
            await self.wait_for_play_status(item, client, raw, paths)
        if self.key.startswith("PRESET_") and item.device_id == self.identity:
            raw["/sources"] = await client.get_xml("/sources")
            if self.desired is not None:
                _source_ready(raw["/sources"], self.identity, self.desired)
        if self.volume_ceiling is not None:
            await finish_ceiling_snapshot(raw, item, client, self.unchanged)
        observed = RadioSnapshot.parse(
            raw,
            item.device_id,
            allow_pending=self.audio_sent,
            require_settled_volume=(self.expected_unmuted is not None or (self.starts_audio and self.safe_volume is not None))
            and item.device_id == self.identity,
        )
        require_selected_scope(observed.zone, self.targets)
        if len(self.devices) == 1 and not observed.zone.standalone(self.identity):
            raise ValueError("zone scope required")
        # Preserve evidence across the normal mute/level correction. Do not
        # interrupt a paired key release, or release the provider on a rebound.
        if self.audio_sent and self.ceiling_excursion is None and unmuted_above_ceiling(
            self.volume_ceiling, self.safe_volume, observed.volume
        ):
            self.ceiling_excursion = observed.volume[0]
        return observed

    async def wait_for_play_status(
        self,
        item: Device,
        client: XmlClient,
        raw: dict[str, str],
        paths: tuple[str, ...],
    ) -> None:
        # After an accepted source command the radio may briefly
        # omit playStatus. Observe only: never replay the command
        # or use this incomplete state to authorize another write.
        for _ in range(20):
            playing = snapshot_root(raw["/now_playing"], "nowPlaying", item.device_id)
            if playing.findall("playStatus") or playing.get("source") in {"STANDBY", "INVALID_SOURCE"}:
                break
            await asyncio.sleep(0.15)
            self.unchanged()
            raw["/info"] = await client.get_xml("/info")
            verify_settings_identity(item, raw["/info"])
            for path in paths:
                raw[path] = await client.get_xml(path)
                self.unchanged()

    def plan_audio(self, audio_locked: bool) -> ET.Element | None:
        key, start, volume_ceiling = self.key, self.start, self.volume_ceiling
        if key == "PLAY_PAUSE" and start.selection.play_status not in {
            "PLAY_STATE",
            "STOP_STATE",
            "PAUSE_STATE",
        }:
            raise ValueError("toggle previous state unknown")
        content_item = preset_item(start, key)
        self.desired = Selection.content(content_item) if content_item is not None else None
        if volume_ceiling is not None:
            if (
                self.desired is None
                or self.desired.source != "LOCAL_INTERNET_RADIO"
                or self.desired.source_account
            ):
                raise ValueError("volume ceiling requires a local station preset")
            self.safe_volume = min(volume_ceiling, start.volume[0])
            self.result.update(volume_ceiling=volume_ceiling, safe_volume=self.safe_volume)
        if self.desired:
            _source_ready(start.raw["/sources"], self.identity, self.desired)
        self.starts_audio = (
            self.desired is not None
            or key == "PLAY"
            or (key == "PLAY_PAUSE" and stopped(start.selection))
            or (key == "POWER" and start.selection.source == "STANDBY")
        )
        if audio_locked and (self.starts_audio or (key == "MUTE" and start.volume[1])):
            self.code = "audio_safety_locked"
            raise ValueError("explicit audio safety check required")
        if self.starts_audio and self.safe_volume is not None:
            # Check the initial observation too, now that we know the toggle direction.
            read_actual_volume(snapshot_root(start.raw["/volume"], "volume"), require_settled=True)
        self.require_preset_wake()
        return content_item

    def require_preset_wake(self) -> None:
        if unsafe_ceiling_wake(self.start.selection.source, self.volume_ceiling):
            self.code = "KEY_CEILING_WAKE_UNSAFE"
            raise ValueError("standby wake cannot guarantee a volume ceiling")
        # The preset itself wakes the radio. Reject a forbidden start
        # before changing its volume or mute state, and recheck after
        # recording the intent. Never split an acknowledged key pair.
        if (
            self.desired is not None
            and self.start.selection.source == "STANDBY"
            and not policy_for_device(self.device, self.db).allow_auto_wakeup
        ):
            raise ValueError("physical wake required by device policy")

    async def persist_start(self) -> None:
        serialized = json.dumps(
            {"schema": 1, "devices": {key: snap.raw for key, snap in self.before.items()}}, sort_keys=True
        )
        self.digest = sha256(serialized.encode()).hexdigest()
        backup = ConfigBackup(device_id=self.identity, path="http8090:key-start", content=serialized)
        self.db.add(backup)
        self.db.flush()
        self.backup_id = backup.id
        self.backup_ref = f"config-backup:{self.backup_id}:sha256:{self.digest}"
        self.result["backup_ref"] = self.backup_ref
        self.ledger(
            "KEY_START",
            {
                "key": self.key,
                "safe_volume": self.safe_volume,
                **({"volume_ceiling": self.volume_ceiling} if self.volume_ceiling is not None else {}),
            },
        )
        self.integrity()
        self.code = "WRITE_PRECONDITION_FAILED"
        self.current = await self.snapshot()
        if not self.equal(self.before, self.current):
            raise ValueError("START changed while persisted")

    def ledger(self, phase: str, requested: object = None, verified: bool = False) -> None:
        record_action(
            self.db,
            job_id=self.result["job_id"],
            device_id=self.identity,
            ip_address=self.frozen[self.identity][1],
            action="key_command",
            trigger=self.trigger,
            phase=phase,
            requested_state=requested,
            backup_ref=self.backup_ref,
            rollback_ref=self.backup_ref,
            verified=verified,
            result="VERIFIED" if verified else "PENDING_READBACK",
        )
        self.db.commit()

    def integrity(self) -> None:
        identity, digest = self.identity, self.digest
        self.unchanged()
        row = self.db.get(ConfigBackup, self.backup_id, populate_existing=True)
        if row is None or row.device_id != identity or sha256(row.content.encode()).hexdigest() != digest:
            raise ValueError("START missing or changed")

    def stable(self, observations: _Snapshots) -> None:
        for target, observed in observations.items():
            if (observed.zone, observed.presets) != (self.before[target].zone, self.before[target].presets):
                raise ValueError("zone or stored presets changed")

    def equal(self, left: _Snapshots, right: _Snapshots) -> bool:
        for target in self.targets:
            old, new = left[target], right[target]
            if target == self.identity and (field := mode_field(self.key)):
                if mode(snapshot_root(old.raw["/now_playing"], "nowPlaying"), field) != mode(
                    snapshot_root(new.raw["/now_playing"], "nowPlaying"), field
                ):
                    return False
            if old.same_state(new):
                continue
            # Buffer completion for the already requested content is
            # forward progress, not permission to ignore STOP, a new
            # source, volume changes or an unowned topology change.
            forward = (
                self.attempted
                and (
                    self.desired is not None
                    or self.key in {"PLAY", "PLAY_PAUSE"}
                    or (self.key == "POWER" and self.start.selection.source == "STANDBY")
                )
                and old.selection.play_status in {"BUFFERING", "BUFFERING_STATE", "UNCONFIRMED_STATE"}
                and new.selection.play_status in {"BUFFERING", "BUFFERING_STATE", "PLAY_STATE"}
                and old.selection.same_content(new.selection)
                and (self.desired is None or new.selection.same_content(self.desired))
            )
            if not forward or not old.same_state(replace(new, selection=old.selection)):
                return False
        return True

    def correction_equal(self, left: _Snapshots, right: _Snapshots) -> bool:
        # While our local provider withholds audio, player state cannot
        # be a prerequisite for volume reduction or muting. Identity,
        # topology, presets and observed volume/mute remain mandatory.
        return all(
            (left[t].volume, left[t].zone, left[t].presets)
            == (right[t].volume, right[t].zone, right[t].presets)
            for t in self.targets
        )

    async def await_unmute_readiness(self, observed: _Snapshots) -> _Snapshots:
        # A live station can briefly rebuffer between final checks.
        # Wait read-only, never toggle mute while readiness is unknown
        # and never treat a different source as our own progress.
        for _ in range(20):
            self.stable(observed)
            actual = observed[self.identity]
            if actual.volume != self.current[self.identity].volume:
                raise ValueError("volume/mute changed before unmute")
            if not actual.selection.same_content(self.current[self.identity].selection):
                raise ValueError("source changed before unmute")
            if actual.selection.play_status == "PLAY_STATE":
                return observed
            if actual.selection.play_status not in {"BUFFERING", "BUFFERING_STATE", "UNCONFIRMED_STATE"}:
                raise ValueError("playback no longer ready for unmute")
            await asyncio.sleep(0.2)
            observed = await self.snapshot(wait_for_state=True)
        raise ValueError("playback did not settle before unmute")

    async def authorize(self, intent: dict[str, object], *, safety: bool, unmuting: bool = False) -> None:
        """Both a single write and a press/release pair have one durable intent."""
        compare = self.correction_equal if safety else self.equal
        latest = await self.snapshot()
        if unmuting:
            latest = await self.await_unmute_readiness(latest)
        self.stable(latest)
        if not compare(self.current, latest):
            raise ValueError(
                "state changed before key pair"
                if intent["path"] == "/key"
                else "state changed before next write"
            )
        self.integrity()
        self.ledger("KEY_WRITE_INTENT", intent)
        latest = await self.snapshot()
        if unmuting:
            latest = await self.await_unmute_readiness(latest)
        if not compare(self.current, latest):
            raise ValueError("state changed while intent persisted")
        self.integrity()
        if not self.audio_sent:
            self.require_preset_wake()
        self.attempted, self.code = True, "KEY_OUTCOME_UNKNOWN"

    async def observe_uncertain(self) -> None:
        # One observation only. A timeout does not prove that the write failed.
        try:
            self.result["last_observation"] = (await self.snapshot())[self.identity].summary(self.identity)
        except Exception:
            self.result["readback_unavailable"] = True

    async def refresh(self) -> None:
        self.current = await self.snapshot(wait_for_state=True)
        self.stable(self.current)
        if self.audio_sent:
            # Keep the first post-selection sample, before any safety correction.
            # Standby may linger after release; it cannot demonstrate a wake.
            for target, snapshot in self.current.items():
                if snapshot.selection.source not in {"STANDBY", "INVALID_SOURCE"}:
                    self.activation.setdefault(target, snapshot.volume)

    def describe_volume(self, *, verified: bool) -> dict[str, Any]:
        if not self.starts_audio and self.key not in {"VOLUME_UP", "VOLUME_DOWN", "MUTE"}:
            return {}
        rooms = {
            target: volume_observation(
                profile_key=self.profiles[target],
                before=start.volume,
                requested=self.safe_volume if target == self.identity and self.starts_audio else None,
                activation=self.activation.get(target),
                final=self.current[target].volume if verified else None,
                woke=start.selection.source == "STANDBY" and target in self.activation,
            )
            for target, start in self.before.items()
        }
        primary = rooms.pop(self.identity)
        return {"smart_volume": primary, **({"member_volumes": rooms} if rooms else {})}

    async def write(self, path: str, body: str, *, safety: bool = False) -> str:
        if safety and (
            not self.audio_sent
            or self.safe_volume is None
            or path != "/volume"
            or body != f"<volume>{self.safe_volume}</volume>"
        ):
            raise ValueError("invalid safety correction")
        await self.authorize({"path": path, "key": self.key}, safety=safety)
        try:
            response = (
                await self.clients[self.identity].get_xml(path)
                if path == "/standby"
                else await self.clients[self.identity].post_xml(path, body)
            )
        except Exception:
            await self.observe_uncertain()
            raise
        await self.refresh()
        return redact_text(response)[:2048]

    async def press(self, name: str, *, safety: bool = False) -> list[str]:
        if safety and (not self.audio_sent or name != "MUTE" or self.current[self.identity].volume[1]):
            raise ValueError("invalid mute-on correction")
        await self.authorize(
            {"path": "/key", "key": name, "sequence": ["press", "release"]},
            safety=safety,
            unmuting=self.audio_sent
            and name == "MUTE"
            and self.current[self.identity].volume[1]
            and not safety,
        )
        try:
            response = await self.clients[self.identity].post_xml(
                "/key", f'<key state="press" sender="Gabbo">{name}</key>'
            )
            if self.starts_audio and (
                name == self.key
                or (self.key == "PLAY" and name == "PLAY_PAUSE" and self.start.selection.source == "STANDBY")
            ):
                self.audio_sent = True
            # Release an acknowledged key promptly. Full state snapshots
            # between press/release artificially hold a physical button
            # for seconds. Release is continuation, never a fresh action.
            await asyncio.sleep(0.12)
            self.integrity()
            live_info = await self.clients[self.identity].get_xml("/info")
            verify_settings_identity(self.device, live_info)
            self.unchanged()
            release = await self.clients[self.identity].post_xml(
                "/key", f'<key state="release" sender="Gabbo">{name}</key>'
            )
        except (Exception, asyncio.CancelledError):
            await self.observe_uncertain()
            raise
        await self.refresh()
        return [redact_text(item)[:2048] for item in (response, release)]

    async def volume_once(self) -> None:
        if (
            self.volume_ceiling is not None
            and self.safe_volume is not None
            and self.current[self.identity].volume[0] < self.safe_volume
        ):
            self.code = "KEY_SAFE_VOLUME_MISMATCH"
            raise ValueError("volume fell below START; never raise to the ceiling")
        if self.current[self.identity].volume[0] != self.safe_volume:
            await self.write("/volume", f"<volume>{self.safe_volume}</volume>", safety=self.audio_sent)
        if self.current[self.identity].volume[0] != self.safe_volume:
            self.code = "KEY_SAFE_VOLUME_MISMATCH"
            raise ValueError("safe volume not confirmed before audio command")
        self.result["confirmed_volume"] = self.safe_volume

    async def mute_once(self, enabled: bool) -> None:
        if self.current[self.identity].volume[1] != enabled:
            await self.press("MUTE", safety=self.audio_sent and enabled)
        if self.current[self.identity].volume[1] != enabled:
            raise ValueError("safe playback mute not confirmed")

    async def prepare_audio(self) -> None:
        if self.safe_volume is not None and self.starts_audio:
            await self.volume_once()
            # Muting before selection protects remembered source-volume
            # normalization. The local provider additionally withholds its
            # audio URL until post-command volume/mute readback is verified.
            if self.safe_volume <= 5 and (
                self.desired is None or self.desired.source == "LOCAL_INTERNET_RADIO"
            ):
                # Resume/POWER can restore the last local station without a
                # preset ContentItem in standby. Apply the same device-bound
                # provider hold; absence of a preset must not skip this gate.
                arm_playback_safety_gate(self.db, self.identity, safe_volume=self.safe_volume, station_id=0)
                self.armed = True
            await self.mute_once(True)
            if self.current[self.identity].volume != (self.safe_volume, True):
                raise ValueError("volume changed during mute")

    async def send_command(self) -> None:
        if self.key == "POWER" and self.start.selection.source != "STANDBY":
            # The explicit standby route is not a toggle. A slow identity
            # response between POWER press/release can otherwise straddle
            # the transition and wake an SCM device again.
            self.result["responses"] = [await self.write("/standby", "")]
            self.result["path"] = "/standby"
        else:
            # SCM accepts PLAY without waking from standby; PLAY_PAUSE is
            # the observed native wake/resume control. Translate only after
            # strict standby readback, never toggle a playing/unknown target.
            command = (
                "PLAY_PAUSE" if self.key == "PLAY" and self.start.selection.source == "STANDBY" else self.key
            )
            self.result["command_sent"] = command
            self.result["responses"] = await self.press(command)

    async def confirm_activation(self) -> None:
        if self.armed and self.start.selection.source == "STANDBY":
            # An acknowledged preset may still leave an old standby sample
            # visible. Its volume is not a post-selection observation: the
            # firmware can restore a louder source volume on activation.
            # Await departure only, NOT successful resolution/PLAY_STATE;
            # the latter depends on the provider response we withhold.
            for _ in range(SOURCE_DEPARTURE_ATTEMPTS):
                if self.current[self.identity].selection.source != "STANDBY":
                    break
                await asyncio.sleep(SOURCE_DEPARTURE_INTERVAL_SECONDS)
                await self.refresh()
            if self.current[self.identity].selection.source == "STANDBY":
                raise ValueError("source activation not observed; provider remains blocked")
        # Do not wait for PLAY_STATE before releasing the provider: the
        # receiver needs that response to enter playback. Only safe volume
        # and mute correction may use an incomplete post-command selection.
        # Firmware can normalize volume during source selection. One
        # deliberate correction is distinct from blindly retrying a POST.
        if self.safe_volume is not None and self.starts_audio:
            await self.volume_once()
            await self.mute_once(True)
            self.check_ceiling()
            if self.armed:
                verify_playback_safety_gate(
                    self.db,
                    self.identity,
                    volume=self.current[self.identity].volume[0],
                    muted=self.current[self.identity].volume[1],
                )
        elif (
            self.safe_volume is not None and self.key == "POWER" and self.start.selection.source == "STANDBY"
        ):
            await self.volume_once()

    def check_ceiling(self) -> None:
        if self.ceiling_excursion is not None:
            self.code = "KEY_CEILING_EXCEEDED"
            raise ValueError("unmuted level exceeded the requested limit")

    async def await_result(self) -> None:
        # A skip has already had its full post-key snapshot. Repeating
        # that read forty times cannot establish which way it skipped.
        attempts = 1 if self.key in {"PREV_TRACK", "NEXT_TRACK"} else SOURCE_RESULT_ATTEMPTS
        for attempt in range(attempts):
            actual = self.current[self.identity]
            if matched(self.key, self.start, actual, self.desired):
                break
            if attempt + 1 < attempts:
                await asyncio.sleep(SOURCE_RESULT_INTERVAL_SECONDS)
                await self.refresh()

    async def try_fallback(self, content_item: ET.Element | None, allowed: bool) -> None:
        # A fallback requires a definite failure for this exact requested
        # content, not unknown state, another station, or a manual STOP.
        if (
            self.desired
            and content_item is not None
            and not matched(self.key, self.start, self.current[self.identity], self.desired)
            and self.current[self.identity].selection.play_status == "INVALID_SOURCE"
            and self.current[self.identity].selection.same_content(self.desired)
            and allowed
        ):
            if self.safe_volume is not None and self.current[self.identity].volume != (
                self.safe_volume,
                True,
            ):
                raise ValueError("volume or mute changed before fallback")
            if (
                self.desired.source != "LOCAL_INTERNET_RADIO"
                or self.desired.source_account
                or content_item.get("type") != "stationurl"
                or any(
                    not validate_outbound_http_url(url).ok
                    for url in [
                        self.desired.location,
                        *(node.text or "" for node in content_item.findall("containerArt")),
                    ]
                    if url
                )
            ):
                raise ValueError("fallback contract not supported")
            response = await self.write("/select", ET.tostring(content_item, encoding="unicode"))
            self.result["select_fallback"] = {"used": True, "path": "/select", "response": response}
            if self.safe_volume is not None:
                await self.volume_once()

    async def verify_result(self) -> RadioSnapshot:
        actual = self.current[self.identity]
        self.result["readback"] = runtime_from_now_playing(actual.raw["/now_playing"])
        self.result["readback_active"] = (
            actual.selection.source != "STANDBY" and actual.selection.play_status == "PLAY_STATE"
        )
        self.code = "KEY_READBACK_MISMATCH"
        if not matched(self.key, self.start, actual, self.desired):
            raise ValueError("expected key state not established")
        if self.safe_volume is not None and self.starts_audio:
            if actual.volume[0] != self.safe_volume:
                raise ValueError("final safe volume diverged")
            if not actual.volume[1]:
                raise ValueError("mute changed before release")
            await self.mute_once(self.start.volume[1])
            actual = self.current[self.identity]
            if (
                not matched(self.key, self.start, actual, self.desired)
                or actual.volume[0] != self.safe_volume
            ):
                raise ValueError("playback or safe volume changed during unmute")
        elif not self.key.startswith("VOLUME_") and actual.volume[0] != self.start.volume[0]:
            raise ValueError("unrequested local volume change")
        if self.key != "MUTE" and actual.volume[1] != self.start.volume[1]:
            raise ValueError("unrequested mute change")
        # Members' volume/mute must not silently change from a master key.
        if any(
            self.current[target].volume != self.before[target].volume
            for target in self.targets
            if target != self.identity
        ):
            raise ValueError("member volume changed")
        self.integrity()
        self.check_ceiling()
        return actual

    def commit_result(self, actual: RadioSnapshot) -> dict[str, Any]:
        self.code = "KEY_RESULT_COMMIT_FAILED"
        if self.armed:
            clear_playback_safety_gate(self.db, self.identity)
            self.armed = False
        if stopped(actual.selection) and self.key in {"STOP", "PAUSE", "PLAY_PAUSE", "POWER"}:
            from basswiesn.app.services.live_radio_ledger import cancel

            cancel(self.db, self.identity)
            close_open_sessions(
                self.db,
                self.identity,
                reason="manual_stop" if self.key in {"STOP", "POWER"} else "manual_pause",
                device_last_seen=self.device.last_seen,
            )
        if self.key in {"PLAY", "PLAY_PAUSE"}:
            ResearchStateRepository(self.db).set_current_restriction_timer(
                self.identity,
                actual.selection.source,
                play_started_at=utc_now() if self.result["readback_active"] else None,
                reason="explicit_play_readback"
                if self.result["readback_active"]
                else "explicit_pause_readback",
            )
        changes = dict(self.result["readback"])
        if self.desired:
            changes["current_preset"] = int(self.key.removeprefix("PRESET_"))
            self.result["select_fallback"]["verified"] = True
        _row, runtime = load_runtime_state(self.db, self.identity)
        runtime.update({name: value for name, value in changes.items() if name in RUNTIME_FIELDS})
        save_runtime_state(self.db, self.identity, runtime, commit=False)
        self.ledger("KEY_COMPLETED", verified=True)
        if self.safe_volume is not None and self.starts_audio:
            self.result["readback"].update(volume=actual.volume[0], muted=actual.volume[1])
        return {**self.result, "ok": True, "verified": True, "status": "VERIFIED"}

    def record_failure(self, exc: BaseException) -> dict[str, Any]:
        self.db.rollback()
        if self.ceiling_excursion is not None and not isinstance(exc, IdentityMismatch):
            self.code = "KEY_CEILING_EXCEEDED"
            self.result.update(unmuted_volume_observed=self.ceiling_excursion, effective_ceiling=self.safe_volume)
        write_masterlog(
            "key_transaction_failed",
            device_id=self.identity,
            job_id=self.result["job_id"],
            code=self.code,
            exception_type=type(exc).__name__,
            reason=redact_text(str(exc))[:300] if isinstance(exc, ValueError) else "details withheld",
        )
        if self.armed:
            fail_playback_safety_gate(self.db, self.identity, self.code)
        if isinstance(exc, IdentityMismatch):
            self.code = "IDENTITY_MISMATCH"
        elif self.activation:
            # An observed excursion should explain a divergence, never turn
            # it into success or expose a stale sample as the final level.
            self.result.update(self.describe_volume(verified=False))
        detail = {
            **self.result,
            "ok": False,
            "verified": False,
            "code": self.code,
            "status": "DIVERGED" if self.attempted else "BLOCKED",
            "reconciliation_required": self.attempted,
            "message": {
                "KEY_CEILING_WAKE_UNSAFE": "Kein Start: Beim Aufwachen kann das Radio das Abendlimit überschreiten.",
                "KEY_CEILING_EXCEEDED": "Abendlimit überschritten. Lautstärke am Radio prüfen, kein automatischer Neustart.",
            }.get(self.code, "Zustand nicht bestätigt. Keine automatische Wiederholung; Radiozustand neu einlesen."),
        }
        record_transport_attempt(
            device_id=self.identity,
            ip_address=self.frozen[self.identity][1],
            action="key_command",
            trigger=self.trigger,
            phase=detail["status"],
            result=detail["status"],
            job_id=self.result["job_id"],
            backup_ref=self.backup_ref,
            rollback_ref=self.backup_ref,
            error_category=self.code,
            verified=False,
        )
        return detail
