"""One unreadable local status must not take all rooms out of the web UI."""

import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from basswiesn.app import db as app_db
from basswiesn.app.db.repositories import DeviceRepository
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, RuntimeState
from basswiesn.app.services import device_policy
from basswiesn.app.services.device_state import runtime_state_key
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_once

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("old", [
    "[]", "false", '{"playback_keepalive":["old"]}', "{bad json",
    '{"playback_keepalive":{"backoff_seconds":"invalid"}}',
    '{"playback_keepalive":{"consecutive_failures":1e999}}',
    '{"playback_keepalive":{"failure_count":false}}',
    '{"playback_keepalive":{"failure_count":"-1"}}',
    r'{"current_source":"\ud800"}',
    '{"playback_keepalive":{"last_heartbeat_at":1e999}}',
    '{"current_source":1e999}',
])
def test_isolated_unreadable_runtime_is_not_an_allowed_device(old):
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="ROOM-A", name="Desk", ip_address="192.0.2.90"),
            Device(device_id="ROOM-B", name="Hall", ip_address="192.0.2.91"),
            RuntimeState(key=runtime_state_key("ROOM-A"), value=old),
        ])
        db.commit()
    with TestClient(create_web_app(background_tasks=False)) as web:
        inventory = web.get("/api/devices").raise_for_status().json()
        health = web.get("/api/devices/health").raise_for_status().json()
        assert [row["device_id"] for row in inventory] == ["ROOM-A", "ROOM-B"]
        assert [room["policy"] for room in inventory] == health
        bad, good = health
        assert bad["safe_mode_active"] and bad["suspected_state"] == "unknown"
        assert not bad["allow_auto_wakeup"] and not bad["allow_preset_restore"]
        assert not good["safe_mode_active"] and good["circuit_state"] == "closed"
    with app_db.SessionLocal() as db:
        opened = []

        def unexpected(address, **kwargs):
            opened.append(address)
            raise AssertionError

        async def rediscover(session, identity):
            opened.append(identity)
            raise AssertionError

        db.query(Device).filter_by(device_id="ROOM-A").one().failure_count = 6
        db.commit()
        results = asyncio.run(run_playback_keepalive_once(db, client_factory=unexpected, rediscovery_handler=rediscover))
        assert opened == ["192.0.2.91"]
        assert not results[0]["ok"] and results[0]["error"] == "PLAYBACK_POLL_UNCONFIRMED"
        assert db.query(RuntimeState).filter_by(key=runtime_state_key("ROOM-A")).one().value == old


@pytest.mark.parametrize(("saved", "stamp", "invalid"), [
    ("", "2024-01-03T11:04:03Z", False),
    ('{"playback_keepalive":{"failure_count":0.0}}', "2024-01-03 11:04:03", False),
    ('{"playback_keepalive":{"backoff_seconds":"15"}}', "2024-01-03T11:04:03+01:00", False),
    ('{"current_source":"TUNEIN"}', "damaged", True),
    ('{"current_source":"TUNEIN"}', "1704128400", True),
])
def test_legacy_empty_default_and_timestamps(saved, stamp, invalid):
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="ROOM-A", name="Desk", ip_address="192.0.2.90"))
        db.add(RuntimeState(key=runtime_state_key("ROOM-A"), value=saved))
        db.flush()
        db.connection().exec_driver_sql(
            "UPDATE runtime_state SET updated_at=? WHERE key=?", (stamp, runtime_state_key("ROOM-A"))
        )
        db.commit()
    with TestClient(create_web_app(background_tasks=False)) as web:
        policy = web.get("/api/devices/ROOM-A/policy").raise_for_status().json()
        assert policy["safe_mode_active"] is invalid
        assert policy["allow_auto_wakeup"] is not invalid


@pytest.mark.parametrize("defect", ["clock", "maintenance", "text", "snapshot"])
def test_unreadable_sqlite_column_is_scoped_to_one_room(defect):
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="ROOM-A", name="Desk", ip_address="192.0.2.90", safe_mode="never"),
            Device(device_id="ROOM-B", name="Hall", ip_address="192.0.2.91"),
            RuntimeState(key=runtime_state_key("ROOM-A"), value="{}"),
        ])
        db.flush()
        sql = db.connection().exec_driver_sql
        if defect == "snapshot":
            sql("UPDATE runtime_state SET value=CAST(X'FF' AS TEXT) WHERE key=?", (runtime_state_key("ROOM-A"),))
        else:
            broken = {
                "clock": "last_seen='damaged'",
                "maintenance": "maintenance_next_run_at='bad'",
                "text": "info_xml=CAST(X'FF' AS TEXT)",
            }[defect]
            sql(f"UPDATE devices SET {broken} WHERE device_id='ROOM-A'")
        db.commit()
    with TestClient(create_web_app(background_tasks=False)) as web:
        inventory = web.get("/api/devices").raise_for_status().json()
        policies = web.get("/api/devices/health").raise_for_status().json()
        assert [row["device_id"] for row in inventory] == ["ROOM-A", "ROOM-B"]
        assert [row["policy"] for row in inventory] == policies
        bad, good = policies
        assert bad == web.get("/api/devices/ROOM-A/policy").raise_for_status().json()
        assert bad["safe_mode_active"] and bad["suspected_state"] == "unknown"
        assert not any(value for key, value in bad.items() if key.startswith("allow_"))
        assert good["suspected_state"] == "online" and good["allow_auto_wakeup"]
        if defect != "snapshot":
            assert inventory[0]["access_protected"] and not inventory[0]["ready"]
            assert not inventory[0]["ip_address"] and inventory[0]["offline_reason"]
            assert web.get("/api/devices?live=true").status_code == 409
        assert inventory[1]["name"] == "Hall" and not inventory[1]["access_protected"]


def test_directory_does_not_mask_database_failures(monkeypatch):
    def locked(*args):
        raise OperationalError("SELECT", (), sqlite3.OperationalError("database is locked"))

    with app_db.SessionLocal() as db:
        repository = DeviceRepository(db)
        monkeypatch.setattr(repository, "list_by_name", locked)
        monkeypatch.setattr(repository, "get_by_device_id", locked)
        monkeypatch.setattr(device_policy, "read_runtime_snapshot", locked)
        with pytest.raises(OperationalError, match="locked"):
            repository.directory()
        with pytest.raises(OperationalError, match="locked"):
            repository.directory_entry("A")
        with pytest.raises(OperationalError, match="locked"):
            device_policy.stored_policy(Device(device_id="A"), db)


def test_policy_of_missing_room_stays_missing():
    with TestClient(create_web_app(background_tasks=False)) as web:
        assert web.get("/api/devices/MISSING/policy").status_code == 404
