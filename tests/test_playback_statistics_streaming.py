"""Exercise repeated station runs, real calendar boundaries and independent event evidence."""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import insert

from basswiesn.app import db as database
from basswiesn.app.models import PlayHistory
from basswiesn.app.services import history_read
from basswiesn.app.services.history_projection import HistoryIdentityProjection
from basswiesn.app.services.listening_stats import overlap_seconds
from basswiesn.app.services.playback_statistics import HISTORY_BATCH, Calendar, PlaybackReport, playback_statistics

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("signal", [{"station_id": 12}, {"preset_button": 4}, {"stream_url": "radio:example"}])
def test_playback_filter_skips_name_cleanup_when_another_signal_is_present(monkeypatch, signal):
    def unexpected_cleanup(_):
        pytest.fail("A known selection needs no name normalization to establish eligibility")

    monkeypatch.setattr(history_read, "clean_station_name", unexpected_cleanup)
    row = PlayHistory(is_confirmed=True, trigger_type="manual", device_name="Room", **signal)
    assert history_read.user_playback_attempt(row)
    assert history_read.user_playback_attempt(row, allow_unresolved_active=True)
    row.trigger_type = "unsupported"
    assert not history_read.user_playback_attempt(row, allow_unresolved_active=True)


def test_history_only_context_and_name_fallback_still_require_a_user_trigger():
    row = PlayHistory(is_confirmed=True, trigger_type="manual", stream_url="  ",
                      station_display_name="Unknown", station_name="Unbekannter Sender", device_name="Room")
    assert not history_read.user_playback_attempt(row)
    assert history_read.user_playback_attempt(row, allow_unresolved_active=True)
    row.station_name = "Example FM"
    assert history_read.user_playback_attempt(row)
    row.trigger = "pause"
    assert not history_read.user_playback_attempt(row, allow_unresolved_active=True)


def test_repeated_station_does_not_repeat_resolution_or_hide_per_play_evidence(monkeypatch):
    now = datetime(2026, 10, 25, 4, tzinfo=UTC)
    reads = []
    original = HistoryIdentityProjection.resolve

    def counted(self, row):
        reads.append((row.device_id, row.station_display_name))
        return original(self, row)

    monkeypatch.setattr(HistoryIdentityProjection, "resolve", counted)
    batch = HISTORY_BATCH
    with database.SessionLocal() as db:
        # Distinct time, volume, trigger and reason do not change identity.
        # Neither an unsuccessful start nor a probe may contribute to totals.
        db.execute(insert(PlayHistory), [
            {"device_id": "ROOM", "station_display_name": "A" if i < batch * 3 else "B",
             "started_at": now - timedelta(minutes=i + 1), "ended_at": now - timedelta(minutes=i),
             "trigger_type": "timer" if i % 2 else "manual", "volume": i % 10, "success": int(i != 1),
             "internal_event": i == 2, "end_reason": "standby" if i % 2 else "source_changed"}
            for i in range(batch * 4)
        ])
        db.commit()
        result = playback_statistics(db, now, ZoneInfo("Europe/Berlin"))
        assert not db.new and not db.dirty
    assert result["lifetime"] == {
        "total_plays": batch * 4 - 2,
        "total_seconds": (batch * 4 - 2) * 60,
        "internal_events_excluded": 2,
    }
    assert result["timer"]["failures"] == 1
    assert result["timer"]["successes"] == batch * 2 - 1
    assert result["by_device"][0]["volume_last"] == 0
    assert result["listening"]["periods"]["today"]["seconds"] == (6 * 60 - 2) * 60
    assert [(item["station"], item["plays"]) for item in result["by_station"]] == [
        ("A", batch * 3 - 2), ("B", batch),
    ]
    assert reads == [("ROOM", "A"), ("ROOM", "B")]


def test_fallback_names_and_expired_identity_columns_do_not_reuse_the_previous_station():
    now = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
    with database.SessionLocal() as db:
        rows = [PlayHistory(device_id="ROOM", preset_button=2, preset_name=name,
                            started_at=now - timedelta(minutes=index + 1), ended_at=now - timedelta(minutes=index))
                for index, name in enumerate(("Morning", "News", "Weather", "Morning"))]
        db.add_all(rows)
        db.commit()
        for row in rows:
            db.refresh(row)
        db.expire(rows[2], ["preset_name"])
        report = PlaybackReport(db, now, ZoneInfo("UTC"))
        for row in rows:
            report.add(row)
        actual = report.result()
    assert {item["station"]: item["seconds"] for item in actual["by_station"]} == {
        "Morning": 120, "News": 60, "Weather": 60,
    }


@pytest.mark.parametrize("zone_name", ["Europe/Berlin", "Australia/Lord_Howe", "Asia/Kathmandu", "America/New_York"])
def test_periods_match_utc_overlap_for_historical_and_boundary_sessions(zone_name):
    zone = ZoneInfo(zone_name)
    now = datetime(2026, 10, 25, 6, 30, tzinfo=UTC)
    calendar = Calendar(now, zone)
    reference = Counter()
    years = Counter()
    starts = Counter()
    for boundary in calendar.boundaries.values():
        for offset in (-86400, -60, -1, 0, 1, 60):
            start = boundary + timedelta(seconds=offset, microseconds=500000)
            end = start + timedelta(seconds=60)
            calendar.add(start, end, 60)
            starts[start.astimezone(zone).year] += 1
            reference["lifetime"] += 60
            for key, since in calendar.boundaries.items():
                reference[key] += overlap_seconds(start, end, since)
            last_year = end.astimezone(zone).year
            carry = overlap_seconds(start, end, datetime(last_year, 1, 1, tzinfo=zone).astimezone(UTC))
            years[last_year] += carry
            years[start.astimezone(zone).year] += 60 - carry
    assert calendar.seconds == reference
    assert calendar.yearly() == [{"year": year, "plays": starts[year], "seconds": years[year]}
                                 for year in sorted(years, reverse=True)]
