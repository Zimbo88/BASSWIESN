"""One definition of playback evidence for the room diary and LAB CSV."""
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import NamedTuple

from sqlalchemy import bindparam, func, select
from sqlalchemy.orm import Query, Session

from basswiesn.app.models import PlayHistory
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services.listening_stats import aware, observed_interval
from basswiesn.app.services.playback_state import PlaybackTimes


_INTERNAL = (
    "standby", "keepalive_internal", "maintenance_internal", "setup_activation",
    "six_hour_refresh", "background_probe", "background_maintenance",
)
_LISTENING_FILTERS = (
    PlayHistory.success == 1, PlayHistory.is_confirmed.is_(True),
    PlayHistory.is_internal.is_(False), PlayHistory.internal_event.is_(False),
    func.lower(PlayHistory.source).not_in(_INTERNAL),
    func.lower(PlayHistory.source_type).not_in(_INTERNAL),
    func.lower(PlayHistory.trigger).not_in((*_INTERNAL, "stop", "pause", "stop_pause")),
    func.lower(PlayHistory.trigger_type).not_in(_INTERNAL),
)
_NEWEST_FIRST = (PlayHistory.started_at.desc(), PlayHistory.id.desc())

# Reuse the statement, never a room's data. The device/start index can still
# visit many older sessions; check the window before the four text filters.
_INTERVAL_ROWS = select(
    PlayHistory.started_at, PlayHistory.ended_at, PlayHistory.last_confirmed_playing_at,
    PlayHistory.station_display_name, PlayHistory.station_name, PlayHistory.source, PlayHistory.id,
    PlayHistory.end_reason,
).where(
    PlayHistory.started_at < bindparam("window_end"),
    PlayHistory.ended_at.is_(None) | (PlayHistory.ended_at > bindparam("window_start")),
    PlayHistory.device_id == bindparam("room"),
    *_LISTENING_FILTERS,
).order_by(*_NEWEST_FIRST).limit(bindparam("max_rows")).execution_options(yield_per=128)


def history_query(db: Session, device_id: str) -> Query[PlayHistory]:
    return db.query(PlayHistory).filter(
        PlayHistory.device_id == device_id, *_LISTENING_FILTERS,
    ).order_by(*_NEWEST_FIRST)


class ListeningWindow(NamedTuple):
    begin: int
    end: int
    raw_end: int
    display_name: str
    station: str
    source: str
    end_reason: str


class HistoryLimit(ValueError):
    """The diary must narrow its query. CSV can still mark a partial export."""


def intervals(db: Session, identity: str, *, start: int, end: int, now: datetime,
              limit: int, visible_ends_only: bool = False) -> Iterator[ListeningWindow]:
    """Newest first. Touch only the report columns, not URLs or ContentItems."""
    boundary = datetime.fromtimestamp(start, UTC)
    window_end = datetime.fromtimestamp(end, UTC)
    next_start = end
    end_limit = min(aware(now), window_end)
    with db.execute(_INTERVAL_ROWS, {
        "room": identity, "window_start": boundary, "window_end": window_end, "max_rows": limit + 1,
    }) as rows:
        for index, row in enumerate(rows):
            if index >= limit:
                raise HistoryLimit("DIARY_NARROW")
            started, ended, confirmed, display, name, source, row_id, reason = row
            times = PlaybackTimes(started, ended, confirmed)
            if not readable_times(times):
                continue
            if ended is None and (confirmed is None or not aware(started) <= aware(confirmed) <= now):
                continue
            left, right = observed_interval(times, now=now, tolerance=360)
            if left < boundary and next_start > start and left < right:
                # A newer session ending before the boundary was filtered out of
                # this window. It still supersedes any stale earlier session.
                if right <= boundary or history_query(db, identity).with_entities(PlayHistory.id).filter(
                    (PlayHistory.started_at > started) |
                    ((PlayHistory.started_at == started) & (PlayHistory.id > row_id)),
                    PlayHistory.ended_at > PlayHistory.started_at, PlayHistory.ended_at <= boundary,
                ).first() is not None:
                    break
            begin, raw_end = max(start, int(left.timestamp())), min(end, int(right.timestamp()))
            if begin >= raw_end:
                continue
            # The raw overlap is needed to prevent ambiguous attribution of a song.
            # A completely superseded row has no duration but may still be ambiguous.
            finish = min(raw_end, next_start)
            # A clipped excerpt doesn't explain why the full session ended.
            # Compare actual timestamps before rounding to whole seconds. CSV
            # retains the original reason, including for clipped excerpts.
            if visible_ends_only and (ended is None or aware(ended) > end_limit):
                reason = ""
            yield ListeningWindow(begin, finish, raw_end, display, name, source, reason)
            if begin < finish:
                next_start = begin
                end_limit = left
