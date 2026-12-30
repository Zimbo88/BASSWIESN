"""An in-flight timer may finish its read-back on shutdown; the next one may not start."""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, RuntimeState, ScheduledAction, Setting
from basswiesn.app.services import alarm_engine, lab_routine_runner as routines, task_registry
from basswiesn.app.services.lab_routines import Plan, Rule

pytestmark = pytest.mark.integration


async def _drain(worker, stop, started):
    task = task_registry.start_owned_task("test-scheduler", worker, stop_event=stop)
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
    finally:
        await task_registry.stop_owned_task("test-scheduler", grace_seconds=2)
    assert task.done() and not task.cancelled()
    assert not task_registry.owned_task_status()


@pytest.mark.parametrize("event", ["start", "end", "start-and-end"])
def test_shutdown_never_claims_another_due_alarm_after_an_in_flight_action(monkeypatch, event):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return cls(2026, 6, 22, 7, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(task_registry, "_TASKS", {})
    monkeypatch.setattr(alarm_engine, "datetime", Clock)
    monkeypatch.setattr(alarm_engine, "_schedule_timezone", lambda db: UTC)
    with app_db.SessionLocal() as db:
        for index in range(2):
            db.add(ScheduledAction(name=f"Timer {index}", days="once", enabled=1,
                                   start_time="06:00" if event == "end" else "07:00",
                                   end_time="" if event == "start" else "07:00"))
        db.commit()
        if event == "end":
            previews = asyncio.run(alarm_engine.run_alarm_engine_once(db, Clock(2026, 6, 22, 6, tzinfo=UTC)))
            assert len(previews) == 2 and all(r["dry_run"] for r in previews)

    calls = []

    async def exercise():
        started = asyncio.Event()
        stop = asyncio.Event()

        async def dispatch(row, db, **kwargs):
            calls.append(row.id)
            started.set()
            await stop.wait()
            calls.append("readback")
            return {"ok": True}

        monkeypatch.setattr(alarm_engine, "trigger_schedule", dispatch)
        monkeypatch.setattr(alarm_engine, "stop_schedule", dispatch)
        await _drain(lambda: alarm_engine.alarm_engine_loop(stop, start_zone=dispatch), stop, started)

    asyncio.run(exercise())
    first, readback = calls
    assert readback == "readback"
    with app_db.SessionLocal() as db:
        pattern = "alarm:last_stop:%" if event == "end" else "alarm:last_%"
        marker, = db.query(RuntimeState).filter(RuntimeState.key.like(pattern)).all()
        assert marker.key == f"alarm:{'last_stop' if event == 'end' else 'last_run'}:{first}"
        # Never consume the remaining once-only timers without executing them.
        assert db.query(ScheduledAction).filter(ScheduledAction.id != first).one().enabled == 1


class _DueTick(asyncio.Event):
    """Trigger the routine loop once without waiting for wall-clock time."""
    due = True

    async def wait(self):
        if self.due:
            self.due = False
            raise TimeoutError
        return await super().wait()


@pytest.mark.parametrize("blocked_on", ["room-slot", "device-lock"])
def test_shutdown_rechecks_admission_after_waiting_for_a_room_or_device(monkeypatch, blocked_on):
    monkeypatch.setattr(task_registry, "_TASKS", {})
    rooms = [f"LAB-{i}" for i in range(5 if blocked_on == "room-slot" else 1)]
    with app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value="lab"))
        db.add_all(Device(device_id=identity, ip_address=f"192.0.2.{i+40}") for i, identity in enumerate(rooms))
        db.commit()

    # Two distinct operations per room to cover advancing an existing queue
    # as well as a queued room gaining one of the four worker slots.
    plans = [Rule(device_id=identity, binding="simulated", phase="FADING",
                  plan=Plan(kind="sleep", minutes=3)) for identity in rooms for _ in range(2)]
    monkeypatch.setattr(routines, "load_rules", lambda db: plans)
    acquired, executing, finished = [], [], []

    async def exercise():
        started = asyncio.Event()
        stop = _DueTick()

        @asynccontextmanager
        async def transaction(targets):
            acquired.extend(targets)
            if blocked_on == "device-lock":
                started.set()
                await stop.wait()
            yield

        async def execute(db, device, plan, current):
            executing.append(device.device_id)
            if len(executing) == 4:
                started.set()
            await stop.wait()
            finished.append(device.device_id)

        monkeypatch.setattr(routines, "device_transaction", transaction)
        monkeypatch.setattr(routines, "execute", execute)
        await _drain(lambda: routines.routine_loop(stop), stop, started)

    asyncio.run(exercise())
    if blocked_on == "device-lock":
        assert acquired == rooms and not executing
    else:
        assert len(acquired) == 4 and len(set(acquired)) == 4
        assert executing == acquired and sorted(finished) == sorted(executing)
