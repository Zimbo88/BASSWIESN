"""Firmware LAB through the web app. Both radio transports are simulated."""

import asyncio
from collections import OrderedDict
from collections.abc import AsyncGenerator, Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, Setting
from basswiesn.app.routers import firmware_lab, lab_dependencies
from basswiesn.app.services import firmware_measurements

pytestmark = pytest.mark.unit
ROOM = "ROOM-FIXTURE"
ADDRESS = "192.0.2.42"
BASE = f"/api/lab/firmware/{ROOM}"
EVENTS = BASE + "/events"
CONSENT = {"confirm": True}
PRIVATE = "not-for-the-browser"


class Radio:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.responses: dict[str, str | Exception] = {
            "/info": f'<info deviceID="{ROOM}"><name>{PRIVATE}</name></info>',
            "/volume": (f'<volume deviceID="{ROOM}"><targetvolume>90</targetvolume>'
                        '<actualvolume>17</actualvolume><muteenabled>false</muteenabled></volume>'),
            "/now_playing": (f'<nowPlaying deviceID="{ROOM}"><track>{PRIVATE}</track>'
                             '<playStatus>PAUSE_STATE</playStatus></nowPlaying>'),
        }
        self.frames: list[str | bytes | Exception] = []
        self.waiting = Event()
        self.release = Event()
        self.release.set()

    def client(self, address: str, *, device_id: str, **kwargs: object) -> "Radio":
        self.calls.append("client")
        assert (address, device_id) == (ADDRESS, ROOM)
        return self

    async def get_xml(self, path: str) -> str:
        self.calls.append(path)
        response = self.responses[path]
        if isinstance(response, Exception):
            raise response
        return response

    async def listen(self, address: str, device_id: str) -> AsyncGenerator[str | bytes, None]:
        self.calls.append("listen")
        assert (address, device_id) == (ADDRESS, ROOM)
        try:
            self.waiting.set()
            if not self.release.is_set():
                assert await asyncio.to_thread(self.release.wait, 5)
            for item in self.frames:
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            self.calls.append("close")


@pytest.fixture
def radio(monkeypatch: pytest.MonkeyPatch) -> Radio:
    fake = Radio()
    monkeypatch.setattr(firmware_measurements, "_pauses", OrderedDict())
    monkeypatch.setattr(lab_dependencies, "SoundTouchClient", fake.client)
    monkeypatch.setattr(firmware_lab, "listen", fake.listen)
    with app_db.SessionLocal() as db:
        db.add_all([Device(device_id=ROOM, name="Test", model="SoundTouch 30", ip_address=ADDRESS),
                    Setting(key="ui_mode", value="lab")])
        db.commit()
    return fake


@pytest.fixture
def web(radio: Radio) -> Iterator[TestClient]:
    with TestClient(create_web_app(background_tasks=False)) as client:
        yield client
    with lab_dependencies.reserve_rooms(ADDRESS):
        pass


@pytest.mark.parametrize("mode", ["standard", "easy", "LAB"])
def test_exact_lab_mode_required_before_transport(web: TestClient, radio: Radio, mode: str) -> None:
    with app_db.SessionLocal() as db:
        db.query(Setting).filter_by(key="ui_mode").one().value = mode
        db.commit()
    response = web.post(EVENTS, json=CONSENT)
    assert response.status_code == 409 and response.json()["detail"]["code"] == "LAB_MODE_REQUIRED"
    assert not radio.calls


@pytest.mark.parametrize("rule,value", [("protected_device_ips", ADDRESS), ("protected_device_ids", ROOM.lower())])
def test_protection_precedes_client_creation(web: TestClient, radio: Radio, rule: str, value: str) -> None:
    with app_db.SessionLocal() as db:
        db.add(Setting(key=rule, value=value))
        db.commit()
    result = web.post(EVENTS, json=CONSENT)
    assert result.status_code == 403 and ADDRESS not in result.text and ROOM not in result.text
    assert not radio.calls


def test_no_implicit_consent_custom_target_or_arbitrary_operation(web: TestClient, radio: Radio) -> None:
    for body in ({}, {"confirm": False}, {"confirm": 1}, {"confirm": "yes"},
                 {"confirm": True, "url": "ws://example.invalid/"}):
        assert web.post(EVENTS, json=body).status_code == 422
    assert web.post(BASE + "/not-a-diagnostic", json=CONSENT).status_code == 422
    assert not radio.calls


