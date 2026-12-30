"""Offline: simulated /select and an actual one-shot local Unix channel, never a radio."""
import asyncio
import base64
import sys
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_cloud_app, create_web_app
from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal, Setting, Station
from basswiesn.app.services import announcement_lab as lab
from basswiesn.app.services.announcement_clip import Clip, ClipOwner, connect_clip, relay_frames
from basswiesn.app.services.orion import StationDescriptor, decode_orion_data, station_location
from basswiesn.app.services.xml import content_item_xml
from test_direct_select_transaction import BUILD, ID, info

pytestmark = [pytest.mark.integration, pytest.mark.skipif(sys.platform != "linux", reason="Linux abstract per-owner channel")]
CHECK = "/api/lab/announcements/check"
PLAY = "/api/lab/announcements/play"
IP = "192.0.2.42"
PRIVATE = b"private-test-clip"
# Raw structural test frames with ancillary marker bytes, not a decoding test.
DATA = (b"\xff\xfb\x94\x00" + bytes(380 - len(PRIVATE)) + PRIVATE) * 10
BODY = {"device_id": ID, "confirm": True, "clip": base64.b64encode(DATA).decode()}


def _request(token):
    return {"device_id": ID, "revision": token, "confirmation": "PLAY_ONCE_AND_RETURN"}


class Speaker:
    def __init__(self, station_xml):
        self.original = self.now = station_xml
        self.volume = self.goal = 3
        self.muted = False
        self.zone = "<zone/>"
        self.status = "PLAY_STATE"
        self.profile = info()
        self.writes, self.contacts, self.transfers = [], [], []
        self.timeout = self.lost_reply = self.change_source = self.intervention = False
        self.consumer = None

    def factory(self, ip_address, **kwargs):
        assert ip_address == IP and kwargs["device_id"] == ID
        assert kwargs["request_purpose"] == "announcement_lab"
        self.contacts.append(ip_address)
        return self

    async def get_xml(self, path):
        if self.timeout and self.writes:
            raise TimeoutError
        if path == "/now_playing":
            return (f'<nowPlaying deviceID="{ID}" source="LOCAL_INTERNET_RADIO">{self.now}'
                    f'<playStatus>{self.status}</playStatus></nowPlaying>')
        return {
            "/volume": (f'<volume deviceID="{ID}"><actualvolume>{self.volume}</actualvolume>'
                        f'<targetvolume>{self.goal}</targetvolume><muteenabled>{str(self.muted).lower()}</muteenabled></volume>'),
            "/info": self.profile,
            "/supportedURLs": f'<supportedURLs deviceID="{ID}"><URL location="/select"/></supportedURLs>',
            "/getZone": self.zone,
            "/sources": '<sources><sourceItem source="LOCAL_INTERNET_RADIO" status="READY"/></sources>',
        }[path]

    async def receive(self, location, url):
        transport = httpx.ASGITransport(app=create_cloud_app(), client=(IP, 12345))
        async with httpx.AsyncClient(transport=transport) as cloud:
            response = await cloud.get(location)
            if response.status_code != 200:
                self.transfers.append((response.status_code, b""))
                return
            assert response.json()["audio"]["streams"][0]["streamUrl"] == url
            result = await cloud.get(url)
            self.transfers.append((result.status_code, result.content))

    async def post_xml(self, path, xml):
        assert path == "/select"
        with app_db.SessionLocal() as db:
            assert db.query(ConfigBackup).count() == len(self.writes) + 1
        self.writes.append(xml)
        self.now = xml
        if len(self.writes) == 1:
            location = ET.fromstring(xml).attrib["location"]
            data = decode_orion_data(parse_qs(urlsplit(location).query)["data"][0])
            assert data["streamUrl"].startswith("http://192.0.2.200:1516/lab-notice/")
            self.consumer = asyncio.create_task(self.receive(location, data["streamUrl"]))
            if self.intervention:
                self.goal = self.volume = 4
            if self.change_source:
                self.now = '<ContentItem source="LOCAL_INTERNET_RADIO" location="changed"/>'
            if self.lost_reply:
                raise TimeoutError
        return "<ok/>"


