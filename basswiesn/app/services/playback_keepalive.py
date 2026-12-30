"""Per-device poll ownership, backoff and strictly bounded, read-only recovery."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import ReadTiming, SoundTouchClient
from basswiesn.app.config import get_settings
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.db.repositories import DeviceRepository, EndpointRevision
from basswiesn.app.models import Device, Station, TelemetryEvent, utc_now
from basswiesn.app.services.dlna_metadata import managed_dlna_track
from basswiesn.app.services.device_state import (
    endpoint_revision,
    invalidate_live_identity,
    load_runtime_state,
    merge_provider_maps,
    needs_fresh_identity,
    parse_service_availability_xml,
    parse_sources_xml,
    save_runtime_state,
    service_observation,
)
from basswiesn.app.services.device_policy import (
    DeviceInteractionPolicy,
    device_lock,
    policy_for_device,
    recommended_backoff_seconds,
    should_poll,
)
from basswiesn.app.services.heartbeat_history import save_heartbeat_timings
from basswiesn.app.services.metadata_engine import MetadataProvenance
from basswiesn.app.services.playback_heartbeat import (
    Heartbeat, HeartbeatIdentityMismatch, HeartbeatReader, confirms_recovery, read_heartbeat, recovery_sample,
)
from basswiesn.app.services.airplay_projection import project_airplay_readiness_from_persisted
from basswiesn.app.services.playback_incidents import PlaybackIncident, collect_incident, record_incident
from basswiesn.app.services.playback_observations import (
    parse_iso as _parse_iso,
    source as _source,
    playback_state as _playback_state,
    explicit_position as _explicit_position,  # noqa: F401 - compatibility with observation readers
    progress_evidence as _progress_evidence,  # noqa: F401 - compatibility with observation readers
    first_text as _first_text,  # noqa: F401
    radio_metadata_observation as _radio_metadata_observation,
)
from basswiesn.app.services.playback_projection import PlaybackProjection, project_failed_readback, project_heartbeat
from basswiesn.app.services.playback_recovery_store import RecoveryStore, RecoverySuperseded
from basswiesn.app.services.playback_restrictions import (
    restriction_observation as _restriction_observation,  # noqa: F401 - compatibility with observation readers
    restriction_selection_identities as _restriction_selection_identities,  # noqa: F401
)
from basswiesn.app.services.playback_session import (
    PlaybackSession as PlaybackSession,
    radio_metadata_selection as _radio_metadata_selection,
)
from basswiesn.app.services.playback_state import close_open_sessions
from basswiesn.app.services.protected_devices import is_protected_device
from basswiesn.app.services.provider_health_observation import _as_utc
from basswiesn.app.services.radio_client_factory import radio_client_for
from basswiesn.app.services.radio_signals import blocks_automatic_restart
from basswiesn.app.services.recovery import RecoveryReason, RecoveryStage, plan_recovery
from basswiesn.app.services.research_runtime import ResearchRuntime
from basswiesn.app.services.ssdp_discovery import rediscover_device_by_id
from basswiesn.app.services.stream_compat import resolve_stream_url

ClientFactory = Callable[..., SoundTouchClient]
Rediscovery = Callable[[Session, str], Awaitable[dict[str, Any]]]

OFFLINE_FAILURE_THRESHOLD = 3
KEEPALIVE_PAUSE_FAILURE_THRESHOLD = 5
REDISCOVERY_INTERVAL_SECONDS = 5 * 60
# A missing radio used to trigger one multicast SSDP search every five minutes
# for the entire outage.  Retained two-week evidence contains hundreds of
# consecutive misses during deliberate multi-hour/day absences.  Keep the
# first probes prompt, then bound background discovery traffic at 30 minutes.
REDISCOVERY_INTERVALS_SECONDS = (
    5 * 60,
    5 * 60,
    5 * 60,
    15 * 60,
    15 * 60,
    15 * 60,
    30 * 60,
)
_last_ok_log: dict[str, datetime] = {}


def _error_text(exc: BaseException) -> str:
    return str(exc).strip() or exc.__class__.__name__


def _service_availability(
    xml: str, source: str, *, expected_device_id: str = ""
) -> bool | None:
    return service_observation(xml, source, expected_device_id=expected_device_id)


def _recovery_station(
    db: Session, stored: dict[str, Any], runtime: dict[str, Any]
) -> Station | None:
    pending = stored.get("playback_pending")
    if isinstance(pending, dict):
        try:
            station_id = int(pending.get("station_id") or 0)
        except (TypeError, ValueError):
            station_id = 0
        if station_id:
            row = db.query(Station).filter(Station.id == station_id).one_or_none()
            if row is not None:
                return row
    metadata = stored.get("current_station_id")
    try:
        station_id = int(metadata or 0)
    except (TypeError, ValueError):
        station_id = 0
    if station_id:
        return db.query(Station).filter(Station.id == station_id).one_or_none()
    selected = runtime.get("selected_content_item")
    location = str(selected.get("location") or "") if isinstance(selected, dict) else ""
    if location:
        return (
            db.query(Station)
            .filter(
                (Station.stream_url == location)
                | (Station.stream_url_original == location)
                | (Station.stream_url_resolved == location)
            )
            .first()
        )
    return None


async def _refresh_stream_analysis(
    store: RecoveryStore, db: Session, stored: dict[str, Any], runtime: dict[str, Any],
) -> dict[str, Any]:
    store.check()
    station = _recovery_station(db, stored, runtime)
    if station is None or not str(station.stream_url or "").strip():
        return {"station_identified": False, "playback_action": "NONE"}
    if managed_dlna_track(db, station):
        # A relay ticket has no file extension. Reclassifying one when the
        # NAS is offline would erase its verified format and block reimport.
        return {"station_identified": True, "skipped": "DLNA_FILE", "changed": False, "playback_action": "NONE"}
    before = str(station.stream_url_resolved or "")
    analysis = await resolve_stream_url(str(station.stream_url))
    store.check()
    resolved = str(analysis.stream_url_resolved or "")
    store.save_analysis(station, analysis)
    return {
        "station_identified": True,
        "resolved": bool(resolved),
        "changed": before != resolved,
        "compatibility_score": analysis.compatibility_score,
        "unsupported": bool(analysis.is_hls or analysis.compatibility_score < 30),
        "playback_action": "NONE",
    }

async def _run_safe_automatic_recovery(
    *,
    store: RecoveryStore,
    device: Device,
    db: Session,
    client: HeartbeatReader,
    runtime: dict[str, Any],
    stored: dict[str, Any],
    research_runtime: ResearchRuntime,
    reason: RecoveryReason,
    source: str,
) -> dict[str, Any]:
    plan = plan_recovery(
        reason=reason,
        requested_max_stage=RecoveryStage.STREAM_RERESOLVE,
        automatic=True,
        protected_device=is_protected_device(device),
    )

    async def player_readback() -> dict[str, Any]:
        # A fresh reply after a DHCP change must meet the same identity and
        # envelope contract as the poll that triggered this recovery.
        store.check()
        xml = await client.get_xml("/now_playing")
        try:
            sample = recovery_sample(xml, store.revision.identity, source, initial=runtime)
        except HeartbeatIdentityMismatch:
            store.conflict()
            raise
        store.check()
        return sample

    async def readback() -> dict[str, Any]:
        observed = await player_readback()
        return {
            "source": _source(observed),
            "radio_status": _playback_state(observed),
            "authoritative": True,
        }

    async def metadata_refresh() -> dict[str, Any]:
        observed = await player_readback()
        payload = _radio_metadata_observation(observed)
        if payload:
            selection_id, station_name = _radio_metadata_selection(observed)
            await research_runtime.ingest_metadata(
                device.device_id,
                payload,
                provenance=MetadataProvenance.RADIO,
                confidence=100,
                observed_at=datetime.now(UTC),
                station_name=station_name,
                station_id=selection_id,
                provider=source or None,
                source=source or None,
            )
        return {"metadata_observed": bool(payload), "playback_action": "NONE"}

    async def provider_refresh() -> dict[str, Any]:
        observed_at = datetime.now(UTC).isoformat()
        store.check()
        sources_xml = await client.get_xml("/sources")
        store.check()
        source_state, source_providers = parse_sources_xml(
            sources_xml, observed_at, expected_device_id=device.device_id, require_valid=True,
        )
        service_xml = await client.get_xml("/serviceAvailability")
        store.check()
        service_state, service_providers = parse_service_availability_xml(
            service_xml, observed_at, expected_device_id=device.device_id, require_valid=True,
        )
        providers = merge_provider_maps(source_providers, service_providers)
        store.save_snapshot(stored | {
            "provider_state": source_state, "service_availability": service_state, "providers": providers,
        })
        return {
            "provider": source or None,
            "provider_observed": source.upper()
            in {str(key).upper() for key in providers},
            "playback_action": "NONE",
        }

    async def stream_reresolve() -> dict[str, Any]:
        return await _refresh_stream_analysis(store, db, stored, runtime)

    async def recovered(_stage: RecoveryStage, result: dict[str, Any] | None) -> bool:
        del result
        observed = await player_readback()
        return confirms_recovery(runtime, observed, require_progress=reason == RecoveryReason.STREAM_FAILURE)

    run = await research_runtime.execute_recovery(
        device.device_id,
        plan,
        actions={
            RecoveryStage.READBACK: readback,
            RecoveryStage.METADATA_REFRESH: metadata_refresh,
            RecoveryStage.PROVIDER_REFRESH: provider_refresh,
            RecoveryStage.STREAM_RERESOLVE: stream_reresolve,
        },
        recovered=recovered,
        provider_id=source or None,
        source=source or None,
        correlation_id=f"keepalive:{device.device_id}:{int(datetime.now(UTC).timestamp())}",
    )
    return {
        "operation_id": run.operation_id,
        "status": run.status.value,
        "stage": int(run.current_stage),
        "automatic": True,
        "radio_write": False,
    }


def _production_rediscovery_handler(
    client_factory: ClientFactory, rediscovery_handler: Rediscovery | None,
) -> Rediscovery | None:
    """Keep injected test clients offline unless a test opts in explicitly."""

    if rediscovery_handler is not None:
        return rediscovery_handler
    if client_factory is SoundTouchClient:
        return rediscover_device_by_id
    return None


def _rediscovery_failures(keepalive: dict[str, Any]) -> int:
    raw = keepalive.get("rediscovery_failure_count", 0)
    try:
        failures = int(raw)
    except (TypeError, ValueError, OverflowError):
        return 0
    return 0 if isinstance(raw, bool) or failures < 0 else failures


def _rediscovery_interval_seconds(keepalive: dict[str, Any]) -> int:
    failures = _rediscovery_failures(keepalive)
    return REDISCOVERY_INTERVALS_SECONDS[
        min(failures, len(REDISCOVERY_INTERVALS_SECONDS) - 1)
    ]


def _rediscovery_due(keepalive: dict[str, Any], now: datetime) -> bool:
    last_attempt = _parse_iso(keepalive.get("last_rediscovery_attempt_at"))
    if last_attempt is None:
        return True
    elapsed = (now - last_attempt).total_seconds()
    # Wall-clock correction must not suppress rediscovery until a stale future
    # timestamp is reached.  One immediate read-only attempt replaces it with
    # the current timestamp and resumes the bounded cadence.
    return elapsed < 0 or elapsed >= _rediscovery_interval_seconds(keepalive)


@dataclass
class _FailedRead:
    revision: EndpointRevision
    snapshot: dict[str, Any]
    failed_at: datetime
    last_seen: datetime | None
    was_failing: bool

    def superseded(self, device: Device, current: EndpointRevision, stored: dict[str, Any], verified: bool) -> bool:
        # Discovery can legitimately reset transport counters, not a station,
        # pending command, or listening session. This comparison also covers
        # a verified move between addresses of the same radio.
        if _playback_snapshot(self.snapshot) != _playback_snapshot(stored):
            return True
        if verified:
            return False
        if self.revision.address != device.ip_address or self.revision.discovery_method != current.discovery_method:
            return True
        # A new play of the same preset can have byte-identical values.
        # Only a plain backoff reset, without a newer sighting, is not
        # sufficient reason to discard the actual transport failure.
        cleared = (self.was_failing and device.reachable and device.last_failed_at is None
                   and not needs_fresh_identity(device)
                   and policy_for_device(device, runtime_state=stored).failure_count == 0)
        if current != self.revision and (not cleared or stored == self.snapshot):
            return True
        # A newer sighting alone (e.g. diagnostic logs) is not recovery.
        # Require the old outage to have cleared after this actual read failed.
        seen = _as_utc(device.last_seen)
        return (
            cleared and seen is not None and seen > self.failed_at
            and (self.last_seen is None or seen > self.last_seen)
        )


def _playback_snapshot(stored: dict[str, Any]) -> dict[str, Any]:
    snapshot = {key: stored.get(key) for key in (
        "current_preset", "current_station_id", "current_source", "playback_pending",
        "selected_content_item", "playback_state", "now_playing", "play_status",
    )}
    heartbeat = stored.get("playback_keepalive") or {}
    snapshot.update({key: heartbeat.get(key) for key in (
        "last_heartbeat_at", "playback_started_at", "playing", "station_id",
    )})
    return snapshot


def _discovery_still_bound(
    db: Session, row_id: int, identity: str, address: str, result: dict[str, Any],
) -> bool:
    # Older handlers attest to the unchanged address without echoing it.
    # A move, however, always requires both a verified address and identity.
    verified = result.get("verified")
    if not isinstance(verified, bool) or result.get("device_id", identity) != identity:
        return False
    expected = result.get("new_ip", address) if verified else address
    if not isinstance(expected, str) or not expected or result.get("old_ip", address) != address:
        return False
    if expected != address and result.get("device_id") != identity:
        return False
    current = DeviceRepository(db).current_polling_target(row_id, identity, expected)
    return current is not None and not is_protected_device(current)


async def _attempt_rediscovery(
    db: Session,
    device: Device,
    *,
    now: datetime,
    handler: Rediscovery | None,
    during_backoff: bool = False,
    failed_read: _FailedRead | None = None,
) -> dict[str, Any]:
    if handler is None:
        return {"status": "not_configured", "verified": False}
    row_id, identity, address = device.id, device.device_id, device.ip_address
    try:
        result = await handler(db, identity)
    except Exception as exc:
        db.rollback()
        result = {
            "status": "error",
            "verified": False,
            "error_type": type(exc).__name__,
        }
    if not _discovery_still_bound(db, row_id, identity, address, result):
        return {"status": "inventory_changed", "verified": False, "superseded": True}
    # Persist attempts for the same outage, including a verified one. Otherwise a verified
    # discovery followed by a failed read can launch a second multicast search
    # in the same keepalive cycle.  The handler may have updated the endpoint,
    # so reload its committed runtime state before adding the cadence fields.
    row, stored = load_runtime_state(db, identity)
    before = endpoint_revision(device, row)
    if failed_read is not None:
        db.refresh(device)
        if failed_read.superseded(device, before, stored, bool(result.get("verified"))):
            return {**result, "verified": False, "superseded": True}
    keepalive = stored.get("playback_keepalive") or {}
    recovered = bool(result.get("verified"))
    if during_backoff and not recovered:
        # A foreground read can clear the outage while multicast is pending.
        # Keep the attempt receipt without reopening its failure counter.
        db.refresh(device)
        recovered = policy_for_device(device, db, runtime_state=stored, now=now).failure_count == 0
    rediscovery_failures = 0 if recovered else _rediscovery_failures(keepalive) + 1
    keepalive.update(
        {
            "last_rediscovery_attempt_at": now.isoformat(),
            "rediscovery_status": str(result.get("status") or "unknown"),
            "rediscovery_failure_count": rediscovery_failures,
        }
    )
    keepalive["next_rediscovery_interval_seconds"] = _rediscovery_interval_seconds(
        keepalive
    )
    stored["playback_keepalive"] = keepalive
    receipt = _commit_discovery_receipt(db, device, before, stored)
    if receipt is None:
        return {"status": "superseded", "verified": False, "superseded": True}
    if not _discovery_still_bound(db, row_id, identity, address, result):
        return {"status": "inventory_changed", "verified": False, "superseded": True}
    write_masterlog(
        "device_rediscovery_attempt",
        device_id=device.device_id,
        radio_ip=device.ip_address,
        status=result.get("status", "unknown"),
        verified=bool(result.get("verified")),
        unicast_attempted=bool(result.get("unicast_attempted")),
        rediscovery_failure_count=rediscovery_failures,
        next_interval_seconds=keepalive["next_rediscovery_interval_seconds"],
    )
    if failed_read is not None:
        failed_read.revision, failed_read.snapshot = receipt, stored
    return result


def _commit_discovery_receipt(
    db: Session, device: Device, before: EndpointRevision, stored: dict[str, Any],
) -> EndpointRevision | None:
    # A user can select a new source without changing the address. Reserve
    # the observed revision only after discovery, and never let a receipt
    # overwrite that selection or apply an older outage to a newer session.
    repository = DeviceRepository(db)
    if not repository.reserve_endpoint(before):
        db.rollback()
        return None
    row = save_runtime_state(db, before.identity, stored, commit=False)
    receipt = endpoint_revision(device, row)
    db.commit()
    return receipt if repository.endpoint_is_current(receipt) else None


async def run_playback_keepalive_for_device(
    device: Device,
    db: Session,
    *,
    now: datetime | None = None,
    client_factory: ClientFactory = SoundTouchClient,
    research_runtime: ResearchRuntime | None = None,
    rediscovery_handler: Rediscovery | None = None,
    stop_event: asyncio.Event | None = None,
) -> dict[str, Any]:
    now = _as_utc(now) or datetime.now(UTC)
    if is_protected_device(device):
        write_masterlog(
            "device_poll_skipped",
            device_id=device.device_id,
            radio_ip=device.ip_address,
            request_purpose="playback_keepalive",
            trigger="background",
            reason="fully protected device",
        )
        return {
            "device_id": device.device_id,
            "ok": False,
            "skipped": True,
            "protected": True,
            "reason": "fully protected device",
            "reads": [],
        }
    # Rediscovery can change the stored endpoint even on a skipped poll.
    # It must not compete with another operation owning this device.
    lock = device_lock(device.device_id)
    if lock.locked():
        policy = policy_for_device(device, db, now=now)
        return {
            "device_id": device.device_id,
            "ok": False,
            "skipped": True,
            "reason": "device poll already running",
            "polling_profile": policy.polling_profile.value,
            "safe_mode_active": policy.safe_mode_active,
            "circuit_state": policy.circuit_state.value,
            "reads": [],
        }
    async with lock:
        return await _poll_if_due_locked(
            device, db, now=now, client_factory=client_factory,
            research_runtime=research_runtime,
            rediscovery=_production_rediscovery_handler(client_factory, rediscovery_handler),
            stop_event=stop_event,
        )


async def _poll_if_due_locked(
    device: Device,
    db: Session,
    *,
    now: datetime,
    client_factory: ClientFactory,
    research_runtime: ResearchRuntime | None,
    rediscovery: Rediscovery | None,
    stop_event: asyncio.Event | None,
) -> dict[str, Any]:
    if stop_event is not None and stop_event.is_set():
        return _draining(device.device_id, [])
    _row, stored = load_runtime_state(db, device.device_id)
    keepalive = stored.get("playback_keepalive") or {}
    policy = policy_for_device(device, db, runtime_state=stored, now=now)
    if policy.suspected_state == "unknown":
        # Preserve the damaged record; no rediscovery or automatic action
        # can safely infer the last playback intent from it.
        return {"device_id": device.device_id, "ok": False, "skipped": True, "reads": [],
                "error": "PLAYBACK_POLL_UNCONFIRMED", "reason": policy.skip_reason}
    last_probe_at = _parse_iso(keepalive.get("last_keepalive_at"))
    decision = should_poll(policy, now=now, last_probe_at=last_probe_at)
    if (
        not decision.allowed
        and policy.failure_count > 0
        and rediscovery is not None
        and _rediscovery_due(keepalive, now)
    ):
        # The handler itself may merge a verified endpoint into this row.
        # Do not let its query reuse the pre-search ORM snapshot.
        if _row is not None:
            db.expire(_row)
        rediscovery_result = await _attempt_rediscovery(
            db, device, now=now, handler=rediscovery, during_backoff=True,
        )
        if stop_event is not None and stop_event.is_set():
            return _draining(policy.device_id, [])
        if rediscovery_result.get("superseded"):
            return {"device_id": policy.device_id, "ok": False, "skipped": True, "superseded": True,
                    "reason": "inventory changed", "reads": []}
        # Rediscovery returned a fresh, identity-bound inventory row.
        _row, stored = load_runtime_state(db, device.device_id)
        keepalive = stored.get("playback_keepalive") or {}
        policy = policy_for_device(device, db, runtime_state=stored, now=now)
        last_probe_at = _parse_iso(keepalive.get("last_keepalive_at"))
        decision = should_poll(policy, now=now, last_probe_at=last_probe_at)
        if not rediscovery_result.get("verified") and (decision.allowed or not policy.failure_count):
            # Only verified discovery may promote a skipped poll to a read.
            return {
                "device_id": device.device_id, "ok": False, "skipped": True, "paused": False,
                "reason": "connectivity changed during rediscovery", "reads": [],
                "polling_profile": policy.polling_profile.value,
                "safe_mode_active": policy.safe_mode_active, "circuit_state": policy.circuit_state.value,
            }
    if not decision.allowed:
        keepalive.update({
            "paused": True,
            "skip_reason": decision.reason,
            "last_skip_at": now.isoformat(),
            "polling_profile": decision.profile.value,
            "circuit_state": policy.circuit_state.value,
            "safe_mode_active": policy.safe_mode_active,
            "device_class": policy.device_class.value,
            "next_retry_at": policy.next_retry_at or keepalive.get("next_retry_at", ""),
            "backoff_seconds": policy.backoff_seconds,
        })
        stored["playback_keepalive"] = keepalive
        save_runtime_state(db, device.device_id, stored, commit=True)
        write_masterlog(
            "device_poll_skipped",
            device_id=device.device_id,
            radio_ip=device.ip_address,
            device_class=policy.device_class.value,
            request_purpose="playback_keepalive",
            trigger="background",
            polling_profile=decision.profile.value,
            safe_mode_active=policy.safe_mode_active,
            circuit_breaker_state=policy.circuit_state.value,
            reason=decision.reason,
            next_retry_at=keepalive.get("next_retry_at", ""),
        )
        return {
            "device_id": device.device_id,
            "ok": False,
            "skipped": True,
            "paused": True,
            "reason": decision.reason,
            "polling_profile": decision.profile.value,
            "safe_mode_active": policy.safe_mode_active,
            "circuit_state": policy.circuit_state.value,
            "reads": [],
        }
    return await _run_playback_keepalive_for_device_locked(
        device,
        db,
        now=now,
        client_factory=client_factory,
        policy=policy,
        research_runtime=research_runtime,
        rediscovery_handler=rediscovery,
        stop_event=stop_event,
    )


def _persist_degraded_failure(
    db: Session, before: EndpointRevision, stored: dict[str, Any], *, conflict: bool,
) -> bool:
    # A failed telemetry/health commit releases the writer. Reacquire on
    # the exact binding before recording a minimal diagnostic; the network
    # failure says nothing about a radio now at another address.
    repo = DeviceRepository(db)
    if not repo.reserve_endpoint(before, identity_fault=conflict):
        return False
    if conflict:
        device = repo.current_polling_target(before.row_id, before.identity, before.address)
        if device is None:
            return False
        unchanged = repo.endpoint_is_current(before)
        invalidate_live_identity(device)
        device.reachable = False
        if not unchanged:
            # Block the conflicting address, but preserve a newer selection.
            db.commit()
            return False
    save_runtime_state(db, before.identity, stored, commit=False)
    db.commit()
    return True


def _record_failed_readback(
    db: Session, before: EndpointRevision, policy: DeviceInteractionPolicy, *, now: datetime,
    stored: dict[str, Any], reads: list[str], exc: Exception,
) -> dict[str, Any]:
    repo = DeviceRepository(db)
    conflict = isinstance(exc, HeartbeatIdentityMismatch)
    if not repo.reserve_endpoint(before, identity_fault=conflict):
        return _superseded(db, before, reads)
    device = repo.current_polling_target(before.row_id, before.identity, before.address)
    if device is None:
        return _superseded(db, before, reads)
    if conflict:
        # A newer selection cannot clear a contradictory identity, but the
        # conflict must be applied to the latest state of that binding.
        current_row, stored = load_runtime_state(db, before.identity)
        before = endpoint_revision(device, current_row)
    keepalive = stored.get("playback_keepalive") or {}
    error = _error_text(exc)
    failures = max(int(keepalive.get("consecutive_failures") or 0), int(getattr(device, "failure_count", 0) or 0)) + 1
    backoff = recommended_backoff_seconds(failures, policy.device_class)
    next_retry = now + timedelta(seconds=backoff) if backoff else None
    reachable_value = getattr(device, "reachable", True)
    was_reachable = reachable_value is not False
    device.failure_count = failures
    device.last_failed_at = utc_now()
    device.offline_reason = error
    if isinstance(exc, HeartbeatIdentityMismatch):
        invalidate_live_identity(device)
    if failures >= OFFLINE_FAILURE_THRESHOLD or isinstance(exc, HeartbeatIdentityMismatch):
        device.reachable = False
        keepalive["playing"] = False
        keepalive["playback_started_at"] = ""
        keepalive["current_playback_seconds"] = 0
        close_open_sessions(db, device.device_id, reason="offline", device_last_seen=device.last_seen)
        if was_reachable:
            write_masterlog("device_marked_offline", device_id=device.device_id, radio_ip=device.ip_address, failure_count=failures, offline_reason=error)
    paused = failures >= KEEPALIVE_PAUSE_FAILURE_THRESHOLD
    keepalive.update({
        "consecutive_failures": failures,
        "last_error": error,
        "last_keepalive_at": now.isoformat(),
        "last_failed_at": now.isoformat(),
        "paused": paused,
        "next_retry_at": next_retry.isoformat() if next_retry else "",
        "backoff_seconds": backoff,
        "playback_observation_status": "readback_warning" if failures >= 2 else keepalive.get("playback_observation_status", "unknown"),
        "skip_reason": "backoff after failed poll" if paused else "",
        "polling_profile": "offline_backoff" if paused else policy.polling_profile.value,
        "circuit_state": "open" if failures >= KEEPALIVE_PAUSE_FAILURE_THRESHOLD else "half_open",
        "safe_mode_active": policy.safe_mode_active,
        "device_class": policy.device_class.value,
    })
    stored["playback_keepalive"] = keepalive
    save_runtime_state(db, device.device_id, stored, commit=False)
    project_failed_readback(db, device, now=now, stored=stored, reads=reads, exc=exc, failures=failures)
    db.add(TelemetryEvent(
        device_id=device.device_id, event_type="playback_keepalive_failed",
        endpoint=",".join(reads) or "/now_playing", payload=error, parsed_summary=f"failure_count={failures}",
    ))
    retry_at = next_retry.isoformat() if next_retry else ""
    if paused:
        write_masterlog(
            "keepalive_backoff", device_id=device.device_id, radio_ip=device.ip_address,
            failure_count=failures, backoff_seconds=backoff, next_retry_at=retry_at,
        )
        write_masterlog(
            "keepalive_paused", device_id=device.device_id, radio_ip=device.ip_address,
            error=error, failure_count=failures, backoff_seconds=backoff, next_retry_at=retry_at,
        )
    else:
        write_masterlog(
            "playback_keepalive_failed", device_id=device.device_id, radio_ip=device.ip_address,
            error=error, failure_count=failures,
        )
    try:
        db.commit()
    except Exception:
        db.rollback()
        if not _persist_degraded_failure(db, before, stored, conflict=conflict):
            return _superseded(db, before, reads)
    return {
        "device_id": before.identity, "ok": False, "error": error, "failure_count": failures,
        "paused": paused, "backoff_seconds": backoff, "next_retry_at": retry_at, "reads": reads,
    }


def _commit_observation(db: Session, device: Device, beat: Heartbeat, before: EndpointRevision) -> None:
    device.last_seen = utc_now()
    # Do not publish a success, execute a recovery or persist a partial
    # snapshot if the session/health transaction could not be committed.
    db.commit()
    if not before.reachable or before.failure_count > 0:
        write_masterlog("device_recovered_online", device_id=beat.device_id, radio_ip=device.ip_address)
    last_log = _last_ok_log.get(beat.device_id)
    log_every = get_settings().playback_keepalive_log_every_seconds
    if last_log is None or (beat.observed_at - last_log).total_seconds() >= log_every:
        write_masterlog(
            "playback_keepalive_ok", device_id=beat.device_id, radio_ip=device.ip_address,
            playing=beat.playing, duration_seconds=beat.duration,
        )
        _last_ok_log[beat.device_id] = beat.observed_at


async def _ingest_metadata(db: Session, beat: Heartbeat, runtime: ResearchRuntime | None) -> bool:
    metadata = _radio_metadata_observation(beat.runtime)
    if runtime is None or metadata is None:
        return False
    selection_id, station_name = _radio_metadata_selection(beat.runtime)
    try:
        snapshot = await runtime.ingest_metadata(
            beat.device_id, metadata, provenance=MetadataProvenance.RADIO,
            confidence=100, observed_at=beat.observed_at, station_name=station_name,
            station_id=selection_id, provider=beat.source or None, source=beat.source or None,
        )
    except Exception as exc:
        # Metadata is independent from an otherwise successful radio readback.
        write_masterlog(
            "radio_metadata_ingest_failed", device_id=beat.device_id,
            error_type=type(exc).__name__, playback_action="NONE",
        )
        return False
    if beat.playing and beat.player.get("deviceID"):
        try:
            from basswiesn.app.services.lab_diary import record_heartbeat

            record_heartbeat(
                db, beat.device_id, xml=beat.now_xml, observed_at=beat.observed_at,
                station_id=selection_id, snapshot=snapshot,
            )
        except Exception as exc:
            db.rollback()
            write_masterlog(
                "radio_diary_projection_failed", device_id=beat.device_id,
                error_type=type(exc).__name__, playback_action="NONE",
            )
    return True


def _recovery_reason(
    beat: Heartbeat, incident: PlaybackIncident, projection: PlaybackProjection, policy: DeviceInteractionPolicy,
) -> RecoveryReason | None:
    if blocks_automatic_restart(beat.player):
        return None
    if beat.entered_invalid_source and not beat.manual_stop and policy.allow_invalid_source_recovery:
        if incident.cause in {"STREAM_FAILURE", "UNSUPPORTED_STREAM"}:
            return RecoveryReason.STREAM_FAILURE
        if incident.cause in {"PROVIDER_UNAVAILABLE", "ACCOUNT_UNAVAILABLE"}:
            return RecoveryReason.PROVIDER_UNAVAILABLE
        if incident.cause == "REPORTING_DEGRADED":
            return RecoveryReason.REPORTING_DEGRADED
        return RecoveryReason.SOURCE_INVALID
    return RecoveryReason.STREAM_FAILURE if projection.entered_stall else None


async def _recover_if_needed(
    db: Session, device: Device, client: HeartbeatReader, beat: Heartbeat, stored: dict[str, Any],
    *, reason: RecoveryReason | None, research_runtime: ResearchRuntime | None, store: RecoveryStore,
) -> dict[str, Any] | None:
    if reason is None or research_runtime is None:
        return None
    try:
        result = await _run_safe_automatic_recovery(
            store=store, device=device, db=db, client=client, runtime=beat.runtime, stored=stored,
            research_runtime=research_runtime, reason=reason, source=beat.binding_source,
        )
    except Exception as exc:
        db.rollback()
        write_masterlog(
            "safe_automatic_recovery_failed", device_id=beat.device_id,
            error_type=type(exc).__name__, radio_write=False,
        )
        result = {"status": "FAILED", "error_type": type(exc).__name__, "automatic": True, "radio_write": False}
    # A recovery action can update provider state. Never write the original
    # stale snapshot over that newer observation.
    try:
        store.check()
        _, latest = load_runtime_state(db, beat.device_id)
        keepalive = latest.get("playback_keepalive") or {}
        keepalive["last_safe_recovery"] = result
        if beat.entered_invalid_source:
            keepalive["invalid_source_automatic_action"] = "SAFE_RECOVERY_0_3"
        latest["playback_keepalive"] = keepalive
        store.save_snapshot(latest)
    except RecoverySuperseded:
        db.rollback()
        return {**result, "superseded": True}
    except Exception as exc:
        db.rollback()
        # A local receipt failure does not invalidate the already committed
        # heartbeat. Never repeat the recovery to reconstruct this summary.
        write_masterlog("recovery_summary_failed", device_id=beat.device_id, error_type=type(exc).__name__)
        return {**result, "summary_saved": False, "summary_error": "RECOVERY_SUMMARY_UNAVAILABLE"}
    return result


def _superseded(db: Session, before: EndpointRevision, reads: list[str]) -> dict[str, Any]:
    db.rollback()
    return {"device_id": before.identity, "ok": False, "superseded": True,
            "error": "PLAYBACK_OBSERVATION_SUPERSEDED", "reads": reads}


def _identity_fault(
    db: Session, before: EndpointRevision, policy: DeviceInteractionPolicy, now: datetime,
    reads: list[str], exc: HeartbeatIdentityMismatch,
) -> dict[str, Any]:
    # A newer playback request is not proof of identity. Invalidate the
    # conflicting endpoint, but never a replacement at a different binding.
    db.rollback()
    return _record_failed_readback(db, before, policy, now=now, stored={}, reads=reads, exc=exc)


def _draining(identity: str, reads: list[str]) -> dict[str, Any]:
    return {"device_id": identity, "ok": False, "skipped": True, "reason": "shutdown", "reads": reads}


async def _run_playback_keepalive_for_device_locked(
    device: Device,
    db: Session,
    *,
    now: datetime,
    client_factory: ClientFactory,
    policy: DeviceInteractionPolicy,
    stop_event: asyncio.Event | None,
    research_runtime: ResearchRuntime | None = None,
    rediscovery_handler: Rediscovery | None = None,
) -> dict[str, Any]:
    row, stored = load_runtime_state(db, device.device_id)
    before = endpoint_revision(device, row)
    keepalive = stored.get("playback_keepalive") or {}
    next_retry_at = _parse_iso(keepalive.get("next_retry_at"))
    if next_retry_at and now < next_retry_at:
        return {
            "device_id": device.device_id, "ok": False, "paused": True, "reads": [],
            "failure_count": int(keepalive.get("consecutive_failures") or 0),
            "next_retry_at": next_retry_at.isoformat(),
        }
    client = radio_client_for(
        device, purpose="playback_keepalive", trigger="background", policy=policy, factory=client_factory,
    )
    reads: list[str] = []
    timings: list[ReadTiming] = []
    address, name = device.ip_address, device.name
    last_seen = _as_utc(device.last_seen)
    was_failing = bool(policy.failure_count or not device.reachable or device.last_failed_at)
    try:
        with client.measure_reads(timings) if isinstance(client, SoundTouchClient) else nullcontext():
            beat = await read_heartbeat(client, device.device_id, reads, now=now, stored=stored)
    except HeartbeatIdentityMismatch as exc:
        return _identity_fault(db, before, policy, now, reads, exc)
    except Exception as exc:
        failed_at = utc_now()
        db.rollback()
        save_heartbeat_timings(db, policy, address, name, timings)
        if not DeviceRepository(db).endpoint_is_current(before):
            return _superseded(db, before, reads)
        if (
            rediscovery_handler is not None
            and not (stop_event is not None and stop_event.is_set())
            and isinstance(exc, (httpx.TransportError, OSError, asyncio.TimeoutError))
            and _rediscovery_due(keepalive, now)
        ):
            failure = _FailedRead(before, stored, failed_at, last_seen, was_failing)
            discovery = await _attempt_rediscovery(
                db, device, now=now, handler=rediscovery_handler,
                failed_read=failure,
            )
            if not DeviceRepository(db).endpoint_is_current(failure.revision):
                return _superseded(db, before, reads)
            if discovery.get("verified"):
                if stop_event is not None and stop_event.is_set():
                    return _draining(before.identity, reads)
                result = await _run_playback_keepalive_for_device_locked(
                    device, db, now=now, client_factory=client_factory,
                    policy=policy_for_device(device, db, now=now),
                    research_runtime=research_runtime, rediscovery_handler=None, stop_event=stop_event,
                )
                result["rediscovery"] = discovery
                return result
            if discovery.get("superseded"):
                # The timing sample still belongs to the original address.
                # Do not project its failure onto the newer endpoint.
                write_masterlog(
                    "playback_keepalive_failure_superseded", device_id=policy.device_id,
                    radio_ip=address, error_type=type(exc).__name__,
                )
                return {
                    "device_id": policy.device_id, "ok": False, "error": _error_text(exc),
                    "superseded": True, "reads": reads, "rediscovery": discovery,
                }
            # Preserve the committed discovery attempt on a miss.
            before, stored = failure.revision, failure.snapshot
        return _record_failed_readback(db, before, policy, now=now, stored=stored, reads=reads, exc=exc)

    return await _accept_heartbeat(
        db, device, before, beat, client, policy, stored=stored, reads=reads,
        timings=timings, research_runtime=research_runtime, stop_event=stop_event,
    )


async def _accept_heartbeat(
    db: Session, device: Device, before: EndpointRevision, beat: Heartbeat, client: SoundTouchClient,
    policy: DeviceInteractionPolicy, *, stored: dict[str, Any], reads: list[str], timings: list[ReadTiming],
    research_runtime: ResearchRuntime | None, stop_event: asyncio.Event | None,
) -> dict[str, Any]:
    # A local storage fault after a valid read is not a radio timeout.
    # It must never trigger SSDP, a second poll or device offline backoff.
    try:
        keepalive = stored.get("playback_keepalive") or {}
        # A complete read can still be recorded during shutdown. Don't
        # start a new round of provider probes or fabricate a diagnosis.
        if beat.entered_invalid_source and stop_event is not None and stop_event.is_set():
            return _draining(beat.device_id, reads)
        evidence = await collect_incident(db, device, beat, client, reads, stored=stored)
        # Readiness checks live protection via an independent session. It
        # must run after network I/O but before the first write: SQLite
        # :memory: shares one connection and closing that reader rolls it back.
        project_airplay_readiness_from_persisted(db, device, runtime_state=stored | beat.runtime)
        # Conditional UPDATE after the last network wait. It and all
        # projections below commit together; no SQL lock during radio I/O.
        if not DeviceRepository(db).recover_endpoint(before, None):
            return _superseded(db, before, reads)
        incident = record_incident(db, device, beat, evidence, stored=stored, keepalive=keepalive)
        projection = project_heartbeat(
            db, device, beat, incident, policy, stored=stored, keepalive=keepalive, reads=reads,
            rediscovery_interval=REDISCOVERY_INTERVAL_SECONDS,
        )
        _commit_observation(db, device, beat, before)
        save_heartbeat_timings(db, policy, before.address, device.name, timings)
        metadata_ingested = await _ingest_metadata(db, beat, research_runtime)
        recovery = None
        if stop_event is None or not stop_event.is_set():
            recovery = await _recover_if_needed(
                db, device, client, beat, stored, reason=_recovery_reason(beat, incident, projection, policy),
                research_runtime=research_runtime, store=RecoveryStore(db, projection.revision, stop_event),
            )
    except HeartbeatIdentityMismatch as exc:
        # Even the optional /info probe can disprove the device binding.
        # Discard incident changes before projecting the failed read-back.
        return _identity_fault(db, before, policy, beat.observed_at, reads, exc)
    except Exception as exc:
        db.rollback()
        write_masterlog(
            "playback_projection_failed", device_id=beat.device_id, error_type=type(exc).__name__,
            radio_write=False,
        )
        return {"device_id": beat.device_id, "ok": False, "error": "PLAYBACK_PROJECTION_FAILED", "reads": reads}
    return {
        "device_id": beat.device_id,
        "ok": True,
        "playing": beat.playing,
        "reads": reads,
        "duration_seconds": beat.duration,
        "playback_observation_status": incident.status,
        "restriction": incident.restriction,
        "invalid_source_action": (
            "SAFE_RECOVERY_0_3" if beat.entered_invalid_source and recovery is not None else "NONE"
        ),
        "invalid_source_cause": incident.cause or None,
        "invalid_source_confidence": incident.confidence if incident.cause else None,
        "provider_health": projection.provider_health,
        "metadata_ingested": metadata_ingested,
        "playback_health": projection.playback_health,
        "position_advancing": projection.position_advancing,
        "progress_observed_for_s": projection.progress_observed_for_s,
        "recovery": recovery,
        "polling_profile": policy.polling_profile.value,
        "safe_mode_active": policy.safe_mode_active,
        "circuit_state": "closed",
    }


async def run_playback_keepalive_once(
    db: Session,
    *,
    client_factory: ClientFactory = SoundTouchClient,
    now: datetime | None = None,
    research_runtime: ResearchRuntime | None = None,
    rediscovery_handler: Rediscovery | None = None,
    stop_event: asyncio.Event | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    inventory = DeviceRepository(db)
    # A previous poll can commit, expire ORM instances and yield to an
    # inventory edit. Never adopt a different target mid-cycle.
    for row_id, identity, address in inventory.polling_targets():
        if stop_event is not None and stop_event.is_set():
            break
        try:
            device = inventory.current_polling_target(row_id, identity, address)
            if device is None:
                results.append({"device_id": identity, "ok": False, "skipped": True,
                                "reason": "inventory changed", "reads": []})
                continue
            result = await run_playback_keepalive_for_device(
                device,
                db,
                now=now,
                client_factory=client_factory,
                research_runtime=research_runtime,
                rediscovery_handler=rediscovery_handler,
                stop_event=stop_event,
            )
        except Exception as exc:
            # Local failures are not evidence that the radio went offline.
            # No implicit retry, no change to device policy or backoff.
            db.rollback()
            write_masterlog("playback_keepalive_failed", scope="device",
                            device_id=identity, error_type=type(exc).__name__)
            result = {"device_id": identity, "ok": False, "error": "PLAYBACK_POLL_UNCONFIRMED"}
        results.append(result)
    return results


async def playback_keepalive_loop(
    stop_event: asyncio.Event, *, research_runtime: ResearchRuntime | None = None
) -> None:
    from basswiesn.app.db import SessionLocal

    settings = get_settings()
    while not stop_event.is_set():
        db = SessionLocal()
        try:
            await run_playback_keepalive_once(
                db, research_runtime=research_runtime, stop_event=stop_event
            )
        except Exception as exc:
            write_masterlog("playback_keepalive_failed", error_type=type(exc).__name__, scope="loop")
        finally:
            db.close()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.playback_keepalive_interval_seconds)
        except TimeoutError:
            pass
