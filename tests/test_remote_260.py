"""Remote regression checks. All radio transports are test doubles."""
import json
from hashlib import sha256

from fastapi.testclient import TestClient
import pytest
from xml.etree import ElementTree as ET

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.routers import multiroom, telemetry
from test_settings_write_safety import BUILD, info


@pytest.mark.parametrize("muted", ["true", "false"])
def test_multiroom_volume_contract_uses_observed_muteenabled(muted):
    value = multiroom._volume_contract(ET.fromstring(
        f'<volume><actualvolume>1</actualvolume><targetvolume>1</targetvolume><muteenabled>{muted}</muteenabled></volume>'
    ), None)
    assert value["muted"] is (muted == "true")
    assert value["actual"] == 1


@pytest.fixture
def remote_api(monkeypatch):
    calls = []
    state = {"zone": "<zone />", "wrong_identity": False, "broken": "", "allowed": "true", "zone_result": None}
    ids = {"192.0.2.41": "REMOTE-A", "192.0.2.42": "REMOTE-B"}
    with app_db.SessionLocal() as db:
        for ip, device_id in ids.items():
            db.add(Device(device_id=device_id, ip_address=ip, name=device_id, reachable=True,
                          model='SoundTouch 30', firmware=BUILD, info_xml=info(device_id=device_id)))
        db.commit()

    class Radio:
        def __init__(self, ip, **kwargs):
            self.ip = ip

        async def get_xml(self, endpoint):
            calls.append((self.ip, "GET", endpoint))
            if endpoint == state["broken"]:
                raise TimeoutError()
            if endpoint == "/info":
                return info(device_id='WRONG' if state['wrong_identity'] else ids[self.ip])
            return {
                "/now_playing": '<nowPlaying source="LOCAL_INTERNET_RADIO"><stationName>Example Station</stationName><track>Example Track</track><artist>Example Artist</artist><playStatus>PLAY_STATE</playStatus></nowPlaying>',
                "/volume": '<volume><actualvolume>23</actualvolume><targetvolume>23</targetvolume><muteenabled>false</muteenabled></volume>',
                "/getZone": state["zone"],
                "/sources": f'<sources><sourceItem source="LOCAL_INTERNET_RADIO" multiroomallowed="{state["allowed"]}" /></sources>',
                "/presets": "<presets />",
                "/rebroadcastlatencymode": '<rebroadcastlatencymode mode="SYNC_TO_ZONE" />',
            }[endpoint]

        async def post_xml(self, endpoint, body):
            calls.append((self.ip, "POST", endpoint))
            # Every write sees fresh /info and durable per-radio backups.
            assert calls[-2] == (self.ip, "GET", "/info")
            with app_db.SessionLocal() as db:
                assert db.query(ConfigBackup).count() == 3
            assert endpoint != "/volume"
            if endpoint == "/setZone":
                state["zone"] = state["zone_result"] or body
            return "<status>OK</status>"

    monkeypatch.setattr(telemetry, "SoundTouchClient", Radio)
    monkeypatch.setattr(multiroom, "SoundTouchClient", Radio)

    async def no_sleep(_):
        pass

    monkeypatch.setattr(multiroom.asyncio, "sleep", no_sleep)
    with TestClient(create_web_app(background_tasks=False)) as client:
        yield client, state, calls


def test_structured_remote_state_reads_only_target_with_identity(remote_api):
    client, state, calls = remote_api
    response = client.get("/api/devices/REMOTE-A/remote-state")
    assert response.status_code == 200
    result = response.json()
    assert result["verified"] is True
    assert result["volume"] == 23
    assert result["now_playing"]["artist"] == "Example Artist"
    assert result["play_status"] == "PLAY_STATE"
    assert [call[2] for call in calls] == ["/info", "/now_playing", "/info", "/volume"]
    assert all(call[:2] == ("192.0.2.41", "GET") for call in calls)


