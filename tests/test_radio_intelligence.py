"""Exercise the manual diagnostic through the API with no radio transport."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, Radio
from test_firmware_lab_api import radio, web  # noqa: F401 - shared isolated fixtures

pytestmark = pytest.mark.unit
URL = BASE + "/intelligence"
BUILD = "27.0.6.46330.5043500"
PATHS = ("/now_playing", "/volume", "/serviceAvailability")


def info(model: str = "20", variant: str = "spotty", platform: str = "sm2",
         product: str = "0x093B", build: str = BUILD) -> str:
    return (f'<info deviceID="{ROOM}"><type>SoundTouch {model}</type><variant>{variant}</variant>'
            f'<productID>{product}</productID><moduleType>{platform}</moduleType>'
            f'<components><component><componentCategory>PackagedProduct</componentCategory>'
            f'<softwareVersion>other</softwareVersion></component><component>'
            f'<componentCategory>SCM</componentCategory><softwareVersion>{build} build</softwareVersion>'
            f'</component></components></info>')


def routes(*paths: str) -> str:
    return (f'<supportedURLs deviceID="{ROOM}">' + "".join(f'<URL location="{p}"/>' for p in paths)
            + '</supportedURLs>')


@pytest.fixture()
def room(radio: Radio) -> Radio:
    radio.responses.update({
        "/info": info(),
        "/supportedURLs": routes(*PATHS, "/never", "https://example.invalid/volume"),
        "/now_playing": (f'<nowPlaying deviceID="{ROOM}" source="LOCAL_INTERNET_RADIO">'
                         f'<track>{PRIVATE}</track><inactivityTimeoutExpired/></nowPlaying>'),
        "/serviceAvailability": (
            '<serviceAvailability><services>'
            '<service type="BLUETOOTH" isAvailable="false" reason="INVALID_SOURCE_TYPE"/>'
            '<service type="LOCAL_INTERNET_RADIO" isAvailable="true"/>'
            '<service type="PRIVATE_PROVIDER" isAvailable="false" reason="INVALID_SOURCE_TYPE"/>'
            '<service type="TUNEIN" isAvailable="false" reason="PRIVATE_REASON"/>'
            '</services></serviceAvailability>'),
    })
    return radio


def snapshot(web: TestClient) -> list[dict]:
    result = web.post(URL, json=CONSENT)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert PRIVATE not in result.text and "PRIVATE_" not in result.text
    assert result.json()["status"] == "OBSERVED"
    return result.json()["readings"]


def test_selected_source_is_not_blamed_for_another_service(web: TestClient, room: Radio) -> None:
    readings = snapshot(web)
    assert room.calls == ["client", "/info", "/supportedURLs", *PATHS, "/info"]
    states = [r["values"] for r in readings if r["topic"] == "serviceState"]
    assert states == [
        {"service": "BLUETOOTH", "available": False, "selected": False},
        {"service": "LOCAL_INTERNET_RADIO", "available": True, "selected": True},
        {"service": "TUNEIN", "available": False, "selected": False},
    ]
    assert [r for r in readings if "code" in r["values"]] == [
        {"topic": "INVALID_SOURCE_TYPE", "state": "HINT_ONLY", "values": {"service": "BLUETOOTH", "code": 1023}}]
    assert {"topic": "volume", "state": "READ_BACK", "values": {"volume": 17, "mute": False}} in readings
    assert {"volumeChanging", "activeSource", "RADIO_INACTIVITY_EXPIRED"} <= {r["topic"] for r in readings}


@pytest.mark.parametrize("model,variant,platform,product,low", [
    ("20 Series III", "spotty", "sm2", "0x093B", 10), ("10", "rhino", "sm2", "0939", 10),
    ("30", "mojo", "scm", "0924", 10), ("Portable", "taigan", "scm", "0925", 30),
    ("300", "mojo", "scm", "0924", None), ("20", "spotty", "sm2", "0923", None),
    ("10", "rhino", "sm2", "093A", None), ("Portable", "taigan", "sm2", "0925", None),
])
def test_exact_board_only(web: TestClient, room: Radio, model, variant, platform, product, low) -> None:
    room.responses["/info"] = info(model, variant, platform, product)
    wake = snapshot(web)[0]
    assert wake["topic"] == "wakeVolume"
    if low:
        assert wake["state"] == "HINT_ONLY"
        assert wake["values"]["low"] == low and wake["values"]["high"] == 70
    else:
        assert wake["state"] == "UNCONFIRMED" and not wake["values"]


def test_missing_or_duplicate_routes_never_called(web: TestClient, room: Radio) -> None:
    room.responses["/info"] = info(build=BUILD + "1")
    room.responses["/supportedURLs"] = routes("/volume", "/volume", "/never")
    readings = snapshot(web)
    assert room.calls == ["client", "/info", "/supportedURLs", "/info"]
    assert {r["topic"]: r["state"] for r in readings} == {
        "wakeVolume": "UNCONFIRMED", "activeSource": "NOT_ADVERTISED",
        "serviceState": "NOT_ADVERTISED", "volume": "UNCONFIRMED"}


@pytest.mark.parametrize("data", [
    '<service type="LOCAL_INTERNET_RADIO" isAvailable="true"/>'
    '<service type="LOCAL_INTERNET_RADIO" isAvailable="false" reason="INVALID_SOURCE_TYPE"/>',
    '<service deviceID="FOREIGN" type="LOCAL_INTERNET_RADIO" isAvailable="false" reason="INVALID_SOURCE_TYPE"/>',
    '<service type="LOCAL_INTERNET_RADIO" isAvailable="false" status="AVAILABLE" reason="INVALID_SOURCE_TYPE"/>',
])
def test_conflicting_or_foreign_data_cannot_report_a_cause(web: TestClient, room: Radio, data) -> None:
    room.responses["/serviceAvailability"] = f"<services>{data}</services>"
    room.responses["/volume"] = f'<volume deviceID="{ROOM}"><actualvolume>-1</actualvolume><muteenabled>true</muteenabled></volume>'
    readings = snapshot(web)
    assert not any("code" in r["values"] for r in readings)
    assert {"serviceState", "volume"} <= {r["topic"] for r in readings if r["state"] == "UNCONFIRMED"}


def test_mute_and_unreachable_service_are_independent(web: TestClient, room: Radio) -> None:
    room.responses["/serviceAvailability"] = TimeoutError(PRIVATE)
    room.responses["/volume"] = f'<volume deviceID="{ROOM}"><actualvolume>50</actualvolume><muteenabled>true</muteenabled></volume>'
    readings = snapshot(web)
    assert {"topic": "serviceState", "state": "UNAVAILABLE", "values": {}} in readings
    assert {"topic": "silentLevel", "state": "HINT_ONLY", "values": {}} in readings


def test_reassigned_address_discards_partial_snapshot(web: TestClient, room: Radio, monkeypatch) -> None:
    read = room.get_xml

    async def replaced(path: str) -> str:
        xml = await read(path)
        return xml.replace(ROOM, "OTHER") if path == "/info" and room.calls.count("/info") > 1 else xml

    monkeypatch.setattr(room, "get_xml", replaced)
    assert web.post(URL, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
