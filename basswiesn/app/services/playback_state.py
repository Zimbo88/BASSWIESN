"""Canonical confirmed-playback rule and conservative history lifecycle."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from sqlalchemy import LargeBinary, cast
from sqlalchemy.orm import Session, load_only

from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import Device, PlayHistory, Station, utc_now
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services.history_projection import HistoryRow
from basswiesn.app.services.playback_identity import (
    apply_identity, clean_station_name, normalize_station_name, resolve_playback_identity,
)


INACTIVE_SOURCES = {"", "STANDBY", "INVALID_SOURCE", "SOURCE_DISCONNECTED"}
INACTIVE_STATES = {
    "", "STOP_STATE", "PAUSE_STATE", "STANDBY", "INVALID_SOURCE",
    "SOURCE_DISCONNECTED", "BUFFERING_STATE", "ERROR_STATE",
}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def is_confirmed_playing(
    *,
    reachable: bool,
    current_source: str | None,
    playback_state: str | None,
    play_status: str | None = None,
    state_observed_at: datetime | None,
    now: datetime | None = None,
    stale_after_seconds: int = 360,
    manual_stop: bool = False,
    timed_out: bool = False,
    zone_removed: bool = False,
) -> bool:
    """Return true only for a fresh, successful Bose PLAY_STATE observation."""

    now = _aware(now or utc_now())
    observed = _aware(state_observed_at)
    source = str(current_source or "").strip().upper()
    status = str(play_status or playback_state or "").strip().upper()
    if not reachable or manual_stop or timed_out or zone_removed:
        return False
    if observed is None or now is None or observed > now + timedelta(seconds=5):
        return False
    if (now - observed).total_seconds() > max(1, stale_after_seconds):
        return False
    if source in INACTIVE_SOURCES or status in INACTIVE_STATES:
        return False
    return status == "PLAY_STATE"


def safe_session_end(
    row: PlayHistory,
    *,
    transition_at: datetime | None = None,
    device_last_seen: datetime | None = None,
) -> datetime:
    """Choose the last defensible playback instant, never the late query time."""

    if not readable_times(row) or (started := _aware(row.started_at)) is None:
        raise ValueError("unreadable history timestamps")
    candidates = (
        _aware(getattr(row, "last_confirmed_playing_at", None)),
        _aware(transition_at),
        _aware(device_last_seen),
        started,
    )
    chosen = next((item for item in candidates if item is not None and item >= started), started)
    return chosen.astimezone(UTC)


def _open_sessions(db: Session, device_id: str) -> list[PlayHistory]:
    # Keep unreadable rows intact. A later real poll must start its own
    # session, not repair the timestamp by overwriting the old observation.
    rows = (db.query(PlayHistory)
            .filter(PlayHistory.device_id == device_id, PlayHistory.ended_at.is_(None))
            .order_by(PlayHistory.started_at.desc(), PlayHistory.id.desc()))
    return [row for row in rows if readable_times(row)]


def close_open_sessions(
    db: Session,
    device_id: str,
    *,
    reason: str,
    transition_at: datetime | None = None,
    device_last_seen: datetime | None = None,
) -> int:
    rows = _open_sessions(db, device_id)
    for row in rows:
        row.ended_at = safe_session_end(row, transition_at=transition_at, device_last_seen=device_last_seen)
        row.end_reason = reason[:64]
    return len(rows)


def confirm_playback_session(
    db: Session,
    device: Device,
    *,
    observed_at: datetime,
    source: str,
    station_id: int | None = None,
    station_name: str = "",
    stream_url: str = "",
    trigger: str = "live_state",
    trigger_type: str = "station",
    internal_event: bool = False,
    source_type: str | None = None,
    zone_master_id: str = "",
    zone_member_ids: str = "",
    preset_button: int | None = None,
    preset_name: str = "",
    volume: int | None = None,
    source_account: str = "",
    content_item_name: str = "",
) -> PlayHistory:
    """Refresh one open session or atomically replace stale/duplicate sessions."""

    observed_at = _aware(observed_at) or utc_now()
    open_rows = _open_sessions(db, device.device_id)
    current = open_rows[0] if open_rows else None
    for duplicate in open_rows[1:]:
        duplicate.ended_at = safe_session_end(duplicate, device_last_seen=device.last_seen)
        duplicate.end_reason = "duplicate_open_session"
    if current is not None and str(current.source or "").upper() != str(source or "").upper():
        current.ended_at = safe_session_end(current, transition_at=observed_at, device_last_seen=device.last_seen)
        current.end_reason = "source_changed"
        current = None
    if current is not None and str(source or "").upper() in {
        "LOCAL_INTERNET_RADIO", "INTERNET_RADIO", "TUNEIN", "RADIO_BROWSER",
    }:
        observed_identity = resolve_playback_identity(
            db, station_id=station_id, station_name=station_name,
            stream_url=stream_url, source=source, source_account=source_account,
            content_item_name=content_item_name, device_id=device.device_id,
            preset_button=preset_button, internal_event=internal_event, is_confirmed=True,
        )
        if current.station_id is not None and observed_identity.station_id is not None:
            station_changed = current.station_id != observed_identity.station_id
        else:
            previous_name = clean_station_name(current.station_display_name or current.station_name)
            station_changed = bool(
                previous_name and int(current.identity_confidence or 0) >= 70
                and observed_identity.identity_confidence >= 70
                and normalize_station_name(previous_name) != observed_identity.station_name_normalized
            )
        if station_changed:
            # A station change need not pass through STOP or a different source
            # family. Do not attribute the new station's hours to the old one.
            # Missing/weak labels and track changes on AirPlay are not evidence
            # of a station change. End at the old last confirmed observation.
            current.ended_at = safe_session_end(current, transition_at=observed_at, device_last_seen=device.last_seen)
            current.end_reason = "station_changed"
            current = None
    if current is None:
        station = db.query(Station).filter(Station.id == station_id).one_or_none() if station_id else None
        identity = resolve_playback_identity(
            db,
            station_id=station_id,
            station_name=station_name or (station.name if station else ""),
            stream_url=stream_url or (station.stream_url if station else ""),
            source=source,
            source_account=source_account,
            content_item_name=content_item_name,
            device_id=device.device_id,
            preset_button=preset_button,
            internal_event=internal_event or bool(getattr(station, "internal", False)),
            is_confirmed=True,
        )
        current = PlayHistory(
            device_id=device.device_id, device_name=device.name, device_ip=device.ip_address,
            station_id=station_id, station_name=station_name or (station.name if station else ""),
            stream_url=stream_url or (station.stream_url if station else ""), source=source,
            source_account=source_account, content_item_name=content_item_name,
            source_type=source_type or source, trigger=trigger, trigger_type=trigger_type,
            zone_master_id=zone_master_id, zone_member_ids=zone_member_ids,
            preset_button=preset_button, preset_name=preset_name, volume=volume,
            internal_event=internal_event or bool(getattr(station, "internal", False)),
            started_at=observed_at, last_confirmed_playing_at=observed_at,
            is_confirmed=True,
        )
        apply_identity(current, identity)
        db.add(current)
        db.flush()
    else:
        current.last_confirmed_playing_at = observed_at
        if station_id and not current.station_id:
            current.station_id = station_id
        if station_name and not clean_station_name(current.station_name):
            current.station_name = station_name
        if stream_url and not current.stream_url:
            current.stream_url = stream_url
        if source_account and not getattr(current, "source_account", ""):
            current.source_account = source_account
        if content_item_name and not getattr(current, "content_item_name", ""):
            current.content_item_name = content_item_name
        if (
            not clean_station_name(getattr(current, "station_display_name", ""))
            or int(getattr(current, "identity_confidence", 0) or 0) < 50
        ):
            apply_identity(current, resolve_playback_identity(
                db,
                station_id=current.station_id,
                station_name=current.station_name,
                stream_url=current.stream_url,
                source=current.source,
                source_account=getattr(current, "source_account", ""),
                content_item_name=getattr(current, "content_item_name", ""),
                device_id=current.device_id,
                preset_button=getattr(current, "preset_button", None),
                internal_event=bool(getattr(current, "internal_event", False)),
                is_confirmed=True,
            ))
    return current


class PlaybackTimes(NamedTuple):
    """Same duration evidence for projected read-only rows and full ORM records."""
    started_at: datetime
    ended_at: datetime | None
    last_confirmed_playing_at: datetime | None


def conservative_duration_seconds(row: HistoryRow | PlaybackTimes, *, now: datetime | None = None,
                                  poll_tolerance_seconds: int = 360) -> int:
    if not readable_times(row) or (start := _aware(row.started_at)) is None:
        return 0
    return measured_seconds(row, start=start, now=now, tolerance=poll_tolerance_seconds)


def measured_seconds(row: HistoryRow | PlaybackTimes, *, start: datetime, now: datetime | None,
                     tolerance: int) -> int:
    """Reuse the already validated, UTC-aware start in streaming reports."""
    if row.ended_at is not None:
        end = _aware(row.ended_at) or start
    else:
        confirmed = _aware(row.last_confirmed_playing_at) or start
        end = _aware(now or utc_now()) or confirmed
        # Avoid overflowing the datetime range before clipping to now.
        if (end - confirmed).total_seconds() > max(0, tolerance):
            end = confirmed + timedelta(seconds=max(0, tolerance))
    return max(0, int((end - start).total_seconds()))


def reconcile_open_play_history(db: Session) -> int:
    """Close readable pre-boot rows; preserve damaged evidence for inspection."""

    pending = db.query(PlayHistory).filter(PlayHistory.ended_at.is_(None))
    candidates = pending.options(load_only(
        PlayHistory.device_id, PlayHistory.started_at, PlayHistory.ended_at, PlayHistory.last_confirmed_playing_at,
    )).all()
    rows = [row for row in candidates if readable_times(row)]
    if skipped := len(candidates) - len(rows):
        write_masterlog("play_history_unreadable_timestamps", skipped=skipped)
    if not rows:
        return 0
    # This optional hint must not make startup depend on decoding the whole
    # device record. SQLite may contain a non-date or non-UTF8 legacy value.
    seen: dict[str, datetime] = {}
    observations = db.query(Device.device_id, cast(Device.last_seen, LargeBinary)).filter(
        Device.device_id.in_(pending.with_entities(PlayHistory.device_id))
    )
    for identity, stamp in observations:
        if stamp:
            try:
                # SQLite drops offsets when SQLAlchemy persists ended_at.
                # Convert legacy offset values before they can add hours.
                value = datetime.fromisoformat(stamp.decode("ascii"))
                seen[identity] = value.astimezone(UTC) if value.tzinfo else value
            except (ValueError, OverflowError):
                continue
    for row in rows:
        row.ended_at = safe_session_end(row, device_last_seen=seen.get(row.device_id))
        row.end_reason = "startup_reconciliation"
    db.commit()
    return len(rows)
