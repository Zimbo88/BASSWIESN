"""A timer must never infer playback on a member just from zone creation."""
import asyncio
from datetime import UTC, datetime

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, PlayHistory, ScheduledAction
from basswiesn.app.services import alarm_engine, zone_request

pytestmark = pytest.mark.unit


def _schedule():
    return ScheduledAction(name="Group", enabled=1, start_time="07:00", days="daily",
                           multiroom_master_id="LEFT", multiroom_member_ids="RIGHT",
                           device_ids="LEFT,RIGHT", preset_button=3, dry_run=0)


@pytest.mark.parametrize("event", ["start", "end"])
def test_failed_final_action_cannot_replay_a_once_timer_tomorrow(monkeypatch, event):
    calls = []

    async def lost(row, db, **kwargs):
        # The command could already have reached the device. Even a process
        # crash here must leave the one-shot retired, not queued for tomorrow.
        with app_db.SessionLocal() as second:
            calls.append(second.get(ScheduledAction, row.id).enabled)
        raise TimeoutError("lost reply")

    monkeypatch.setattr(alarm_engine, "_schedule_timezone", lambda db: UTC)
    monkeypatch.setattr(alarm_engine, "stop_schedule", lost)
    with app_db.SessionLocal() as db:
        row = _schedule()
        row.days = "once"
        row.end_time = "08:00" if event == "end" else ""
        if event == "end":
            # A stop is only due after a corresponding start. Simulate the
            # start here; the stop stub tests claim durability, not radio I/O.
            row.dry_run = 1
        else:
            monkeypatch.setattr(alarm_engine, "trigger_schedule", lost)
        db.add(row)
        db.commit()
        first = datetime(2026, 6, 26, 8 if event == "end" else 7, tzinfo=UTC)
        if event == "end":
            preview, = asyncio.run(alarm_engine.run_alarm_engine_once(db, first.replace(hour=7)))
            assert preview["dry_run"]
        failed, = asyncio.run(alarm_engine.run_alarm_engine_once(db, first))
        assert not failed["ok"]
        assert calls == [0]
        assert asyncio.run(alarm_engine.run_alarm_engine_once(db, first.replace(day=27, hour=7))) == []


def test_alarm_delegates_once_and_distinguishes_topology_from_playback(monkeypatch):
    calls = []

    async def activate(payload, session):
        assert session is db
        calls.append(payload)
        return {"verified": True, "playback": {"verified": True}}

    monkeypatch.setattr(alarm_engine, "_schedule_timezone", lambda db: UTC)
    with app_db.SessionLocal() as db:
        db.add(_schedule())
        db.commit()
        now = datetime(2026, 6, 26, 7, tzinfo=UTC)
        result, = asyncio.run(alarm_engine.run_alarm_engine_once(db, now, start_zone=activate))
        assert not result["verified"] and result["status"] == "PENDING_READBACK"
        assert asyncio.run(alarm_engine.run_alarm_engine_once(db, now, start_zone=activate)) == []
        payload, = calls
        assert payload["master_device_id"] == "LEFT"
        assert payload["member_device_ids"] == ["RIGHT"]
        assert payload["preset_button"] == 3
        assert zone_request.preserve_volumes(payload)
        assert {row.device_id: row.success for row in db.query(PlayHistory)} == {"LEFT": 1, "RIGHT": 0}


def test_group_preview_needs_no_transport_but_live_group_requires_one():
    with app_db.SessionLocal() as db:
        row = _schedule()
        preview = asyncio.run(alarm_engine.trigger_schedule(row, db, force_dry_run=True))
        assert preview["dry_run"] is True
        assert preview["actions"][0]["preset_button"] == 3
        assert db.query(PlayHistory).count() == 0
        with pytest.raises(RuntimeError, match="zone starter not configured"):
            asyncio.run(alarm_engine.trigger_schedule(row, db))
        assert db.query(PlayHistory).filter_by(success=1).count() == 0


@pytest.mark.parametrize(("present", "missing"), [
    ((), "master device not found"),
    (("LEFT",), "unknown multiroom devices"),
    (("LEFT", "RIGHT"), "station not found"),
])
def test_group_alarm_records_what_was_missing_without_serializing_the_request(monkeypatch, present, missing):
    async def preflight(payload, db):
        zone_request.prepare_zone(payload, db)
        pytest.fail("a missing target must block before playback")

    monkeypatch.setattr(alarm_engine, "_schedule_timezone", lambda db: UTC)
    with app_db.SessionLocal() as db:
        for i, key in enumerate(present):
            db.add(Device(device_id=key, name=key, ip_address=f"192.0.2.{10+i}"))
        row = _schedule()
        row.station_id = 9999
        db.add(row)
        db.commit()
        now = datetime(2026, 6, 26, 7, tzinfo=UTC)
        failure, = asyncio.run(alarm_engine.run_alarm_engine_once(db, now, start_zone=preflight))
        assert not failure["ok"]
        assert failure["error"] == f"TARGET_NOT_FOUND: {missing}"
        records = db.query(PlayHistory).all()
        assert len(records) == 2
        assert all(not x.success and x.error_message == failure["error"] for x in records)
        assert asyncio.run(alarm_engine.run_alarm_engine_once(db, now, start_zone=preflight)) == []
