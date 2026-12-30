"""Standalone radio transaction for a timed LAB source; no runtime activation."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from enum import StrEnum
import re
from time import monotonic_ns
from typing import Literal, get_args

from sqlalchemy.orm import Session

from basswiesn.app.core.masterlog import timed_read_log_batch
from basswiesn.app.models import Device, Station
from basswiesn.app.services.device_settings_writer import SettingsDispatchBlocked, SettingsOperationError, XmlClient
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.direct_selection import _volume
from basswiesn.app.services.radio_snapshot import RadioSnapshot
from basswiesn.app.services.playback_safety_gate import clear_playback_safety_gate
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from basswiesn.app.services.station_playback import (
    StationPlaybackError, TimedConflict, TimedObservedState, TimedReadbackPhase, TimedSourceClass,
)
from basswiesn.app.services.zone_changes import ZonePorts

from .pilot_source import PilotSource
from .timed_lab_station import TimedPilotProvider, staged_timed_volume

_PreparationPhase = Literal["snapshot_backup", "stage_level", "station", "play_state", "listening_level"]


class TimedRadioVolumePolicy(StrEnum):
    LIMIT_ONE = "LIMIT_ONE"
    PRESERVE = "PRESERVE"
    PRESERVE_CURRENT = "PRESERVE_CURRENT"


class _CurrentLevelFence:
    """Keep the live snapshot authoritative through the station handoff.

    The settings and station services take separate START snapshots. If a
    physical button changes the level between them, the second service must
    not treat it as a new baseline and write the old value back. Reuse its
    existing reads; firmware changes after selection retain their own gate.
    """

    def __init__(self, client: XmlClient, identity: str, level: int) -> None:
        self.client = client
        self.identity = identity
        self.level = level
        self._selected = False
        self._mute_started = False

    async def get_xml(self, path: str) -> str:
        xml = await self.client.get_xml(path)
        if not self._selected and path == "/volume":
            level, muted = _volume(xml, self.identity)
            if level != self.level or (muted and not self._mute_started):
                raise ValueError("AIRPLAY_PILOT_PREVIOUS_STATE_CHANGED")
        return xml

    async def post_xml(self, path: str, xml: str) -> str:
        if not self._selected and path == "/volume":
            raise ValueError("AIRPLAY_PILOT_PREVIOUS_STATE_CHANGED")
        response = await self.client.post_xml(path, xml)
        if path == "/select":
            self._selected = True
        elif path == "/key":
            self._mute_started = True
        return response


class TimedPilotSource(PilotSource):
    """Keep the original protected/backup/readback transaction for one target."""

    def __init__(
        self, db: Session, device: Device, *, station: Station, provider: TimedPilotProvider,
        ports: ZonePorts, guard_audio: Callable[[], None], volume_policy: TimedRadioVolumePolicy,
        listening_volume: int | None = None,
    ) -> None:
        if (
            device_fingerprint(device) != provider.target.fingerprint
            or station.id != provider.station_id
            or provider.fingerprint(station) != provider.snapshot
        ):
            raise ValueError("AIRPLAY_TIMED_SOURCE_SCOPE_CHANGED")
        if volume_policy is TimedRadioVolumePolicy.LIMIT_ONE:
            if provider.safe_volume != 1 or listening_volume is not None:
                raise ValueError("AIRPLAY_TIMED_SOURCE_VOLUME_LIMIT")
        elif volume_policy is TimedRadioVolumePolicy.PRESERVE_CURRENT:
            if provider.safe_volume != 1 or listening_volume is not None:
                raise ValueError("AIRPLAY_TIMED_SOURCE_CURRENT_VOLUME_POLICY_INVALID")
        elif volume_policy is not TimedRadioVolumePolicy.PRESERVE or not 1 <= provider.safe_volume <= 5:
            raise ValueError("AIRPLAY_TIMED_SOURCE_VOLUME_POLICY_UNVERIFIED")
        if listening_volume is not None and staged_timed_volume(listening_volume) != provider.safe_volume:
            raise ValueError("AIRPLAY_TIMED_SOURCE_STAGED_VOLUME_MISMATCH")
        self.provider = provider
        self.volume_policy = volume_policy
        self.listening_volume = provider.safe_volume if listening_volume is None else listening_volume
        self._preserve_level = volume_policy is not TimedRadioVolumePolicy.LIMIT_ONE
        self._listening_write_started = False
        self._timed_prepared = False
        self._initial_output_verified = False
        self._closed_output_verified = False
        self._phase_start_ns: int | None = None
        self._preparation_ms: dict[str, int] = {}
        self.primary_failure: dict[str, object] | None = None
        super().__init__(db, [device], device.device_id, station, provider.content_item_xml(), ports,
                         guard_audio, provider.safe_volume)
        self.timed_response = provider.await_station_response
        if provider.silent_handoff:
            self.silent_descriptor = provider.confirm_selection
        self._bind_current = (
            provider.reserve_current_volume() if volume_policy is TimedRadioVolumePolicy.PRESERVE_CURRENT else None
        )

    @property
    def timed_station_key(self) -> str:
        return self.station.provider_station_id

    @property
    def preparation_ms(self) -> dict[str, int]:
        """Completed, disjoint preparation intervals. Not acoustic latency."""
        return dict(self._preparation_ms)

    def _finish_interval(self, phase: _PreparationPhase) -> None:
        if self._phase_start_ns is not None:
            now = monotonic_ns()
            self._preparation_ms[phase] = max(0, now - self._phase_start_ns) // 1_000_000
            self._phase_start_ns = now

    def guard(self, db: Session, device: Device) -> None:
        super().guard(db, device)
        station = db.get(Station, self.provider.station_id, populate_existing=True)
        if station is None or self.provider.fingerprint(station) != self.provider.snapshot:
            raise ValueError("AIRPLAY_TIMED_SOURCE_SCOPE_CHANGED")

    async def read(self, device: Device) -> RadioSnapshot:
        snapshot = await super().read(device)
        if self.preparing and not self.before:
            if self._bind_current is not None:
                # This first snapshot is taken under the exact device lock
                # after the producer is held. PilotSource backs it up and
                # compares it again before any write. Never adopt later drift.
                self.volume = self._bind_current(device, snapshot)
                self.listening_volume = snapshot.volume[0]
                if self.volume == self.listening_volume:
                    identity = device.device_id
                    self.clients[identity] = _CurrentLevelFence(self.clients[identity], identity, self.volume)
            elif self.volume_policy is TimedRadioVolumePolicy.PRESERVE and snapshot.volume != (
                self.listening_volume, False,
            ):
                raise ValueError("AIRPLAY_TIMED_SOURCE_PRESERVE_ABOVE_GATE_OR_CHANGED")
        return snapshot

    async def volume_write(self, device: Device, value: int, previous: int, *,
                           before_write: Callable[[], None] | None = None,
                           expected_state: RadioSnapshot | None = None) -> None:
        # Only the first settings transaction is staging. A later write can
        # restore the captured listening level, follow a slider or roll back.
        staging = self.preparing and not self._preparation_ms
        if staging:
            self._finish_interval("snapshot_backup")
        await super().volume_write(device, value, previous, before_write=before_write, expected_state=expected_state)
        if self.preparing and self._preserve_level and value == self.volume:
            # A different staging level cannot be fenced at the first read:
            # the guarded settings write must be allowed to reach it first.
            # Pin its verified result before the station takes a new baseline.
            identity = device.device_id
            client = self.clients[identity]
            if not isinstance(client, _CurrentLevelFence):
                self.clients[identity] = _CurrentLevelFence(client, identity, value)
        if staging:
            self._finish_interval("stage_level")

    async def _await_master_play_state(self, startup_volume: int) -> None:
        # Station selection may be confirmed while the radio is still buffering.
        self._finish_interval("station")
        await super()._await_master_play_state(startup_volume)
        self._finish_interval("play_state")

    async def _verified_output(self, expected_volume: int | None) -> RadioSnapshot:
        self.integrity()
        actual = await self.read(self.master)
        self._check_output(actual, expected_volume)
        return actual

    def _check_output(self, actual: RadioSnapshot, expected_volume: int | None) -> None:
        identity = self.master.device_id
        if (
            not actual.selection.same_content(self.selection)
            or actual.selection.play_status != "PLAY_STATE"
            or actual.presets != self.before[identity].presets
            or not actual.zone.standalone(identity)
            or actual.volume[1]
            or (expected_volume is not None and actual.volume != (expected_volume, False))
        ):
            raise ValueError("AIRPLAY_TIMED_SOURCE_OUTPUT_DIVERGED")

    async def observe_output(self) -> RadioSnapshot:
        """Check radio state separately from APServer pull and audibility."""
        expected = 1 if self.volume_policy is TimedRadioVolumePolicy.LIMIT_ONE else (
            self.listening_volume if not self._initial_output_verified else None
        )
        with timed_read_log_batch():
            observed = await self._verified_output(expected)
        self._initial_output_verified = True
        return observed

    def _guard_airplay_level(self) -> None:
        if (
            self.volume_policy is not TimedRadioVolumePolicy.PRESERVE_CURRENT
            or not self._timed_prepared or not self._initial_output_verified or self.preparing
            or self.restore_result != "NOT_STARTED"
        ):
            raise ValueError("AIRPLAY_TIMED_VOLUME_NOT_ARMED")
        self.guard(self.db, self.master)
        self.integrity()
        if load_audio_safety(self.db, self.master.device_id).locked:
            raise ValueError("AIRPLAY_TIMED_SOURCE_AUDIO_SAFETY_LOCKED")
        self.guard_audio()

    async def apply_airplay_level(
        self, *, previous: int, target: int, check_latest: Callable[[], Awaitable[bool]],
        observed: RadioSnapshot | None = None,
    ) -> int | None:
        """One absolute /volume under the owning task's lock. None means no dispatch."""
        if any(type(value) is not int or not 0 <= value <= 100 for value in (previous, target)):
            raise ValueError("AIRPLAY_TIMED_VOLUME_INVALID_LEVEL")
        self._guard_airplay_level()
        identity = self.master.device_id
        raw = self.clients[identity]
        owner = self

        class LatestLevelFence:
            dispatched = False
            superseded = False
            rejection: Exception | None = None

            async def get_xml(self, path: str) -> str:
                return await raw.get_xml(path)

            async def post_xml(self, path: str, xml: str) -> str:
                if self.dispatched or path != "/volume" or xml != f"<volume>{target}</volume>":
                    raise ValueError("AIRPLAY_TIMED_SOURCE_UNEXPECTED_WRITE")
                # The outer dispatch fence has now compared the *full* radio
                # snapshot. Avoid replaying an old slider sample after those
                # reads. A control-plane timeout is NOT a lost radio response.
                try:
                    latest = await check_latest()
                    if latest is False:
                        self.superseded = True
                        raise ValueError("AIRPLAY_TIMED_VOLUME_SUPERSEDED")
                    if latest is not True:
                        raise ValueError("AIRPLAY_TIMED_VOLUME_UNVERIFIED")
                    owner._guard_airplay_level()
                except Exception as exc:
                    self.rejection = exc
                    raise SettingsDispatchBlocked("AIRPLAY_TIMED_VOLUME_NOT_DISPATCHED") from None
                self.dispatched = True
                return await raw.post_xml(path, xml)

        with timed_read_log_batch():
            # The slider owner just read the full snapshot in the same
            # locked task. Use it as an expectation, never as proof. The
            # settings writer still takes its own backup and the dispatch
            # fence still compares a fresh full snapshot before the POST.
            if observed is None or target == previous:
                before = await self._verified_output(previous)
            else:
                self._check_output(observed, previous)
                before = observed
            if target == previous:
                self._guard_airplay_level()
                return before.volume[0]
            fence = LatestLevelFence()
            self.clients[identity] = fence
            try:
                # The settings writer resolves a lost POST response with
                # identity + actual level readback. It never retries the POST.
                await self.volume_write(self.master, target, previous, expected_state=before)
            except SettingsOperationError:
                if fence.superseded:
                    self.record("AIRPLAY_VOLUME_SUPERSEDED", detail={"dispatched": False})
                    return None
                if fence.rejection is not None:
                    raise fence.rejection from None
                raise
            finally:
                self.clients[identity] = raw
            if not fence.dispatched:
                raise ValueError("AIRPLAY_TIMED_VOLUME_NOT_DISPATCHED")
            actual = await self._verified_output(target)
            self._guard_airplay_level()
        # Preserve the input level as the standby transaction's baseline;
        # restore() deliberately keeps any later operator-selected level.
        self.record("AIRPLAY_VOLUME_READBACK", verified=True, detail={"applied": actual.volume[0]})
        return actual.volume[0]

    async def prepare(self) -> None:
        self._phase_start_ns = monotonic_ns()
        # A timed attempt must not change even the staging level on a radio
        # already blocked by the ordinary playback safety workflow.
        if load_audio_safety(self.db, self.master.device_id).locked:
            raise ValueError("AIRPLAY_TIMED_SOURCE_AUDIO_SAFETY_LOCKED")
        try:
            with timed_read_log_batch():
                await super().prepare()
        finally:
            # Restoration must observe any operator changes, not reapply a
            # staging precondition after an interrupted preparation.
            client = self.clients.get(self.master.device_id)
            if isinstance(client, _CurrentLevelFence):
                self.clients[self.master.device_id] = client.client
        if self.listening_volume != self.volume:
            # The original pilot verified the exact local source and playback
            # after its bounded mute/volume gate. PCM is still held at zero.
            # Restore the listening level only on that owned source, not on
            # anything that happened to start during the settings transaction.
            identity, owner = self.master.device_id, self
            raw = self.clients[identity]

            class ListeningVolumeFence:
                async def get_xml(self, path: str) -> str:
                    return await raw.get_xml(path)

                async def post_xml(self, path: str, xml: str) -> str:
                    if path != "/volume" or xml != f"<volume>{owner.listening_volume}</volume>":
                        raise ValueError("AIRPLAY_TIMED_SOURCE_UNEXPECTED_WRITE")
                    await owner._verified_output(owner.volume)
                    owner.guard_audio()
                    owner._listening_write_started = True
                    return await raw.post_xml(path, xml)

            self.clients[identity] = ListeningVolumeFence()
            try:
                # Both sides of the listening-level write take fresh snapshots.
                # Only successful read logs share a sync; the POST flushes them.
                with timed_read_log_batch():
                    await self.volume_write(self.master, self.listening_volume, self.volume,
                                            before_write=self.guard_audio)
                    self.expected_volume[identity] = self.listening_volume
                    await self._verified_output(self.listening_volume)
            finally:
                self.clients[identity] = raw
        # Includes the final journal flush even if the level already matches.
        self._finish_interval("listening_level")
        self._phase_start_ns = None
        self._timed_prepared = True

    def draining_standby_matches(self, expected: RadioSnapshot, actual: RadioSnapshot) -> bool:
        # With the held stream gone the decoder may drain between the power
        # intent and the last fence. Never accept a missing or foreign item.
        return (
            self._closed_output_verified and self.provider.silent_handoff
            and self.volume_policy is TimedRadioVolumePolicy.PRESERVE_CURRENT
            and self._timed_prepared and self._initial_output_verified and not self.preparing
            and self.primary_failure is None and self.restore_result == "NOT_STARTED"
            and expected.selection.play_status == "PLAY_STATE" and expected.selection.same_content(self.selection)
            and actual.same_state(replace(expected, selection=replace(expected.selection, play_status="BUFFERING_STATE")))
        )

    async def restore(self) -> None:
        if not self._timed_prepared or not self._preserve_level:
            if self.attempted and self._preserve_level:
                # When the original idle selection is already verified, an
                # earlier startup ambiguity does not authorize overwriting a
                # newer independently observed listening level.
                self.preparing = False
                self.integrity()
                identity = self.master.device_id
                before = self.before[identity]
                current = await self.read(self.master)
                if (
                    current.selection == before.selection
                    and current.volume[1] == before.volume[1]
                    and current.presets == before.presets
                    and current.zone.standalone(identity)
                    and current.volume[0] != self.expected_volume[identity]
                    and current.volume != before.volume
                ):
                    self.restore_result = "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"
                    self.record("AIRPLAY_SOURCE_RESTORED", verified=True, detail={"operator_volume_preserved": True})
                    return
            if self._listening_write_started:
                # If the transport was interrupted after dispatch, accept
                # only the known prior or intended level. The base rollback
                # still requires exact source, topology and preset readback.
                self.preparing = False
                current = await self.read(self.master)
                if current.volume == (self.listening_volume, False):
                    self.expected_volume[self.master.device_id] = self.listening_volume
            await super().restore()
            return

        self.preparing = False
        self.integrity()
        identity = self.master.device_id
        device = self.master
        before = self.before[identity]
        current = await self.read(device)
        if current.volume == before.volume:
            await super().restore()
            return
        if (
            current.volume[1] != before.volume[1]
            or current.presets != before.presets
            or not current.zone.standalone(identity)
            or (current.selection.source != "STANDBY" and not current.selection.same_content(self.selection))
        ):
            raise ValueError("AIRPLAY_TIMED_SOURCE_RESTORE_NEEDS_RECONCILIATION")

        if current.selection.source != "STANDBY":
            await self._restore_standby(device, current)
        restored = await self.read(device)
        if (
            restored.selection != before.selection or restored.volume != current.volume
            or restored.presets != before.presets or not restored.zone.standalone(identity)
        ):
            raise ValueError("AIRPLAY_TIMED_SOURCE_RESTORE_NEEDS_RECONCILIATION")
        self.restore_result = "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"
        self.record("AIRPLAY_SOURCE_RESTORED", verified=True, detail={"operator_volume_preserved": True})


