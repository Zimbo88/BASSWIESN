"""Time offsets of first visible notices, not evidence of a shared cause."""

from datetime import UTC, datetime, timedelta
import json

from basswiesn.app.services.playback_notice_series import Event, Interval, summarize_notices


def _at(seconds: int) -> datetime:
    return datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)


def _stall(seconds: int) -> Event:
    return _at(seconds), "PLAYBACK", "PLAYBACK_STALLED"


_INTERVALS: list[Interval] = [(_at(i), _at(i + 900)) for i in (0, 1000, 2000)]


def test_series_breaks_do_not_create_more_listening_intervals() -> None:
    events = [
        _stall(0), _stall(1), (_at(5), "PLAYBACK", "PLAYBACK_PLAYING"),
        _stall(10), _stall(800),
    ]
    one = summarize_notices(events, _INTERVALS, intervals_truncated=False)
    assert one["event_count"] == 4 and one["recurrences"] == []

    # All later series in interval 1 must leave its first offset of zero intact.
    result = summarize_notices(events + [_stall(1300), _stall(2150)], _INTERVALS, intervals_truncated=False)
    assert result["recurrences"] == [{
        "domain": "PLAYBACK", "code": "PLAYBACK_STALLED", "intervals": 3,
        "min_offset_seconds": 0, "max_offset_seconds": 300,
    }]


def test_first_offsets_must_all_fit_before_rounding_to_seconds() -> None:
    # Adjacent pairs fit; the overall range exceeds five minutes by 1 µs.
    outlier = (_at(2300) + timedelta(microseconds=1), "PLAYBACK", "PLAYBACK_STALLED")
    events = [_stall(0), _stall(299), _stall(1150), outlier]
    assert summarize_notices(events, _INTERVALS, intervals_truncated=False)["recurrences"] == []


def test_ambiguous_boundaries_overlaps_and_unassigned_notices_do_not_count() -> None:
    intervals = [(_at(0), _at(600)), (_at(600), _at(1200)), (_at(1100), _at(1500))]
    events = [_stall(600), _stall(620), _stall(1150), _stall(1501)]
    result = summarize_notices(events, intervals, intervals_truncated=False)
    assert result["unassigned"] == 3 and result["recurrences"] == []
    result = summarize_notices([_stall(10), *events], intervals, intervals_truncated=False)
    assert result["recurrences"] == [{
        "domain": "PLAYBACK", "code": "PLAYBACK_STALLED", "intervals": 2,
        "min_offset_seconds": 10, "max_offset_seconds": 20,
    }]


def test_truncated_listening_history_prevents_any_comparison() -> None:
    result = summarize_notices([_stall(12), _stall(1012)], _INTERVALS, intervals_truncated=True)
    assert result["unassigned"] == 2 and result["recurrences"] == []
    assert summarize_notices([], [], intervals_truncated=False)["recurrences"] == []


def test_comparison_is_per_allowlisted_pair_and_contains_only_aggregates() -> None:
    events: list[Event] = [
        _stall(1), (_at(2), "PROVIDER", "PROVIDER_DEGRADED"),
        (_at(3), "PROVIDER", "PROVIDER_FAILED"), (_at(4), "PROVIDER", "private-message"),
        (_at(1001), "PLAYBACK", "PLAYBACK_FAILED"), (_at(1002), "PROVIDER", "PROVIDER_FAILED"),
        (_at(1003), "PLAYBACK", "PROVIDER_DEGRADED"), (_at(1004), "PROVIDER", "private-message"),
        (_at(2005), "PLAYBACK", "PLAYBACK_FAILED"),
    ]
    result = summarize_notices(events, list(reversed(_INTERVALS)), intervals_truncated=False)
    assert json.loads(json.dumps(result["recurrences"])) == [
        {"domain": "PLAYBACK", "code": "PLAYBACK_FAILED", "intervals": 2,
         "min_offset_seconds": 1, "max_offset_seconds": 5},
        {"domain": "PROVIDER", "code": "PROVIDER_FAILED", "intervals": 2,
         "min_offset_seconds": 2, "max_offset_seconds": 3},
    ]
