"""Exercise the actual scheduler and radio services with a stateful XML transport."""
import asyncio
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
import pytest

from basswiesn.app.main import create_web_app
from basswiesn.app.models import Setting, Station
from basswiesn.app.routers import api
from basswiesn.app.services import lab_routine_radio, station_activation, station_reserve
from basswiesn.app.services.alarm_engine import _schedule_timezone
from basswiesn.app.services.lab_routine_runner import run_once
from basswiesn.app.services.lab_routines import load_rules, store
from test_maintenance_reboot_safety import ID, now, volume
from test_station_playback_safety import LOCATION, rig as rig

pytestmark = pytest.mark.integration
PATH = "/api/lab/routines/" + ID
SLEEP = {"kind": "sleep", "minutes": 1, "standby": True}


@pytest.fixture
def lab(rig, monkeypatch):
    rig.db.add(Setting(key="ui_mode", value="lab"))
    rig.station.is_direct_audio = 1
    rig.station.stream_url = LOCATION
    rig.station.stream_format = "mp3"
    rig.db.commit()
    rig.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE", rig.station.stream_url)
    read = rig.get_xml

    async def identified(path):
        body = await read(path)
        if path in {"/volume", "/now_playing"} and "deviceID=" not in body:
            return body.replace(">", f' deviceID="{ID}">', 1)
        return body

    rig.get_xml = identified
    monkeypatch.setattr(api, "SoundTouchClient", rig.factory)
    monkeypatch.setattr(lab_routine_radio, "SoundTouchClient", rig.factory)
    monkeypatch.setattr(station_activation, "radio_client_for", rig.factory)
    monkeypatch.setattr(station_activation, "station_location", lambda d, **_: d.stream_url)
    with TestClient(create_web_app(background_tasks=False)) as web:
        rig.web = web
        yield rig


def screen(lab):
    res = lab.web.get(PATH)
    assert res.status_code == 200, res.text
    return res.json()


def change(lab, plan=None, action="save", expect=200, **args):
    fields = {"revision": screen(lab)["revision"], "action": action, "confirm": True, **args}
    if plan:
        fields["plan"] = plan
    resp = lab.web.post(PATH, json=fields)
    assert resp.status_code == expect, resp.text
    return resp.json().get("rules", [])


def tick(lab, when):
    lab.db.rollback()
    asyncio.run(run_once(lab.db, datetime.fromtimestamp(when, UTC)))
    return screen(lab)["rules"][0]


def test_sleep_readback_on_each_change_and_standby(lab):
    rev = screen(lab)["revision"]
    assert not lab.constructed
    rule, = change(lab, SLEEP)
    assert rule["phase"] == "FADING", (rule["journal"], lab.reads)
    change(lab, SLEEP, revision=rev, expect=409)
    ts = rule["began"]
    for sec, level in [(15, 12), (30, 8), (45, 5)]:
        updated = tick(lab, ts + sec)
        assert updated["level"] == level, (updated["journal"], lab.posts)
        assert lab.raw["/volume"] == volume(level)
    assert tick(lab, ts + 60)["phase"] == "DONE"
    assert lab.raw["/now_playing"] == now()
    count = len(lab.posts)
    assert tick(lab, ts + 3600)["phase"] == "DONE" and len(lab.posts) == count
    assert change(lab, action="delete", uid=rule["uid"]) == []


def test_manual_change_blocks_late_write(lab):
    rule, = change(lab, SLEEP)
    lab.raw["/volume"] = volume(14)
    assert tick(lab, rule["began"] + 15)["phase"] == "REVIEW"
    assert not lab.posts


def test_lost_readback_not_replayed(lab):
    rule, = change(lab, SLEEP)
    lab.after_write = lambda: lab.raw.update({"/volume": TimeoutError()})
    assert tick(lab, rule["began"] + 15)["phase"] == "REVIEW"
    tick(lab, rule["began"] + 30)
    assert len(lab.posts) == 1


