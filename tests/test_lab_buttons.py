"""Use the real LAB and transaction paths with only isolated XML fixtures."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.app.models import Device, MultiroomScenario, Preset, Setting
from basswiesn.app.routers import lab_buttons
from test_maintenance_reboot_safety import ID, info, now, volume
from test_station_playback_safety import rig as rig

pytestmark = pytest.mark.integration
BASE = "/api/lab/buttons"


@pytest.fixture
def controls(rig, monkeypatch):
    rig.db.add_all([Setting(key="ui_mode", value="lab"),
                    Device(device_id="OTHER", name="Desk", ip_address="192.0.2.43")])
    rig.db.commit()
    monkeypatch.setattr(lab_buttons, "SoundTouchClient", rig.factory)
    app = FastAPI()
    app.include_router(lab_buttons.router)
    with TestClient(app) as client:
        yield client


def load(controls, identity=ID):
    result = controls.post(BASE, json={"device_id": identity})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    return result.json()


def bound(controls, kind, key="1"):
    data = load(controls)
    choice = next(item for item in data["choices"] if item["action"] == kind)
    result = controls.post(BASE+"/save", json={"device_id": ID, "gesture": key, "revision": data["revision"],
                                                "choice": choice["ref"], "enabled": True})
    assert result.status_code == 200
    return {"device_id": ID, "gesture": key, "revision": result.json()["revision"], "confirm": True}


def test_persistent_gestures_scoped_optional_and_edit_only(controls, rig):
    initial = load(controls)
    assert "example.invalid" not in str(initial)
    action = bound(controls, "station", "2+4")
    assert load(controls, "OTHER")["assignments"] == {}
    assignment = load(controls)["assignments"]["2+4"]
    edit = {"device_id": ID, "gesture": "2+4", "revision": action["revision"],
            "choice": assignment["choice"], "enabled": False}
    for key in ("4+2", "2+2", "2+4+5", "POWER", "0", "7"):
        assert controls.post(BASE+"/save", json=edit | {"gesture": key}).status_code in (409, 422)
    result = controls.post(BASE+"/save", json=edit)
    assert result.status_code == 200
    assert controls.post(BASE+"/apply", json=action).status_code == 409
    stale = action | {"revision": result.json()["revision"]}
    assert controls.post(BASE+"/apply", json=stale).status_code == 409
    assert controls.post(BASE+"/save", json=edit).status_code == 409
    assert not controls.post(BASE+"/save", json=edit | {"revision": stale["revision"],
                                                         "choice": None}).json()["assignments"]
    assert not rig.constructed and not rig.posts and not rig.db.query(Preset).count()


def test_rebinding_a_station_invalidates_the_action(controls, rig):
    payload = bound(controls, "station")
    assert controls.post(BASE+"/apply", json=payload | {"confirm": False}).status_code == 422
    assert controls.post(BASE+"/apply", json=payload | {"station_id": 88}).status_code == 422
    rig.station.stream_url = "https://example.invalid/another"
    rig.db.commit()
    assert controls.post(BASE+"/apply", json=payload).status_code == 409
    assert not rig.constructed


def test_scene_is_a_link_to_the_group_preview_not_a_shortcut_around_it(controls, rig):
    rig.db.add(MultiroomScenario(name="Home", master_device_id=ID, member_device_ids="OTHER", preserve_volumes=True))
    rig.db.commit()
    payload = bound(controls, "scene")
    assert controls.post(BASE+"/apply", json=payload).status_code == 409
    assert not rig.constructed


def test_station_uses_verified_transaction_and_rejects_repeated_submission(controls, rig):
    payload = bound(controls, "station")
    result = controls.post(BASE+"/apply", json=payload)
    assert result.json() == {"verified": True, "device_id": ID, "action": "station", "station_id": rig.station.id}
    assert controls.post(BASE+"/apply", json=payload).status_code == 409
    assert [path for path, _ in rig.posts] == ["/select"]
    assert "/now_playing" in rig.reads and not rig.db.query(Preset).count()


def test_guard_before_transport_and_mode_gate(controls, rig):
    payload = bound(controls, "night")
    rig.db.add(Setting(key="protected_device_ips", value=rig.device.ip_address))
    rig.db.commit()
    assert controls.post(BASE+"/apply", json=payload).status_code >= 400
    rig.db.query(Setting).filter_by(key="ui_mode").update({"value": "easy"})
    rig.db.commit()
    assert controls.post(BASE, json={"device_id": ID}).status_code == 409
    assert controls.post(BASE+"/apply", json=payload).status_code == 409
    assert not rig.constructed


@pytest.mark.parametrize("reason", ["quiet", "reduce", "unchanged", "muted", "group", "identity", "standby"])
def test_night_never_wakes_unmutes_raises_or_trusts_the_transport(controls, rig, reason):
    payload = bound(controls, "night")
    if reason != "standby":
        rig.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE")
    if reason == "quiet":
        rig.raw["/volume"] = volume(4)
    if reason == "unchanged":
        rig.ignore_volume = True
    if reason == "muted":
        rig.raw["/volume"] = volume(22, "true")
    if reason == "identity":
        rig.raw["/info"] = info("BB22CC33DD44")
    if reason == "group":
        rig.raw["/getZone"] = f'<zone master="{ID}"><member ipaddress="192.0.2.43">BB22CC33DD44</member></zone>'
    rig.raw["/volume"] = rig.raw["/volume"].replace("<volume>", f'<volume deviceID="{ID}">')
    rig.raw["/now_playing"] = rig.raw["/now_playing"].replace("<nowPlaying ", f'<nowPlaying deviceID="{ID}" ')
    result = controls.post(BASE+"/apply", json=payload)
    if reason in ("quiet", "reduce"):
        assert result.status_code == 200, (result.json(), rig.reads)
        assert result.json()["verified"] and result.json()["volume"] == (4 if reason == "quiet" else 10)
    else:
        assert result.status_code == 409
    assert [path for path, _ in rig.posts] == (["/volume"] if reason in ("reduce", "unchanged") else [])
