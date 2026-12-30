"""The seven-date forecast is a read of local state, not another scheduler."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event

from basswiesn.app.models import ScheduledAction, Setting
from basswiesn.app.routers import lab_routines
from basswiesn.app.services.lab_routines import Plan, Rule, binding, load_rules, store
from test_lab_routines import ID, SLEEP, alarm, change, lab as lab, now, rig as rig, screen, tick

pytestmark = pytest.mark.integration
BERLIN = ZoneInfo("Europe/Berlin")


def freeze(lab, monkeypatch, local):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return local.astimezone(tz)

    monkeypatch.setattr(lab_routines, "datetime", Clock)
    if not lab.db.query(Setting).filter_by(key="default_timezone").count():
        lab.db.add(Setting(key="default_timezone", value=str(BERLIN)))
        lab.db.commit()


def test_sorted_agenda_one_schedule_read_including_overnight_multiroom_stop(lab, monkeypatch):
    freeze(lab, monkeypatch, datetime(2030, 3, 4, 6, 0, tzinfo=BERLIN))
    change(lab, {**alarm(lab), "days": list(range(7)), "at": "08:00"})
    _, early = change(lab, alarm(lab))
    before = screen(lab)
    lab.db.add_all([
        ScheduledAction(start_time="22:01", end_time="06:31", days="sunday",
                        multiroom_member_ids=ID, dry_run=0),
        ScheduledAction(start_time="08:00", device_ids=ID, dry_run=1),
        ScheduledAction(start_time="08:00", device_ids=ID, dry_run=0, enabled=0),
        ScheduledAction(start_time="08:00", device_ids="elsewhere", dry_run=0),
    ])
    lab.db.commit()
    reads = []

    def observe(_conn, _cursor, statement, *_):
        if "FROM scheduled_actions" in statement:
            reads.append(statement)

    engine = lab.db.get_bind()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        after = screen(lab)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert len(reads) == 1
    assert before["revision"] == after["revision"] and before["rules"] == after["rules"]
    first, *rest = after["agenda"]
    assert first == {"uid": early["uid"], "at": early["next_alarm"],
                     "conflict_at": early["next_alarm"] + 60, "sleep_until": None}
    assert [row["at"] for row in rest] == [
        datetime(2030, 3, day, 8, tzinfo=BERLIN).timestamp() for day in range(4, 11)]
    assert all(row["conflict_at"] is None for row in rest)
    assert not lab.constructed


def test_spring_gap_not_in_agenda_but_fade_reaches_next_real_minute(lab, monkeypatch):
    freeze(lab, monkeypatch, datetime(2030, 3, 31, 1, 59, 45, tzinfo=BERLIN))
    skipped, = change(lab, {**alarm(lab), "days": [6], "at": "02:30"})
    assert skipped["next_alarm"] == datetime(2030, 4, 7, 2, 30, tzinfo=BERLIN).timestamp()
    assert screen(lab)["agenda"] == []
    change(lab, {**alarm(lab), "days": [6], "at": "01:59"})
    lab.db.add(ScheduledAction(start_time="03:00", device_ids=ID, dry_run=0))
    lab.db.commit()
    occurrence, = screen(lab)["agenda"]
    assert occurrence["at"] == datetime(2030, 3, 31, 1, 59, tzinfo=BERLIN).timestamp()
    assert occurrence["conflict_at"] == datetime(2030, 3, 31, 3, tzinfo=BERLIN).timestamp()


@pytest.mark.parametrize("reverse", [False, True])
def test_spring_collision_rejected_in_both_save_orders_and_visible_for_old_rules(lab, monkeypatch, reverse):
    # A weekly rule saved months before the change must also be checked.
    freeze(lab, monkeypatch, datetime(2030, 1, 1, tzinfo=BERLIN))
    plan = {**alarm(lab), "days": [6]}
    pair = [{**plan, "at": "01:59", "minutes": 2}, {**plan, "at": "03:00"}]
    if reverse:
        pair.reverse()
    change(lab, pair[0])
    change(lab, pair[1], expect=409)
    # Emulate an older version that allowed both approvals.
    second = Plan(**pair[1])
    store(lab.db, Rule(device_id=ID, plan=second, approved_timezone=str(BERLIN),
                       binding=binding(lab.db, lab.device, second)), new=True)
    assert all(item["conflict_at"] is None for item in screen(lab)["agenda"])
    freeze(lab, monkeypatch, datetime(2030, 3, 31, 1, 55, tzinfo=BERLIN))
    first, last = screen(lab)["agenda"]
    assert last["at"] == first["at"] + 60 == first["conflict_at"] == last["conflict_at"]
    assert not lab.constructed
    lab.raw["/now_playing"] = now()
    for seconds in (0, 15, 30, 45):
        tick(lab, first["at"] + seconds)
    # A user switched to standby while the earlier ramp was active.
    lab.raw["/now_playing"] = now()
    tick(lab, last["at"])
    journals = {r["plan"]["at"]: r["journal"][0][1] for r in screen(lab)["rules"]}
    assert journals == {"01:59": "USER_OVERRIDE", "03:00": "OTHER_TIMER"}
    assert [path for path, _ in lab.posts].count("/select") == 1


def test_spring_collision_with_classic_timer_blocks_approval(lab, monkeypatch):
    freeze(lab, monkeypatch, datetime(2030, 3, 31, 1, 59, tzinfo=BERLIN))
    lab.db.add(ScheduledAction(start_time="03:00", device_ids=ID, dry_run=0))
    lab.db.commit()
    change(lab, {**alarm(lab), "days": [6], "at": "01:59", "minutes": 2}, expect=409)
    assert not lab.constructed


@pytest.mark.parametrize("reverse", [False, True])
def test_sleep_ending_at_alarm_wins_in_both_save_orders(lab, monkeypatch, reverse):
    local = datetime(2030, 3, 4, 6, 29, tzinfo=BERLIN)
    freeze(lab, monkeypatch, local)
    pair = [alarm(lab), SLEEP]
    for plan in reversed(pair) if reverse else pair:
        change(lab, plan)
    alarm_slot, = screen(lab)["agenda"]
    assert alarm_slot["at"] == alarm_slot["sleep_until"]
    for seconds in (15, 30, 45, 60, 75):
        tick(lab, local.timestamp() + seconds)
    rules = {row["plan"]["kind"]: row for row in screen(lab)["rules"]}
    assert rules["sleep"]["phase"] == "DONE"
    assert rules["alarm"]["journal"][0][1] == "NOT_STANDBY"
    assert not any(path == "/select" for path, _ in lab.posts)


@pytest.mark.parametrize("hour,minute,fold", [(1, 55, 0), (2, 45, 1)])
def test_fall_repeat_at_most_once_and_never_after_claim(lab, monkeypatch, hour, minute, fold):
    freeze(lab, monkeypatch, datetime(2030, 10, 27, hour, minute, tzinfo=BERLIN))
    change(lab, {**alarm(lab), "days": [6], "at": "02:30"})
    occurrence, = screen(lab)["agenda"]
    assert occurrence["at"] == datetime(2030, 10, 27, 2, 30, tzinfo=BERLIN, fold=fold).timestamp()
    saved, = load_rules(lab.db)
    saved.minute = "2030-10-27T02:30"
    store(lab.db, saved)
    assert screen(lab)["agenda"] == []


def test_sleep_warning_and_room_approval_gates(lab, monkeypatch):
    local = datetime(2030, 3, 4, 6, tzinfo=BERLIN)
    freeze(lab, monkeypatch, local)
    change(lab, {**alarm(lab), "days": [0, 1]})
    plan = Plan(kind="sleep", minutes=30)
    sleep = Rule(device_id=ID, plan=plan, binding=binding(lab.db, lab.device, plan),
                 phase="FADING", began=int(local.timestamp()), next_check=int(local.timestamp()) + 15)
    store(lab.db, sleep, new=True)
    today, tomorrow = screen(lab)["agenda"]
    assert today["sleep_until"] == today["at"] and tomorrow["sleep_until"] is None
    sleep.phase = "CLAIMED"
    store(lab.db, sleep)
    assert screen(lab)["agenda"] == []
    change(lab, action="disable", uid=sleep.uid)
    assert all(row["sleep_until"] is None for row in screen(lab)["agenda"])
    lab.station.stream_url = "https://example.invalid/replacement.mp3"
    lab.db.commit()
    assert screen(lab)["agenda"] == []
    assert not lab.constructed