def test_alarm_arms_without_contact_and_fires_once(lab):
    local = datetime(2030, 3, 5, 6, 30, tzinfo=_schedule_timezone(lab.db))
    plan = {"kind": "alarm", "days": [local.weekday()], "at": "06:30", "station": lab.station.id,
            "start": 2, "target": 6, "minutes": 1}
    rule, = change(lab, plan)
    change(lab, plan, expect=409)
    change(lab, action="disable", uid=rule["uid"])
    tick(lab, local.timestamp())
    assert not lab.constructed
    change(lab, action="enable", uid=rule["uid"])
    lab.raw["/now_playing"] = now()
    ts = local.timestamp()
    assert tick(lab, ts - 60)["phase"] == "WAIT" and not lab.constructed
    fired = tick(lab, ts)
    assert fired["phase"] == "FADING", (fired["journal"], lab.posts, lab.reads)
    tick(lab, ts + 1)
    for step in (1, 2, 3, 4):
        assert tick(lab, ts + step * 15)["level"] == 2 + step
    assert [path for path, _ in lab.posts].count("/select") == 1
    assert tick(lab, (local + timedelta(days=1)).timestamp())["phase"] == "WAIT"


def test_pending_claim_suspends_other_alarms_until_user_resolves(lab):
    change(lab, alarm(lab))
    change(lab, {**alarm(lab), "at": "08:00"})
    first, _ = load_rules(lab.db)
    first.phase = "CLAIMED"
    store(lab.db, first)
    lab.raw["/now_playing"] = now()
    ts = monday(lab) + 90 * 60
    tick(lab, ts)
    assert not lab.constructed
    change(lab, action="disable", uid=first.uid)
    tick(lab, ts + 7 * 86400)
    assert [path for path, _ in lab.posts] == ["/volume", "/key", "/key", "/select"]


def test_stale_worker_cannot_override_newer_disable(lab, monkeypatch):
    from basswiesn.app.services import lab_routine_runner as runner

    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    current, = load_rules(lab.db)
    stale = current.model_copy(deep=True)
    change(lab, action="disable", uid=current.uid)
    logs = []
    monkeypatch.setattr(runner, "load_rules", lambda db: [stale])
    monkeypatch.setattr(runner, "write_masterlog", lambda *args, **kwargs: logs.append((args, kwargs)))
    assert tick(lab, monday(lab))["phase"] == "DONE"
    assert not lab.constructed and not logs


def test_final_store_failure_leaves_claim_and_safe_log(lab, monkeypatch):
    from basswiesn.app.services import lab_routine_runner as runner

    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    logs = []

    def interrupted(db, rule, *, new=False):
        if rule.phase != "CLAIMED":
            raise RuntimeError("https://example.invalid/stream?token=private")
        return store(db, rule, new=new)

    monkeypatch.setattr(runner, "store", interrupted)
    monkeypatch.setattr(runner, "write_masterlog", lambda *args, **kwargs: logs.append((args, kwargs)))
    ts = monday(lab)
    assert tick(lab, ts)["phase"] == "CLAIMED"
    assert logs == [(("lab_routine_poll_failed",), {"code": "ROOM_PROCESSING_FAILED"})]
    assert tick(lab, ts + 7 * 86400)["phase"] == "CLAIMED"
    assert [path for path, _ in lab.posts] == ["/volume", "/key", "/key", "/select"]


def test_claim_survives_restart_and_mode_gate(lab):
    r, = change(lab, SLEEP)
    rule, = load_rules(lab.db)
    lab.db.query(Setting).filter_by(key="ui_mode").update({"value": "standard"})
    lab.db.commit()
    assert lab.web.get(PATH).status_code >= 400
    asyncio.run(run_once(lab.db, datetime.fromtimestamp(r["began"] + 15, UTC)))
    assert not lab.posts
    lab.db.query(Setting).filter_by(key="ui_mode").update({"value": "lab"})
    rule.phase = "CLAIMED"
    store(lab.db, rule)
    assert tick(lab, r["began"] + 30)["phase"] == "CLAIMED" and not lab.posts


def test_reserve_requires_persistent_failure_and_restores(lab, monkeypatch):
    alt = Station(name="Alternative", stream_url="http://192.0.2.81/stream.mp3",
                  stream_format="mp3", is_direct_audio=1)
    lab.db.add(alt)
    lab.db.commit()
    broken = {lab.station.stream_url}

    async def probe(url):
        if url in broken:
            return {"status": "BROKEN", "reachable": False, "http_status": 410}
        return {"status": "VALID", "reachable": True, "mime": "audio/mpeg",
                "http_status": 200, "has_payload": True}

    monkeypatch.setattr(station_reserve, "_check", probe)
    rule, = change(lab, {"kind": "fallback", "station": lab.station.id, "reserves": [alt.id], "wait": 60})
    ts = rule["next_check"]
    first = tick(lab, ts)
    assert first["phase"] == "WATCH" and not lab.posts, first["journal"]
    switched = tick(lab, ts + 60)
    assert switched["current"] == alt.id, (switched["journal"], lab.posts)
    broken.clear()
    assert tick(lab, ts + 120)["current"] == alt.id
    assert tick(lab, ts + 180)["current"] == lab.station.id
    assert [path for path, _ in lab.posts].count("/select") == 2


