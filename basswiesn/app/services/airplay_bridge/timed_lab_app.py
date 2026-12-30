"""Explicit app-side owner for the timed AirPlay LAB, never startup wiring."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import re
import signal
import time
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.types import Receive, Scope, Send

from basswiesn.app.core.device_ingress import canonical_peer, reject
from basswiesn.app.models import Device, Preset, Station
from basswiesn.app.services.zone_changes import ZonePorts

from .pilot_runner import PilotConfig, PilotRunner, ProviderServer, _state_file, _station_snapshot, preflight, safe_error
from .runtime_contract import RADIO_VOLUME_PATCH_SHA256, validate_numeric_ipv4
from .session_service import configuration_digest
from .timed_display import TimedDisplay
from .timed_lab_control import TimedLabControlError
from .timed_lab_owner import Exchange, TimedLabOwner, TimedPairRendezvous
from .timed_lab_source import TimedPilotSource, TimedRadioVolumePolicy, timed_pilot_source_scope
from .timed_lab_station import OrionDiagnostics, TimedPilotProvider, new_timed_lab_station, staged_timed_volume
from .timed_provider_plan import TimedProviderPilotPlan
from .timed_provider_runtime import TimedOutputGeneration
from .timed_volume_control import TimedLevelControl
from .timed_xml_latency import MeasuredXmlClient, XmlLatency


_CLEAN = frozenset({
    "NO_RADIO_WRITE_ATTEMPTED",
    "CAPTURED_STATE_RESTORED",
    "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED",
})
_CLEANUP_TIMEOUT = 100.0
_DELETED = "DELETED_EXACT_OWNED_ROW"


class TimedProviderMux:
    """Dispatch only by the actual owned socket peer, never HTTP headers."""

    def __init__(self, providers: Mapping[str, TimedPilotProvider]) -> None:
        if not providers or any(peer != provider.target.radio_ip for peer, provider in providers.items()):
            raise ValueError("AIRPLAY_TIMED_PROVIDER_DISPATCH_SCOPE")
        self._providers = dict(providers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        peer = canonical_peer(str((scope.get("client") or ("", 0))[0]))
        provider = self._providers.get(peer)
        if provider is None:
            await reject(send, "AIRPLAY_PROVIDER_SCOPE_DENIED", 403)
            return
        await provider(scope, receive, send)


@dataclass
class _Slot:
    device_id: str
    station_id: int
    station_key: str
    station_snapshot: tuple[object, ...]
    guard: Callable[[], None] | None = None
    source: TimedPilotSource | None = None
    error: str | None = None
    error_code: str | None = None
    trial_stage: str | None = None
    terminal_cause: str | None = None
    producer_seen: bool = False
    startup_status_timeouts: int = 0
    producer_wait_ms: int | None = None
    since_producer_ms: dict[str, int] = field(default_factory=dict)
    radio_readback: bool = False
    audio_released: bool = False
    startup_pcm_band: str | None = None
    startup_pcm_frames: int = 0
    first_pcm_sent_ms: int | None = None
    first_signal_sent_ms: int | None = None
    display_end_race: bool = False
    display_projected: bool = False
    display_degraded: bool = False
    volume: TimedLevelControl | None = field(default=None, repr=False)
    cleanup: str = "RETAINED"
    active: tuple[TimedLabOwner, TimedDisplay] | None = field(default=None, repr=False)
    xml_latency: XmlLatency = field(default_factory=XmlLatency, repr=False)
    orion: OrionDiagnostics = field(default_factory=OrionDiagnostics, repr=False)
    display_issues: dict[str, int] = field(default_factory=dict, init=False, repr=False)

    def progress(self) -> dict[str, object]:
        if self.active is None:
            if self.trial_stage or self.error:
                return {**self._captured_milestones(), "trial_stage": "ENDED"}
            return {"trial_stage": "WAITING_FOR_PRODUCER"}
        owner, display = self.active
        return {
            "trial_stage": owner.progress_stage,
            "producer_seen": owner.producer_seen,
            "producer_wait_ms": owner.producer_wait_ms,
            "since_producer_ms": dict(owner.since_producer_ms),
            "radio_readback_verified": owner.readback_verified,
            "timed_output_released": owner.audio_released,
            "startup_pcm_band": owner.startup_pcm_band,
            "startup_pcm_frames": owner.startup_pcm_frames,
            "first_pcm_sent_ms": owner.first_pcm_sent_ms,
            "first_signal_sent_ms": owner.first_signal_sent_ms,
            "display_projected": display.projected,
            "display_degraded": display.degraded,
            **self._level_summary(),
        }

    def _level_summary(self) -> dict[str, object]:
        return {"volume_control": self.volume.summary()} if self.volume is not None else {}

    @property
    def restore(self) -> str:
        if self.source is None:
            return "NO_RADIO_WRITE_ATTEMPTED"
        result = self.source.restore_result
        if result == "NOT_STARTED":
            return "MANUAL_REQUIRED" if self.source.attempted else "NO_RADIO_WRITE_ATTEMPTED"
        return result

    def _captured_milestones(self) -> dict[str, object]:
        return {
            "terminal_cause": self.terminal_cause,
            "producer_seen": self.producer_seen,
            "producer_wait_ms": self.producer_wait_ms,
            "since_producer_ms": dict(self.since_producer_ms),
            "radio_readback_verified": self.radio_readback,
            "timed_output_released": self.audio_released,
            "startup_pcm_band": self.startup_pcm_band,
            "startup_pcm_frames": self.startup_pcm_frames,
            "first_pcm_sent_ms": self.first_pcm_sent_ms,
            "first_signal_sent_ms": self.first_signal_sent_ms,
            "display_projected": self.display_projected,
            "display_degraded": self.display_degraded,
            **self._level_summary(),
        }

    def receipt(self) -> dict[str, object]:
        preparation = self.source.preparation_ms if self.source is not None else {}
        return {
            **self._captured_milestones(),
            # Keep partial timings on failure, but never treat them as a grant.
            **({"preparation_ms": preparation} if preparation else {}),
            **({"startup_status_timeouts": self.startup_status_timeouts} if self.startup_status_timeouts else {}),
            # Private final receipt only: no progress schema or audio change.
            **({"display_issues": dict(self.display_issues)} if self.display_issues else {}),
            **({"display_end_race": True} if self.display_end_race else {}),
            "device_id": self.device_id,
            "restore": self.restore,
            "station_cleanup": self.cleanup,
            "backup_id": self.source.backup_id if self.source is not None else None,
            "error_type": self.error,
            "error_code": self.error_code,
            "source_failure": self.source.primary_failure if self.source is not None else None,
            "trial_stage": self.trial_stage,
            "physical_display_verified": False,
            "audible_audio_verified": False,
        }


class TimedLabApp(PilotRunner):
    """Reuse the guarded radio transport/pool, not the legacy group controller."""

    # One verified standalone target per owner, two concurrent reads at most.
    _snapshot_width = 2

    def __init__(
        self, config: PilotConfig, factory: Callable[[], Session], *, plan: TimedProviderPilotPlan,
        owner_digest: str, exchange: Exchange, preserve_volumes: Mapping[str, int] | None = None,
        preserve_current_levels: bool = False,
        trial_nonrealtime: bool = False,
        trial_pair_buffer: bool = False,
        trial_pair_realtime: bool = False,
        trial_radio_volume: bool = False,
        trial_held_station: bool = False,
        trial_joint_start: bool = False,
        ports: ZonePorts | None = None, manage_signals: bool = True,
    ) -> None:
        config.validate()
        plan.validate()
        bmx_host = str(validate_numeric_ipv4(config.listen_host))
        origin = urlsplit(config.base_url)
        preserved = dict(preserve_volumes or {})
        wanted = {item.device_id: item.fingerprint for item in config.devices}
        if (
            configuration_digest(config) != plan.pilot_configuration_digest
            or wanted != {item.device_id: item.fingerprint for item in plan.targets}
            or config.base_url != f"http://{bmx_host}:{config.listen_port}"
            or (origin.hostname, origin.port) != (bmx_host, config.listen_port)
            or config.radio_volume_forwarding
            or config.test_volume != 1
            or re.fullmatch(r"[a-f0-9]{64}", owner_digest) is None
            or type(preserve_current_levels) is not bool
            or type(trial_nonrealtime) is not bool
            or type(trial_pair_buffer) is not bool
            or type(trial_pair_realtime) is not bool
            or (trial_pair_realtime and (not trial_joint_start or trial_pair_buffer or trial_nonrealtime))
            or (trial_pair_buffer and (len(plan.targets) != 2 or not preserve_current_levels or trial_nonrealtime))
            or type(trial_radio_volume) is not bool
            or type(trial_held_station) is not bool
            or type(trial_joint_start) is not bool
            or (trial_joint_start and (not trial_held_station or trial_nonrealtime))
            # The pair profile is explicit. Never expand a single-room handoff
            # when a second target appears in a replacement configuration.
            or (trial_held_station and (
                not trial_radio_volume or not preserve_current_levels
                or len(plan.targets) != (2 if trial_pair_buffer or trial_joint_start else 1)
            ))
            or trial_radio_volume != (plan.artifact.backend_patch_sha256 == RADIO_VOLUME_PATCH_SHA256)
            or (trial_radio_volume and not preserve_current_levels)
            or (trial_nonrealtime and len(plan.targets) != 1)
            or (preserve_current_levels and preserved)
            or any(key not in wanted or type(value) is not int or not 0 <= value <= 100
                   for key, value in preserved.items())
        ):
            raise ValueError("AIRPLAY_TIMED_APP_PLAN_SCOPE_CHANGED")
        super().__init__(config, factory, ports=ports, manage_signals=manage_signals)
        # Always require the full callback on the built-in radio transport.
        self._require_station_request = ports is None
        self.plan, self.owner_digest, self.exchange = plan, owner_digest, exchange
        self.preserved = preserved
        self.preserve_current_levels = preserve_current_levels
        # A pair is two standalone providers, not a zone. Both must request
        # the same profile or the radios can buffer different durations.
        self.trial_nonrealtime = trial_nonrealtime or trial_pair_buffer
        self.trial_radio_volume = trial_radio_volume
        self.trial_held_station = trial_held_station
        # A late join is normal in ordinary AirPlay. Only the dedicated
        # simultaneous-start experiment is allowed to wait for its partner.
        self._pair_start = TimedPairRendezvous() if trial_joint_start else None
        if trial_held_station:
            self.receipt["held_station_trial"] = True
        if trial_radio_volume:
            self.receipt["radio_volume_policy"] = "RADIO_FIRST_THEN_PICKUP"
        if self.trial_nonrealtime or trial_joint_start:
            self.receipt["requested_is_realtime"] = not self.trial_nonrealtime
        self._used = False
        self._deadline = 0.0
        self._producer_window_seconds = min(config.wait_seconds, config.lifetime_seconds, 90)
        self.slots: dict[str, _Slot] = {}
        self.receipt.update(mode="TIMED_LAB", hardware_validation="MANUAL_REQUIRED",
                            deployment_digest=self.plan.deployment_digest,
                            producer_window_seconds=self._producer_window_seconds,
                            lifetime_seconds=config.lifetime_seconds)

    def request_stop(self) -> None:
        self.stop.set()

    def _stopping(self) -> bool:
        return (
            self.stop.is_set() or time.monotonic() >= self._deadline
            or self.config.stop_path.exists() or self.config.stop_path.is_symlink()
        )

    def _live(self) -> None:
        if self._stopping() or self.server is None or not self.server.live:
            raise RuntimeError("AIRPLAY_TIMED_APP_OWNER_UNAVAILABLE")

    def _check_startup(self) -> None:
        if self._stopping():
            raise RuntimeError("AIRPLAY_TIMED_APP_STOP_REQUESTED")

    async def _exchange(self, request: Mapping[str, object]) -> dict[str, object]:
        # Stop gates first hold/release. Let an in-flight owner reach its
        # close normally; rejecting renew while stop is unwinding could
        # spuriously cancel the radio's restore scope.
        if request.get("operation") in {"hold", "release", "volume", "volume_resume", "volume_feedback"}:
            self._live()
        return await self.exchange(request)

    def _provider_guard(self, slot: _Slot) -> None:
        self._live()
        if slot.guard is None:
            raise RuntimeError("AIRPLAY_TIMED_APP_TARGET_UNOWNED")
        slot.guard()

    def _prepare_providers(self) -> tuple[dict[str, TimedPilotProvider], dict[str, TimedPilotProvider]]:
        by_identity: dict[str, TimedPilotProvider] = {}
        by_peer: dict[str, TimedPilotProvider] = {}
        with self.factory() as db:
            preflight(db, self.config)
            stations: dict[str, Station] = {}
            for target in self.plan.targets:
                self._check_startup()
                stations[target.device_id] = new_timed_lab_station(
                    target, base_url=self.config.base_url, run_nonce=self.config.controller_nonce,
                )
            # Capture SQLite's canonical defaults and exact cleanup identities
            # before committing any room. A failed readback rolls back the pair.
            db.add_all(stations.values())
            db.flush()
            staged: dict[str, _Slot] = {}
            for identity, station in stations.items():
                db.refresh(station)
                staged[identity] = _Slot(identity, station.id, station.provider_station_id, _station_snapshot(station))
            self._check_startup()
            db.commit()
            self.slots.update(staged)

            for target in self.plan.targets:
                slot = self.slots[target.device_id]

                def guard(owned: _Slot = slot) -> None:
                    self._provider_guard(owned)

                provider = TimedPilotProvider(
                    self.factory, station=stations[slot.device_id], target=target, base_url=self.config.base_url,
                    guard=guard, safe_volume=staged_timed_volume(self.preserved.get(slot.device_id)),
                    orion=slot.orion, trial_nonrealtime=self.trial_nonrealtime,
                    require_station_request=self._require_station_request,
                )
                by_identity[slot.device_id] = by_peer[target.radio_ip] = provider
        return by_identity, by_peer

    async def _target(self, slot: _Slot, provider: TimedPilotProvider) -> None:
        display = TimedDisplay(
            self.factory, self._exchange, lambda: self._provider_guard(slot), self.owner_digest,
            self.plan.deployment_digest, provider,
        )

        @asynccontextmanager
        async def radio_scope(
            audio_guard: Callable[[], None], close_audio: Callable[[], Awaitable[None]],
        ) -> AsyncIterator[TimedPilotSource]:
            def guard() -> None:
                self._live()
                audio_guard()

            def capture(source: TimedPilotSource) -> None:
                slot.source = source

            def measured_client(target: Device) -> MeasuredXmlClient:
                # Construct only on the existing, locked client path. Do not
                # move either the client or policy checks into diagnostics.
                return MeasuredXmlClient(self.ports.client(target), lambda: owner.progress_stage, slot.xml_latency)

            slot.guard = guard
            try:
                with self.factory() as db:
                    device = db.query(Device).filter_by(device_id=slot.device_id).one()
                    station = db.get(Station, slot.station_id)
                    if station is None:
                        raise ValueError("AIRPLAY_TIMED_APP_STATION_MISSING")
                    if self.preserve_current_levels:
                        policy = TimedRadioVolumePolicy.PRESERVE_CURRENT
                    elif slot.device_id in self.preserved:
                        policy = TimedRadioVolumePolicy.PRESERVE
                    else:
                        policy = TimedRadioVolumePolicy.LIMIT_ONE
                    async with timed_pilot_source_scope(
                        db, device, station=station, provider=provider, guard_audio=guard,
                        ports=ZonePorts(client=measured_client, guard=self.ports.guard),
                        close_audio=close_audio, volume_policy=policy, owner_created=capture,
                        closed_output_verified=lambda: owner.released_output_closed,
                        listening_volume=self.preserved.get(slot.device_id),
                    ) as source:
                        try:
                            yield source
                        finally:
                            display.close()
            finally:
                slot.guard = None

        async def poll_volume(generation: TimedOutputGeneration) -> None:
            def slider_guard() -> None:
                # Clean END or a requested stop may race a read-only poll.
                # Transport and radio readback failures must still propagate.
                if self.stop.is_set() or owner.producer_ended:
                    raise TimedLabControlError("slider session stopped")
                self._provider_guard(slot)

            if slot.volume is None:
                if slot.source is None:
                    raise RuntimeError("AIRPLAY_TIMED_APP_TARGET_UNOWNED")
                slot.volume = TimedLevelControl(
                    instance=provider.target.instance_id, owner_digest=self.owner_digest,
                    deployment_digest=self.plan.deployment_digest, source=slot.source, generation=generation,
                    exchange=self._exchange, guard=slider_guard, align_to_radio=self.trial_radio_volume,
                )
            await slot.volume.poll()

        async def observe_volume(actual: tuple[int, bool]) -> None:
            if slot.volume is not None:
                await slot.volume.observe_periodic(actual)

        owner = TimedLabOwner(owner_digest=self.owner_digest, instance=provider.target.instance_id,
                              exchange=self._exchange, radio_scope=radio_scope,
                              pair_start=self._pair_start,
                              poll_volume=poll_volume if self.trial_radio_volume else None,
                              observe_volume=observe_volume if self.trial_radio_volume else None,
                              project_display=display.after_readback)
        display.confirm_end = owner.confirm_display_end
        slot.active = (owner, display)
        try:
            if self.trial_held_station:
                provider.bind_silent_owner(owner.verify_silent_descriptor)
            await owner.run(self.stop, wait_seconds=self._producer_window_seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Keep other receivers independently stoppable and never put
            # vendor XML, address-bearing messages or capabilities in receipts.
            slot.error = type(exc).__name__
            code = safe_error(exc).get("error_code")
            slot.error_code = code if isinstance(code, str) else None
        finally:
            if slot.volume is not None:
                slot.volume.close()
            slot.active = None
            slot.trial_stage = owner.trial_stage
            slot.terminal_cause = owner.terminal_cause
            slot.producer_seen = owner.producer_seen
            slot.startup_status_timeouts = owner.startup_status_timeouts
            slot.producer_wait_ms = owner.producer_wait_ms
            slot.since_producer_ms = dict(owner.since_producer_ms)
            slot.radio_readback = owner.readback_verified
            slot.audio_released = owner.audio_released
            slot.startup_pcm_frames = owner.startup_pcm_frames
            slot.startup_pcm_band = owner.startup_pcm_band
            slot.first_pcm_sent_ms = owner.first_pcm_sent_ms
            slot.first_signal_sent_ms = owner.first_signal_sent_ms
            slot.display_projected = display.projected
            slot.display_degraded = display.degraded
            slot.display_end_race = display.end_race
            slot.display_issues = display.issue_counts()

    def _remove_slot(self, slot: _Slot) -> None:
        if slot.restore not in _CLEAN:
            return
        try:
            with self.factory() as db:
                db.execute(text("BEGIN IMMEDIATE"))
                station = db.get(Station, slot.station_id)
                if (
                    station is not None
                    and station.provider_station_id == slot.station_key
                    and _station_snapshot(station) == slot.station_snapshot
                    and db.query(Preset).filter_by(station_id=slot.station_id).first() is None
                ):
                    db.delete(station)
                    db.commit()
                    # Check in a new transaction, bypassing the identity map.
                    # A blocked delete or reused PK is never a reason to retry.
                    if db.get(Station, slot.station_id, populate_existing=True) is None:
                        slot.cleanup = _DELETED
        except Exception:
            slot.cleanup = "RETAINED_CHECK_FAILED"

    async def _settle_targets(self, tasks: dict[asyncio.Task[None], _Slot]) -> None:
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=_CLEANUP_TIMEOUT)
        if pending:
            self.receipt["cleanup_timeout"] = True
            for task in pending:
                task.cancel()
        # A worker can fail before its owner exists, or be cancelled before
        # entering _target at all. Never infer completion from an empty error.
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        for (task, slot), outcome in zip(tasks.items(), outcomes, strict=True):
            if task in pending:
                slot.error = slot.error or "TimeoutError"
                slot.error_code = slot.error_code or "AIRPLAY_TIMED_TARGET_CLEANUP_TIMEOUT"
            elif isinstance(outcome, BaseException) or task.cancelling():
                slot.error = slot.error or (type(outcome).__name__ if isinstance(outcome, BaseException)
                                            else "CancelledError")
                slot.error_code = slot.error_code or "AIRPLAY_TIMED_TARGET_INTERRUPTED"
            elif slot.trial_stage is None and not slot.error:
                slot.error = "RuntimeError"
                slot.error_code = "AIRPLAY_TIMED_TARGET_UNOBSERVED"

    def _final_status(self) -> str:
        slots = self.slots.values()
        restores = {slot.restore for slot in slots}
        cleanups = {slot.cleanup for slot in slots}
        self.receipt["targets"] = [slot.receipt() for slot in slots]
        if self._pair_start is not None:
            self.receipt["pair_release_ack_delta_ms"] = self._pair_start.release_ack_delta_ms
        # Host trials are bounded to one or two rooms. Never grow the live
        # progress feed per request or expand the larger simulator receipts.
        if 1 <= len(slots) <= 2:
            self.receipt["xml_latency_ms"] = [slot.xml_latency.snapshot_ms() for slot in slots]
            self.receipt["orion"] = [slot.orion.snapshot() for slot in slots]
        self.receipt["restore"] = (next(iter(restores), "NO_RADIO_WRITE_ATTEMPTED")
                                   if len(restores) <= 1 else "PER_TARGET")
        self.receipt["station_cleanup"] = (next(iter(cleanups), "NOT_CREATED")
                                           if len(cleanups) <= 1 else "PER_TARGET")
        # Preserve evidence of a verified radio restore even when an edited
        # or referenced station needs separate, manual catalog review.
        if not restores <= _CLEAN:
            return "MANUAL_REQUIRED"
        if ("error_type" in self.receipt or self.receipt.get("cleanup_timeout")
                or not slots or any(slot.error or slot.cleanup != _DELETED for slot in slots)):
            return "FAILED"
        return "FINISHED"

    async def _run(self) -> dict[str, object]:
        if self._used:
            raise RuntimeError("AIRPLAY_TIMED_APP_ONE_USE")
        self._used = True
        config = self.config
        for path in (config.status_path, config.receipt_path, config.stop_path):
            if path.exists() or path.is_symlink():
                raise ValueError("AIRPLAY_FRESH_RUN_PATHS_REQUIRED")
        self._deadline = time.monotonic() + config.lifetime_seconds
        _state_file(config.status_path, self.receipt, exclusive=True)
        loop = asyncio.get_running_loop()
        if self.manage_signals:
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, self.request_stop)
        tasks: dict[asyncio.Task[None], _Slot] = {}
        try:
            by_identity, by_peer = self._prepare_providers()
            if self.slots.keys() != by_identity.keys() or self.slots.keys() != {t.device_id for t in self.plan.targets}:
                raise RuntimeError("AIRPLAY_TIMED_APP_MISSING_TARGET")
            self._check_startup()
            self.server = ProviderServer(TimedProviderMux(by_peer), config)
            await self.server.start()
            self.receipt["waiting_since_monotonic_ns"] = int(time.monotonic() * 1_000_000_000)
            self.status("WAITING_FOR_APPLE")
            for key, provider in by_identity.items():
                slot = self.slots[key]
                tasks[asyncio.create_task(self._target(slot, provider))] = slot
            previous: dict[str, dict[str, object]] = {}
            while not all(task.done() for task in tasks):
                if self._stopping():
                    self.receipt["stop_reason"] = (
                        "LIFETIME_EXPIRED" if time.monotonic() >= self._deadline else "STOP_REQUESTED"
                    )
                    break
                if not self.server.live:
                    raise RuntimeError("AIRPLAY_TIMED_PROVIDER_LISTENER_EXITED")
                await asyncio.sleep(.075)
                # Private /run status only. Keep the final receipt independent
                # and never call a radio to populate a progress snapshot.
                current = {key: slot.progress() for key, slot in self.slots.items()}
                if current != previous and not self._stopping():
                    _state_file(config.status_path, {**self.receipt, "progress": current})
                    previous = current
        except asyncio.CancelledError:
            self.receipt.update(error_type="CancelledError", stop_reason="TASK_CANCELLED")
            raise
        except Exception as exc:
            self.receipt["error_type"] = type(exc).__name__
        finally:
            self.stop.set()
            try:
                await self._settle_targets(tasks)
                if self.server is not None:
                    await self.server.close()
                for slot in self.slots.values():
                    self._remove_slot(slot)
                self.status(self._final_status())
                _state_file(config.receipt_path, self.receipt, exclusive=True)
            finally:
                if self.manage_signals:
                    for sig in (signal.SIGINT, signal.SIGTERM):
                        loop.remove_signal_handler(sig)
        return self.receipt
