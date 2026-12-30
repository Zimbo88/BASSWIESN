"""Use real SQLite claims and a virtual radio across discontinuous wall clocks."""
import asyncio
from contextlib import closing
from datetime import UTC, datetime, timedelta
import sqlite3

import pytest

from basswiesn.app import db as database
from basswiesn.app.models import ScheduledAction, Setting
from basswiesn.app.services import alarm_engine, lab_routine_runner
from test_alarm_occurrences import BERLIN, MON, enabled, lab as lab, rig as rig, save, tick, timer as timer
from test_lab_alarm_agenda import freeze
from test_lab_routines import SLEEP, change, tick as lab_tick, volume


pytestmark = pytest.mark.integration
AUTUMN = datetime(2030, 10, 27, 2, 10, tzinfo=BERLIN)


@pytest.mark.parametrize("days", ["once", "daily"])
@pytest.mark.parametrize("start_fold", [0, 1])
def test_repeated_end_minute_belongs_only_to_its_matching_start(timer, days, start_fold):
    uid = save(timer, start_time="02:10", end_time="02:15", days=days)
    assert tick(AUTUMN.replace(fold=start_fold))[0]["verified"]
    sent = list(timer.posts)
    # No scheduler poll during the first 02:15. In the repeated hour the
    # same local time can be five minutes or 65 minutes after playback began.
    end = AUTUMN.replace(minute=15, fold=1)
    result = tick(end)
    if start_fold:
        assert result[0]["verified"] and timer.posts != sent
    else:
        assert not result and timer.posts == sent
    assert not tick(end.replace(second=30))
    assert enabled(timer) == ({uid} if days == "daily" else set())


def test_timezone_edit_during_first_readback_does_not_dispatch_an_obsolete_alarm(timer, monkeypatch):
    first, second = [save(timer, dry_run=True, end_time="") for _ in range(2)]
    calls = []

    async def dispatch(row, db, **kwargs):
        calls.append(row.id)
        if row.id == first:
            with database.SessionLocal() as other:
                other.query(Setting).filter_by(key="default_timezone").update({"value": "UTC"})
                other.commit()
        return {"ok": True}

    monkeypatch.setattr(alarm_engine, "trigger_schedule", dispatch)
    tick(MON)
    assert calls == [first] and enabled(timer) == {second}
    tick(MON + timedelta(hours=1))
    assert calls == [first, second]


@pytest.mark.parametrize("event", ["start", "end"])
def test_slow_claim_crossing_minute_never_dispatches_a_late_write(timer, monkeypatch, event):
    save(timer)
    if event == "end":
        assert tick(MON)[0]["verified"]
    sent = list(timer.posts)

    class Clock(datetime):
        instant = MON.replace(hour=8 if event == "end" else 7, second=59)

        @classmethod
        def now(cls, tz=UTC):
            return cls.instant.astimezone(tz)

    claim = alarm_engine._claim_schedule_marker

    def slow_claim(*args, **kwargs):
        result = claim(*args, **kwargs)
        assert result
        Clock.instant += timedelta(seconds=1)
        return result

    monkeypatch.setattr(alarm_engine, "datetime", Clock)
    monkeypatch.setattr(alarm_engine, "_claim_schedule_marker", slow_claim)
    assert not tick(None)
    assert not tick(None)
    assert timer.posts == sent


def test_concurrent_edit_after_preview_claim_cannot_promote_it_to_live(timer, monkeypatch):
    uid = save(timer, dry_run=True, days="daily", end_time="")
    claim = alarm_engine._claim_schedule_marker

    def edit_after_claim(*args, **kwargs):
        granted = claim(*args, **kwargs)
        assert granted
        with database.SessionLocal() as operator:
            operator.get(ScheduledAction, uid).dry_run = 0
            operator.commit()
        return granted

    monkeypatch.setattr(alarm_engine, "_claim_schedule_marker", edit_after_claim)
    tick(MON)
    assert not timer.constructed and not timer.posts


def test_locked_first_tick_does_not_disable_future_alarms(timer, monkeypatch):
    missed = save(timer, dry_run=True, end_time="")
    following = save(timer, dry_run=True, start_time="07:01", end_time="")
    calls = []

    class Clock(datetime):
        instant = MON

        @classmethod
        def now(cls, tz=UTC):
            return cls.instant.astimezone(tz)

    def short_session():
        db = database.SessionLocal()
        db.connection().exec_driver_sql("PRAGMA busy_timeout=10")
        return db

    class Poll(asyncio.Event):
        async def wait(self):
            if writer.in_transaction:
                writer.rollback()
                Clock.instant += timedelta(minutes=1)
                raise TimeoutError
            self.set()
            return True

    async def dispatch(row, db, **kwargs):
        calls.append(row.id)
        return {"ok": True}

    monkeypatch.setattr(alarm_engine, "datetime", Clock)
    monkeypatch.setattr(alarm_engine, "SessionLocal", short_session)
    monkeypatch.setattr(alarm_engine, "trigger_schedule", dispatch)
    with closing(sqlite3.connect(database.engine.url.database)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        asyncio.run(alarm_engine.alarm_engine_loop(Poll(), start_zone=dispatch))
    assert calls == [following] and enabled(timer) == {missed}


@pytest.mark.parametrize("start", [
    datetime(2030, 3, 3, 23, 59, 30, tzinfo=BERLIN),
    datetime(2030, 3, 31, 1, 59, 30, tzinfo=BERLIN),
    datetime(2030, 10, 27, 2, 59, 30, tzinfo=BERLIN),
], ids=["midnight", "spring", "autumn"])
def test_sleep_uses_elapsed_seconds_and_competing_ticks_end_once(lab, monkeypatch, start):
    freeze(lab, monkeypatch, start)
    rule, = change(lab, SLEEP)
    assert rule["began"] == start.timestamp()
    for elapsed, level in ((15, 12), (30, 8), (45, 5)):
        assert lab_tick(lab, rule["began"] + elapsed)["level"] == level
        assert lab.raw["/volume"] == volume(level)

    async def simultaneous():
        finish = datetime.fromtimestamp(rule["began"] + 60, UTC)
        with database.SessionLocal() as first, database.SessionLocal() as second:
            await asyncio.gather(lab_routine_runner.run_once(first, finish),
                                 lab_routine_runner.run_once(second, finish))

    asyncio.run(simultaneous())
    assert lab_tick(lab, rule["began"] + 90)["phase"] == "DONE"
    assert [path for path, _ in lab.posts].count("/standby") == 1


@pytest.mark.parametrize("interruption", ["manual-volume", "missing-readback"])
def test_sleep_does_not_resume_after_intervention_in_the_repeated_hour(lab, monkeypatch, interruption):
    start = AUTUMN.replace(minute=59, second=30)
    freeze(lab, monkeypatch, start)
    rule, = change(lab, SLEEP)
    assert lab_tick(lab, rule["began"] + 15)["level"] == 12
    if interruption == "manual-volume":
        lab.raw["/volume"] = volume(13)
    else:
        lab.after_write = lambda: lab.raw.update({"/volume": TimeoutError()})
    interrupted = lab_tick(lab, rule["began"] + 30)
    assert interrupted["phase"] == "REVIEW" and not interrupted["enabled"]
    sent = list(lab.posts)
    assert [path for path, _ in sent] == ["/volume"] * (1 if interruption == "manual-volume" else 2)
    lab.raw["/volume"] = volume(12)
    for elapsed in (45, 60, 3600):
        assert lab_tick(lab, rule["began"] + elapsed)["phase"] == "REVIEW"
    assert lab.posts == sent