def alarm(lab):
    return {"kind": "alarm", "days": [0], "at": "06:30", "station": lab.station.id,
            "start": 2, "target": 6, "minutes": 1}


def monday(lab):
    return datetime(2030, 3, 4, 6, 30, tzinfo=_schedule_timezone(lab.db)).timestamp()


@pytest.mark.parametrize("instant", [datetime(2030, 3, 4, 5, 30, tzinfo=UTC),
                                     datetime(2030, 7, 1, 4, 30, tzinfo=UTC)])
def test_immediate_sleep_is_blocked_by_local_schedule_before_contact(lab, monkeypatch, instant):
    from basswiesn.app.models import ScheduledAction
    from basswiesn.app.routers import lab_routines

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(lab_routines, "datetime", Clock)
    lab.db.add(Setting(key="default_timezone", value="Europe/Berlin"))
    lab.db.add(ScheduledAction(start_time="06:30", days="monday", device_ids=ID, dry_run=0))
    lab.db.commit()
    change(lab, {**SLEEP, "start": 2}, expect=409)
    assert not lab.constructed and not screen(lab)["rules"]


def test_overlap_never_competes_with_normal_timer(lab):
    from basswiesn.app.models import ScheduledAction
    legacy = ScheduledAction(start_time="22:01", end_time="06:31", days="sunday",
                             multiroom_member_ids=ID, dry_run=0)
    lab.db.add(legacy)
    lab.db.commit()
    change(lab, alarm(lab), expect=409)
    legacy.enabled = 0
    lab.db.commit()
    change(lab, alarm(lab))
    change(lab, {**alarm(lab), "at": "06:31"}, expect=409)
    legacy.enabled, legacy.end_time = 1, "06:30"
    lab.db.commit()
    result = tick(lab, monday(lab))
    assert result["journal"][0][1] == "OTHER_TIMER" and not lab.constructed


@pytest.mark.parametrize("path,value", [
    ("/now_playing", now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "http://example.invalid/manual.mp3")),
    ("/volume", volume(5)),
    ("/volume", volume(15, "true")),
])
def test_listener_intervenes_at_station_handoff(lab, monkeypatch, path, value):
    original = station_activation.start_scheduled

    async def intervened(*args, **kwargs):
        lab.raw[path] = value
        return await original(*args, **kwargs)

    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    monkeypatch.setattr(station_activation, "start_scheduled", intervened)
    assert tick(lab, monday(lab))["phase"] == "REVIEW"
    assert lab.raw[path] == value and not lab.posts


def test_alarm_skips_playing_then_checks_safety_during_next_fade(lab):
    from basswiesn.app.services.setup_rebuild.audio_safety import lock_audio_safety
    change(lab, alarm(lab))
    ts = monday(lab)
    skipped = tick(lab, ts)
    assert skipped["phase"] == "WAIT" and skipped["journal"][0][1] == "NOT_STANDBY"
    lab.raw["/now_playing"] = now()
    assert tick(lab, ts + 30)["phase"] == "WAIT" and not lab.posts
    ts += 7 * 86400
    assert tick(lab, ts)["phase"] == "FADING"
    count = len(lab.posts)
    lock_audio_safety(lab.db, ID, "TEST")
    assert tick(lab, ts + 15)["phase"] == "REVIEW" and len(lab.posts) == count


def test_stale_station_requires_new_approval(lab):
    change(lab, alarm(lab))
    lab.station.stream_url = "http://192.0.2.90/changed.mp3"
    lab.db.commit()
    result = tick(lab, monday(lab))
    assert result["phase"] == "REVIEW" and result["journal"][0][1] == "APPROVAL_CHANGED"
    assert not lab.constructed


