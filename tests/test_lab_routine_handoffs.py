"""Reopen the saved room between decisions; no network or wall-clock waits."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi.testclient import TestClient
import pytest

from basswiesn.app.main import create_web_app
from basswiesn.app.models import Setting, Station
from basswiesn.app.routers import stations_presets
from basswiesn.app.services import lab_routine_radio, lab_routine_runner as runner, station_reserve
from basswiesn.app.services.lab_routines import load_rules, store
from test_lab_alarm_agenda import BERLIN, freeze
from test_lab_routines import ID, PATH, SLEEP, alarm, change, lab as lab, now, rig as rig, screen, tick

pytestmark = pytest.mark.integration


def _backup(lab, *, resolved=""):
    backup = Station(name="Alternative", stream_url="http://192.0.2.81/stream.mp3",
                     stream_url_resolved=resolved, stream_format="mp3", is_direct_audio=1)
    lab.db.add(backup)
    lab.db.commit()
    return {"kind": "fallback", "station": lab.station.id, "reserves": [backup.id], "wait": 60}


@pytest.mark.parametrize("lead", [20, 60])
def test_standby_ends_monitor_before_alarm_restarts_same_station(lab, monkeypatch, lead):
    local = datetime(2030, 3, 4, 6, 30, tzinfo=BERLIN)
    start = int(local.timestamp())
    freeze(lab, monkeypatch, datetime.fromtimestamp(start - lead, BERLIN))
    plan = _backup(lab)
    change(lab, plan)
    change(lab, {**alarm(lab), "target": 2, "minutes": 0})
    primary = lab.station.stream_url
    probes = []

    async def probe(address):
        probes.append(address)
        if address == primary:
            return {"status": "BROKEN", "http_status": 410, "reachable": False}
        return {"status": "VALID", "http_status": 200, "reachable": True,
                "mime": "audio/mpeg", "has_payload": True}

    monkeypatch.setattr(station_reserve, "_check", probe)
    # The listener switched off before the monitor's next poll. The alarm
    # observes standby, then starts its own, separate playback on that station.
    lab.raw["/now_playing"] = now()
    assert tick(lab, start)["phase"] == "REVIEW"
    for offset in range(15, 181, 15):
        tick(lab, start + offset)
    monitor, wake = screen(lab)["rules"]
    assert wake["journal"][0][1] == "ALARM_STARTED"
    assert [path for path, _ in lab.posts].count("/select") == 1
    assert not probes
    assert not monitor["enabled"] and monitor["phase"] == "REVIEW"
    assert monitor["journal"][0][1] == "CHANGED"


def test_interrupted_claim_while_waiting_for_device_blocks_another_alarm(lab, monkeypatch):
    local = datetime(2030, 3, 4, 6, 30, tzinfo=BERLIN)
    freeze(lab, monkeypatch, local)
    change(lab, {**alarm(lab), "at": "06:28"})
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    transaction = runner.device_transaction

    @asynccontextmanager
    async def after_interrupted_action(targets):
        # A previous owner lost its reply after the scheduler listed this room.
        first, _ = load_rules(lab.db, ID)
        first.phase = "CLAIMED"
        store(lab.db, first)
        async with transaction(targets):
            yield

    monkeypatch.setattr(runner, "device_transaction", after_interrupted_action)
    tick(lab, local.timestamp())
    assert not lab.constructed and not lab.posts
    first, second = screen(lab)["rules"]
    assert first["phase"] == "CLAIMED"
    assert second["phase"] == "WAIT" and not second["journal"] and not second["minute"]


def test_web_restart_between_sleep_write_and_readback_keeps_room_paused(rig, monkeypatch):
    local = datetime(2030, 3, 4, 6, 29, tzinfo=BERLIN)
    freeze(rig, monkeypatch, local)
    rig.db.add(Setting(key="ui_mode", value="lab"))
    rig.db.commit()
    monkeypatch.setattr(lab_routine_radio, "SoundTouchClient", rig.factory)
    rig.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE", rig.station.stream_url)
    for path in ("/now_playing", "/volume"):
        rig.raw[path] = rig.raw[path].replace(">", f' deviceID="{ID}">', 1)
    with TestClient(create_web_app(background_tasks=False)) as rig.web:
        sleep, = change(rig, SLEEP)
        change(rig, alarm(rig))
        rig.error = asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            tick(rig, sleep["next_check"])
        assert [path for path, _ in rig.posts] == ["/volume"]

    calls = rig.constructed
    rig.error = None
    rig.raw["/now_playing"] = now()
    with TestClient(create_web_app(background_tasks=False)) as rig.web:
        tick(rig, local.timestamp() + 60)
        pending, wake = screen(rig)["rules"]
        assert pending["phase"] == "CLAIMED" and wake["next_alarm"] is None
        assert not wake["journal"] and not wake["minute"]
        stopped, wake = change(rig, action="disable", uid=sleep["uid"])
        assert stopped["phase"] == "REVIEW" and wake["next_alarm"] is not None
        assert rig.constructed == calls and len(rig.posts) == 1


def test_two_station_ids_resolving_to_same_stream_are_not_a_fallback(lab):
    plan = _backup(lab, resolved=lab.station.stream_url)
    view = screen(lab)
    assert lab.station.stream_url not in str(view)
    assert len({row["direct_group"] for row in view["stations"]}) == 1
    response = lab.web.post(PATH, json={"revision": view["revision"], "action": "save",
                                        "confirm": True, "plan": plan})
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "DUPLICATE_STREAM"
    assert not screen(lab)["rules"] and not lab.constructed


@pytest.mark.parametrize("kind", ["sleep", "fallback", "alarm"])
def test_browser_changes_station_and_returns_between_polls(lab, monkeypatch, kind):
    local = datetime(2030, 3, 4, 6, 30, tzinfo=BERLIN)
    freeze(lab, monkeypatch, local)
    backup = _backup(lab)
    rule, = change(lab, {"sleep": SLEEP, "fallback": backup, "alarm": alarm(lab)}[kind])
    if kind == "alarm":
        lab.raw["/now_playing"] = now()
        rule = tick(lab, local.timestamp())
        assert rule["phase"] == "FADING"
    probes = []

    async def probe(address):
        probes.append(address)
        return {"status": "BROKEN", "http_status": 410, "reachable": False}

    monkeypatch.setattr(station_reserve, "_check", probe)
    monkeypatch.setattr(stations_presets, "_station_location_or_409", lambda descriptor, *_: descriptor.stream_url)
    for sid in [backup["reserves"][0], lab.station.id]:
        response = lab.web.post(f"/api/devices/{ID}/stations/{sid}/play",
                                json={"trigger": "webui", "trigger_type": "station", "memory_checked": True})
        assert response.status_code == 200 and response.json()["verified"]
    sent = list(lab.posts)
    result = tick(lab, rule["next_check"])
    assert result["phase"] == "REVIEW" and not result["enabled"]
    assert lab.posts == sent and not probes


@pytest.mark.parametrize("kind", ["sleep", "fallback"])
def test_large_backward_clock_step_expires_automation_without_contact(lab, monkeypatch, kind):
    local = datetime(2030, 3, 4, 6, 30, tzinfo=BERLIN)
    freeze(lab, monkeypatch, local)
    rule, = change(lab, SLEEP if kind == "sleep" else _backup(lab))
    contacted = lab.constructed
    result = tick(lab, local.timestamp() - 3600)
    assert result["phase"] == "REVIEW" and result["journal"][0][1] == "EXPIRED"
    assert tick(lab, rule["next_check"])["phase"] == "REVIEW"
    assert lab.constructed == contacted and not lab.posts


@pytest.mark.parametrize("kind", ["sleep", "fallback"])
def test_volume_round_trip_ends_fade_but_not_station_monitor(lab, monkeypatch, kind):
    async def probe(_):
        return {"status": "VALID", "http_status": 200, "reachable": True,
                "mime": "audio/mpeg", "has_payload": True}

    monkeypatch.setattr(station_reserve, "_check", probe)
    rule, = change(lab, SLEEP if kind == "sleep" else _backup(lab))
    for level in (14, 15):
        response = lab.web.post(f"/api/devices/{ID}/settings/volume", json={"value": level, "dry_run": False})
        assert response.status_code == 200
    result = tick(lab, rule["next_check"])
    assert result["phase"] == ("REVIEW" if kind == "sleep" else "WATCH")
    assert [path for path, _ in lab.posts] == ["/volume", "/volume"]


@pytest.mark.parametrize("local", [
    datetime(2030, 3, 31, 1, 59, 30, tzinfo=BERLIN),
    datetime(2030, 10, 27, 2, 59, 30, fold=0, tzinfo=BERLIN),
])
def test_sleep_uses_elapsed_seconds_across_normal_dst_step(lab, monkeypatch, local):
    freeze(lab, monkeypatch, local)
    rule, = change(lab, SLEEP)
    for offset in (15, 30, 45):
        assert tick(lab, rule["began"] + offset)["phase"] == "FADING"
    assert tick(lab, rule["began"] + 60)["phase"] == "DONE"
    assert lab.raw["/now_playing"] == now()


def test_rewound_date_cannot_replay_an_alarm_from_before_the_last_occurrence(lab, monkeypatch):
    local = datetime(2030, 3, 4, 6, 30, tzinfo=BERLIN)
    freeze(lab, monkeypatch, local)
    change(lab, {**alarm(lab), "days": list(range(7)), "target": 2, "minutes": 0})
    for day in (0, 1, 0):
        lab.raw["/now_playing"] = now()
        tick(lab, local.timestamp() + 86400 * day)
    assert [path for path, _ in lab.posts].count("/select") == 2
    view = screen(lab)
    assert view["rules"][0]["next_alarm"] == view["agenda"][0]["at"] == local.timestamp() + 2 * 86400


def test_future_claim_does_not_lock_out_unhandled_dates_after_clock_correction(lab, monkeypatch):
    local = datetime(2030, 3, 4, 6, 30, tzinfo=BERLIN)
    freeze(lab, monkeypatch, local)
    change(lab, {**alarm(lab), "days": list(range(7)), "target": 2, "minutes": 0})
    future = local.replace(year=2099)
    lab.raw["/now_playing"] = now()
    tick(lab, future.timestamp())
    view = screen(lab)
    assert view["rules"][0]["next_alarm"] == view["agenda"][0]["at"] == local.timestamp()
    for at in (local, future, local):
        lab.raw["/now_playing"] = now()
        tick(lab, at.timestamp())
    assert [path for path, _ in lab.posts].count("/select") == 2