@pytest.mark.parametrize("model,variant,module,product,build,hint", [
    ("Portable", "taigan", "scm", "0925", "27.0.6.46330.5043500", "wifiRecoveryPortable"),
    ("20", "spotty", "sm2", "093B", "27.0.6.46330.5043500", "wifiRecoverySm2"),
    ("30", "mojo", "scm", "0924", "27.0.6.46330.5043500", "wifiRecoveryBench"),
    ("Portable", "taigan", "scm", "0924", "27.0.6.46330.5043500", "wifiRecoveryUnknown"),
    ("20", "spotty", "scm", "0923", "27.0.6.46330.5043500", "wifiRecoveryUnknown"),
    ("20", "spotty", "sm2", "093B", "27.0.6.46330.5043501", "wifiRecoveryUnknown"),
])
def test_wifi_recovery_hints_never_enable_actions(
    web: TestClient, radio: Radio, model: str, variant: str, module: str, product: str, build: str, hint: str,
) -> None:
    radio.responses["/info"] = (
        f'<info deviceID="{ROOM}"><type>SoundTouch {model}</type><variant>{variant}</variant>'
        f'<moduleType>{module}</moduleType><productID>{product}</productID>'
        f'<softwareVersion>{build} build</softwareVersion></info>'
    )
    radio.responses["/networkInfo"] = '<networkInfo/>'
    radio.responses["/netStats"] = OSError(PRIVATE)
    result = web.post(BASE + "/wifi", json=CONSENT).json()
    assert result["status"] == "UNCONFIRMED"
    assert result["readings"][-1] == {"topic": hint, "state": "HINT_ONLY", "values": {}}
    assert radio.calls == ["client", "/info", "/networkInfo", "/netStats", "/info"]


def test_wifi_bracketed_manual_read_without_profile_or_survey(web: TestClient, radio: Radio) -> None:
    path = BASE + "/wifi"
    assert web.post(path, json={"confirm": False}).status_code == 422
    assert not radio.calls
    radio.responses["/networkInfo"] = (
        f'<networkInfo><interfaces><interface type="WIFI_INTERFACE" ssid="{PRIVATE}" '
        'state="NETWORK_WIFI_CONNECTED" signal="MARGINAL_SIGNAL"/></interfaces></networkInfo>'
    )
    radio.responses["/netStats"] = OSError(PRIVATE)
    result = web.post(path, json=CONSENT)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json()["readings"][0]["topic"] == "wifiWeak"
    assert all(value not in result.text for value in (PRIVATE, ADDRESS, ROOM))
    assert radio.calls == ["client", "/info", "/networkInfo", "/netStats", "/info"]
    radio.responses["/netStats"] = '<network-data><devices><device deviceID="OTHER"/></devices></network-data>'
    assert web.post(path, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}


def test_first_frame_coalesced_close_then_read_authoritative_values(web: TestClient, radio: Radio) -> None:
    radio.frames = [
        (f'<updates deviceID="{ROOM}"><volumeUpdated>99</volumeUpdated><nowPlayingUpdated/>'
         f'<volumeUpdated/><nowSelectionUpdated/><errorNotification>{PRIVATE}</errorNotification>'
         '<vendor><presetsUpdated/></vendor></updates>').encode(),
        RuntimeError("another frame must not be consumed"),
    ]
    response = web.post(EVENTS, json=CONSENT)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert PRIVATE not in response.text and ADDRESS not in response.text and ROOM not in response.text
    assert response.json() == {"status": "OBSERVED", "readings": [
        {"topic": "volume", "state": "READ_BACK", "values": {"volume": 17, "mute": False}},
        {"topic": "playback", "state": "READ_BACK", "values": {"playStatus": "PAUSE_STATE"}},
        {"topic": "radio_error", "state": "HINT_ONLY", "values": {}},
    ]}
    assert radio.calls == ["client", "/info", "listen", "close", "/volume", "/now_playing"]


def test_activity_before_update_needs_real_readback(web: TestClient, radio: Radio) -> None:
    radio.frames = [
        f'<userActivityUpdate deviceID="{ROOM}" />',
        f'<updates deviceID="{ROOM}"><volumeUpdated/></updates>',
        RuntimeError("another frame must not be consumed"),
    ]
    assert web.post(EVENTS, json=CONSENT).json() == {"status": "OBSERVED", "readings": [
        {"topic": "volume", "state": "READ_BACK", "values": {"volume": 17, "mute": False}},
    ]}
    assert radio.calls == ["client", "/info", "listen", "close", "/volume"]