def test_buffering_not_user_stop_and_timeout_not_failure(lab, monkeypatch):
    alt = Station(name="Other", stream_url="http://192.0.2.88/audio.mp3", is_direct_audio=1)
    lab.db.add(alt)
    lab.db.commit()

    results = iter([{"http_status": 404}, {"reason": "stream probe timed out"},
                    {"http_status": 410, "protected": True}, {"http_status": 429}])

    async def unavailable(_):
        result = next(results, None)
        if result is None:
            raise station_reserve.ReserveUnavailable
        return {"status": "BROKEN", "reachable": False, **result}

    monkeypatch.setattr(station_reserve, "_check", unavailable)
    rule, = change(lab, {"kind": "fallback", "station": lab.station.id, "reserves": [alt.id]})
    lab.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "BUFFERING_STATE", lab.station.stream_url)
    watch = tick(lab, rule["next_check"])
    assert watch["phase"] == "WATCH" and watch["down"] == rule["next_check"]
    for _ in range(4):
        watch = tick(lab, watch["next_check"])
        assert watch["phase"] == "WATCH" and watch["down"] is None and not lab.posts
    lab.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "STOP_STATE", lab.station.stream_url)
    assert tick(lab, watch["next_check"])["phase"] == "REVIEW" and not lab.posts


def test_temporary_server_failure_needs_radio_buffering_and_healthy_reserve(lab, monkeypatch):
    first = Station(name="Not ready", stream_url="http://192.0.2.83/a.mp3", is_direct_audio=1)
    last = Station(name="Available", stream_url="http://192.0.2.84/b.mp3", is_direct_audio=1)
    lab.db.add_all([first, last])
    lab.db.commit()

    async def probe(url):
        if url == lab.station.stream_url:
            return {"status": "BROKEN", "reachable": False, "http_status": 503}
        return {"status": "VALID", "reachable": True, "mime": "audio/mpeg",
                "http_status": 200, "has_payload": url == last.stream_url}

    monkeypatch.setattr(station_reserve, "_check", probe)
    rule, = change(lab, {"kind": "fallback", "station": lab.station.id,
                         "reserves": [first.id, last.id], "wait": 60})
    ts = rule["next_check"]
    for when in (ts, ts + 60):
        assert tick(lab, when)["down"] is None and not lab.posts
    lab.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "BUFFERING_STATE", lab.station.stream_url)
    assert tick(lab, ts + 120)["down"] == ts + 120 and not lab.posts
    after = tick(lab, ts + 180)
    assert after["current"] == last.id, after["journal"]
    assert [path for path, _ in lab.posts].count("/select") == 1


def test_sleep_stop_without_standby(lab):
    rule, = change(lab, {**SLEEP, "standby": False, "start": 10})
    assert rule["level"] == 10 and lab.raw["/volume"] == volume(10)
    for offset in (15, 30, 45, 60):
        result = tick(lab, rule["began"] + offset)
    assert result["phase"] == "DONE", (result["journal"], lab.posts)
    assert "STOP_STATE" in lab.raw["/now_playing"] and "STANDBY" not in lab.raw["/now_playing"]
    assert [path for path, _ in lab.posts].count("/key") == 2


def test_sleep_blocks_unapproved_level_or_zone(lab):
    change(lab, SLEEP, confirm=False, expect=422)
    assert not lab.constructed
    result = change(lab, {**SLEEP, "start": 16})[0]
    assert result["phase"] == "REVIEW" and result["journal"][0][1] == "NO_VOLUME_INCREASE"
    lab.raw["/getZone"] = f'<zone master="{ID}"><member ipaddress="192.0.2.43">BB22CC33DD44</member></zone>'
    group = change(lab, SLEEP)[-1]
    assert group["phase"] == "REVIEW" and group["journal"][0][1] == "GROUP_ACTIVE"
    assert not lab.posts


def test_local_removal_revokes_only_this_rooms_schedules_and_consent(lab):
    from basswiesn.app.models import Device, RuntimeState
    from basswiesn.app.services import lab_buttons, lab_diary, lab_link_trace

    def keys(device):
        return [lab_buttons._key(device), lab_diary._key(device.device_id), lab_link_trace.key(device.device_id)]

    change(lab, alarm(lab))
    template, = load_rules(lab.db, ID)
    other = Device(device_id="020000002224", ip_address="192.0.2.248", name="Other")
    other_keys = keys(other)
    first_keys = keys(lab.device)
    lab.db.add(other)
    for key in first_keys + other_keys:
        lab.db.add(RuntimeState(key=key, value="{}"))
    second = template.model_copy(update={"device_id": other.device_id, "uid":"a"*32})
    store(lab.db, second, new=True)

    def remove(confirmation):
        return lab.web.request("DELETE", "/api/devices/" + ID, json={"confirmation":confirmation})

    assert remove("NO").status_code == 400
    assert len(load_rules(lab.db)) == 2
    lab.db.rollback()
    assert remove("YES").json()["radio_write"] is False
    lab.db.rollback()
    assert [r.device_id for r in load_rules(lab.db)] == [other.device_id]
    saved = {k for (k,) in lab.db.query(RuntimeState.key).all()}
    assert set(other_keys) <= saved and set(first_keys).isdisjoint(saved)
    assert not lab.constructed


