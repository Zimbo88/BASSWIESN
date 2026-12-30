"""Compare the read-only statistics cursor with the full history objects."""
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, insert, select

from basswiesn.app import db as database
from basswiesn.app.models import Device, PlayHistory, Station
from basswiesn.app.services.playback_statistics import HISTORY_BATCH, PlaybackReport, playback_statistics


pytestmark = pytest.mark.unit
NOW = datetime(2026, 1, 1, 0, 15, tzinfo=UTC)
ZONE = ZoneInfo("Europe/Berlin")


def test_mixed_history_matches_full_objects_including_equal_start_times():
    common = dict(device_id="ROOM", device_name="Old room", device_ip="192.0.2.5",
                  station_name="Radio", started_at=NOW - timedelta(minutes=90),
                  ended_at=NOW - timedelta(minutes=60), volume=12)
    with database.SessionLocal() as db:
        db.add(Device(device_id="ROOM", name="New room", ip_address="192.0.2.7"))
        db.add(Station(id=42, name="Current station", stream_url="https://example.invalid/radio"))
        db.execute(insert(PlayHistory), [common | changes for changes in [
            {"station_id": 42, "end_reason": "manual_stop"},
            {"station_name": "", "preset_button": 3, "preset_name": "Morning"},
            {"source_account": "https://example.invalid/radio", "end_reason": "Invalid!"},
            {"device_id": "OLD", "station_display_name": "München", "volume": None},
            {"device_id": "OPEN", "ended_at": None, "last_confirmed_playing_at": NOW - timedelta(minutes=70)},
            {"trigger_type": "timer", "success": 0, "error_message": "PLAYBACK_PENDING_READBACK"},
            {"trigger_type": "timer", "success": 0, "error_message": "FAILED"},
            {"trigger_type": "timer", "ended_at": NOW + timedelta(days=1)},
            {"started_at": NOW + timedelta(seconds=1)},
            {"started_at": NOW - timedelta(minutes=59), "volume": None},
            {"is_confirmed": False}, {"is_internal": True}, {"source_type": "standby"},
            {"trigger": "pause"}, {"internal_event": True, "ended_at": None},
            *[{"trigger_type": "preset", "preset_button": 2, "content_item_name": "Morning"}
              for _ in range(HISTORY_BATCH)],
            {"station_name": "Latest", "volume": 0},
        ]])
        db.commit()
    with database.SessionLocal() as db:
        reference = PlaybackReport(db, NOW, ZONE)
        for row in db.scalars(select(PlayHistory).order_by(PlayHistory.started_at.desc(), PlayHistory.id.desc())):
            reference.add(row)
        expected = reference.result()
    with database.SessionLocal() as db:
        # Guard the memory/CPU property without a machine-specific time limit.
        loaded_history = []

        @event.listens_for(db, "loaded_as_persistent")
        def loaded(session, instance):
            if isinstance(instance, PlayHistory):
                loaded_history.append(instance.id)

        actual = playback_statistics(db, NOW, ZONE)
        assert not loaded_history
        assert not db.new and not db.dirty
    assert actual == expected
    assert actual["timer"]["pending"] == actual["timer"]["failures"] == 1
    assert actual["by_device"][0]["volume_last"] == 0
    assert actual["listening"]["periods"]["all"]["open_sessions"] == 1


def test_existing_session_sees_its_pending_history_edits_without_flushing():
    with database.SessionLocal() as db:
        row = PlayHistory(device_id="ROOM", station_name="Persisted", started_at=NOW - timedelta(minutes=2),
                          ended_at=NOW)
        db.add(row)
        db.commit()
        db.refresh(row)
        row.station_name = "Edited"
        row.ended_at = NOW - timedelta(minutes=1)
        actual = playback_statistics(db, NOW, ZONE)
        assert actual["lifetime"]["total_seconds"] == 60
        assert actual["by_station"][0]["station"] == "Edited"
        assert row in db.dirty
        assert db.scalar(select(PlayHistory.station_name)) == "Persisted"
