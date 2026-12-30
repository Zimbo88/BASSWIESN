"""Persist authoritative heartbeat evidence without controlling a radio.

The worker owns the transaction. A successful provider probe cannot prove
stream liveness or playback, nor can a failed heartbeat prove a manual stop.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy.orm import Session

from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.db.repositories import EndpointRevision
from basswiesn.app.models import Device, PlaybackHealthState, TelemetryEvent
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services.device_policy import DeviceInteractionPolicy
from basswiesn.app.services.device_state import endpoint_revision, save_runtime_state
from basswiesn.app.services.health_models import PlaybackSignals, reduce_playback_health
from basswiesn.app.services.playback_heartbeat import Heartbeat, progress_binding
from basswiesn.app.services.playback_incidents import PlaybackIncident
from basswiesn.app.services.playback_observations import playback_state, progress_evidence, source
from basswiesn.app.services.playback_session import history_identity_payload, session_fields
from basswiesn.app.services.playback_state import close_open_sessions, confirm_playback_session
from basswiesn.app.services.provider_health_observation import _as_utc, _provider_health_projection
from basswiesn.app.services.xml import summarize_payload


@dataclass(frozen=True, slots=True)
class PlaybackProjection:
    provider_health: str | None
    playback_health: str
    entered_stall: bool
    position_advancing: bool | None
    progress_observed_for_s: float | None
    revision: EndpointRevision


def _record_session(
    db: Session, device: Device, beat: Heartbeat, incident: PlaybackIncident, stored: dict[str, Any],
) -> None:
    if not beat.playing and beat.previous_playing:
        elapsed = int((beat.observed_at - beat.previous_started).total_seconds()) if beat.previous_started else 0
        state = incident.restriction["state"]
        db.add(TelemetryEvent(
            device_id=beat.device_id, event_type="playback_stop_observed", endpoint="/now_playing",
            payload=summarize_payload(beat.now_xml),
            parsed_summary=f"previous_playback_seconds={elapsed};restriction_state={state}",
        ))
        write_masterlog(
            "playback_stop_observed", device_id=beat.device_id, radio_ip=device.ip_address,
            previous_playback_seconds=elapsed, restriction_state=state,
        )
    if beat.playing:
        if not beat.previous_playing:
            write_masterlog(
                "playback_session_start", device_id=beat.device_id, radio_ip=device.ip_address, source=beat.source,
            )
        identity = history_identity_payload(stored, beat.runtime, stored.get("playback_pending") or {})
        confirm_playback_session(db, device, observed_at=beat.observed_at, source=beat.source, **identity)
        stored.pop("playback_pending", None)
    else:
        close_open_sessions(
            db, beat.device_id, reason=(beat.state or beat.source or "inactive").lower(),
            transition_at=beat.observed_at, device_last_seen=device.last_seen,
        )
    write_masterlog(
        "playback_session_heartbeat", device_id=beat.device_id, radio_ip=device.ip_address,
        source=beat.source, playing=beat.playing, duration_seconds=beat.duration,
    )


def _update_snapshot(
    beat: Heartbeat, incident: PlaybackIncident, policy: DeviceInteractionPolicy,
    keepalive: dict[str, Any], reads: list[str], rediscovery_interval: int,
) -> None:
    now = beat.observed_at.isoformat()
    started = beat.started_at
    # manual_stop is sticky through INVALID_SOURCE. Date the actual
    # interruption, not the next failed-source poll. A bare STOP_STATE may
    # also be a transient between native FINISH and source deactivation.
    if beat.source == "STANDBY" or beat.state in {"PAUSE_STATE", "STANDBY"}:
        keepalive["last_pause_or_standby_at"] = now
    keepalive.update({
        "playing": beat.playing,
        "last_keepalive_at": now,
        "last_heartbeat_at": now,
        "last_seen_playback": now if beat.playing else keepalive.get("last_seen_playback", ""),
        "playback_started_at": started.isoformat() if started else "",
        "current_playback_seconds": beat.duration,
        "longest_playback_seconds": max(int(keepalive.get("longest_playback_seconds") or 0), beat.duration),
        **session_fields(
            beat.device_id, beat.source, beat.state, playing=beat.playing,
            started_at=started, observed_at=beat.observed_at, keepalive=keepalive,
        ),
        "last_source": beat.source or beat.previous_source,
        "last_preset_slot": beat.preset_slot or keepalive.get("last_preset_slot", ""),
        "manual_stop": beat.manual_stop if not beat.playing else False,
        "invalid_source_automatic_action": "NONE" if beat.source == "INVALID_SOURCE" else "",
        "invalid_source_cause": incident.cause,
        "invalid_source_confidence": incident.confidence,
        "consecutive_failures": 0,
        "failure_count": 0,
        "backoff_seconds": 0,
        "last_error": "",
        "next_retry_at": "",
        "paused": False,
        "last_stop_detected": (
            now if not beat.playing and beat.previous_playing else keepalive.get("last_stop_detected", "")
        ),
        "playback_observation_status": incident.status,
        "restriction": incident.restriction,
        "last_restriction_source_key": str(incident.restriction.get("source_key") or ""),
        "last_read_endpoints": reads,
        "last_volume_summary": summarize_payload(beat.volume_xml),
        "skip_reason": "",
        "polling_profile": policy.polling_profile.value,
        "circuit_state": "closed",
        "rediscovery_failure_count": 0,
        "next_rediscovery_interval_seconds": rediscovery_interval,
        "safe_mode_active": policy.safe_mode_active,
        "device_class": policy.device_class.value,
    })


def _record_provider(
    db: Session, beat: Heartbeat, incident: PlaybackIncident, stored: dict[str, Any],
) -> str | None:
    projection = _provider_health_projection(
        db, beat.device_id, stored, current_source=beat.source, previous_source=beat.previous_source,
        observed_at=beat.observed_at, incident_provider=incident.provider,
    )
    if projection is None:
        return None
    assessment = projection["assessment"]
    ResearchStateRepository(db).upsert_provider_health(
        beat.device_id, projection["provider_id"], assessment, source=projection["provider_id"],
        availability=projection["availability"], association=projection["association"],
    )
    return str(assessment.state)


def _previous(db: Session, device_id: str) -> PlaybackHealthState | None:
    return db.query(PlaybackHealthState).filter(PlaybackHealthState.device_id == device_id).one_or_none()


def project_heartbeat(
    db: Session, device: Device, beat: Heartbeat, incident: PlaybackIncident, policy: DeviceInteractionPolicy,
    *, stored: dict[str, Any], keepalive: dict[str, Any], reads: list[str], rediscovery_interval: int,
) -> PlaybackProjection:
    binding = progress_binding(beat.runtime)
    same_selection = binding == (keepalive.get("progress_binding") or progress_binding(stored))
    advancing, elapsed, progress = progress_evidence(
        keepalive if same_selection else {}, beat.runtime, beat.observed_at,
    )
    if not same_selection:
        # A first sample establishes the new cursor; it cannot prove movement.
        advancing = None
    keepalive["progress_binding"] = binding
    _record_session(db, device, beat, incident, stored)
    _update_snapshot(beat, incident, policy, keepalive, reads, rediscovery_interval)
    keepalive.update(progress)
    stored.update(beat.runtime)
    stored["playback_keepalive"] = keepalive
    row = save_runtime_state(db, beat.device_id, stored, commit=False)
    provider = _record_provider(db, beat, incident, stored)
    # Snapshot before upsert: SQLAlchemy mutates the same identity-mapped row.
    previous = _previous(db, beat.device_id)
    was_stalled = previous is not None and str(previous.state).upper() == "STALLED"
    source_valid = beat.source != "INVALID_SOURCE" if beat.source else None
    assessment = reduce_playback_health(
        PlaybackSignals(
            radio_status=beat.state, source=beat.source, source_valid=source_valid,
            position_advancing=advancing, progress_observed_for_s=elapsed, last_success=beat.observed_at,
            evidence=[{
                "type": "AUTHORITATIVE_RADIO_READBACK", "endpoints": list(reads),
                "source": beat.source or None, "radio_status": beat.state or None,
                "position_advancing": advancing, "progress_observed_for_s": elapsed,
            }],
        ),
        since=beat.observed_at,
    )
    ResearchStateRepository(db).upsert_playback_health(
        beat.device_id, assessment, source_valid=source_valid, stream_alive=None,
        position_advancing=advancing, provider_health=provider,
    )
    state = str(assessment.state)
    return PlaybackProjection(
        provider, state, state.upper() == "STALLED" and not was_stalled, advancing, elapsed,
        endpoint_revision(device, row),
    )


def project_failed_readback(
    db: Session, device: Device, *, now: datetime, stored: dict[str, Any], reads: list[str],
    exc: Exception, failures: int,
) -> None:
    # A failed /now_playing read is not evidence that the previously
    # observed PLAYING state is still current.  Persist an explicit
    # authoritative-readback failure immediately (not only after the
    # offline threshold), while retaining the old source merely as
    # diagnostic context.  This path performs no radio action.
    previous_health = _previous(db, device.device_id)
    keepalive = stored["playback_keepalive"]
    last_source = str(keepalive.get("last_source") or "").strip().upper()
    # A transport failure after a confirmed standby is a lost connection,
    # not a failed listening session. A stop alone, a carried-forward source
    # or a newer selection must not qualify as confirmed standby.
    standby_connection_lost = (
        isinstance(exc, (httpx.NetworkError, httpx.ConnectTimeout, httpx.ReadTimeout, OSError))
        and previous_health is not None
        and previous_health.state == "STOPPED"
        and previous_health.source_valid is True
        and last_source == source(stored) == "STANDBY"
        and keepalive.get("playing") is False
        and playback_state(stored) in {"", "STOP_STATE", "STOPPED", "STANDBY"}
        and not stored.get("playback_pending")
    )
    readback_evidence = [
        {
            "type": "AUTHORITATIVE_RADIO_READBACK_FAILED",
            "attempted_endpoints": list(reads) or ["/now_playing"],
            "failed_endpoint": reads[-1] if reads else "/now_playing",
            "error_type": type(exc).__name__,
            "failure_count": failures,
            "automatic_action": "NONE",
        }
    ]
    failed_assessment = reduce_playback_health(
        PlaybackSignals(
            radio_status=None,
            source=last_source or None,
            source_valid=None,
            last_success=(
                _as_utc(previous_health.observed_at)
                if previous_health is not None
                and previous_health.state == "PLAYING"
                else None
            ),
            evidence=readback_evidence,
        ),
        since=now,
    )
    ResearchStateRepository(db).upsert_playback_health(
        device.device_id,
        failed_assessment,
        standby_connection_lost=standby_connection_lost,
        source_valid=None,
        stream_alive=None,
        position_advancing=None,
        provider_health=(
            previous_health.provider_health
            if previous_health is not None
            else None
        ),
    )