def test_protected_identity_denies_first_transport(lab):
    lab.db.add(Setting(key="protected_device_ids", value=ID))
    lab.db.commit()
    assert lab.web.get(PATH).status_code == 403
    assert lab.web.post(PATH, json={"confirm":True, "action":"save", "plan":SLEEP, "revision":"a"*64}).status_code == 403
    assert not lab.constructed and not load_rules(lab.db)


def test_outdated_sleep_does_not_contact_radio_after_long_scheduler_pause(lab):
    rule, = change(lab, SLEEP)
    count = lab.constructed
    result = tick(lab, rule["began"] + 3600)
    assert result["phase"] == "REVIEW" and result["journal"][0][1] == "EXPIRED"
    assert lab.constructed == count and not lab.posts


def test_strict_offline_change_during_probe_stops_switch(lab, monkeypatch):
    alt = Station(name="Other", stream_url="http://192.0.2.88/audio.mp3", is_direct_audio=1)
    lab.db.add(alt)
    lab.db.commit()

    async def probe(url):
        if url == lab.station.stream_url:
            return {"status": "BROKEN", "reachable": False, "http_status": 410}
        lab.db.add(Setting(key="offline_mode", value="strict"))
        lab.db.commit()
        return {"status": "VALID", "reachable": True, "mime": "audio/mpeg",
                "http_status": 200, "has_payload": True}

    monkeypatch.setattr(station_reserve, "_check", probe)
    rule, = change(lab, {"kind": "fallback", "station": lab.station.id, "reserves": [alt.id], "wait": 60})
    ts = rule["next_check"]
    assert tick(lab, ts)["phase"] == "WATCH"
    result = tick(lab, ts + 60)
    assert result["phase"] == "REVIEW" and result["journal"][0][1] == "OFFLINE_MODE"
    assert not lab.posts


def test_background_loop_survives_local_failure_and_stops_cleanly(monkeypatch):
    from basswiesn.app.services import lab_room_state, lab_routine_runner as runner

    class StopAfterTwoTicks(asyncio.Event):
        remaining = 2

        async def wait(self):
            if self.remaining:
                self.remaining -= 1
                raise TimeoutError
            self.set()
            return True

    seen = []
    logs = []

    async def poll(db, *, stop_event=None):
        assert isinstance(stop_event, StopAfterTwoTicks)
        seen.append("poll")
        if len(seen) == 1:
            raise OSError("private")

    def prune(_):
        seen.append("prune")
        raise OSError("private")

    monkeypatch.setattr(runner, "run_once", poll)
    monkeypatch.setattr(lab_room_state, "expire_samples", prune)
    monkeypatch.setattr(runner, "write_masterlog", lambda name, **kwargs: logs.append((name, kwargs)))
    asyncio.run(runner.routine_loop(StopAfterTwoTicks()))
    assert seen == ["poll", "prune", "poll"]
    assert logs == [("lab_routine_poll_failed", {"code": "LOCAL_STORE_UNAVAILABLE"}),
                    ("lab_sample_expiry_deferred", {"code": "LOCAL_STORE_UNAVAILABLE"})]


def test_alarm_approval_includes_timezone_before_and_after_save(lab):
    zone = Setting(key="default_timezone", value="Europe/Berlin")
    lab.db.add(zone)
    lab.db.commit()
    old = screen(lab)["revision"]
    zone.value = "America/New_York"
    lab.db.commit()
    stale = lab.web.post(PATH, json={"confirm":True, "action":"save", "plan":alarm(lab), "revision":old})
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"code":"ROUTINE_CONFLICT", "reason":"STALE"}
    assert not screen(lab)["rules"]
    saved, = change(lab, alarm(lab))
    assert saved["approved_timezone"] == "America/New_York"
    zone.value = "Europe/Berlin"
    lab.db.commit()
    lab.raw["/now_playing"] = now()
    result = tick(lab, monday(lab))
    assert result["phase"] == "REVIEW" and not result["enabled"]
    assert result["journal"][0][1] == "APPROVAL_CHANGED"
    enabled, = change(lab, action="enable", uid=saved["uid"])
    assert enabled["approved_timezone"] == "Europe/Berlin"
    assert not lab.constructed


