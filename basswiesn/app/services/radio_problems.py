"""Local history only. Never infer the contents of the physical display."""
from __future__ import annotations

from datetime import datetime
import json
from typing import Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, load_only

from basswiesn.app.models import Device, DeviceActionJournal, DiagnosticEvent, PlaybackHealthState
from basswiesn.app.repositories.research_state_repository import aware_utc
from basswiesn.app.services.protected_devices import is_protected_device
from basswiesn.app.services.station_playback import TimedReadbackPhase, TimedSourceClass

Issue = Literal["source", "provider", "stream", "unreachable", "readback", "group", "metadata",
                "playback", "reporting", "generic"]
Severity = Literal["warning", "error"]


class AirPlayReadback(BaseModel):
    phase: TimedReadbackPhase
    source: TimedSourceClass


class Problem(BaseModel):
    device_id: str
    device_name: str
    occurred_at: datetime
    code: str
    severity: Severity
    issue: Issue
    airplay_readback: AirPlayReadback | None = None


class ProblemHistory(BaseModel):
    items: list[Problem]


# The health reducers also record negative observations at INFO. Do not
# promote UNKNOWN, an expired title in standby, or a missing report to an
# audio failure. Only allow-listed codes, never free text, cross into the UI.
_SIGNALS: dict[str, tuple[Issue, Severity]] = {
    "INVALID_SOURCE_OBSERVED": ("source", "error"),
    "PROVIDER_SOURCE_INVALID": ("source", "error"),
    "PROVIDER_UNAVAILABLE": ("provider", "error"),
    # A degraded health probe does not establish an outage.
    "PROVIDER_DEGRADED": ("generic", "warning"),
    "STREAM_UNREACHABLE": ("stream", "error"),
    "STREAM_UNSUPPORTED": ("stream", "error"),
    "PLAYBACK_FAILED": ("playback", "error"),
    "RECOVERY_FAILED": ("generic", "error"),
    "METADATA_INGEST_FAILED": ("metadata", "warning"),
    "REPORT_DEGRADED": ("reporting", "warning"),
    "RADIO_UNREACHABLE": ("unreachable", "error"),
    "DEVICE_OFFLINE": ("unreachable", "warning"),
}
_FAILURES = ("DIVERGED", "READBACK_MISMATCH", "AIRPLAY_SOURCE_RECONCILIATION")


def _recorded_observation(row: DeviceActionJournal) -> dict[str, object]:
    try:
        data = json.loads(row.readback) if isinstance(row.readback, str) and len(row.readback) <= 8192 else None
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _airplay_details(cause: dict[str, object]) -> AirPlayReadback | None:
    try:
        return AirPlayReadback.model_validate({
            "phase": cause.get("readback_phase"), "source": cause.get("source_class"),
        }, strict=True)
    except ValidationError:
        return None


def _action_issue(row: DeviceActionJournal) -> tuple[str, Issue, AirPlayReadback | None]:
    if row.action == "airplay_pilot" and row.phase == "AIRPLAY_SOURCE_RECONCILIATION":
        # A restore error can hide the original playback failure. Only a
        # field-specific readback can distinguish source from volume/mute.
        cause = _recorded_observation(row).get("original_failure")
        if (isinstance(cause, dict) and cause.get("error_code") == "STATION_READBACK_MISMATCH"
                and cause.get("changed_fields") == ["source"]):
            return "AIRPLAY_SOURCE_MISMATCH", "source", _airplay_details(cause)
        return "AIRPLAY_SOURCE_RECONCILIATION", "readback", None
    if row.action in {"zone_create", "zone_add", "zone_clear", "zone_remove"}:
        return "ZONE_READBACK_MISMATCH", "group", None
    if row.error_category == "STATION_READBACK_MISMATCH":
        if row.action == "station_playback" and row.trigger == "explicit_airplay_test":
            details = _airplay_details(_recorded_observation(row))
            if details is not None:
                return "AIRPLAY_SOURCE_MISMATCH", "source", details
        return "STATION_READBACK_MISMATCH", "readback", None
    return "READBACK_MISMATCH", "readback", None


