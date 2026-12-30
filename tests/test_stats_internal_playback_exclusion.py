from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, PlayHistory


def test_playback_stats_exclude_internal_events_but_count_user_playback():
    db = app_db.SessionLocal()
    db.add(Device(device_id="STATS1", name="Stats", ip_address="192.0.2.30", model="SoundTouch Test"))
    start = datetime.now(UTC) - timedelta(minutes=10)
    rows = [
        PlayHistory(device_id="STATS1", device_name="Stats", station_name="User Radio", started_at=start, ended_at=start + timedelta(minutes=5), trigger_type="manual", source_type="LOCAL_INTERNET_RADIO"),
        PlayHistory(device_id="STATS1", device_name="Stats", started_at=start, ended_at=start + timedelta(hours=1), trigger_type="keepalive_internal", source_type="keepalive_internal", internal_event=True),
        PlayHistory(device_id="STATS1", device_name="Stats", started_at=start, ended_at=start + timedelta(hours=1), trigger_type="setup_activation", source_type="setup_activation"),
        PlayHistory(device_id="STATS1", device_name="Stats", started_at=start, ended_at=start + timedelta(hours=1), trigger_type="manual", source_type="STANDBY"),
        PlayHistory(device_id="STATS1", device_name="Stats", station_display_name="Unbekannter Sender", started_at=start, ended_at=start + timedelta(minutes=5), trigger_type="station", source_type="LOCAL_INTERNET_RADIO"),
    ]
    db.add_all(rows)
    db.commit()
    db.close()

    with TestClient(create_web_app()) as client:
        stats = client.get("/api/stats/playback").json()

    assert stats["lifetime"]["total_plays"] == 1
    assert stats["lifetime"]["total_seconds"] == 5 * 60
    assert stats["lifetime"]["internal_events_excluded"] == 4
    assert stats["by_device"][0]["seconds"] == 5 * 60


def test_timer_counts_attempts_separately_from_observed_playback(monkeypatch):
    import asyncio

    from basswiesn.app.routers import api

    now = datetime(2026, 4, 18, 12, tzinfo=UTC)
    monkeypatch.setattr(api, "utc_now", lambda: now)

    def timer(minutes_ago, **kwargs):
        start = now - timedelta(minutes=minutes_ago)
        return PlayHistory(
            device_id="TIMER", trigger="scheduler", trigger_type="timer", station_name="Example",
            started_at=start, ended_at=start + timedelta(minutes=5), **kwargs,
        )

    with app_db.SessionLocal() as db:
        db.add_all([
            timer(60, end_reason="manual_pause"),
            timer(40, success=0, error_message="SOURCE_UNAVAILABLE"),
            timer(30, success=0, error_message="PLAYBACK_PENDING_READBACK"),
            timer(20, success=0, internal_event=True),
            timer(10, success=0, is_confirmed=False),
            timer(5, success=0, is_internal=True),
        ])
        db.commit()
        stats = asyncio.run(api.playback_stats(db=db, timezone="UTC"))

    assert stats["timer"] == {
        "plays": 1, "seconds": 300, "successes": 1, "failures": 1, "pending": 1,
        "attempts": 3, "success_rate_percent": 50.0,
    }
    assert stats["today"] == {"starts": 1, "stops": 1, "errors": 1}
    assert stats["by_device"][0]["failures"] == 1
    assert stats["by_station"][0]["plays"] == 1
    assert stats["lifetime"]["total_seconds"] == 300
    assert stats["lifetime"]["total_plays"] == 1


def test_stop_counts_on_end_day_and_only_for_observed_transitions(monkeypatch):
    import asyncio

    from basswiesn.app.routers import api

    now = datetime(2026, 2, 1, 0, 15, tzinfo=UTC)
    monkeypatch.setattr(api, "utc_now", lambda: now)
    with app_db.SessionLocal() as db:
        for reason in ("manual_stop", "manual_pause", "offline", "station_changed", "startup_reconciliation"):
            db.add(PlayHistory(
                device_id=reason, station_name="Example", started_at=now - timedelta(hours=2),
                ended_at=now - timedelta(minutes=30), end_reason=reason,
            ))
        db.commit()
        local = asyncio.run(api.playback_stats(db=db, timezone="Europe/Berlin"))
        utc = asyncio.run(api.playback_stats(db=db, timezone="UTC"))
    assert local["today"] == {"starts": 0, "stops": 2, "errors": 0}
    assert utc["today"] == {"starts": 0, "stops": 0, "errors": 0}


import pytest as _pytest_marker
pytestmark = _pytest_marker.mark.integration