def test_unexpected_details_cannot_escape_through_conflict_reason(lab, monkeypatch):
    from basswiesn.app.routers import lab_routines

    def failed(*args):
        raise ValueError("https://example.invalid/music?token=private")

    monkeypatch.setattr(lab_routines, "_check", failed)
    resp = lab.web.post(PATH, json={"confirm": True, "action": "save", "plan": alarm(lab),
                                    "revision": screen(lab)["revision"]})
    assert resp.status_code == 409 and "private" not in resp.text
    assert resp.json()["detail"] == {"code": "ROUTINE_CONFLICT", "reason": "UNCONFIRMED"}
    assert not lab.constructed and not screen(lab)["rules"]


def test_claimed_alarm_blocks_edit_and_automatic_replay_until_stopped(lab):
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    lab.error = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        tick(lab, monday(lab))
    rule, = screen(lab)["rules"]
    assert rule["phase"] == "CLAIMED" and len(lab.posts) == 1
    lab.error = None
    change(lab, alarm(lab), uid=rule["uid"], expect=409)
    change(lab, {**alarm(lab), "at": "08:00"}, expect=409)
    assert tick(lab, monday(lab))["phase"] == "CLAIMED"
    stopped, = change(lab, action="disable", uid=rule["uid"])
    assert stopped["journal"][0][1] == "VERIFY_BEFORE_RETRY"
    enabled, = change(lab, action="enable", uid=rule["uid"])
    assert enabled["phase"] == "WAIT"
    assert tick(lab, monday(lab) + 10)["phase"] == "WAIT"
    assert len(lab.posts) == 1


@pytest.mark.parametrize("path,value", [
    ("/now_playing", now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "http://example.invalid/manual.mp3")),
    ("/volume", volume(15, "true")),
    ("/getZone", f'<zone master="{ID}"><member ipaddress="192.0.2.43">BB22CC33DD44</member></zone>'),
])
def test_sleep_does_not_change_volume_after_listener_takes_over(lab, path, value):
    rule, = change(lab, SLEEP)
    lab.reads.clear()

    def intervene(read):
        # The initial observation passed; the settings writer is about to
        # collect its own backup. A user can still intervene here.
        if read == "/info" and lab.reads.count("/info") == 2:
            lab.raw[path] = value

    lab.after_read = intervene
    result = tick(lab, rule["began"] + 15)
    assert result["phase"] == "REVIEW"
    assert lab.raw[path] == value and not lab.posts


def test_repeated_autumn_minute_does_not_start_a_second_alarm(lab):
    lab.db.add(Setting(key="default_timezone", value="Europe/Berlin"))
    lab.db.commit()
    change(lab, {**alarm(lab), "days": [6], "at": "02:30", "target": 2, "minutes": 0})
    lab.raw["/now_playing"] = now()
    first = datetime(2030, 10, 27, 2, 30, tzinfo=_schedule_timezone(lab.db))
    assert tick(lab, first.timestamp())["journal"][0][1] == "ALARM_STARTED"
    count = lab.constructed
    lab.raw["/now_playing"] = now()
    tick(lab, first.replace(fold=1).timestamp())
    assert lab.constructed == count
    assert [path for path, _ in lab.posts].count("/select") == 1


@pytest.mark.parametrize("standby", [True, False], ids=["standby", "stop"])
@pytest.mark.parametrize("path,value", [
    ("/now_playing", now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "http://example.invalid/new.mp3")),
    ("/volume", volume(15, "true")),
    ("/volume", volume(15).replace("</volume>", "<targetvolume>20</targetvolume></volume>")),
], ids=["new-station", "muted", "unsettled-level"])
def test_sleep_end_cannot_adopt_new_session_during_handoff(lab, standby, path, value):
    rule, = change(lab, {**SLEEP, "standby": standby})
    lab.reads.clear()

    def intervene(read):
        # Both LAB observations still saw the old session. The underlying
        # power/key transaction sees a different but internally stable START.
        if read == "/info" and lab.reads.count("/info") == 3:
            lab.raw[path] = value

    lab.after_read = intervene
    result = tick(lab, rule["began"] + 60)
    assert result["phase"] == "REVIEW" and not result["enabled"]
    assert lab.raw[path] == value and not lab.posts


