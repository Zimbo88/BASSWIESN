"""Synthetic model directories and readings. No radio or external HTTP."""
import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from basswiesn.app.routers import multiroom
from basswiesn.app.services import firmware_measurements as measurements
from basswiesn.app.services.catalogs import RADIO_LOG_GUARDED_HTTP_ENDPOINTS, RADIO_LOG_HTTP_ENDPOINTS
from test_firmware_accessories import BT, COUNT, playing
from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, radio as radio, web as web
from test_radio_intelligence import BUILD, info, routes

pytestmark = pytest.mark.unit
PAIRING = "/bluetoothInfo"
LATENCY = "/outputLatency"
STATUS = f"/api/multiroom/status/{ROOM}"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    seconds = [50.0]
    monkeypatch.setattr(measurements, "monotonic", lambda: seconds[0])
    return seconds


def missing():
    return httpx.HTTPStatusError(PRIVATE, request=httpx.Request("GET", "http://example.invalid"),
                                 response=httpx.Response(404))


def test_generic_log_does_not_probe_pairing_counts():
    assert PAIRING not in RADIO_LOG_HTTP_ENDPOINTS
    assert PAIRING in RADIO_LOG_GUARDED_HTTP_ENDPOINTS


@pytest.mark.parametrize("model,board,platform,product", [
    ("30", "mojo", "scm", "0924"), ("Portable", "taigan", "scm", "0925"),
    ("20 Series III", "spotty", "sm2", "093B"),
])
def test_other_selection_stays_visible_without_advertisement(web, radio, model, board, platform, product):
    radio.responses.update({"/info": info(model, board, platform, product), "/now_playing": playing(source="STANDBY"),
                            "/supportedURLs": routes("/volume", "https://example.invalid/bluetoothInfo")})
    hint, count = web.post(BT, json=CONSENT).json()["readings"]
    assert hint["topic"] == "btOtherSource"
    assert count == {"topic": "paired", "state": "UNCONFIRMED", "values": {"cause": "NOT_ADVERTISED"}}
    assert radio.calls == ["client", "/info", "/now_playing", "/supportedURLs", "/now_playing", "/info"]


@pytest.mark.parametrize("response,cause,delay", [
    (httpx.ReadTimeout(PRIVATE), "TIMEOUT", 60),
    (f'<other deviceID="{ROOM}">{PRIVATE}</other>', "INVALID_RESPONSE", 60),
    (missing(), "NOT_FOUND", 900),
])
def test_count_only_and_combined_check_share_backoff_not_values(web, radio, clock, response, cause, delay):
    radio.responses.update({"/info": info(), "/now_playing": playing(),
                            "/supportedURLs": routes(PAIRING), PAIRING: response})
    first = web.post(BASE + "/bluetooth", json=CONSENT)
    assert first.json() == {"status": "UNCONFIRMED", "readings": [
        {"topic": "paired", "state": "UNCONFIRMED", "values": {"cause": cause}}]}
    clock[0] += delay - 1
    radio.responses[PAIRING] = COUNT
    second = web.post(BT, json=CONSENT)
    hint, count, _, _ = second.json()["readings"]
    assert PRIVATE not in second.text and hint["topic"] == "btPlaying"
    assert count["values"] == {"cause": cause, "deferred": True}
    assert radio.calls.count(PAIRING) == radio.calls.count("/supportedURLs") == 1
    clock[0] += 1
    assert web.post(BT, json=CONSENT).json()["readings"][1]["values"] == {"count": 2}
    assert radio.calls.count(PAIRING) == 2


def test_directory_bound_to_identity_and_one_exact_route(web, radio):
    radio.responses.update({"/info": info(), "/supportedURLs": routes(PAIRING).replace(ROOM, "FOREIGN")})
    assert web.post(BASE + "/bluetooth", json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    radio.responses["/supportedURLs"] = routes(PAIRING).replace("<URL ", '<URL deviceID="FOREIGN" ')
    assert web.post(BASE + "/bluetooth", json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    radio.responses["/supportedURLs"] = routes(PAIRING, PAIRING)
    assert web.post(BASE + "/bluetooth", json=CONSENT).json()["readings"][0]["values"] == {"cause": "INVALID_RESPONSE"}
    assert PAIRING not in radio.calls


def test_no_profile_blacklist_on_firmware_change_or_missing_directory(web, radio):
    radio.responses.update({"/info": info(), "/supportedURLs": routes("/other")})
    assert web.post(BASE + "/bluetooth", json=CONSENT).json()["status"] == "UNCONFIRMED"
    radio.responses.update({"/info": info(build=BUILD + "7"), "/supportedURLs": missing(), PAIRING: COUNT})
    assert web.post(BASE + "/bluetooth", json=CONSENT).json()["readings"][0]["values"] == {"count": 2}
    assert radio.calls.count(PAIRING) == 1


@pytest.fixture
def zone(radio, monkeypatch):
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id=ROOM).one().firmware = BUILD
        db.commit()
    radio.responses.update({
        "/getZone": '<zone/>', "/sources": '<sources/>',
        "/rebroadcastlatencymode": '<rebroadcastlatencymode mode="SYNC_TO_ZONE" controllable="true"/>',
        "/supportedURLs": routes(LATENCY),
    })
    monkeypatch.setattr(multiroom, "SoundTouchClient", radio.client)
    return radio


@pytest.mark.parametrize("data,expected,value", [
    ('<OutputLatency value="37"/>', "READ_BACK", 37),
    ('<outputLatency>0</outputLatency>', "READ_BACK", 0),
    ('<outputLatency><latency>21</latency></outputLatency>', "READ_BACK", 21),
    ('<OutputLatency/>', "UNCONFIRMED", None),
    ('<OutputLatency value="1" latency="2"/>', "UNCONFIRMED", None),
    ('<OutputLatency value="-1"/>', "UNCONFIRMED", None),
    ('<OutputLatency value="Infinity"/>', "UNCONFIRMED", None),
    ('<OutputLatency deviceID="FOREIGN" value="9"/>', "IDENTITY_MISMATCH", None),
    ('<OutputLatency><latency deviceID="FOREIGN">9</latency></OutputLatency>', "IDENTITY_MISMATCH", None),
    ('<fault value="0"/>', "INVALID_RESPONSE", None),
    (httpx.ReadTimeout(PRIVATE), "TIMEOUT", None),
    (OSError(PRIVATE), "UNAVAILABLE", None),
])
def test_output_latency_not_derived_from_zone_mode(web, zone, data, expected, value):
    zone.responses[LATENCY] = data
    result = web.get(STATUS).json()
    assert result["latency_mode"] == "SYNC_TO_ZONE" and result["latency_controllable"]
    sample = result["output_latency"]
    assert sample == result["contracts"]["output_latency"]
    assert sample["state"] == expected and sample["known"] == (value is not None)
    assert sample["milliseconds"] == value and PRIVATE not in str(sample)


@pytest.mark.parametrize("listed", [True, False])
def test_missing_output_latency_does_not_repeat_or_disable_other_reads(web, zone, listed):
    zone.responses.update({LATENCY: missing(), "/supportedURLs": routes(LATENCY if listed else "/volume")})
    for deferred in (False, True):
        state = web.get(STATUS).json()["output_latency"]
        assert state["deferred"] is deferred and state["milliseconds"] is None
        assert state["state"] == ("NOT_FOUND" if listed else "NOT_ADVERTISED")
    assert zone.calls.count(LATENCY) == int(listed)
    assert zone.calls.count("/supportedURLs") == 1
    assert zone.calls.count("/getZone") == zone.calls.count("/rebroadcastlatencymode") == 2
