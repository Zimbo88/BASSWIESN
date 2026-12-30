"""SQLite sessions, web startup reconciliation, and a stateful simulated radio."""
import asyncio
from datetime import datetime, timedelta
import json

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import DeviceActionJournal, PlayHistory, RuntimeState, ScheduledAction
from basswiesn.app.services import alarm_claims, alarm_engine, station_activation
from test_lab_alarm_agenda import BERLIN, freeze
from test_lab_routines import ID, alarm, change, lab as lab, now, rig as rig, tick as lab_tick, volume
from test_station_playback_safety import LOCATION

pytestmark = pytest.mark.integration
MON = datetime(2030, 3, 4, 7, tzinfo=BERLIN)


@pytest.fixture
def timer(lab, monkeypatch):
    freeze(lab, monkeypatch, MON)
    monkeypatch.setattr(alarm_engine, "SoundTouchClient", lab.factory)
    lab.raw["/now_playing"] = now()
    return lab


def save(timer, **changes):
    plan = dict(name="Morning", days="once", start_time="07:00", end_time="08:00",
                station_id=timer.station.id, device_ids=[ID], dry_run=False, volume=15)
    response = timer.web.post("/api/schedules", json={**plan, **changes})
    assert response.status_code == 200
    return response.json()["id"]


def tick(at):
    with app_db.SessionLocal() as db:
        return asyncio.run(alarm_engine.run_alarm_engine_once(db, at))


def enabled(timer):
    return {row["id"] for row in timer.web.get("/api/schedules").json() if row["enabled"]}


@pytest.mark.parametrize("end", ["08:00", "01:00", ""])
def test_one_start_even_after_missing_end_and_reopening_database(timer, end):
    uid = save(timer, end_time=end)
    assert tick(MON)[0]["verified"]
    assert not tick(MON + timedelta(seconds=30))
    timer.raw["/now_playing"] = now()
    assert not tick(MON + timedelta(days=1))
    assert not enabled(timer)
    assert [path for path, _ in timer.posts].count("/select") == 1
    assert timer.db.query(PlayHistory).filter_by(trigger_type="timer", success=1).count() == 1
    assert timer.web.post(f"/api/schedules/{uid}/enable", json={"enabled": True}).status_code == 200
    assert tick(MON + timedelta(days=2))[0]["verified"]


def test_missing_spring_end_expires_without_late_stop_or_replay(timer):
    start = datetime(2030, 3, 31, 1, 59, tzinfo=BERLIN)
    save(timer, start_time="01:59", end_time="02:15")
    assert tick(start)[0]["verified"]
    writes = list(timer.posts)
    assert not tick(datetime.fromtimestamp(start.timestamp() + 60, BERLIN))
    assert not enabled(timer)
    assert not tick(start + timedelta(days=1))
    assert timer.posts == writes


def test_repeated_autumn_minute_and_missing_spring_minute(timer):
    save(timer, start_time="02:30", days="daily", end_time="")
    spring = datetime(2030, 3, 31, 1, 59, tzinfo=BERLIN)
    for secs in (0, 60, 1860):
        assert not tick(datetime.fromtimestamp(spring.timestamp() + secs, BERLIN))
    autumn = datetime(2030, 10, 27, 2, 30, tzinfo=BERLIN)
    assert tick(autumn)[0]["verified"]
    assert not tick(autumn.replace(fold=1))
    assert [path for path, _ in timer.posts].count("/select") == 1


@pytest.mark.parametrize("first,second", [(MON, MON + timedelta(days=1)), (MON.replace(year=2099), MON)])
def test_recurring_alarm_remembers_exact_dates_without_future_clock_lockout(timer, first, second):
    uid = save(timer, days="daily", end_time="")
    for at in (first, second):
        assert tick(at)[0]["verified"]
    sent = list(timer.posts)
    assert not tick(first)
    assert not tick(second)
    assert timer.posts == sent and enabled(timer) == {uid}
    assert tick(MON + timedelta(days=2))[0]["verified"]