@pytest.mark.parametrize("at_read", [1, 3, 4, 6], ids=["observe", "start", "arm", "intent"])
@pytest.mark.parametrize("marker", ["<inactivityTimeoutExpired/>", "<userAccountSuspended>false</userAccountSuspended>"])
def test_restriction_at_alarm_start_or_before_dispatch_stops_wake(lab, marker, at_read):
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()

    def restrict(read):
        if read == "/now_playing" and lab.reads.count(read) == at_read:
            lab.raw[read] = now().replace("</nowPlaying>", marker + "</nowPlaying>")
        elif read == "/now_playing" and lab.reads.count(read) == at_read + 1 and not lab.posts:
            # A single transient marker already invalidates this operation.
            lab.raw[read] = now()

    lab.after_read = restrict
    result = tick(lab, monday(lab))
    assert result["phase"] == "REVIEW" and not result["enabled"]
    assert not lab.posts


def test_restriction_after_wake_only_completes_the_key_pair(lab):
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    lab.raw["/volume"] = volume(2)  # No reduction needed; POWER is the first action.

    def restrict():
        lab.raw["/now_playing"] = lab.raw["/now_playing"].replace(
            "</nowPlaying>", "<inactivityTimeoutExpired/></nowPlaying>")

    lab.after_write = restrict
    assert tick(lab, monday(lab))["phase"] == "REVIEW"
    assert [path for path, _ in lab.posts] == ["/key", "/key"]
    assert 'state="press"' in lab.posts[0][1] and 'state="release"' in lab.posts[1][1]


def test_restricted_fallback_avoids_external_probe_and_station_change(lab, monkeypatch):
    other = Station(name="Other", stream_url="http://192.0.2.86/b.mp3", is_direct_audio=1)
    lab.db.add(other)
    lab.db.commit()
    probes = []

    async def probe(link):
        probes.append(link)
        return {"status": "BROKEN", "reachable": False, "http_status": 410}

    monkeypatch.setattr(station_reserve, "_check", probe)
    rule, = change(lab, {"kind": "fallback", "station": lab.station.id, "reserves": [other.id]})
    lab.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "BUFFERING_STATE", LOCATION).replace(
        "</nowPlaying>", "<userAccountSuspended/></nowPlaying>")
    assert tick(lab, rule["next_check"])["phase"] == "REVIEW"
    assert not probes and not lab.posts


@pytest.mark.parametrize("initial,order", [
    (15, ["/volume", "/key", "/key", "/select"]),
    (2, ["/key", "/key", "/select"]),
    (1, ["/key", "/key", "/volume", "/select"]),
])
def test_alarm_wakes_at_or_below_start_level_after_verified_reduction(lab, initial, order):
    import json
    from basswiesn.app.models import ConfigBackup

    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    lab.raw["/volume"] = volume(initial)
    wake_level = []
    standby_rechecks = []
    originals = []

    def evidence():
        if len(lab.posts) == 1:
            backup = lab.db.query(ConfigBackup).filter_by(path="http8090:station-start").one()
            originals.append(json.loads(backup.content)["devices"][ID]["/volume"])
            lab.db.rollback()
        if ">POWER<" in lab.posts[-1][1] and 'state="press"' in lab.posts[-1][1]:
            wake_level.append(lab.raw["/volume"])

    def read_level(path):
        if path == "/volume" and len(lab.posts) == 1 and lab.posts[0][0] == "/volume":
            standby_rechecks.append((lab.raw["/now_playing"], lab.raw[path]))

    lab.after_write = evidence
    lab.after_read = read_level
    assert tick(lab, monday(lab))["phase"] == "FADING"
    assert [path for path, _ in lab.posts] == order
    assert len(originals) == 1 and f"<actualvolume>{initial}</actualvolume>" in originals[0]
    assert wake_level == [volume(min(2, initial))]
    if initial > 2:
        assert standby_rechecks and set(standby_rechecks) == {(now(), volume(2))}


