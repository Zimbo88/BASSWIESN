"""Read-only listening summaries over confirmed, bounded history intervals."""
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TypedDict
from zoneinfo import ZoneInfo

from basswiesn.app.models import PlayHistory
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services.history_projection import HistoryRow
from basswiesn.app.services.playback_state import PlaybackTimes, measured_seconds


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def observed_interval(row: HistoryRow | PlaybackTimes, *, now: datetime, tolerance: int) -> tuple[datetime, datetime]:
    start = aware(row.started_at)
    seconds = measured_seconds(row, start=start, now=now, tolerance=tolerance)
    # Neither malformed future timestamps nor a future end grow the counters.
    return start, max(start, min(now, start + timedelta(seconds=seconds)))


def overlap_seconds(start: datetime, end: datetime, boundary: datetime) -> int:
    return max(0, int((end - max(start, boundary)).total_seconds()))


_STOP_REASONS = frozenset({
    "manual_stop", "manual_pause", "timer_stop", "stop_state", "pause_state", "standby",
})


@dataclass(slots=True)
class PlaybackOutcomes:
    """Keep attempts apart from listening time and from unverified client reports."""

    midnight: datetime
    now: datetime
    plays: int = 0
    starts: int = 0
    stops: int = 0
    errors: int = 0
    failures: dict[str, int] = field(default_factory=dict)
    timer_failures: int = 0
    timer_pending: int = 0

    def observe(self, row: HistoryRow, *, timer: bool) -> bool:
        """Return whether a non-internal, confirmed row may contribute listening time."""
        started = aware(row.started_at)
        if started > self.now:
            return False
        if not row.success:
            if row.error_message == "PLAYBACK_PENDING_READBACK":
                self.timer_pending += int(timer)
                return False
            self.errors += int(started >= self.midnight)
            self.timer_failures += int(timer)
            key = row.device_id or "unknown"
            self.failures[key] = self.failures.get(key, 0) + 1
            return False
        self.plays += 1
        self.starts += int(started >= self.midnight)
        # A session may cross midnight. Loss of contact, source changes and
        # startup reconciliation also close rows but are not observed stops.
        if row.ended_at is not None and row.end_reason in _STOP_REASONS:
            ended = aware(row.ended_at)
            self.stops += int(started <= ended <= self.now and ended >= self.midnight)
        return True

    def timer_stats(self, successes: int, seconds: int) -> dict[str, int | float]:
        settled = successes + self.timer_failures
        return {
            "plays": successes, "successes": successes, "seconds": seconds,
            "failures": self.timer_failures, "pending": self.timer_pending,
            "attempts": settled + self.timer_pending,
            "success_rate_percent": round(100 * successes / settled, 1) if settled else 0,
        }


class _Bucket(TypedDict):
    name: str
    seconds: int
    sessions: int


@dataclass(slots=True)
class _Window:
    boundary: datetime
    seconds: int = 0
    sessions: int = 0
    open_sessions: int = 0
    endings: dict[str, int] = field(default_factory=dict)
    devices: dict[str, _Bucket] = field(default_factory=dict)
    stations: dict[str, _Bucket] = field(default_factory=dict)

    def result(self) -> dict[str, object]:
        return {
            "seconds": self.seconds, "sessions": self.sessions,
            "window_start_utc": self.boundary.isoformat(),
            "open_sessions": self.open_sessions, "observed_end_reasons": self.endings,
            "by_device": sorted(self.devices.values(), key=lambda item: item["seconds"], reverse=True),
            "by_station": sorted(self.stations.values(), key=lambda item: item["seconds"], reverse=True),
        }


class ListeningPeriods:
    """Accumulate each measured interval once, without retaining session rows."""

    def __init__(self, *, now: datetime, timezone_name: str) -> None:
        self.now = aware(now)
        zone = ZoneInfo(timezone_name)
        self.timezone_name = zone.key
        # Local midnight can be 23 or 25 hours from the next one. Rolling
        # periods are elapsed UTC time, even across a daylight-saving change.
        midnight = self.now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        self.windows = {
            "today": _Window(midnight.astimezone(UTC)),
            "7d": _Window(self.now - timedelta(days=7)),
            "30d": _Window(self.now - timedelta(days=30)),
            "all": _Window(datetime.min.replace(tzinfo=UTC)),
        }

    def add(
        self, row: HistoryRow, start: datetime, end: datetime, *, device_name: str, station_name: str,
    ) -> None:
        if end <= start:
            return
        ended = aware(row.ended_at) if row.ended_at is not None else None
        reason = str(row.end_reason or "unknown")
        if not re.fullmatch(r"[a-z_]{1,64}", reason):
            reason = "unknown"
        for window in self.windows.values():
            if end <= window.boundary:
                continue
            duration = overlap_seconds(start, end, window.boundary)
            if not duration:
                continue
            window.sessions += 1
            window.seconds += duration
            if ended is None:
                window.open_sessions += 1
            elif window.boundary <= ended <= self.now:
                window.endings[reason] = window.endings.get(reason, 0) + 1
            for buckets, identity, label in (
                (window.devices, row.device_id, device_name or row.device_name or row.device_id),
                (window.stations, station_name, station_name),
            ):
                bucket = buckets.setdefault(identity, {"name": label, "seconds": 0, "sessions": 0})
                bucket["seconds"] += duration
                bucket["sessions"] += 1

    def result(self) -> dict[str, object]:
        return {
            "timezone": self.timezone_name, "scope": "CONFIRMED_HISTORY_INTERVALS",
            "rolling_periods_are_elapsed_days": True, "end_reason_is_cause_proof": False,
            "duration_is_estimate": True, "audible_output_verified": False,
            "generated_at": self.now.isoformat(),
            "periods": {key: window.result() for key, window in self.windows.items()},
        }


def listening_summary(
    rows: Iterable[PlayHistory], *, now: datetime, tolerance: int, device_names: Mapping[str, str],
    station_names: Mapping[int, str], timezone_name: str = "UTC",
) -> dict[str, object]:
    periods = ListeningPeriods(now=now, timezone_name=timezone_name)
    for row in rows:
        if not readable_times(row):
            continue
        start, end = observed_interval(row, now=periods.now, tolerance=tolerance)
        if end > start:
            periods.add(row, start, end, device_name=device_names.get(row.device_id, ""),
                        station_name=station_names[row.id])
    return periods.result()