@pytest.mark.parametrize("kind", ["classic", "lab"])
def test_repeated_hour_remembers_an_earlier_room_reservation_after_another_timer(timer, kind):
    first = datetime(2030, 10, 27, 2, 15, tzinfo=BERLIN)
    save(timer, start_time="02:15", end_time="")
    save(timer, start_time="02:40", end_time="")
    assert tick(first)[0]["verified"]
    assert tick(first.replace(minute=40))[0]["verified"]
    # Both original one-shots are retired. A fresh rule cannot replay
    # the room's earlier action during the repeated hour.
    sent = list(timer.posts)
    repeated = first.replace(fold=1)
    if kind == "classic":
        save(timer, start_time="02:15", end_time="")
        assert not tick(repeated)
    else:
        change(timer, {**alarm(timer), "days": [6], "at": "02:15"})
        timer.raw["/now_playing"] = now()
        assert lab_tick(timer, repeated.timestamp())["journal"][0][1] == "OTHER_TIMER"
    assert not enabled(timer) and timer.posts == sent


def test_future_one_shot_cannot_keep_a_stale_end_armed_after_clock_correction(timer):
    save(timer)
    future = MON.replace(year=2099)
    assert tick(future)[0]["verified"]
    sent = list(timer.posts)
    assert not tick(MON)
    assert not enabled(timer)
    assert not tick(future + timedelta(hours=1)) and timer.posts == sent


def test_repeated_hour_does_not_expire_same_date_one_shot_end(timer):
    start = datetime(2030, 10, 27, 2, 55, tzinfo=BERLIN)
    uid = save(timer, start_time="02:55", end_time="03:03")
    assert tick(start)[0]["verified"]
    assert not tick(start.replace(minute=0, fold=1)) and enabled(timer) == {uid}
    assert tick(start.replace(hour=3, minute=3))[0]["verified"]
    assert not enabled(timer)


