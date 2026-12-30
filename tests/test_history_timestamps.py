"""Bad SQLite dates must never become evidence of playback or block other rooms."""
from datetime import UTC, datetime, timedelta
import json
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as database
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, PlayHistory, Station
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.services.history_read import recent_history
from basswiesn.app.services.history_reports import observed_session
from basswiesn.app.services.lab_listening import intervals
from basswiesn.app.services.playback_state import (
    close_open_sessions, confirm_playback_session, reconcile_open_play_history,
)
from basswiesn.app.services.playback_statistics import playback_statistics


pytestmark = pytest.mark.integration
START = datetime(2026, 1, 12, 12, tzinfo=UTC)
NOW = START + timedelta(minutes=5)


def damaged(db):
    return db.connection().exec_driver_sql(
        "SELECT id, typeof(started_at), hex(started_at), typeof(last_confirmed_playing_at), "
        "hex(last_confirmed_playing_at), typeof(ended_at), hex(ended_at), end_reason, "
        "is_confirmed, success, station_name FROM play_history WHERE id <= 6 ORDER BY id"
    ).all()


@pytest.fixture
def mixed():
    with database.SessionLocal() as db:
        db.add(Device(device_id="ROOM", ip_address="192.0.2.42", last_seen=NOW))
        db.add_all(PlayHistory(id=i, device_id="ROOM", station_name="Damaged",
                               started_at=START, last_confirmed_playing_at=NOW)
                   for i in range(1, 7))
        db.add(PlayHistory(id=7, device_id="ROOM", station_name="Healthy", started_at=START))
        db.flush()
        sql = db.connection().exec_driver_sql
        sql("UPDATE play_history SET started_at='private-bad-date' WHERE id=1")
        sql("UPDATE play_history SET last_confirmed_playing_at=CAST(X'FF' AS TEXT) WHERE id=2")
        sql("UPDATE play_history SET started_at='2026-02-30 12:00:00' WHERE id=3")
        sql("UPDATE play_history SET last_confirmed_playing_at=20260112 WHERE id=4")
        sql("UPDATE play_history SET started_at=CAST(started_at AS BLOB) WHERE id=5")
        sql("UPDATE play_history SET ended_at='not-an-end' WHERE id=6")
        sql("UPDATE play_history SET last_confirmed_playing_at='2026-01-12T14:00:18+02:00' WHERE id=7")
        db.commit()
        return damaged(db)


def test_web_boot_preserves_damaged_rows_and_only_closes_readable_siblings(mixed, tmp_path):
    with TestClient(create_web_app(background_tasks=False)) as client:
        for internal in ("true", "false"):
            result = client.get(f"/api/play-history?include_internal={internal}&limit=1")
            assert result.status_code == 200
            row, = result.json()
            assert (row["id"], row["duration_seconds"], row["end_reason"]) == (
                7, 18, "startup_reconciliation",
            )
        assert client.get("/api/stats/playback").json()["lifetime"]["total_seconds"] == 18
        assert client.post("/api/play-history/start", json={"device_id": "ROOM"}).json()["opened"] is False
        for identity in (1, 6):
            rejected = client.post(f"/api/play-history/{identity}/stop")
            assert rejected.status_code == 409
            assert rejected.json()["detail"]["code"] == "HISTORY_OBSERVATION_REQUIRED"
    with database.SessionLocal() as db:
        assert reconcile_open_play_history(db) == 0
        assert damaged(db) == mixed
    log = (tmp_path / "logs/master.log").read_text()
    events = [json.loads(line) for line in log.splitlines()]
    assert any(e["event"] == "play_history_unreadable_timestamps" and e["skipped"] == 5 for e in events)
    assert "private-bad-date" not in log


def test_followup_polls_refresh_and_close_only_real_observations(mixed):
    with database.SessionLocal() as db:
        assert reconcile_open_play_history(db) == 1
        device = db.query(Device).one()
        assert observed_session(db, device, now=NOW) is None
        first = confirm_playback_session(db, device, observed_at=NOW, source="AIRPLAY", station_name="New")
        db.commit()
        second = confirm_playback_session(db, device, observed_at=NOW + timedelta(seconds=12), source="AIRPLAY")
        assert first.id == second.id > 7
        db.commit()
        assert close_open_sessions(db, device.device_id, reason="offline") == 1
        db.commit()
        assert close_open_sessions(db, device.device_id, reason="offline") == 0
        assert second.ended_at - second.started_at == timedelta(seconds=12)
        assert damaged(db) == mixed


@pytest.mark.parametrize("stamp", [
    "2026-01-12", "2026-01-12\x0012:00:00", "0001-01-01T00:00:00+01:00",
])
def test_missing_clock_bad_separator_and_overflow_never_claim_a_recent_station(stamp):
    with database.SessionLocal() as db:
        db.add(Station(id=42, name="Radio", stream_url="https://example.invalid/radio"))
        db.add(PlayHistory(device_id="ROOM", station_id=42, last_confirmed_playing_at=NOW))
        db.flush()
        db.connection().exec_driver_sql("UPDATE play_history SET started_at=?", (stamp,))
        db.commit()
        assert reconcile_open_play_history(db) == 0
        assert CatalogRepository(db).recent_stations() == []
        assert db.connection().exec_driver_sql("SELECT started_at, ended_at FROM play_history").one() == (stamp, None)


@pytest.mark.parametrize("with_orm", [False, True])
def test_damaged_rows_are_neither_listening_time_nor_a_limit_on_readable_rows(mixed, with_orm):
    with database.SessionLocal() as db:
        if with_orm:
            row = db.get(PlayHistory, 7)
            row.volume = 9
        report = playback_statistics(db, NOW, ZoneInfo("UTC"))
        assert report["lifetime"]["total_plays"] == 1
        assert report["active"] == []
        if with_orm:
            assert report["by_device"][0]["volume_last"] == 9
            assert row in db.dirty
        for internal in (True, False):
            recent = recent_history(db, limit=1, include_internal=internal)
            assert [item["id"] for item in recent] == [7]
        windows = intervals(db, "ROOM", start=int(START.timestamp()), end=int(NOW.timestamp()), now=NOW, limit=10)
        assert [window.station for window in windows] == ["Healthy"]
        assert damaged(db) == mixed