def test_remote_identity_mismatch_stops_followups(remote_api):
    client, state, calls = remote_api
    state["wrong_identity"] = True
    assert client.get("/api/devices/REMOTE-A/remote-state").status_code == 409
    assert calls == [("192.0.2.41", "GET", "/info")]


def test_remote_failed_volume_is_not_reported_as_zero(remote_api):
    client, state, calls = remote_api
    state["broken"] = "/volume"
    response = client.get("/api/devices/REMOTE-A/remote-state")
    assert response.status_code == 502
    assert "volume" not in response.json()


def test_remote_group_backups_and_readback_without_volume_writes(remote_api):
    client, state, calls = remote_api
    response = client.post("/api/multiroom/remote-start", json={"master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"], "volume": 99})
    assert response.status_code == 200, response.json()
    result = response.json()
    assert result["automatic_volume_action"] == "NONE"
    assert result["preserve_volumes"] is True
    assert len(result["verification"]) == 2
    assert all(item["ok"] and item["volume"] == 23 for item in result["verification"])
    assert len(result["backup_ids"]) == 2
    assert not any(method == "POST" and endpoint in {"/volume", "/key", "/select"} for _, method, endpoint in calls)
    with app_db.SessionLocal() as db:
        for row in db.query(ConfigBackup).filter(ConfigBackup.id.in_(result['backup_ids'])).all():
            data = json.loads(row.content)
            assert data["sha256"] == {path: sha256(xml.encode()).hexdigest() for path, xml in data["http"].items()}


@pytest.mark.parametrize("failure", ["identity", "backup", "source", "zone"])
def test_remote_group_preflight_failure_never_writes(remote_api, failure):
    client, state, calls = remote_api
    if failure == "identity": state["wrong_identity"] = True
    elif failure == "backup": state["broken"] = "/presets"
    elif failure == "source": state["allowed"] = "false"
    else: state["zone"] = '<zone master="OTHER" />'
    response = client.post("/api/multiroom/remote-start", json={"master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"]})
    assert response.status_code in {409, 502}
    assert not any(method == "POST" for _, method, _ in calls)


@pytest.mark.parametrize("endpoint", ["/now_playing", "/sources", "/presets", "/getZone", "/volume"])
def test_remote_snapshot_cannot_combine_different_radios(remote_api, monkeypatch, endpoint):
    client, _, calls = remote_api
    read = multiroom.SoundTouchClient.get_xml

    async def swapped(self, path):
        xml = await read(self, path)
        if self.ip == "192.0.2.41" and path == endpoint:
            root = ET.fromstring(xml)
            root.set("deviceID", "REMOTE-B")
            return ET.tostring(root, encoding="unicode")
        return xml

    monkeypatch.setattr(multiroom.SoundTouchClient, "get_xml", swapped)
    response = client.post("/api/multiroom/remote-start", json={
        "master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"],
    })
    assert response.status_code in {409, 502}
    assert not any(method == "POST" for _, method, _ in calls)
    with app_db.SessionLocal() as db:
        assert not db.query(ConfigBackup).count()


def test_remote_rejoin_after_coordinator_retains_own_id(remote_api, monkeypatch):
    client, state, calls = remote_api
    read = multiroom.SoundTouchClient.get_xml

    async def after_clear(self, path):
        xml = await read(self, path)
        if self.ip == "192.0.2.41" and path == "/getZone" and state["zone"] == "<zone />":
            return '<zone master="REMOTE-A"/>'
        return xml

    monkeypatch.setattr(multiroom.SoundTouchClient, "get_xml", after_clear)
    response = client.post("/api/multiroom/remote-start", json={
        "master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"],
    })
    assert response.status_code == 200, response.text
    assert all(item["ok"] for item in response.json()["verification"])
    assert sum(method == "POST" and path == "/setZone" for _, method, path in calls) == 1


