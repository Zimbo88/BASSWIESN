import csv
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, PlayHistory
from basswiesn.app.services import lab_diary, lab_listening, lab_workbench

pytestmark = pytest.mark.integration
NOW = datetime(2030, 5, 15, 15, tzinfo=UTC)


def _track(name, start, end=None, confirmed=None):
    return PlayHistory(
        device_id="DESK", station_name=name, source="RADIO",
        started_at=NOW + timedelta(seconds=start),
        ended_at=NOW + timedelta(seconds=end) if end is not None else None,
        last_confirmed_playing_at=NOW+timedelta(seconds=confirmed) if confirmed is not None else None,
    )


def _export(db):
    output, truncated = lab_workbench.listening_csv(db, "DESK", now=NOW, days=1)
    return list(csv.DictReader(StringIO(output))), truncated


def test_overlaps_and_unconfirmed_open_rows_agree_with_diary():
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="DESK", name="Desk"))
        db.add_all([
            _track("First", -1200, -450), _track("Second", -600, -300),
            _track("No heartbeat", -280), _track("From the future", -275, confirmed=25),
            _track("Prior heartbeat", -251, confirmed=-270), _track("Current", -200, confirmed=-20),
        ])
        db.commit()
        diary = lab_diary.report(db, now=NOW, period="week", device_id="DESK")
        rows, limited = _export(db)
        assert not limited and diary["seconds"] == 1100
        assert [(r["station"], r["estimated_seconds_in_window"]) for r in rows] == [
            ("Current","200"), ("Second","300"), ("First","600")
        ]
        assert rows[2]["observed_end_utc"] == rows[1]["start_utc"]
        assert sum(int(r["estimated_seconds_in_window"]) for r in rows) == diary["seconds"]
        assert all(r["audible_output_verified"] == "false" for r in rows)


def test_later_station_ending_exactly_at_cutoff_supersedes_stale_session():
    with app_db.SessionLocal() as db:
        db.add_all([_track("Old", -87000, -86100), _track("Later", -86500, -86400)])
        db.commit()
        assert _export(db) == ([],False)


def test_csv_is_truncated_at_its_bound_even_with_hidden_rows(monkeypatch):
    monkeypatch.setattr(lab_workbench, "HISTORY_LIMIT", 2)
    with app_db.SessionLocal() as db:
        db.add_all([_track("A", -40, -30), _track("B", -25, -20), _track("C", -10)])
        db.commit()
        rows, limited = _export(db)
        assert limited
        assert [row["station"] for row in rows] == ["B"]
        assert rows[0]["export_truncated"] == "true"


def test_interleaved_intervals_keep_their_own_room_bounds_and_limit():
    now = int(NOW.timestamp())
    with app_db.SessionLocal() as db:
        desk = _track("Desk", -100, -80)
        office = [_track("Earlier", -65, -55), _track("Later", -45, -35)]
        for row in office:
            row.device_id = "OFFICE"
        db.add_all([desk, _track("Recent", -75, -60), *office])
        db.commit()

        first = lab_listening.intervals(db, "DESK", start=now - 90, end=now - 70, now=NOW, limit=2)
        second = lab_listening.intervals(db, "OFFICE", start=now - 70, end=now, now=NOW, limit=1)
        newer = next(first)
        assert (newer.station, newer.end) == ("Recent", now - 70)
        assert next(second).station == "Later"
        with pytest.raises(lab_listening.HistoryLimit):
            next(second)
        older, = first
        assert (older.station, older.begin, older.end) == ("Desk", now - 90, now - 80)

        desk.station_name = "Changed"
        db.commit()
        fresh = lab_listening.intervals(db, "DESK", start=now - 100, end=now - 75, now=NOW, limit=1)
        assert [row.station for row in fresh] == ["Changed"]


def test_interval_and_workbench_filters_agree_before_limiting_and_break_ties_by_id():
    hidden = (
        ("source", "STANDBY"), ("source_type", "Keepalive_Internal"),
        ("trigger", "Stop_Pause"), ("trigger_type", "Background_Probe"),
        ("internal_event", True), ("is_internal", True), ("is_confirmed", False), ("success", 0),
    )
    with app_db.SessionLocal() as db:
        db.add_all([_track("First", -120, -30), _track("Second", -120, -60)])
        for key, value in hidden:
            row = _track("Invisible", -20, -10)
            setattr(row, key, value)
            db.add(row)
        db.commit()
        history = lab_listening.history_query(db, "DESK").all()
        assert [row.station_name for row in history] == ["Second", "First"]
        end = int(NOW.timestamp())
        rows = lab_listening.intervals(db, "DESK", start=end - 180, end=end, now=NOW, limit=2)
        assert [(row.station, row.end - row.begin) for row in rows] == [("Second", 60), ("First", 0)]
