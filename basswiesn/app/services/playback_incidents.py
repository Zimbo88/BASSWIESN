"""Join local timer evidence with radio/provider observations, never playback actions."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree as ET

from sqlalchemy.orm import Session

from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import Device, DiagnosticEvent, ReportingState, RestrictionState, TelemetryEvent
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services.device_state import _provider_name, parse_sources_xml, service_observation
from basswiesn.app.services.health_models import ProviderSignals, classify_invalid_source
from basswiesn.app.services.playback_heartbeat import (
    Heartbeat, HeartbeatIdentityMismatch, HeartbeatReader, read_endpoint, validate_heartbeat,
)
from basswiesn.app.services.playback_restrictions import restriction_observation, restriction_selection_identities
from basswiesn.app.services.provider_health_observation import _as_utc, current_provider_sample
from basswiesn.app.services.radio_signals import stop_signals
from basswiesn.app.services.reporting_store import historical_receipts
from basswiesn.app.services.xml import summarize_payload


@dataclass(frozen=True, slots=True)
class PlaybackIncident:
    status: str
    restriction: dict[str, Any]
    cause: str = ""
    confidence: int = 0
    provider: ProviderSignals | None = None


def _add_diagnostic_event(
    db: Session,
    *,
    device_id: str,
    occurred_at: datetime,
    code: str,
    message: str,
    evidence: list[dict[str, Any]],
    severity: str = "WARNING",
) -> None:
    db.add(
        DiagnosticEvent(
            event_id=str(uuid4()),
            occurred_at=occurred_at,
            domain="PLAYBACK",
            severity=severity,
            device_id=device_id,
            code=code,
            message=message,
            evidence_json=json.dumps(evidence, ensure_ascii=False, sort_keys=True),
            redacted=True,
        )
    )


async def _collect_invalid_source_evidence(
    client: HeartbeatReader,
    db: Session,
    device: Device,
    previous_source: str,
    reads: list[str],
    *,
    observed_at: datetime,
    binding_started_at: datetime | None,
) -> ProviderSignals:
    """Collect abnormal-path evidence only; every unknown remains nullable."""

    captured: dict[str, str] = {}
    errors: dict[str, str] = {}
    for endpoint in ("/sources", "/serviceAvailability", "/info"):
        try:
            captured[endpoint] = await read_endpoint(client, endpoint, reads)
        except Exception as exc:
            errors[endpoint] = exc.__class__.__name__
    _, source_items = parse_sources_xml(
        captured.get("/sources", ""), expected_device_id=device.device_id
    )
    provider = _provider_name(previous_source) if previous_source and previous_source != "STANDBY" else ""
    source_visible = provider in source_items if source_items and provider else None
    source_available = source_items.get(provider, {}).get("source_available")
    account_available = None
    try:
        info = validate_heartbeat(captured.get("/info", ""), "info", device.device_id)
        account_node = info.find(".//margeAccountUUID")
        if account_node is not None:
            account_available = bool(str(account_node.text or "").strip())
    except HeartbeatIdentityMismatch:
        raise
    except (ET.ParseError, LookupError, ValueError):
        pass
    provider_available = service_observation(
        captured.get("/serviceAvailability", ""), provider, expected_device_id=device.device_id
    ) if provider else None
    reporting = (
        db.query(ReportingState)
        .filter(
            ReportingState.device_id == device.device_id,
            ReportingState.provider_id == provider,
        )
        .one_or_none()
    )
    reporting_state = str(reporting.state or "").upper() if reporting else ""
    reporting_at = _as_utc(reporting.updated_at) if reporting else None
    reporting_current = bool(provider) and current_provider_sample(
        reporting_at, observed_at, binding_started_at
    )
    if reporting and historical_receipts(db, [reporting]):
        reporting_state = "UNKNOWN"
        reporting_current = False
    semantic_reporting_failure = bool(
        reporting
        and reporting_current
        and reporting_state in {"DEGRADED", "FAILED"}
        and reporting.last_http_status is not None
        and 400 <= int(reporting.last_http_status) < 500
    )
    return ProviderSignals(
        source_invalid=True,
        source_visible=source_visible,
        source_available=source_available,
        service_available=provider_available,
        account_available=account_available,
        reporting_semantic_persistent=semantic_reporting_failure,
        evidence=[
            {
                "type": "RADIO_SOURCE_LIST",
                "observed": bool(source_items),
                "previous_source_visible": source_visible,
                "source_available": source_available,
                "source_count": len(source_items) if source_items else None,
            },
            {
                "type": "RADIO_ACCOUNT_READBACK",
                "account_available": account_available,
            },
            {
                "type": "SERVICE_AVAILABILITY_READBACK",
                "provider": previous_source or None,
                "available": provider_available,
            },
            {
                "type": "REPORTING_STATE",
                "state": reporting_state or None,
                "updated_at": reporting_at.isoformat() if reporting_at else None,
                "current": reporting_current,
                "last_http_status": reporting.last_http_status if reporting else None,
                "semantic_persistent": semantic_reporting_failure,
            },
            {"type": "COLLECTOR_ERRORS", "errors": errors},
        ],
    )


def _observe_restriction(db: Session, beat: Heartbeat, stored: dict[str, Any]) -> dict[str, Any]:
    previous = stored.get("playback_keepalive") or {}
    identities = restriction_selection_identities(db, beat.device_id, beat.runtime, stored)

    def read_timer() -> dict[str, Any]:
        return restriction_observation(
            db, beat.device_id, beat.binding_source, beat.observed_at, selection_identities=identities,
        )

    timer = read_timer()
    key = str(timer.get("source_key") or "")
    old_key = str(previous.get("last_restriction_source_key") or "")
    changed = bool(old_key and key and key != old_key)
    if beat.playing and key and (timer.get("state") == "PENDING_PLAY" or not beat.previous_playing or changed):
        ResearchStateRepository(db).set_restriction_timer(
            beat.device_id, key,
            play_started_at=beat.observed_at if not beat.previous_playing or changed else beat.started_at,
            reason="selection_play_readback" if changed else "play_transition_readback",
        )
        return read_timer()
    return timer


def _record_restriction(
    db: Session, beat: Heartbeat, restriction: dict[str, Any], keepalive: dict[str, Any],
) -> None:
    # A configured deadline and the radio's own timeout signal are independent.
    signals = stop_signals(beat.player, beat.device_id)
    for signal in signals:
        if signal not in (keepalive.get("radio_stop_signals") or []):
            _add_diagnostic_event(
                db, device_id=beat.device_id, occurred_at=beat.observed_at, code=signal,
                message=("Radio meldet eine abgelaufene Inaktivitätsfrist."
                         if signal == "RADIO_INACTIVITY_EXPIRED" else "Radio meldet eine Kontosperre."),
                evidence=[{"type": "NOW_PLAYING_MARKER", "code": signal}],
            )
    keepalive["radio_stop_signals"] = list(signals)
    marker = restriction.get("effective_until") or restriction.get("received_at")
    if restriction["state"] == "EXPIRED" and keepalive.get("last_restriction_expired_marker") != marker:
        db.add(TelemetryEvent(
            device_id=beat.device_id, event_type="restriction_expired_observed",
            endpoint="/now_playing", payload=summarize_payload(beat.now_xml), parsed_summary="automatic_action=NONE",
        ))
        _add_diagnostic_event(
            db, device_id=beat.device_id, occurred_at=beat.observed_at, code="INACTIVITY_RESTRICTION_EXPIRED",
            message=("Der gespeicherte Provider-Inaktivitaetstimer ist abgelaufen; "
                     "BASSWIESN fuehrt keine automatische Wiedergabeaktion aus."),
            evidence=[{"type": "BMX_RESTRICTION", "source": beat.binding_source, **restriction}],
        )
        keepalive["last_restriction_expired_event_at"] = beat.observed_at.isoformat()
        keepalive["last_restriction_expired_marker"] = marker


def _cancel_observed_timer(db: Session, beat: Heartbeat, restriction: dict[str, Any]) -> None:
    key = str(restriction.get("source_key") or "")
    if beat.playing or not key or not restriction.get("timer_started_at"):
        return
    if beat.entered_invalid_source:
        # Flush the incident telemetry (not a commit) to reserve the SQLite
        # writer before checking whether the probe overlapped a timer renewal.
        db.flush()
        current = db.query(RestrictionState).populate_existing().filter_by(
            device_id=beat.device_id, source_key=key,
        ).one_or_none()
        if current is None:
            return
        for field in ("timer_started_at", "effective_until", "received_at"):
            stamp = _as_utc(getattr(current, field))
            if (stamp.isoformat() if stamp else None) != restriction.get(field):
                return
    ResearchStateRepository(db).set_restriction_timer(
        beat.device_id, key, play_started_at=None, reason="pause_stop_or_deactivate_readback",
    )


def _diagnose_invalid_source(
    db: Session, device: Device, beat: Heartbeat, restriction: dict[str, Any],
    provider: ProviderSignals, keepalive: dict[str, Any],
) -> PlaybackIncident:
    evidence: list[dict[str, Any]] = [
        {"type": "RADIO_READBACK", "source": beat.source, "play_state": beat.state},
        {"type": "PREVIOUS_SOURCE", "source": beat.previous_source or None},
        {"type": "BMX_RESTRICTION", **restriction},
    ]
    _record_restriction(db, beat, restriction, keepalive)
    evidence.extend(provider.evidence)
    diagnosis = classify_invalid_source(
        restriction_expired=(
            restriction["state"] == "EXPIRED"
            and bool(restriction.get("source_key"))
        ),
        provider_available=provider.service_available,
        account_available=provider.account_available,
        reporting_semantic_persistent=provider.reporting_semantic_persistent,
        source_removed=provider.source_visible is False,
        evidence=evidence,
    )
    diagnosis_evidence = {
        "type": "INVALID_SOURCE_DIAGNOSIS",
        "cause": diagnosis.cause.value,
        "confidence": diagnosis.confidence,
        "user_visible_reason": diagnosis.user_visible_reason,
        "automatic_action": "NONE",
    }
    evidence.append(diagnosis_evidence)
    db.add(
        TelemetryEvent(
            device_id=device.device_id,
            event_type="invalid_source_observed",
            endpoint="/now_playing",
            payload=summarize_payload(beat.now_xml),
            parsed_summary=(
                f"cause={diagnosis.cause.value};"
                f"confidence={diagnosis.confidence};"
                "automatic_action=NONE"
            ),
        )
    )
    _cancel_observed_timer(db, beat, restriction)
    _add_diagnostic_event(
        db,
        device_id=device.device_id,
        occurred_at=beat.observed_at,
        code="INVALID_SOURCE_OBSERVED",
        message=(
            f"{diagnosis.user_visible_reason} "
            "Es wurde keine automatische Wiedergabeaktion ausgeführt."
        ),
        evidence=evidence,
        severity="ERROR",
    )
    write_masterlog(
        "invalid_source_observed",
        device_id=device.device_id,
        radio_ip=device.ip_address,
        previous_source=beat.previous_source,
        restriction_state=restriction["state"],
        cause=diagnosis.cause.value,
        confidence=diagnosis.confidence,
        automatic_action="NONE",
    )
    return PlaybackIncident(
        "invalid_source_diagnosis_required", restriction, diagnosis.cause.value, diagnosis.confidence, provider,
    )


@dataclass(frozen=True, slots=True)
class InvalidSourceEvidence:
    restriction: dict[str, Any]
    provider: ProviderSignals


async def collect_incident(
    db: Session, device: Device, beat: Heartbeat, client: HeartbeatReader, reads: list[str],
    *, stored: dict[str, Any],
) -> InvalidSourceEvidence | None:
    if not beat.entered_invalid_source:
        return None
    # Snapshot the timer on entry, before the optional probes. A renewal
    # while we await the provider must not be attributed to this incident.
    restriction = _observe_restriction(db, beat, stored)
    provider = await _collect_invalid_source_evidence(
        client, db, device, beat.previous_source, reads,
        observed_at=beat.observed_at, binding_started_at=beat.previous_started,
    )
    return InvalidSourceEvidence(restriction, provider)


def record_incident(
    db: Session, device: Device, beat: Heartbeat, evidence: InvalidSourceEvidence | None,
    *, stored: dict[str, Any], keepalive: dict[str, Any],
) -> PlaybackIncident:
    if evidence is not None:
        return _diagnose_invalid_source(db, device, beat, evidence.restriction, evidence.provider, keepalive)
    restriction = _observe_restriction(db, beat, stored)
    _record_restriction(db, beat, restriction, keepalive)
    _cancel_observed_timer(db, beat, restriction)

    status = "playing_observed" if beat.playing else "stopped_observed"
    if restriction["state"] == "EXPIRED":
        status = "restriction_expired_observed"
    if not beat.playing and beat.previous_playing:
        status = "invalid_source_diagnosis_required" if beat.source == "INVALID_SOURCE" else "stop_observed"
    # Preserve the initial diagnosis for this episode only. A repeated poll
    # is not a fresh provider probe or a reason to run another recovery.
    if beat.source == "INVALID_SOURCE":
        return PlaybackIncident(
            status, restriction, keepalive.get("invalid_source_cause", ""),
            keepalive.get("invalid_source_confidence", 0),
        )
    return PlaybackIncident(status, restriction)
