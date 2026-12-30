"""Conservative LAB rehearsal for two already-authorized rooms.

Only inspect stored observations for those two devices. A plausible pairing
still needs live identity, stream, zone and target-audio checks. This is
neither a command payload nor a transferable authorization.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, PlaybackHealthState, PlaybackState, PlayHistory, RuntimeState, Station
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services.orion import ORION_STATION_PATH, decode_orion_data
from basswiesn.app.services.playback_observations import parse_iso

MAX_AGE = timedelta(seconds=120)
LOCAL = "LOCAL_INTERNET_RADIO"
PLAYING = {"PLAY_STATE", "PLAYING"}
STOPPED = {"STANDBY", "STOP_STATE", "STOPPED"}
BUSY = PLAYING | {"BUFFERING_STATE", "BUFFERING", "PAUSE_STATE", "PAUSED"}

Missing = Literal["UNKNOWN", "STALE", "OFFLINE"]
Source = Missing | Literal["LOCAL_RADIO", "NOT_PLAYING", "UNSUPPORTED", "STATION_UNCONFIRMED"]
Target = Missing | Literal["IDLE", "IN_USE"]
Group = Literal["UNKNOWN", "SOURCE_HINT", "TARGET_HINT", "BOTH_HINT"]
Status = Literal["LIVE_CHECK_REQUIRED", "INCOMPLETE", "BLOCKED"]


class RoomTransferPreview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    status: Status
    source: Source
    target: Target
    group: Group
    volume_policy: Literal["KEEP_TARGET"] = "KEEP_TARGET"
    live_check_required: Literal[True] = True
    executable: Literal[False] = False
    radio_contacted: Literal[False] = False


@dataclass(frozen=True)
class _Observation:
    at: datetime
    source: str
    status: str
    location: str = ""
    track: str = ""
    artist: str = ""


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _age(when: datetime | None, now: datetime) -> Missing | None:
    if when is None or _aware(when) > now:
        return "UNKNOWN"
    return "STALE" if now - _aware(when) > MAX_AGE else None


def _object(raw: str) -> dict[str, object] | None:
    if len(raw) > 65536:
        return None
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _observe(db: Session, device: Device, now: datetime) -> _Observation | Missing:
    identity = device.device_id
    return observe_saved(
        device, now, db.scalar(select(PlaybackState).filter_by(device_id=identity)),
        db.scalar(select(RuntimeState).filter_by(key=f"device:{identity}:runtime_state")),
        db.scalar(select(PlaybackHealthState).filter_by(device_id=identity)),
    )


def observe_saved(
    device: Device, now: datetime, row: PlaybackState | None, runtime: RuntimeState | None,
    health: PlaybackHealthState | None,
) -> _Observation | Missing:
    """Same evidence for a pair of rooms and the batched dashboard. No I/O."""
    if not device.reachable:
        return _age(device.last_failed_at, now) or "OFFLINE"
    missing = _age(device.last_seen, now)
    if missing:
        return missing
    if device.last_failed_at and _aware(device.last_failed_at) >= _aware(device.last_seen):
        return "UNKNOWN"

    track = artist = ""
    if runtime and (not row or _aware(runtime.updated_at) >= _aware(row.updated_at)):
        # Discovery/backoff can refresh the container timestamp without a
        # playback read. Never promote an old heartbeat or a pending selection.
        data = _object(runtime.value)
        if not data or data.get("playback_pending"):
            return "UNKNOWN"
        heartbeat = data.get("playback_keepalive")
        item = data.get("selected_content_item", {})
        if not isinstance(heartbeat, dict) or not isinstance(item, dict):
            return "UNKNOWN"
        at = parse_iso(heartbeat.get("last_heartbeat_at"))
        if not at or heartbeat.get("consecutive_failures") or heartbeat.get("last_error"):
            return "UNKNOWN"
        if at > _aware(runtime.updated_at) or _aware(runtime.updated_at) > now:
            return "UNKNOWN"
        source = data.get("current_source")
        status = data.get("playback_state")
        # A newer non-poll write may have changed just the current selection.
        if heartbeat.get("last_source", source) != source or heartbeat.get("paused"):
            return "UNKNOWN"
        if "playing" in heartbeat and heartbeat["playing"] is not (isinstance(status, str) and status in PLAYING):
            return "UNKNOWN"
        playing = data.get("now_playing")
        if isinstance(playing, dict) and playing.get("playStatus", status) == status:
            title = playing.get("track", playing.get("title"))
            performer = playing.get("artist")
            track = title if isinstance(title, str) else ""
            artist = performer if isinstance(performer, str) else ""
    elif row:
        at = _aware(row.updated_at)
        item = _object(row.content_item_json or "{}")
        if item is None or row.source_account:
            return "UNKNOWN"
        source, status = row.source, row.status
    else:
        return "UNKNOWN"
    location = item.get("location", "")
    if not isinstance(source, str) or not isinstance(status, str) or not isinstance(location, str):
        return "UNKNOWN"
    if item.get("source", source) != source or item.get("sourceAccount"):
        return "UNKNOWN"
    if source == LOCAL and item.get("type", "stationurl") != "stationurl":
        return "UNKNOWN"
    missing = _age(at, now)
    if missing:
        return missing
    if health and _aware(health.observed_at) >= at:
        if _aware(health.observed_at) > now:
            return "UNKNOWN"
        if status in PLAYING and (
            health.state != "PLAYING" or health.stream_alive is False or health.source_valid is False
        ):
            return "UNKNOWN"
        if source == "STANDBY" and health.state != "STOPPED":
            return "UNKNOWN"
    return _Observation(at, source, status, location, track, artist)


def _open(db: Session, device: Device) -> list[PlayHistory]:
    # Two open rows already make the station ambiguous; never scan closed history.
    return list(db.scalars(select(PlayHistory).filter_by(
        device_id=device.device_id, ended_at=None
    ).order_by(PlayHistory.started_at.desc(), PlayHistory.id.desc()).limit(2)))


def station_location_matches(location: str, station: Station) -> bool:
    # Stored ContentItems normally carry an Orion descriptor, not the stream
    # URL itself. Compare its media fields locally; never follow either URL.
    if location == station.stream_url:
        return True
    try:
        url = urlsplit(location)
        if (
            url.scheme != "http" or not url.hostname or url.username is not None or not url.port
            or url.path != ORION_STATION_PATH or url.fragment
        ):
            return False
        values = parse_qs(url.query, strict_parsing=True, max_num_fields=1).get("data")
        if not values:
            return False
        info = decode_orion_data(values[0])
        return (
            info.get("streamUrl") == station.stream_url
            and info.get("streamUrlResolved", "") == station.stream_url_resolved
            and info.get("name") == station.name
        )
    except (ValueError, RecursionError):
        return False


def confirmed_session(row: PlayHistory, seen: _Observation, now: datetime) -> bool:
    """A session must still be open, recent and tied to this observed source."""
    confirmed = row.last_confirmed_playing_at
    return bool(
        readable_times(row) and confirmed and not _age(confirmed, now)
        and _aware(row.started_at) <= min(_aware(confirmed), seen.at)
        and not row.ended_at and row.is_confirmed and row.success == 1
        and not row.is_internal and not row.internal_event and row.source == seen.source
        and not row.end_reason
    )


def station_evidence(
    station: Station | None, seen: _Observation | Missing, rows: list[PlayHistory], now: datetime
) -> Source:
    if isinstance(seen, str):
        return seen
    if seen.status not in PLAYING:
        return "NOT_PLAYING" if seen.status in STOPPED | BUSY or seen.source == "STANDBY" else "UNKNOWN"
    if not seen.source or seen.source in {"STANDBY", "UNKNOWN", "INVALID_SOURCE"}:
        return "UNKNOWN"
    if seen.source != LOCAL:
        return "UNSUPPORTED"
    if len(rows) != 1:
        return "STATION_UNCONFIRMED"
    row = rows[0]
    if (
        not confirmed_session(row, seen, now) or not row.station_id or row.source_type != LOCAL
        or row.source_account
    ):
        return "STATION_UNCONFIRMED"
    if (
        not station or station.id != row.station_id or station.internal or station.lab_only or station.provider != LOCAL
        # A physical preset can leave the Orion descriptor in both slots.
        # It must match the observation exactly AND decode to this station.
        or (station.stream_url != row.stream_url and (not seen.location or seen.location != row.stream_url))
        or (seen.location and not station_location_matches(seen.location, station))
    ):
        return "STATION_UNCONFIRMED"
    # Syntax only. No URL lookup, media probe, or assertion of live content.
    try:
        url = urlsplit(station.stream_url)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None or url.port == 0:
            return "STATION_UNCONFIRMED"
    except ValueError:
        return "STATION_UNCONFIRMED"
    return "LOCAL_RADIO"


def _target(seen: _Observation | Missing, rows: list[PlayHistory]) -> Target:
    if isinstance(seen, str):
        return seen
    if seen.status in BUSY:
        return "IN_USE"
    if rows:
        return "UNKNOWN"  # An open session conflicts with a supposedly idle room.
    if seen.source == "STANDBY" and seen.status in STOPPED | {""}:
        return "IDLE"
    return "UNKNOWN"


def _group(source: list[PlayHistory], target: list[PlayHistory]) -> Group:
    # A missing zone hint never proves either device is standalone.
    a = any(row.zone_master_id or row.zone_member_ids for row in source)
    b = any(row.zone_master_id or row.zone_member_ids for row in target)
    if a and b:
        return "BOTH_HINT"
    if a:
        return "SOURCE_HINT"
    return "TARGET_HINT" if b else "UNKNOWN"


def room_transfer_preview(
    db: Session, source: Device, target: Device, *, now: datetime | None = None
) -> RoomTransferPreview:
    """Call only after LAB and protection checks for both distinct devices."""
    now = _aware(now or datetime.now(UTC))
    with db.no_autoflush:
        a, b = _open(db, source), _open(db, target)
        station = db.get(Station, a[0].station_id) if len(a) == 1 and a[0].station_id else None
        origin = station_evidence(station, _observe(db, source, now), a, now)
        destination = _target(_observe(db, target, now), b)
        group = _group(a, b)
    status: Status = "INCOMPLETE"
    if (
        group != "UNKNOWN" or origin in {"OFFLINE", "NOT_PLAYING", "UNSUPPORTED"}
        or destination in {"OFFLINE", "IN_USE"}
    ):
        status = "BLOCKED"
    elif origin == "LOCAL_RADIO" and destination == "IDLE":
        status = "LIVE_CHECK_REQUIRED"
    return RoomTransferPreview(status=status, source=origin, target=destination, group=group)