def _failure_summary(exc: BaseException) -> dict[str, object]:
    """Keep the original startup failure distinct from an unsettled restore."""
    result: dict[str, object] = {"error_type": type(exc).__name__}
    if isinstance(exc, StationPlaybackError):
        detail = exc.detail
        code = detail.get("code")
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z_0-9]{0,80}", code):
            result["error_code"] = code
        fields = detail.get("changed_fields")
        if isinstance(fields, list):
            result["changed_fields"] = [
                key for key in ("source", "volume", "mute", "presets", "topology") if key in fields
            ]
        if code == "STATION_READBACK_MISMATCH" and result.get("changed_fields") == ["source"]:
            phase, source = detail.get("readback_phase"), detail.get("source_class")
            if (isinstance(phase, str) and phase in get_args(TimedReadbackPhase)
                    and isinstance(source, str) and source in get_args(TimedSourceClass)):
                result.update(readback_phase=phase, source_class=source)
                reads = detail.get("handoff_reads")
                if phase == "NORMALIZATION" and type(reads) is int and 1 <= reads <= 3:
                    result["handoff_reads"] = reads
                conflict = detail.get("item_conflict")
                if source == "ITEM_CONFLICT" and isinstance(conflict, str) and conflict in get_args(TimedConflict):
                    result["item_conflict"] = conflict
                    state = detail.get("item_state")
                    if isinstance(state, str) and state in get_args(TimedObservedState):
                        result["item_state"] = state
        path = detail.get("undispatched_path")
        if isinstance(path, str) and path in ("/key", "/volume", "/select", "/standby"):
            result["undispatched_path"] = path
    elif re.fullmatch(r"AIRPLAY_[A-Z_0-9]{1,100}", str(exc)):
        result["error_code"] = str(exc)
    return result


