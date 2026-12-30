"""A group check must not contact even the first room until every target passes."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Setting
from basswiesn.app.routers import firmware_lab, lab_dependencies
from test_firmware_lab_api import ADDRESS, BASE, CONSENT, PRIVATE, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit

SECOND = "ROOM-SECOND"
OTHER_ADDRESS = "192.0.2.43"
URL = "/api/lab/firmware/zone/observe"
PAIR = {**CONSENT, "device_ids": [ROOM, SECOND]}


@pytest.fixture
def pair(radio: Radio, monkeypatch: pytest.MonkeyPatch) -> dict[str, Radio]:
    with app_db.SessionLocal() as db:
        db.add(Device(device_id=SECOND, ip_address=OTHER_ADDRESS, name="Second", model="SoundTouch 20"))
        db.commit()
    clients = {ROOM: radio, SECOND: Radio()}
    for identity, client in clients.items():
        client.responses.update({
            "/info": f'<info deviceID="{identity}"/>',
            "/getZone": f'<zone master="{ROOM}"><member>{ROOM}</member><member>{SECOND}</member></zone>',
            "/now_playing": (f'<nowPlaying deviceID="{identity}" source="LOCAL_INTERNET_RADIO">'
                             f'<track>{PRIVATE}</track><playStatus>PLAY_STATE</playStatus></nowPlaying>'),
        })

    def factory(host: str, *, device_id: str, **kwargs: object) -> Radio:
        assert host == {ROOM: ADDRESS, SECOND: OTHER_ADDRESS}[device_id]
        assert kwargs["trigger"] == "manual" and kwargs["request_purpose"] == "firmware_lab"
        clients[device_id].calls.append("client")
        return clients[device_id]

    monkeypatch.setattr(lab_dependencies, "SoundTouchClient", factory)
    return clients


def test_zone_snapshot(web: TestClient, pair: dict[str, Radio]) -> None:
    result = web.post(URL, json=PAIR)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert PRIVATE not in result.text and ADDRESS not in result.text
    data = result.json()
    assert data["topology"] == "CONSISTENT" and data["master_device_id"] == ROOM
    assert data["playback"] == "PLAYING" and data["acoustic_sync_verified"] is False
    for client in pair.values():
        assert client.calls == ["client", "/info", "/getZone", "/now_playing", "/info"]
    with lab_dependencies.reserve_rooms(ADDRESS, OTHER_ADDRESS):
        pass


@pytest.mark.parametrize("setting,value", [
    ("protected_device_ids", SECOND.lower()), ("protected_device_ips", OTHER_ADDRESS),
    ("ui_mode", "standard"), ("ui_mode", "easy"),
])
def test_policy_before_first_transport(web: TestClient, pair: dict[str, Radio], setting: str, value: str) -> None:
    with app_db.SessionLocal() as db:
        if setting == "ui_mode":
            db.query(Setting).filter_by(key=setting).one().value = value
        else:
            db.add(Setting(key=setting, value=value))
        db.commit()
    response = web.post(URL, json=PAIR)
    assert response.status_code == (409 if setting == "ui_mode" else 403)
    assert SECOND not in response.text and OTHER_ADDRESS not in response.text
    assert not any(c.calls for c in pair.values())


def test_invalid_or_ambiguous_request_is_not_a_probe(web: TestClient, pair: dict[str, Radio]) -> None:
    for override in [
        {"confirm": False}, {"confirm": 1}, {"device_ids": [ROOM]}, {"device_ids": [ROOM, ROOM.lower()]},
        {"device_ids": [ROOM, PRIVATE + "/path"]}, {"device_ids": [str(i) for i in range(9)]}, {"url": PRIVATE},
    ]:
        response = web.post(URL, json={**PAIR, **override})
        assert response.status_code == 422 and PRIVATE not in response.text
    assert web.post(URL, json={**PAIR, "device_ids": [ROOM, "UNKNOWN"]}).status_code == 404
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id=SECOND).one().ip_address = ADDRESS
        db.commit()
    assert web.post(URL, json=PAIR).status_code == 409
    assert not any(c.calls for c in pair.values())


def test_overlapping_observations_do_not_race(web: TestClient, pair: dict[str, Radio], monkeypatch) -> None:
    import asyncio

    entered, finish = Event(), Event()
    read = pair[SECOND].get_xml

    async def hold(path: str) -> str:
        if path == "/getZone":
            entered.set()
            assert await asyncio.to_thread(finish.wait, 6)
        return await read(path)

    monkeypatch.setattr(pair[SECOND], "get_xml", hold)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(web.post, URL, json=PAIR)
        try:
            assert entered.wait(4)
            assert web.post(BASE + "/silence", json=CONSENT).json()["detail"]["code"] == "RADIO_BUSY"
            assert web.post(URL, json=PAIR).status_code == 409
        finally:
            finish.set()
        assert pending.result(timeout=5).status_code == 200
    assert all(r.calls.count("client") == 1 for r in pair.values())
    with lab_dependencies.reserve_rooms(ADDRESS, OTHER_ADDRESS):
        pass


@pytest.mark.parametrize("error,expected", [(TimeoutError(PRIVATE), 504), (RuntimeError(PRIVATE), 502)])
def test_sampling_failure_releases_all_rooms(web: TestClient, pair, monkeypatch, error, expected) -> None:
    async def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(firmware_lab, "observe_zone", fail)
    reply = web.post(URL, json=PAIR)
    assert reply.status_code == expected and PRIVATE not in reply.text
    with lab_dependencies.reserve_rooms(ADDRESS, OTHER_ADDRESS):
        pass
