"""Characterize persisted projections independently of network transports."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from basswiesn.app import db as app_db
from basswiesn.app.db.settings import compare_and_set, find_setting
from basswiesn.app.models import (
    ConfigBackup,
    Device,
    DiagnosticEvent,
    MultiroomScenario,
    PlayHistory,
    Preset,
    PresetMutation,
    RequestLog,
    RuntimeState,
    ScheduledAction,
    Setting,
    Station,
    TelemetryEvent,
)
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.repositories.diagnostics import DiagnosticsRepository
from basswiesn.app.repositories.media import MediaRepository
from basswiesn.app.repositories.multiroom import MultiroomRepository
from basswiesn.app.repositories.runtime_state import RuntimeRepository
from basswiesn.app.routers import (
    airplay_bridge,
    devices,
    lab_workbench,
    multiroom,
    research_state,
    stations_presets,
)

pytestmark = pytest.mark.integration


def test_reference_slots_keep_missing_stations_without_per_slot_queries():
    with app_db.SessionLocal() as db:
        db.add(Station(id=10, name="Stored", stream_url="https://example.invalid/radio"))
        db.add_all([
            Preset(device_id="ONE", button=4, station_id=11),
            Preset(device_id="ONE", button=3, station_id=10),
            Preset(device_id="ONE", button=1),
            Preset(device_id="TWO", button=2, station_id=10),
        ])
        db.commit()
        statements = []
        connection = db.connection()

        def capture(conn, cursor, statement, params, context, many):
            statements.append(statement)

        event.listen(connection, "before_cursor_execute", capture)
        try:
            snapshot = MediaRepository(db).reference_slots("ONE")
            assert [(slot.button, station.name if station else None) for slot, station in snapshot] == [
                (1, None), (3, "Stored"), (4, None),
            ]
        finally:
            event.remove(connection, "before_cursor_execute", capture)
        assert len(statements) == 1


def test_playlist_edits_use_existing_identity_and_can_be_rolled_back():
    with app_db.SessionLocal() as db:
        repo = MediaRepository(db)
        first = repo.playlist_for_edit("Home")
        first.uri = "first"
        db.commit()
        edit = repo.playlist_for_edit("Home")
        assert first is edit
        edit.uri = "second"
        assert repo.delete_playlists() == 1
        db.rollback()
        assert [row.uri for row in repo.playlists()] == ["first"]


def test_device_lists_preserve_distinct_tiebreaks(monkeypatch):
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="ROOM-B", name="Room", ip_address="192.0.2.2"),
            Device(device_id="ROOM-A", name="Room", ip_address="192.0.2.3"),
        ])
        db.flush()
        monkeypatch.setattr(airplay_bridge, "bridge_status", lambda rows: [row.device_id for row in rows])
        assert airplay_bridge.status(db) == ["ROOM-A", "ROOM-B"]
        assert [row["id"] for row in lab_workbench.devices(db)["devices"]] == ["ROOM-B", "ROOM-A"]


def test_catalog_visibility_needs_lab_and_explicit_opt_in():
    with app_db.SessionLocal() as db:
        normal = Station(id=1, name="Normal", stream_url="a")
        local = Station(id=2, name="Internal", stream_url="b", internal=True, provider_station_id="1")
        db.add_all([normal, local, Station(name="Lab", stream_url="c", lab_only=True)])
        db.flush()
        assert [x["name"] for x in asyncio.run(stations_presets.stations(True, db))] == ["Normal"]
        db.add(Setting(key="lab_mode", value="true"))
        db.flush()
        assert [x["name"] for x in asyncio.run(stations_presets.stations(False, db))] == ["Normal"]
        assert [x["name"] for x in asyncio.run(stations_presets.stations(True, db))] == [
            "Internal", "Lab", "Normal",
        ]
        assert research_state._artwork_station(db, "1") is local
        assert research_state._artwork_station(db, "2") is local
        assert research_state._artwork_station(db, "") is None


def test_recent_stations_prioritize_history_then_presets_and_skip_missing_rows():
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        assert asyncio.run(multiroom.multiroom_recent_stations(db)) == []
        db.add_all([Station(id=i, name=str(i), stream_url=str(i)) for i in (1, 2, 3)])
        db.add_all([
            PlayHistory(device_id="A", station_id=i, started_at=now - timedelta(minutes=n))
            for n, i in enumerate([2, 99, 2, 1])
        ])
        db.add_all([Preset(device_id="B", button=i, station_id=i) for i in (1, 3)])
        db.flush()
        assert [x["id"] for x in asyncio.run(multiroom.multiroom_recent_stations(db))] == [2, 1, 3]
        db.add_all([
            ScheduledAction(name="A", start_time="09:00"), ScheduledAction(name="C", start_time="08:00"),
            ScheduledAction(name="B", start_time="08:00"),
        ])
        db.flush()
        assert [x["name"] for x in asyncio.run(multiroom.schedules(db))] == ["B", "C", "A"]


def test_timeline_cursor_splits_same_timestamp_without_cross_device_leak():
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="ROOM", ip_address="192.0.2.1"))
        for n, target in enumerate(["ROOM", "OTHER", "ROOM"]):
            db.add(DiagnosticEvent(
                device_id=target, event_id=f"event-{n}", occurred_at=now,
                domain="PLAYBACK", severity="INFO", code="OK",
            ))
        db.flush()

        def page(cursor):
            return asyncio.run(research_state.diagnostics_timeline(
                "ROOM", now, now, " playback ", "info", cursor, 1, db,
            ))

        first = page(None)
        assert [event["event_id"] for event in first["items"]] == ["event-2"]
        second = page(first["next_cursor"])
        assert [event["event_id"] for event in second["items"]] == ["event-0"]
        assert second["next_cursor"] is None


def test_explicit_rename_updates_references_but_does_not_merge_an_existing_room():
    with app_db.SessionLocal() as db:
        old = Device(device_id="OLD", ip_address="192.0.2.1")
        occupied = Device(device_id="BUSY", ip_address="192.0.2.2")
        slot = Preset(device_id="OLD", button=4)
        scene = MultiroomScenario(name="Home", master_device_id="OLD", member_device_ids="OTHER,OLD,OLD")
        task = ScheduledAction(device_ids="OLD,OTHER", multiroom_master_id="OLD")
        history = PlayHistory(device_id="OLD", zone_master_id="OLD", zone_member_ids="OLD,OTHER")
        db.add_all([old, occupied, slot, scene, task, history])
        db.commit()
        with pytest.raises(HTTPException) as conflict:
            asyncio.run(devices.migrate_device_id("OLD", {"new_device_id": "BUSY", "confirmation": "YES"}, db))
        assert conflict.value.status_code == 409
        assert slot.device_id == "OLD" and scene.member_device_ids == "OTHER,OLD,OLD"

        result = asyncio.run(devices.migrate_device_id("OLD", {"new_device_id": "NEW", "confirmation": "YES"}, db))
        db.expire_all()
        assert result["updated_rows"]["presets"] == result["updated_rows"]["multiroom_members"] == 1
        assert old.device_id == scene.master_device_id == slot.device_id == history.device_id == "NEW"
        assert history.zone_master_id == task.multiroom_master_id == "NEW"
        assert history.zone_member_ids == task.device_ids == "NEW,OTHER"
        # Unlike a merge, an explicit rename preserves repeated source occurrences.
        assert scene.member_device_ids == "OTHER,NEW,NEW"
        assert occupied.device_id == "BUSY"


def test_stream_import_prefers_exact_url_then_first_matching_alias():
    with app_db.SessionLocal() as db:
        catalog = CatalogRepository(db)
        first = Station(id=1, name="Alias", stream_url="new", stream_url_original="old")
        second = Station(id=2, name="Alias 2", stream_url="newer", stream_url_original="old")
        exact = Station(id=3, name="Exact", stream_url="old")
        db.add_all([first, second])
        db.flush()
        assert catalog.match_stream("missing") is None
        assert catalog.match_stream("old") is first
        db.add(exact)
        db.flush()
        assert catalog.match_stream("old") is exact


@pytest.mark.parametrize("state", ["PREPARED", "RADIO_WRITE", "RADIO_READBACK", "VERIFIED", "RECONCILE"])
def test_pending_callback_scoped_to_device_button_state_operation_and_latest_revision(state):
    with app_db.SessionLocal() as db:
        catalog = CatalogRepository(db)
        db.add_all([
            PresetMutation(
                mutation_id=str(revision), device_id=room, button=button,
                operation=operation, state=status, revision=revision,
            )
            for revision, room, button, operation, status in (
                (1, "A", 1, "DELETE", state),
                (2, "A", 1, "WRITE", state),
                (3, "A", 1, "DELETE", "COMMITTED"),
                (4, "A", 1, "DELETE", "FAILED"),
                (5, "A", 2, "DELETE", state),
                (6, "B", 1, "DELETE", state),
            )
        ])
        db.flush()
        assert catalog.pending_callback("A", 1, deletion=False).revision == 2
        assert catalog.pending_callback("A", 1, deletion=True).revision == 1
        assert catalog.pending_callback("B", 2, deletion=True) is None
        # A lookup must not publish the caller's in-flight transaction.
        db.rollback()
        assert catalog.pending_callback("A", 1, deletion=False) is None


def test_maintenance_rejects_missing_confirmation_and_keeps_captures():
    with app_db.SessionLocal() as db:
        db.add_all([
            RequestLog(direction="in", service="test", method="GET", path="/"),
            TelemetryEvent(device_id="A"),
            ConfigBackup(device_id="A", path="radio-log/manual/http/info", content="<info />"),
        ])
        db.commit()
        repository = DiagnosticsRepository(db)
        with pytest.raises(HTTPException) as missing:
            asyncio.run(devices.clear_logs({}, db))
        assert missing.value.status_code == 409
        assert repository.log_counts() == {"request_logs": 1, "telemetry_logs": 1}
        assert asyncio.run(devices.clear_logs({"confirmation": "YES"}, db)) == {
            "request_logs": 1, "telemetry_logs": 1, "backups_preserved": True,
        }
        assert repository.log_counts() == {"request_logs": 0, "telemetry_logs": 0}
        assert repository.http_capture_count("A") == 1
        assert repository.latest_capture("A", "http/info").content == "<info />"


def test_configuration_guards_and_maintenance_participate_in_caller_rollback():
    with app_db.SessionLocal() as db:
        db.add_all([
            Setting(key="patch", value="original"),
            RuntimeState(key="lab:routines:one", value="scheduled"),
            ScheduledAction(name="Morning"),
        ])
        db.commit()
        runtime = RuntimeRepository(db)
        rooms = MultiroomRepository(db)
        runtime.begin_immediate()
        assert not compare_and_set(db, "missing", "", "unexpected")
        assert not compare_and_set(db, "patch", "stale", "unexpected")
        assert compare_and_set(db, "patch", "original", "new")
        assert not compare_and_set(db, "patch", "original", "stale")
        assert runtime.delete("lab:routines:one") == rooms.clear_schedules() == 1
        db.rollback()
        assert find_setting(db, "patch").value == "original"
        assert runtime.find("lab:routines:one").value == "scheduled"
        assert [row.name for row in rooms.schedules()] == ["Morning"]