@pytest.mark.parametrize("frame,status", [
    ('<userActivityUpdate deviceID="OTHER"/>', "IDENTITY_MISMATCH"),
    (f'<userActivityUpdate deviceID="{ROOM}"><volumeUpdated/></userActivityUpdate>', "INVALID_RESPONSE"),
    (None, "DISCONNECTED"),
    ("", "INVALID_RESPONSE"),
    (f'<updates deviceID="{ROOM}"/>', "UNKNOWN_EVENT"),
    (f'<updates deviceID="{ROOM}"><unsupported>{PRIVATE}</unsupported></updates>', "UNKNOWN_EVENT"),
    ('<updates deviceID="OTHER"><volumeUpdated/></updates>', "IDENTITY_MISMATCH"),
    (TimeoutError(PRIVATE), "TIMEOUT"),
    (firmware_lab.QuietWindow(PRIVATE), "NO_CHANGE_OBSERVED"),
    (OSError(PRIVATE), "UNAVAILABLE"),
])
def test_no_readback_without_valid_hint(
    web: TestClient, radio: Radio, frame: str | Exception | None, status: str
) -> None:
    if frame is not None:
        radio.frames = [frame]
    response = web.post(EVENTS, json=CONSENT)
    assert response.status_code == 200 and response.json() == {"status": status, "readings": []}
    assert PRIVATE not in response.text
    assert radio.calls == ["client", "/info", "listen", "close"]
    with lab_dependencies.reserve_rooms(ADDRESS):
        pass


@pytest.mark.parametrize("info,status", [
    ('<info deviceID="OTHER"/>', "IDENTITY_MISMATCH"),
    ("<info/>", "IDENTITY_MISMATCH"),
    (TimeoutError(PRIVATE), "TIMEOUT"),
    (httpx.ReadTimeout(PRIVATE), "TIMEOUT"),
])
def test_require_live_identity_before_socket(
    web: TestClient, radio: Radio, info: str | Exception, status: str
) -> None:
    radio.responses["/info"] = info
    response = web.post(EVENTS, json=CONSENT)
    assert response.json() == {"status": status, "readings": []}
    assert radio.calls == ["client", "/info"]


def test_changed_device_during_readback_aborts_other_topics(web: TestClient, radio: Radio) -> None:
    radio.frames = [f'<updates deviceID="{ROOM}"><volumeUpdated/><nowPlayingUpdated/></updates>']
    radio.responses["/volume"] = '<volume deviceID="OTHER"><actualvolume>7</actualvolume><muteenabled>true</muteenabled></volume>'
    assert web.post(EVENTS, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    assert radio.calls == ["client", "/info", "listen", "close", "/volume"]


@pytest.mark.parametrize("path,value,topic", [
    ("/volume", TimeoutError(PRIVATE), "volume"),
    ("/now_playing", TimeoutError(PRIVATE), "playback"),
    ("/now_playing", f'<nowPlaying deviceID="{ROOM}"><playStatus>{PRIVATE}</playStatus></nowPlaying>', "playback"),
])
def test_unconfirmed_readback_does_not_report_success(
    web: TestClient, radio: Radio, path: str, value: str | Exception, topic: str
) -> None:
    radio.frames = [f'<updates deviceID="{ROOM}"><volumeUpdated/><nowPlayingUpdated/></updates>']
    radio.responses[path] = value
    response = web.post(EVENTS, json=CONSENT)
    assert response.json() == {"status": "UNCONFIRMED", "readings": [
        {"topic": topic, "state": "UNCONFIRMED", "values": {}},
    ]}
    assert radio.calls == ["client", "/info", "listen", "close", "/volume"] + (
        ["/now_playing"] if path == "/now_playing" else []
    )


def test_busy_during_observation_then_accept_next_after_timeout(web: TestClient, radio: Radio) -> None:
    radio.release.clear()
    radio.frames = [TimeoutError(PRIVATE)]
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(web.post, EVENTS, json=CONSENT)
        try:
            assert radio.waiting.wait(3)
            rejected = web.post(EVENTS, json=CONSENT)
            assert rejected.status_code == 409 and rejected.json()["detail"]["code"] == "RADIO_BUSY"
            assert radio.calls == ["client", "/info", "listen"]
        finally:
            radio.release.set()
        assert pending.result(timeout=3).json()["status"] == "TIMEOUT"
    radio.frames = []
    assert web.post(EVENTS, json=CONSENT).json()["status"] == "DISCONNECTED"
    assert radio.calls == ["client", "/info", "listen", "close"] * 2