def _room_history(db: Session, device: Device, since: datetime) -> list[Problem]:
    result: list[Problem] = []
    seen: set[tuple[datetime, Issue]] = set()

    def add(when: datetime, code: str, issue: Issue, severity: Severity,
            readback: AirPlayReadback | None = None) -> None:
        timestamp = aware_utc(when)
        if (timestamp, issue) in seen:
            return
        seen.add((timestamp, issue))
        result.append(Problem(device_id=device.device_id, device_name=device.name or device.model,
                              occurred_at=timestamp, code=code, severity=severity, issue=issue,
                              airplay_readback=readback))

    event = DiagnosticEvent
    health = PlaybackHealthState
    failed_at = aware_utc(device.last_failed_at) if not device.reachable and device.last_failed_at else None
    # The first missed standby poll records a transition. Later retries only
    # advance last_failed_at. Match that exact transition, not any old outage.
    signals = (db.query(event.occurred_at, event.code, event.severity, health.since)
               .outerjoin(health, and_(
                   health.device_id == event.device_id, health.since == event.occurred_at,
                   health.state == "FAILED", health.reason == "NO_AUTHORITATIVE_RADIO_READBACK",
                   event.domain == "NETWORK", event.code == "RADIO_UNREACHABLE",
               ))
               .filter(event.device_id == device.device_id, event.occurred_at >= since,
                       or_(event.severity.in_(("WARNING", "WARN", "ERROR", "CRITICAL")),
                           event.code.in_(tuple(_SIGNALS))))
               .order_by(event.occurred_at.desc(), event.id.desc()).limit(50))
    for when, code, level, outage_start in signals:
        if outage_start and failed_at and aware_utc(device.last_seen) < aware_utc(outage_start) <= failed_at:
            failed_at = None
        severity: Severity = "error" if level in {"ERROR", "CRITICAL"} else "warning"
        issue: Issue = "generic"
        if code in _SIGNALS:
            issue, minimum = _SIGNALS[code]
            if minimum == "error":
                severity = minimum
        else:
            code = "RADIO_EVENT"
        add(when, code, issue, severity)

    log = DeviceActionJournal
    actions = (db.query(log).options(load_only(
                   log.ts, log.action, log.phase, log.error_category, log.readback, log.trigger))
               .filter(log.device_id == device.device_id, log.ts >= since, log.phase.in_(_FAILURES),
                       log.verified.is_(False)).order_by(log.ts.desc(), log.id.desc()).limit(50))
    # The outer AirPlay job and nested station change have separate backup
    # IDs. Pair only the immediately preceding matching operation in this room.
    # Both original records stay available in the journal.
    source_failure: datetime | None = None
    for entry in actions:
        key, kind, readback = _action_issue(entry)
        if (key in ("STATION_READBACK_MISMATCH", "AIRPLAY_SOURCE_MISMATCH") and entry.action == "station_playback"
                and entry.trigger == "explicit_airplay_test" and source_failure is not None
                and 0 <= (source_failure - entry.ts).total_seconds() <= 1):
            source_failure = None
            continue
        source_failure = entry.ts if key == "AIRPLAY_SOURCE_MISMATCH" and entry.action == "airplay_pilot" else None
        add(entry.ts, key, kind, "error", readback)

    if failed_at and failed_at >= since:
        add(failed_at, "RADIO_UNREACHABLE", "unreachable", "error")
    # A single failed selection is frequently recorded by several reducers
    # at the same instant. Prefer the actual observation to the umbrella error.
    specific = {row.occurred_at for row in result if row.issue == "source"}
    return [row for row in result if row.code != "PLAYBACK_FAILED" or row.occurred_at not in specific]


def problem_history(db: Session, since: datetime) -> ProblemHistory:
    rooms = db.query(Device).options(load_only(
        Device.device_id, Device.name, Device.model, Device.ip_address, Device.reachable,
        Device.last_seen, Device.last_failed_at,
    )).order_by(Device.id).all()
    history = [item for room in rooms if not is_protected_device(room) for item in _room_history(db, room, since)]
    history.sort(key=lambda item: item.occurred_at, reverse=True)
    return ProblemHistory(items=history[:100])
