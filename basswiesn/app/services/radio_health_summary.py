"""Passive per-radio health: return codes, never diagnostic text or media URLs."""

from datetime import datetime, timedelta
from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from basswiesn.app.models import Device, DiagnosticEvent, MetadataState, PlaybackHealthState, ReportingState
from basswiesn.app.repositories.research_state_repository import aware_utc, load_evidence
from basswiesn.app.services.radio_incidents import recent_events
from basswiesn.app.services.reporting_store import historical_health_pairs, historical_receipts


class RadioSummary(TypedDict):
    recent: dict[str, str]
    device_id: str
    name: str
    observed_at: str | None
    status: str
    cause: str
    checks: dict[str, str]


# Three normal polling intervals. A page refresh must never trigger a probe.
MAX_AGE = timedelta(minutes=15)
PLANES = ("network", "provider", "stream", "playback", "metadata", "reporting")


def _playback_checks(row: PlaybackHealthState, checks: dict[str, str]) -> str:
    if row.state in {"PLAYING", "PAUSED", "STOPPED"}:
        checks["playback"] = "OK"
    elif row.state in {"STALLED", "FAILED"}:
        checks["playback"] = "ERROR"
    elif row.state == "RECOVERING":
        checks["playback"] = "WARN"
    if row.state == "STOPPED":
        return ""
    if row.stream_alive is not None:
        checks["stream"] = "OK" if row.stream_alive else "ERROR"
    if row.provider_health == "HEALTHY":
        checks["provider"] = "OK"
    elif row.provider_health in {"FAILED", "SERVICE_UNAVAILABLE", "AUTH_REFRESH_REQUIRED"}:
        checks["provider"] = "ERROR"
    elif row.provider_health in {"DEGRADED", "RECOVERING"}:
        checks["provider"] = "WARN"
    elif row.provider_health == "REPORTING_DEGRADED":
        checks["reporting"] = "WARN"
    elif row.provider_health == "METADATA_STALE":
        checks["metadata"] = "WARN"
    for item in load_evidence(row.evidence_json):
        if item.get("type") == "AUTHORITATIVE_RADIO_READBACK":
            return str(item.get("source") or "").upper()
    return ""


def _invalid_source(db: Session, row: PlaybackHealthState, checks: dict[str, str]) -> None:
    # Only the active episode may explain this failure, never an old incident.
    evidence = db.scalar(
        select(DiagnosticEvent.evidence_json)
        .where(
            DiagnosticEvent.device_id == row.device_id,
            DiagnosticEvent.domain == "PLAYBACK",
            DiagnosticEvent.code == "INVALID_SOURCE_OBSERVED",
            DiagnosticEvent.occurred_at.between(row.since, row.observed_at),
        )
        .order_by(DiagnosticEvent.occurred_at.desc(), DiagnosticEvent.id.desc())
        .limit(1)
    )
    for item in load_evidence(evidence):
        if item.get("type") != "INVALID_SOURCE_DIAGNOSIS":
            continue
        cause = str(item.get("cause"))
        if cause in {"PROVIDER_UNAVAILABLE", "ACCOUNT_UNAVAILABLE"}:
            checks["provider"] = "ERROR"
        elif cause in {"STREAM_FAILURE", "UNSUPPORTED_STREAM"}:
            checks["stream"] = "ERROR"
        elif cause == "REPORTING_DEGRADED":
            checks["reporting"] = "WARN"


def radio_health_summaries(db: Session, *, now: datetime | None = None) -> list[RadioSummary]:
    current = aware_utc(now)
    cutoff = current - MAX_AGE
    metadata = {m.device_id: m for m in db.scalars(
        select(MetadataState).options(load_only(
            MetadataState.device_id, MetadataState.provider, MetadataState.source,
            MetadataState.stale, MetadataState.updated_at,
        )).where(MetadataState.updated_at.between(cutoff, current))
    )}
    reports = {(r.device_id, r.provider_id.upper()): r for r in db.scalars(
        select(ReportingState).where(ReportingState.updated_at.between(cutoff, current))
    )}
    historical = historical_receipts(db, reports.values())
    linked_alerts = historical_health_pairs(db, reports.values(), historical)
    radios = select(Device, PlaybackHealthState).outerjoin(
        PlaybackHealthState, PlaybackHealthState.device_id == Device.device_id
    ).options(load_only(
        Device.device_id, Device.name, Device.last_failed_at, Device.reachable, Device.discovery_last_seen,
    )).order_by(Device.name, Device.device_id)
    result: list[RadioSummary] = []
    events = recent_events(db, current)
    for device, row in db.execute(radios):
        checks = dict.fromkeys(PLANES, "UNKNOWN")
        # Device.last_seen and reachable default to "now" and True on insert.
        # Neither alone proves a successful connection.
        seen = aware_utc(device.discovery_last_seen) if device.discovery_last_seen else None
        failed = aware_utc(device.last_failed_at) if device.last_failed_at else None
        read = aware_utc(row.observed_at) if row is not None and row.reason else None
        if seen and seen > current:
            seen = None
        if read and read <= current and (
            row.reason.startswith(("AUTHORITATIVE_", "RADIO_")) or row.reason == "NO_PLAYBACK_PROGRESS"
        ):
            seen = max(seen or read, read)
        observed = max((t for t in (seen, failed, read) if t and t <= current), default=None)
        if failed and cutoff <= failed <= current and (not seen or failed >= seen):
            checks["network"] = "WARN" if device.reachable else "ERROR"
        elif seen and cutoff <= seen <= current:
            checks["network"] = "OK"
        # A failed poll can retain the previous provider. Never present that
        # as current or confuse a missing reply with stopped playback.
        if read and cutoff <= read <= current and not (failed and read < failed <= current) and row.reason not in {
            "NO_AUTHORITATIVE_RADIO_READBACK", "UNKNOWN_RADIO_PLAYER_STATE",
        }:
            source = _playback_checks(row, checks)
            if row.reason == "AUTHORITATIVE_INVALID_SOURCE":
                _invalid_source(db, row, checks)
            elif source:
                since = aware_utc(row.since)
                meta = metadata.get(device.device_id)
                if meta and meta.updated_at and aware_utc(meta.updated_at) >= since and source in {
                    (meta.source or "").upper(), (meta.provider or "").upper()
                }:
                    checks["metadata"] = "WARN" if meta.stale else "OK"
                report = reports.get((device.device_id, source))
                if (device.device_id, source) in linked_alerts:
                    checks["reporting"] = "UNKNOWN"
                if report and report.id not in historical and aware_utc(report.updated_at) >= since:
                    if report.state in {"SUCCESS", "RECOVERED"}:
                        checks["reporting"] = "OK"
                    elif report.state in {"RETRY_WAIT", "DEGRADED", "FAILED"}:
                        checks["reporting"] = "WARN"
        status = next((s for s in ("ERROR", "WARN", "OK") if s in checks.values()), "UNKNOWN")
        if status == "UNKNOWN":
            cause = "STALE" if observed and observed < cutoff else "NO_DATA"
        elif status == "OK":
            cause = "NONE"
        else:
            cause = next(key.upper() for key in PLANES if checks[key] == status)
        result.append(RadioSummary(
            recent=events.get(device.device_id, {}),
            device_id=device.device_id, name=device.name, observed_at=observed.isoformat() if observed else None,
            checks=checks, status=status, cause=cause,
        ))
    return result