@pytest.fixture
def speaker(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "experimental_announcements", True)
    monkeypatch.setattr(cfg, "lan_host", "192.0.2.200")
    monkeypatch.setattr(cfg, "lan_host_configured", True)
    monkeypatch.setattr(lab, "_pending", {})
    monkeypatch.setattr(lab, "_TRAIL", 0.01)
    with app_db.SessionLocal() as db:
        station = Station(name="Fixture", stream_url="http://192.0.2.80/live.mp3")
        location = station_location(StationDescriptor(station.name, station.stream_url), db)
        radio = Speaker(content_item_xml(station, location, include_container_art=False))
        db.add_all([Setting(key="ui_mode", value="lab"), station, Device(
            device_id=ID, ip_address=IP, name="Test", model="SoundTouch 30", firmware=BUILD,
            info_xml=info(), identity_verified=True, reachable=True,
        )])
        db.commit()
    monkeypatch.setattr(lab, "SoundTouchClient", radio.factory)
    with TestClient(create_web_app(background_tasks=False)) as web:
        yield web, radio


@pytest.mark.parametrize("lost", [False, True])
def test_one_shot_return_and_no_level_write(speaker, lost):
    web, radio = speaker
    radio.lost_reply = lost
    response = web.post(CHECK, json=BODY)
    assert response.status_code == 200 and not radio.writes, response.text
    assert response.json()["volume"] == 3 and not response.json()["playback_started"]
    command = _request(response.json()["revision"])
    result = web.post(PLAY, json=command)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "RETURN_VERIFIED"
    assert result.json()["returned"] and result.json()["clip_dispatched"]
    assert not result.json()["audible_audio_verified"] and not result.json()["automatic_retry"]
    assert len(result.json()["backups"]) == 2
    assert radio.volume == radio.goal == 3
    assert len(radio.writes) == 2 and radio.writes[1] == radio.original
    assert web.post(PLAY, json=command).status_code == 409
    assert len(radio.writes) == 2
    assert PRIVATE.decode() not in result.text and BODY["clip"] not in result.text
    assert len(radio.transfers) == 1
    code, received = radio.transfers[0]
    assert code == 200 and received.count(DATA) == 1
    with app_db.SessionLocal() as db:
        for record in db.query(DeviceActionJournal):
            assert BODY["clip"] not in record.requested_state


def test_busy_radio_and_changed_file_never_write(speaker):
    from basswiesn.app.routers.lab_dependencies import reserve_rooms
    web, radio = speaker
    with reserve_rooms(IP):
        assert web.post(CHECK, json=BODY).status_code == 409
        assert not radio.contacts
    old = web.post(CHECK, json=BODY).json()["revision"]
    new = web.post(CHECK, json=BODY).json()["revision"]
    assert old != new
    assert web.post(PLAY, json=_request(old)).status_code == 409
    assert not radio.writes
    with reserve_rooms(IP):
        pass


def test_missing_reader_can_return_but_cannot_confirm_clip(speaker, monkeypatch):
    web, radio = speaker

    async def no_reader(location, url):
        return None

    monkeypatch.setattr(radio, "receive", no_reader)
    monkeypatch.setattr(lab, "_CONNECTION_TIMEOUT", 0.01)
    token = web.post(CHECK, json=BODY).json()["revision"]
    result = web.post(PLAY, json=_request(token))
    assert result.status_code == 409 and result.json()["status"] == "CLIP_UNCONFIRMED"
    assert result.json()["returned"] and not result.json()["clip_dispatched"]
    assert len(radio.writes) == 2 and radio.now == radio.original
    assert not radio.transfers


def test_return_applied_but_readback_unavailable_does_not_repeat(speaker, monkeypatch):
    web, radio = speaker
    read = radio.get_xml

    async def observe(path):
        if len(radio.writes) == 2:
            raise TimeoutError
        return await read(path)

    monkeypatch.setattr(radio, "get_xml", observe)
    token = web.post(CHECK, json=BODY).json()["revision"]
    result = web.post(PLAY, json=_request(token))
    assert result.status_code == 409 and result.json()["status"] == "RECONCILE"
    assert not result.json()["returned"] and result.json()["clip_dispatched"]
    assert len(radio.writes) == 2 and radio.now == radio.original
    assert len(result.json()["backups"]) == 2