@asynccontextmanager
async def timed_pilot_source_scope(
    db: Session, device: Device, *, station: Station, provider: TimedPilotProvider,
    ports: ZonePorts, guard_audio: Callable[[], None], close_audio: Callable[[], Awaitable[None]],
    volume_policy: TimedRadioVolumePolicy = TimedRadioVolumePolicy.LIMIT_ONE,
    listening_volume: int | None = None,
    owner_created: Callable[[TimedPilotSource], None] | None = None,
    closed_output_verified: Callable[[], bool] | None = None,
) -> AsyncIterator[TimedPilotSource]:
    """Own one radio; close the target's timed output before restoring it."""
    owner = TimedPilotSource(db, device, station=station, provider=provider, ports=ports,
                             guard_audio=guard_audio, volume_policy=volume_policy,
                             listening_volume=listening_volume)
    if owner_created is not None:
        owner_created(owner)
    async with device_transaction(owner.devices):
        try:
            await owner.prepare()
            owner.preparing = False
            yield owner
        except BaseException as exc:
            owner.primary_failure = _failure_summary(exc)
            raise
        finally:
            try:
                if owner.attempted:
                    await close_audio()
                    owner._closed_output_verified = closed_output_verified is not None and closed_output_verified() is True
                await owner.restore()
                # Clear only the exact private row after the reconciliation
                # path succeeded. Ordinary radio safety state is independent.
                clear_playback_safety_gate(db, device.device_id, timed_station_key=owner.timed_station_key)
            except BaseException as exc:
                owner.restore_result = "MANUAL_REQUIRED"
                db.rollback()
                owner.record("AIRPLAY_SOURCE_RECONCILIATION", detail={
                    "cause": _failure_summary(exc), "original_failure": owner.primary_failure,
                    "automatic_retry": False, "restore": owner.restore_result,
                })
                raise
