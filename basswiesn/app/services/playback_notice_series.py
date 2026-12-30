"""Time correlation, not causation. Inputs are ordered, per-device UTC projections."""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta


# Some state transitions are recorded as INFO. Neither severity alone nor
# arbitrary diagnostic strings describe which subsystem actually changed.
_NOTICES = {
    "PLAYBACK": {
        "INACTIVITY_RESTRICTION_EXPIRED", "INVALID_SOURCE_OBSERVED",
        "RADIO_INACTIVITY_EXPIRED", "RADIO_ACCOUNT_SUSPENDED", "PROVIDER_AUDIO_WITHHELD",
        "PLAYBACK_STALLED", "PLAYBACK_FAILED",
    },
    "METADATA": {"METADATA_STALE"},
    "PROVIDER": {
        "PROVIDER_FAILED", "PROVIDER_DEGRADED", "PROVIDER_SOURCE_INVALID",
        "PROVIDER_SERVICE_UNAVAILABLE", "PROVIDER_AUTH_REFRESH_REQUIRED",
    },
    "REPORTING": {"REPORT_FAILED", "REPORT_DEGRADED", "REPORT_RETRY_WAIT"},
}
_BREAKS = {
    "PLAYBACK": {
        "PLAYBACK_STOPPED", "PLAYBACK_PAUSED", "PLAYBACK_PLAYING", "PLAYBACK_STARTING",
    },
    "METADATA": {"METADATA_UPDATED"},
    "PROVIDER": {"PROVIDER_HEALTHY"},
    "REPORTING": {"REPORT_OK", "REPORT_SUCCESS", "REPORT_RECOVERED"},
}
MAX_GAP = timedelta(minutes=5)
Event = tuple[datetime, str, str]
Interval = tuple[datetime, datetime]


@dataclass
class _Series:
    domain: str
    code: str
    first_at: datetime
    last_at: datetime
    offset_seconds: int | None
    count: int = 1


def has_notices(events: list[Event]) -> bool:
    return any(code in _NOTICES.get(domain, ()) for _, domain, code in events)


def summarize_notices(
    events: list[Event], intervals: list[Interval], *, intervals_truncated: bool,
) -> dict[str, object]:
    """Keep ambiguous observations separate, even at a shared end/start instant."""
    series: list[_Series] = []
    active: dict[str, _Series] = {}
    first_offsets: dict[tuple[str, str], dict[int, timedelta]] = {}
    previous: int | None = None
    unassigned = 0
    for at, domain, code in events:
        if code in _BREAKS.get(domain, ()):
            active.pop(domain, None)
            continue
        if code not in _NOTICES.get(domain, ()):
            continue
        matches = [] if intervals_truncated else [
            i for i, (start, end) in enumerate(intervals) if start <= at <= end
        ]
        index = matches[0] if len(matches) == 1 else None
        if index is None or index != previous:
            active.clear()
        previous = index
        current = active.get(domain)
        if (current and current.code == code and at - current.last_at <= MAX_GAP
                and not any(i != index and start <= at and end >= current.last_at
                            for i, (start, end) in enumerate(intervals))):
            current.last_at = at
            current.count += 1
            continue
        offset = None
        if index is None:
            unassigned += 1
        else:
            elapsed = at - intervals[index][0]
            offset = int(elapsed.total_seconds())
            # Events are chronological. A recovery, gap or code change can
            # start another series but not another listening interval.
            first_offsets.setdefault((domain, code), {}).setdefault(index, elapsed)
        entry = _Series(domain, code, at, at, offset)
        series.append(entry)
        if index is not None:
            active[domain] = entry

    recurrences = []
    for (domain, code), offsets in sorted(first_offsets.items()):
        if len(offsets) < 2:
            continue
        earliest, latest = min(offsets.values()), max(offsets.values())
        # Compare the entire spread before rounding for display. Do not
        # cherry-pick nearby pairs when another first observation differs.
        if latest - earliest <= MAX_GAP:
            recurrences.append({
                "domain": domain, "code": code, "intervals": len(offsets),
                "min_offset_seconds": int(earliest.total_seconds()),
                "max_offset_seconds": int(latest.total_seconds()),
            })

    return {
        "event_count": sum(group.count for group in series),
        "unassigned": unassigned,
        "intervals_truncated": intervals_truncated,
        "max_gap_seconds": int(MAX_GAP.total_seconds()),
        "series": [asdict(group) for group in reversed(series)],
        "recurrences": recurrences,
    }