@pytest.mark.parametrize("changed", ["source", "level", "mute", "zone", "target", "catalog", "profile", "expired"])
def test_preview_is_not_a_write_lease(speaker, changed):
    web, radio = speaker
    token = web.post(CHECK, json=BODY).json()["revision"]
    if changed == "source":
        radio.now = '<ContentItem source="LOCAL_INTERNET_RADIO" location="changed"/>'
    elif changed == "level":
        radio.goal = radio.volume = 4
    elif changed == "mute":
        radio.muted = True
    elif changed == "zone":
        radio.zone = f'<zone master="{ID}"><member>OTHER</member></zone>'
    elif changed == "profile":
        radio.profile = info(firmware="27.0.7")
    elif changed == "expired":
        lab._pending.clear()
    else:
        with app_db.SessionLocal() as db:
            if changed == "target":
                db.query(Device).one().ip_address = "192.0.2.43"
            if changed == "catalog":
                db.query(Station).one().stream_url = "http://192.0.2.80/new.mp3"
            db.commit()
    assert web.post(PLAY, json=_request(token)).status_code == 409
    assert not radio.writes


@pytest.mark.parametrize("changed", ["volume", "source", "timeout"])
def test_intervention_or_read_failure_does_not_restore_over_a_user(speaker, changed):
    web, radio = speaker
    token = web.post(CHECK, json=BODY).json()["revision"]
    radio.timeout = changed == "timeout"
    radio.change_source = changed == "source"
    radio.intervention = changed == "volume"
    result = web.post(PLAY, json=_request(token))
    assert result.status_code == 409
    assert result.json()["status"] == "RECONCILE" and not result.json()["returned"]
    assert len(result.json()["backups"]) == 1
    assert len(radio.writes) == 1 and not result.json()["clip_dispatched"]
    assert all(DATA not in received for _, received in radio.transfers)


@pytest.mark.parametrize("rule,value,expected", [
    ("protected_device_ids", ID.lower(), 403), ("protected_device_ips", IP, 403),
    ("ui_mode", "standard", 409), ("ip_write_guard", "true", 403),
])
def test_access_denied_before_client(speaker, rule, value, expected):
    web, radio = speaker
    with app_db.SessionLocal() as db:
        if rule == "ui_mode":
            db.query(Setting).filter_by(key=rule).one().value = value
        else:
            db.add(Setting(key=rule, value=value))
        db.commit()
    result = web.post(CHECK, json=BODY)
    assert result.status_code == expected
    assert IP not in result.text and ID not in result.text and not radio.contacts


@pytest.mark.parametrize("extra", [
    {"url": "https://example.invalid"}, {"confirm": 1}, {"confirm": False}, {"clip": "!invalid!"},
    {"clip": base64.b64encode(DATA+b"!").decode()}, {"clip": "A"*213340},
])
def test_no_arbitrary_media_or_unconfirmed_probe(speaker, extra):
    web, radio = speaker
    result = web.post(CHECK, json={**BODY, **extra})
    assert result.status_code == 422 and BODY["clip"] not in result.text
    assert not radio.contacts


def test_active_low_settled_volume_required(speaker, monkeypatch):
    web, radio = speaker
    monkeypatch.setattr(get_settings(), "experimental_announcements", False)
    assert web.post(CHECK, json=BODY).json()["detail"]["code"] == "PILOT_DISABLED"
    assert not radio.contacts
    monkeypatch.setattr(get_settings(), "experimental_announcements", True)
    for actual, goal in [(0, 0), (12, 12), (1, 2)]:
        radio.volume, radio.goal = actual, goal
        assert web.post(CHECK, json=BODY).status_code == 409
    assert not radio.writes


def test_clip_bound_to_one_peer_and_expires_with_owner(speaker):
    async def exercise():
        owner = ClipOwner(Clip(DATA), ID, IP)
        async with owner.serving():
            with pytest.raises(EOFError):
                await connect_clip(owner.ticket, "192.0.2.99")
            assert not owner.ready.is_set()
            reader, writer = await connect_clip(owner.ticket, IP)
            with pytest.raises(EOFError):
                await connect_clip(owner.ticket, IP)
            stream = relay_frames(reader, writer)
            prefill = await anext(stream)
            assert DATA not in prefill and owner.release.is_set() is False
            owner.release.set()
            assert await anext(stream) == DATA
            await stream.aclose()
        with pytest.raises(OSError):
            await connect_clip(owner.ticket, IP)

    asyncio.run(exercise())


def test_modes_and_relay_route_do_not_overlap(speaker):
    web, _ = speaker
    path = "/lab-notice/" + "a"*48 + ".mp3"
    assert web.get(path).status_code == 404
    with TestClient(create_cloud_app()) as cloud:
        # The emulator's unknown-operation handler uses 501.
        assert cloud.post(CHECK, json=BODY).status_code == 501
        assert cloud.post(PLAY, json=_request("a"*48)).status_code == 501
        assert cloud.get(path, headers={"x-forwarded-for": IP}).status_code == 404