@pytest.mark.parametrize("when", ["member_backup", "after_latency", "source_switched", "already_grouped"])
def test_remote_source_must_still_allow_sharing_at_dispatch(remote_api, monkeypatch, when):
    client, state, calls = remote_api
    read = multiroom.SoundTouchClient.get_xml

    async def switched(self, path):
        if when == "member_backup" and self.ip == "192.0.2.42":
            state["allowed"] = "false"
        if when == "after_latency" and any(method == "POST" for _, method, _ in calls):
            state["allowed"] = "false"
        xml = await read(self, path)
        if ("192.0.2.42", "GET", "/rebroadcastlatencymode") in calls:
            if when == "source_switched" and self.ip == "192.0.2.41" and path in {"/sources", "/now_playing"}:
                # Another shareable source is still not the reviewed one.
                return xml.replace("LOCAL_INTERNET_RADIO", "AUX")
            if when == "already_grouped" and path == "/getZone":
                return '<zone master="REMOTE-A"><member>REMOTE-B</member></zone>'
        return xml

    monkeypatch.setattr(multiroom.SoundTouchClient, "get_xml", switched)
    response = client.post("/api/multiroom/remote-start", json={
        "master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"],
    })
    writes = [path for _, method, path in calls if method == "POST"]
    assert "/setZone" not in writes
    if when != "after_latency":
        assert response.status_code == 409 and not writes
    else:
        assert response.status_code == 502 and writes
        assert response.json()["detail"]["cause"]["reconciliation_required"]


@pytest.mark.parametrize("volume", [
    '<volume deviceID="REMOTE-B"><actualvolume>7</actualvolume></volume>',
    '<volume><actualvolume deviceID="REMOTE-B">7</actualvolume></volume>',
    "<volume><actualvolume>7</actualvolume><actualvolume>8</actualvolume></volume>",
    "<volume><actualvolume>Infinity</actualvolume></volume>",
    "<volume><actualvolume>7.5</actualvolume></volume>",
    "<error/>",
])
def test_bad_optional_volume_preserves_only_independent_status(remote_api, monkeypatch, volume):
    client, _, calls = remote_api
    read = multiroom.SoundTouchClient.get_xml

    async def invalid(self, path):
        return volume if path == "/volume" else await read(self, path)

    monkeypatch.setattr(multiroom.SoundTouchClient, "get_xml", invalid)
    response = client.get("/api/multiroom/status/REMOTE-A")
    assert response.status_code == 200
    result = response.json()
    assert not result["zone"]["active"] and result["source"]["known"]
    assert not result["volume"]["known"] and result["volume"]["actual"] is None
    assert not any(method == "POST" for _, method, _ in calls)


def test_remote_protected_target_never_opens_transport(remote_api, monkeypatch):
    from basswiesn.app.config import get_settings
    client, state, calls = remote_api
    try:
        with monkeypatch.context() as scoped:
            scoped.setenv("PROTECTED_DEVICE_IDS", "REMOTE-A")
            get_settings.cache_clear()
            assert client.get("/api/devices/REMOTE-A/remote-state").status_code == 403
            assert client.post("/api/multiroom/remote-start", json={"master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"]}).status_code == 403
            assert client.put("/api/devices/REMOTE-A/metadata/clock", json={"enabled": True}).status_code == 403
            assert calls == []
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("zone", [
    '<zone master="REMOTE-A" />',
    '<zone master="REMOTE-A"><member>REMOTE-B</member><member>UNREQUESTED</member></zone>',
])
def test_remote_master_only_or_extra_member_is_not_a_verified_group(remote_api, zone):
    client, state, calls = remote_api
    state["zone_result"] = zone
    response = client.post("/api/multiroom/remote-start", json={"master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"]})
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert len(detail["backup_ids"]) == 2
    assert detail["cause"]["verification"][0]["zone_ok"] is False
    assert not any(method == "POST" and endpoint == "/volume" for _, method, endpoint in calls)
