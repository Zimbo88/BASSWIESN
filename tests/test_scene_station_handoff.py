"""A scene must still own its complete group when the station starts."""
import asyncio

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import MultiroomScenario, Station
from basswiesn.app.routers import multiroom
from basswiesn.app.services import station_activation
from basswiesn.app.services.device_policy import device_lock
from test_lab_scenes import ROOMS
from test_lab_scenes import rig, web  # noqa: F401
from test_maintenance_reboot_safety import now, volume
from test_room_favorites import has_intent
from test_scenario_confirmation import CLASSIC, _approval
from test_zone_creation_safety import ADDRESSES, MASTER, MEMBER

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("event", ["direct", "joined", "member-left", "foreign-sender", "scene-deleted"])
def test_scene_station_dispatch_needs_confirmed_membership_and_live_scene(web, rig, monkeypatch, event):
    with app_db.SessionLocal() as db:
        station = Station(name="Office radio", stream_url="http://fixture.invalid/live")
        db.add(station)
        db.commit()
        station_id = station.id
    if event == "direct":
        route = "/api/multiroom/set"
        approval = {"master_device_id": MASTER, "member_device_ids": [MEMBER], "station_id": station_id,
                    "dry_run": False, "memory_checked": True, "preserve_volumes": True}
    else:
        saved = web.post(CLASSIC, json={**ROOMS, "station_id": station_id}).raise_for_status().json()
        base = f"{CLASSIC}/{saved['id']}"
        route, approval = base + "/activate", _approval(web, base)
    playing = dict.fromkeys(ADDRESSES, now("AUX", "PLAY_STATE"))
    changed = False

    def factory(ip, **kwargs):
        key = next(identity for identity, address in ADDRESSES.items() if address == ip)
        client = rig.factory(ip, **kwargs)
        read, write = client.get_xml, client.post_xml

        async def get_xml(path):
            nonlocal changed
            if path == "/now_playing":
                # The station transaction begins after the zone was verified.
                if not changed:
                    assert rig.posts[-1][:2] == (MASTER, "/setZone")
                    if event == "member-left":
                        rig.zones[MEMBER] = "<zone/>"
                    elif event == "foreign-sender":
                        rig.zones[MEMBER] = (f'<zone master="{MASTER}" senderIPAddress="192.0.2.111" '
                                             'senderIsMaster="true"/>')
                    else:
                        rig.zones[MEMBER] = f'<zone master="{MASTER}"/>'
                    changed = True
                return playing[key]
            if path == "/volume":
                return volume(rig.volumes[key])
            if path == "/presets":
                if event == "scene-deleted" and key == MEMBER and has_intent("STATION_WRITE_INTENT"):
                    with app_db.SessionLocal() as db:
                        db.query(MultiroomScenario).filter_by(id=saved["id"]).delete()
                        db.commit()
                return "<presets/>"
            if path == "/sources":
                return '<sources><sourceItem source="LOCAL_INTERNET_RADIO" status="READY"/></sources>'
            return await read(path)

        async def post_xml(path, xml):
            if path != "/select":
                return await write(path, xml)
            rig.posts.append((key, path, xml))
            playing[key] = ('<nowPlaying source="LOCAL_INTERNET_RADIO">'
                            f'<playStatus>PLAY_STATE</playStatus>{xml}</nowPlaying>')
            return "<status>OK</status>"

        client.get_xml, client.post_xml = get_xml, post_xml
        return client

    async def no_wait(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(station_activation, "station_location", lambda *a, **k: "http://192.0.2.80/station")
    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    result = web.post(route, json=approval)
    assert changed, result.text
    selected = [key for key, path, _ in rig.posts if path == "/select"]
    if event in {"direct", "joined"}:
        assert result.status_code == 200 and selected == [MASTER], result.text
        data = result.json()
        if event == "joined":
            assert data["activated"]
            data = data["result"]
        assert data["playback"]["verified"]
    else:
        assert result.status_code == 502 and not selected, result.text
        detail = result.json()["detail"]
        assert detail["reconciliation_required"] and not detail["automatic_retry"] and not detail["automatic_rollback"]
        if event == "scene-deleted":
            assert detail["error"] == "SCENARIO_CHANGED"
            with app_db.SessionLocal() as db:
                assert db.get(MultiroomScenario, saved["id"]) is None
        else:
            assert detail["error"] == "ZONE_CREATION_PRECONDITION_CHANGED" and not detail["verification"]
    assert sum(path == "/setZone" for _, path, _ in rig.posts) == 1
    assert rig.volumes == {MASTER: 12, MEMBER: 24}
    assert all(not device_lock(key).locked() for key in ADDRESSES)