def test_claim_history_is_bounded_and_corrupt_history_never_allows_replay(timer):
    marker = alarm_claims.marker_row(timer.db, "alarm:last_run:demo")
    minutes = [(MON + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M") for i in range(70)]
    for minute in minutes:
        assert alarm_claims.claim_schedule_marker(timer.db, marker, minute)
    data = json.loads(marker.value)
    assert [data["minute"], *data["earlier"]] == list(reversed(minutes[-64:]))
    assert not alarm_claims.claim_schedule_marker(timer.db, marker, minutes[-64])
    marker.value = json.dumps({**data, "earlier": [None]})
    timer.db.commit()
    assert not alarm_claims.claim_schedule_marker(timer.db, marker, "2030-03-05T07:00")
    assert not timer.constructed


@pytest.mark.parametrize("days", ["once", "daily", "weekdays"])
def test_end_before_first_start_cannot_stop_a_listener(timer, days):
    uid = save(timer, days=days, stop_action="standby")
    timer.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE", timer.station.stream_url)
    assert not tick(MON + timedelta(hours=1))
    assert not timer.constructed and not timer.posts
    assert enabled(timer) == {uid}


@pytest.mark.parametrize("action", ["stop", "standby", "stop_standby"])
def test_verified_session_survives_database_reopen_and_stops_once_overnight(timer, action):
    save(timer, end_time="01:00", stop_action=action)
    assert tick(MON)[0]["verified"]
    marker = timer.db.query(RuntimeState).filter(RuntimeState.key.like("alarm:last_run:%")).one()
    assert json.loads(marker.value)["sessions"][ID]
    assert timer.station.stream_url not in marker.value
    end = MON + timedelta(hours=18)
    assert tick(end)[0]["verified"]
    assert not tick(end + timedelta(seconds=30))
    assert not enabled(timer)
    assert timer.db.query(PlayHistory).filter_by(trigger_type="timer").one().ended_at is not None


@pytest.mark.parametrize("change", [
    "source", "volume", "mute", "history", "unreadable_time", "journal", "plan", "marker", "late",
])
def test_end_does_not_adopt_another_session(timer, change, monkeypatch):
    uid = save(timer)
    assert tick(MON)[0]["verified"]
    writes = list(timer.posts)

    def switch():
        timer.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "http://example.invalid/manual")

    if change == "source":
        switch()
    elif change == "volume":
        timer.raw["/volume"] = volume(14)
    elif change == "mute":
        timer.raw["/volume"] = volume(15, "true")
    elif change == "history":
        timer.db.add(PlayHistory(device_id=ID, station_id=timer.station.id, trigger="manual"))
    elif change == "unreadable_time":
        timer.db.connection().exec_driver_sql(
            "UPDATE play_history SET started_at='broken' WHERE trigger_type='timer'"
        )
    elif change == "journal":
        timer.db.add(DeviceActionJournal(device_id=ID, job_id="manual", action="preset", verified=True))
    elif change == "plan":
        timer.db.get(ScheduledAction, uid).stop_action = "standby"
    elif change == "marker":
        marker = timer.db.query(RuntimeState).filter_by(key=f"alarm:last_run:{uid}").one()
        marker.value = json.dumps({"minute": MON.strftime("%Y-%m-%dT%H:%M")})
    else:
        dispatch = alarm_engine.key_command

        async def late_switch(*args, **kwargs):
            switch()
            return await dispatch(*args, **kwargs)

        monkeypatch.setattr(alarm_engine, "key_command", late_switch)
    timer.db.commit()
    assert not any(row["ok"] for row in tick(MON + timedelta(hours=1)))
    assert not tick(MON + timedelta(hours=1, seconds=30))
    assert timer.posts == writes
    timer.db.rollback()
    assert not timer.db.query(PlayHistory).filter(PlayHistory.ended_at.is_not(None)).count()


@pytest.mark.parametrize("failure", ["lost", "pending"])
def test_unverified_start_cannot_authorize_end_or_replay(timer, monkeypatch, failure):
    async def uncertain(*args, **kwargs):
        if failure == "lost":
            raise TimeoutError("lost reply")
        return {ID: {"verified": False}}

    monkeypatch.setattr(alarm_engine, "_play_schedule_devices", uncertain)
    save(timer)
    assert tick(MON)[0]["ok"] is False
    assert not tick(MON + timedelta(hours=1))
    assert not tick(MON + timedelta(days=1))
    assert not enabled(timer)
    assert not timer.constructed


@pytest.mark.parametrize("second", [
    {"volume": 12},
    {"device_ids": ["SECOND"], "multiroom_master_id": "SECOND", "multiroom_member_ids": [ID], "end_time": ""},
])
def test_lowest_id_wins_room_for_the_entire_minute_including_group_members(timer, second):
    first = save(timer, volume=7, end_time="")
    save(timer, **second)
    result, = tick(MON)
    assert result["verified"] and result["schedule"]["id"] == first
    assert not tick(MON + timedelta(seconds=30))
    assert not tick(MON + timedelta(hours=1))
    assert not tick(MON + timedelta(days=1))
    assert not enabled(timer)
    assert timer.raw["/volume"] == volume(7)
    assert [path for path, _ in timer.posts].count("/select") == 1


def test_preview_does_not_reserve_and_other_rooms_still_run(timer, monkeypatch):
    save(timer, dry_run=True)
    first = save(timer, days="daily")
    second = save(timer, days="daily", device_ids=["OTHER"])
    calls = []

    async def dispatch(row, db, **kwargs):
        calls.append(row.id)
        return {"ok": True}

    monkeypatch.setattr(alarm_engine, "trigger_schedule", dispatch)
    assert len(tick(MON)) == 3
    assert calls[-2:] == [first, second]
    assert not tick(MON + timedelta(seconds=30))


def test_classic_room_claim_outlives_retired_once_alarm_in_lab(timer):
    change(timer, {**alarm(timer), "at": "07:00"})
    save(timer, end_time="")
    assert tick(MON)[0]["verified"] and not enabled(timer)
    timer.raw["/now_playing"] = now()
    assert lab_tick(timer, MON.timestamp() + 15)["journal"][0][1] == "OTHER_TIMER"
    assert [path for path, _ in timer.posts].count("/select") == 1


def test_clear_schedules_does_not_leave_an_old_claim_for_reused_ids(timer):
    save(timer)
    assert tick(MON)[0]["verified"]
    assert timer.web.delete("/api/schedules").status_code == 200
    save(timer)
    assert not tick(MON + timedelta(hours=1))
    assert tick(MON + timedelta(days=1))[0]["verified"]


def test_web_restart_closes_preboot_session_and_cannot_stop_it(rig, monkeypatch):
    # Two web lifespans exercise main.lifespan's reconcile_open_play_history,
    # not just the SessionLocal() reopen that occurs on every timer tick.
    monkeypatch.setattr(alarm_engine, "_schedule_timezone", lambda db: BERLIN)
    monkeypatch.setattr(alarm_engine, "SoundTouchClient", rig.factory)
    monkeypatch.setattr(station_activation, "radio_client_for", rig.factory)
    monkeypatch.setattr(station_activation, "station_location", lambda d, **_: d.stream_url)
    rig.station.stream_url = LOCATION
    rig.station.is_direct_audio = 1
    rig.station.stream_format = "mp3"
    rig.db.commit()
    with TestClient(create_web_app(background_tasks=False)) as rig.web:
        save(rig, stop_action="standby")
        started, = tick(MON)
        assert started.get("verified"), started
        assert rig.db.query(PlayHistory).filter_by(trigger_type="timer").one().ended_at is None
        rig.db.rollback()
    writes = list(rig.posts)
    with TestClient(create_web_app(background_tasks=False)) as rig.web:
        before = rig.db.query(PlayHistory).filter_by(trigger_type="timer").one()
        assert before.ended_at is not None and before.end_reason == "startup_reconciliation"
        result, = tick(MON + timedelta(hours=1))
        assert not result["ok"] and "no longer current" in result["error"]
        assert not tick(MON + timedelta(days=1))
        assert rig.posts == writes and not enabled(rig)


def test_live_group_end_rejected_on_creation_edit_and_activation(timer):
    group = {"device_ids": [ID], "multiroom_master_id": ID, "multiroom_member_ids": ["SECOND"],
             "start_time": "07:00", "end_time": "08:00", "dry_run": False}
    bad = timer.web.post("/api/schedules", json=group)
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "MULTIROOM_END_UNSUPPORTED"
    assert not enabled(timer)
    uid = save(timer, **{**group, "dry_run": True})
    base = f"/api/schedules/{uid}"
    assert timer.web.post(base, json={"dry_run": False}).status_code == 422
    assert timer.web.post(base + "/trigger", json={}).json()["dry_run"] is True
    # Legacy data predating the validation is still editable and removable.
    row = timer.db.get(ScheduledAction, uid)
    row.dry_run = 0
    timer.db.commit()
    assert timer.web.post(base + "/trigger", json={"dry_run": False}).status_code == 422
    assert timer.web.post(base + "/enable", json={"enabled": False}).status_code == 200
    assert timer.web.post(base + "/enable", json={"enabled": True}).status_code == 422
    assert timer.web.post(base, json={"enabled": True}).status_code == 422
    assert not enabled(timer)
    assert timer.web.post(base, json={"end_time": "", "enabled": True}).status_code == 200
    assert enabled(timer) == {uid}
    assert not timer.constructed


def test_legacy_group_end_blocked_before_dispatch_or_reserving_rooms(timer):
    row = ScheduledAction(start_time="07:00", end_time="08:00", dry_run=0,
                          multiroom_master_id=ID, multiroom_member_ids="SECOND")
    timer.db.add(row)
    timer.db.commit()
    valid = save(timer, end_time="")

    async def forbidden(*args, **kwargs):
        pytest.fail("unverifiable end must block group dispatch")

    with app_db.SessionLocal() as db:
        blocked, played = asyncio.run(alarm_engine.run_alarm_engine_once(db, MON, start_zone=forbidden))
    assert blocked["error"] == "MULTIROOM_END_UNSUPPORTED" and blocked["verified"] is False
    assert played["verified"] and played["schedule"]["id"] == valid
    assert not enabled(timer)


def test_daily_to_once_rearms_without_releasing_current_room_claim(timer):
    uid = save(timer, days="daily", end_time="")
    assert tick(MON)[0]["verified"]
    response = timer.web.post(f"/api/schedules/{uid}", json={"days": "once"})
    assert response.status_code == 200
    with app_db.SessionLocal() as db:
        assert db.query(RuntimeState).filter_by(key=f"alarm:last_run:{uid}").count() == 0
        assert db.query(RuntimeState).filter_by(key=f"alarm:room:{ID}").count() == 1
    assert not tick(MON + timedelta(minutes=1))
    assert enabled(timer) == {uid}
    assert tick(MON + timedelta(days=1))[0]["verified"]
    assert not enabled(timer)
    assert not tick(MON + timedelta(days=2))


def test_duplicate_device_ids_dispatch_only_once(timer):
    save(timer, device_ids=[ID, ID, f" {ID} "])
    assert tick(MON)[0]["verified"]
    assert [path for path, _ in timer.posts].count("/select") == 1
    assert timer.db.query(PlayHistory).filter_by(trigger_type="timer").count() == 1


@pytest.mark.parametrize("route", ["new", "edit", "enable"])
def test_text_false_cannot_rearm_or_enable_a_live_plan(timer, route):
    uid = save(timer, enabled=False)
    if route == "new":
        path = "/api/schedules"
    else:
        path = f"/api/schedules/{uid}" + ("/enable" if route == "enable" else "")
    response = timer.web.post(path, json={"enabled": "false"})
    assert response.status_code == 422
    assert not enabled(timer)
    assert not tick(MON) and not timer.constructed


@pytest.mark.parametrize("bad_end", ["07:00", "24:00", "7:1", "08:00:00"])
def test_invalid_live_stop_cannot_leave_timer_running(timer, bad_end):
    uid = save(timer, end_time="00:00")
    response = timer.web.post(f"/api/schedules/{uid}", json={"end_time": bad_end})
    assert response.status_code == 422
    assert timer.web.get("/api/schedules").json()[0]["end_time"] == "00:00"


@pytest.mark.parametrize("changes", [
    {"volume": True}, {"volume": -1}, {"volume": 101}, {"volume": 5.9},
    {"preset_button": "7"}, {"station_id": "none"}, {"station_id": True},
    {"station_id": 1 << 64}, {"days": ["fri"]}, {"device_ids": [None]},
    {"device_ids": ["one,two"]}, {"multiroom_master_id": ["two"]},
    {"end_time": 0}, {"start_time": "17:32:00"}, {"days": "mondx"},
])
def test_invalid_timer_edit_is_rejected_without_changing_original_plan(timer, changes):
    uid = save(timer)
    original = timer.web.get("/api/schedules").json()
    assert timer.web.post(f"/api/schedules/{uid}", json=changes).status_code == 422
    assert timer.web.get("/api/schedules").json() == original
    assert not timer.constructed


def test_multi_target_alarm_resolves_every_device_before_start(timer):
    save(timer, device_ids=[ID, "GONE"])
    result, = tick(MON)
    assert not result["ok"] and not timer.constructed
    assert not timer.posts and not tick(MON + timedelta(seconds=30))
    assert not timer.db.query(PlayHistory).filter_by(success=1).count()


def test_solo_master_without_members_is_an_independent_alarm(timer):
    save(timer, multiroom_master_id=ID, multiroom_member_ids=[], stop_action="standby")
    assert tick(MON)[0]["verified"]
    stopped, = tick(MON + timedelta(hours=1))
    assert stopped["verified"] and set(stopped["result"]) == {ID}
    assert [path for path, _ in timer.posts].count("/standby") == 1


@pytest.mark.parametrize("later", ["removed", "occupied", "aborted"])
def test_unstarted_rooms_never_block_a_confirmed_room_end(timer, monkeypatch, later):
    from basswiesn.app.models import Device

    timer.db.add(Device(device_id="SECOND", ip_address="192.0.2.82", name="Second"))
    rooms = [ID, "SECOND"]
    if later == "aborted":
        timer.db.add(Device(device_id="THIRD", ip_address="192.0.2.83", name="Third"))
        rooms.append("THIRD")
    timer.db.commit()
    if later == "occupied":
        save(timer, device_ids=["SECOND"], start_time="08:00", end_time="")
    primary = save(timer, device_ids=rooms, stop_action="standby")
    start = station_activation.start_scheduled
    attempted = []

    async def dispatch(db, device_id, *args):
        attempted.append(device_id)
        if device_id == "SECOND":
            raise TimeoutError("no second receipt")
        return await start(db, device_id, *args)

    monkeypatch.setattr(station_activation, "start_scheduled", dispatch)
    result, = tick(MON)
    assert attempted == [ID, "SECOND"] and not result["ok"]
    if later == "aborted":
        assert result["result"]["THIRD"]["skipped"] is True
        history = timer.db.query(PlayHistory).filter_by(device_id="THIRD").one()
        assert history.error_message == "NOT_ATTEMPTED"
    if later == "removed":
        timer.db.query(Device).filter_by(device_id="SECOND").delete()
        timer.db.commit()
    results = tick(MON + timedelta(hours=1))
    stopped, = (r for r in results if r.get("schedule_id") == primary)
    assert not stopped["ok"] and set(stopped["result"]) == {ID}
    assert stopped["result"][ID]["ok"]
    assert [path for path, _ in timer.posts].count("/standby") == 1
    assert not tick(MON + timedelta(hours=1, seconds=30))


@pytest.mark.parametrize("failure", ["timeout", "pending"])
def test_independent_timer_keeps_confirmed_start_when_a_later_room_fails(timer, monkeypatch, failure):
    from basswiesn.app.models import Device
    from basswiesn.app.services.device_policy import device_lock

    timer.db.add(Device(device_id="SECOND", ip_address="192.0.2.82", name="Second"))
    timer.db.commit()
    save(timer, device_ids=[ID, "SECOND"], stop_action="standby")
    start = station_activation.start_scheduled
    attempted = []

    async def dispatch(db, device_id, *args):
        attempted.append(device_id)
        if device_id == "SECOND":
            if failure == "timeout":
                raise TimeoutError("no second receipt")
            return {"verified": False}
        assert device_lock("SECOND").owned_by_current_task()
        return await start(db, device_id, *args)

    monkeypatch.setattr(station_activation, "start_scheduled", dispatch)
    result, = tick(MON)
    assert attempted == [ID, "SECOND"]
    assert not result["ok"] and not result["verified"]
    assert {r.device_id: r.success for r in timer.db.query(PlayHistory)} == {ID: 1, "SECOND": 0}
    assert not tick(MON + timedelta(seconds=30))
    stopped, = tick(MON + timedelta(hours=1))
    assert set(stopped["result"]) == {ID} and stopped["result"][ID]["ok"]
    assert not stopped["ok"] and not stopped["verified"]
    assert not tick(MON + timedelta(hours=1, seconds=30))
    assert [path for path, _ in timer.posts].count("/standby") == 1
    assert not timer.db.query(PlayHistory).filter_by(ended_at=None).count()


def test_delete_during_dispatch_does_not_abort_remaining_timers(timer, monkeypatch):
    ids = [save(timer, dry_run=True, end_time="") for _ in range(3)]
    calls = []

    async def dispatch(row, db, **kwargs):
        calls.append(row.id)
        if len(calls) == 1:
            with app_db.SessionLocal() as concurrent:
                concurrent.query(ScheduledAction).filter(ScheduledAction.id.in_(ids[:2])).delete()
                concurrent.commit()
            raise TimeoutError("lost reply")
        return {"ok": True}

    monkeypatch.setattr(alarm_engine, "trigger_schedule", dispatch)
    failed, completed = tick(MON)
    assert not failed["ok"] and failed["schedule_id"] == ids[0] and completed["ok"]
    assert calls == [ids[0], ids[2]]


def test_clock_crossing_minute_never_dispatches_a_late_second_alarm(timer, monkeypatch):
    first, second = [save(timer, dry_run=True, end_time="") for _ in range(2)]

    class Clock(datetime):
        local = MON

        @classmethod
        def now(cls, tz=None):
            return cls.local.astimezone(tz)

    async def delay(row, db, **kwargs):
        assert row.id == first
        Clock.local += timedelta(minutes=1)
        return {"ok": True}

    monkeypatch.setattr(alarm_engine, "datetime", Clock)
    monkeypatch.setattr(alarm_engine, "trigger_schedule", delay)
    assert tick(None) == [{"ok": True}]
    assert enabled(timer) == {second}