@pytest.mark.parametrize("failure", [
    "ignored", "lost-reply", "lost-readback", "muted", "manual-source", "manual-level", "unsettled",
    "identity", "policy", "left-lab", "audio-lock", "backup", "group",
])
def test_failed_alarm_reduction_never_wakes_or_retries(lab, failure):
    from test_maintenance_reboot_safety import info
    from basswiesn.app.models import ConfigBackup
    from basswiesn.app.services.setup_rebuild.audio_safety import lock_audio_safety

    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    lab.ignore_volume = failure == "ignored"

    def intervene():
        if lab.posts[-1][0] != "/volume":
            return
        if failure == "lost-reply":
            lab.error = TimeoutError()
        elif failure == "lost-readback":
            lab.raw["/volume"] = TimeoutError()
        elif failure == "muted":
            lab.raw["/volume"] = volume(2, "true")
        elif failure == "manual-source":
            lab.raw["/now_playing"] = now("AUX", "PLAY_STATE")
        elif failure == "unsettled":
            lab.raw["/volume"] = volume(2).replace("</volume>", "<targetvolume>20</targetvolume></volume>")
        elif failure == "identity":
            lab.raw["/info"] = info("BB22CC33DD44")
        elif failure == "policy":
            lab.device.safe_mode = "always"
            lab.db.commit()
        elif failure == "left-lab":
            lab.db.query(Setting).filter_by(key="ui_mode").update({"value": "standard"})
            lab.db.commit()
        elif failure == "audio-lock":
            lock_audio_safety(lab.db, ID, "synthetic")
        elif failure == "backup":
            lab.db.query(ConfigBackup).filter_by(path="http8090:station-start").update({"content": "{}"})
            lab.db.commit()
        elif failure == "group":
            lab.raw["/getZone"] = f'<zone master="{ID}"><member ipaddress="192.0.2.43">BB22CC33DD44</member></zone>'

    reads = 0

    def change_after_confirmation(path):
        nonlocal reads
        if failure == "manual-level" and path == "/volume" and lab.posts:
            reads += 1
            if reads == 2:
                lab.raw[path] = volume(8)

    lab.after_write = intervene
    lab.after_read = change_after_confirmation
    ts = monday(lab)
    for when in (ts, ts + 15):
        lab.db.rollback()
        asyncio.run(run_once(lab.db, datetime.fromtimestamp(when, UTC)))
        result, = load_rules(lab.db)
        assert result.phase == "REVIEW" and not result.enabled
    assert lab.posts == [("/volume", "<volume>2</volume>")]


@pytest.mark.parametrize("event", ["wake", "selection"])
def test_alarm_does_not_repeat_reduction_when_volume_jumps(lab, monkeypatch, event):
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    receipts = []
    play = station_activation.start_scheduled

    async def record(*args, **kwargs):
        try:
            return await play(*args, **kwargs)
        except station_activation.StartFailure as exc:
            receipts.append(exc.detail)
            raise

    def change_level():
        path, body = lab.posts[-1]
        if ((event == "wake" and ">POWER<" in body and 'state="release"' in body)
                or (event == "selection" and path == "/select")):
            lab.raw["/volume"] = volume(10)

    lab.after_write = change_level
    monkeypatch.setattr(station_activation, "start_scheduled", record)
    assert tick(lab, monday(lab))["phase"] == "REVIEW"
    order = ["/volume", "/key", "/key"]
    assert [path for path, _ in lab.posts] == order + (["/select"] if event == "selection" else [])
    receipt, = receipts
    assert receipt["status"] == "DIVERGED" and not receipt["verified"]
    assert receipt["confirmed_volume"] is None and not receipt["automatic_retry"]
    observation = receipt["smart_volume"]
    assert observation["before"] == 15 and observation["requested"] == 2 and observation["final"] is None
    assert observation["activation"] == (10 if event == "wake" else 2)
    assert observation["matches_wake_threshold"] is (event == "wake")


@pytest.mark.parametrize("event", ["temporary-level", "mute", "invalid-source", "still-standby"])
def test_alarm_finishes_key_pair_but_does_not_select_after_uncertain_wake(lab, event):
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()

    def interrupt():
        path, body = lab.posts[-1]
        if path != "/key":
            return
        if event == "temporary-level":
            lab.raw["/volume"] = volume(10 if 'state="press"' in body else 2)
        elif event == "mute":
            lab.raw["/volume"] = volume(2, "true")
        elif 'state="release"' in body:
            lab.raw["/now_playing"] = now("INVALID_SOURCE") if event == "invalid-source" else now()

    lab.after_write = interrupt
    assert tick(lab, monday(lab))["phase"] == "REVIEW"
    assert [path for path, _ in lab.posts] == ["/volume", "/key", "/key"]
    assert 'state="release"' in lab.posts[-1][1]


def test_alarm_wake_denied_does_not_change_volume(lab):
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    lab.device.safe_mode = "always"
    lab.db.commit()
    assert tick(lab, monday(lab))["phase"] == "REVIEW"
    assert not lab.posts and lab.raw["/volume"] == volume(15)


def test_web_trigger_cannot_opt_in_to_lab_alarm_reduction(lab):
    from test_station_playback_safety import run

    lab.raw["/now_playing"] = now()
    result = run(lab, trigger="scheduler", trigger_type="timer", target_volume=2,
                 expected_unmuted=["STANDBY", 15])
    assert result["verified"]
    assert [path for path, _ in lab.posts] == ["/key", "/key", "/volume", "/select"]
