"""One opt-in read, actual identity bracketing and no accessory writes."""
from unittest.mock import AsyncMock

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting
from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, radio as radio, web as web

pytestmark = pytest.mark.unit

BT = BASE + "/bluetooth-check"
REMOTE = BASE + "/remote"
COUNT = (f'<bluetoothInfo deviceID="{ROOM}"><BluetoothMACAddress>{PRIVATE}</BluetoothMACAddress>'
         '<NumberOfPairedDevices>2</NumberOfPairedDevices></bluetoothInfo>')
INFO = (f'<info deviceID="{ROOM}"><components><component><componentCategory>Lightswitch</componentCategory>'
        f'<serialNumber>{PRIVATE}</serialNumber></component></components></info>')
CAPS = f'<capabilities deviceID="{ROOM}"><lightswitch>true</lightswitch></capabilities>'


def playing(link: str = "CONNECTED", state: str = "PLAY_STATE", source: str = "BLUETOOTH") -> str:
    return (f'<nowPlaying deviceID="{ROOM}" source="{source}" sourceAccount="{PRIVATE}">'
            f'<connectionStatusInfo status="{link}" deviceName="{PRIVATE}"/>'
            f'<playStatus>{state}</playStatus><track>{PRIVATE}</track></nowPlaying>')


@pytest.mark.parametrize("route", [BT, REMOTE])
def test_hidden_or_protected_radio_never_constructs_client(web, radio, route):
    assert web.post(route, json={"confirm": False}).status_code == 422
    with app_db.SessionLocal() as db:
        db.add(Setting(key="protected_device_ids", value=ROOM.lower()))
        db.commit()
    assert web.post(route, json=CONSENT).status_code == 403
    assert not radio.calls


@pytest.mark.parametrize("link,state,hint", [
    ("CONNECTED", "PLAY_STATE", "btPlaying"),
    ("CONNECTED", "STOP_STATE", "btIdle"),
    ("CONNECTED", "BUFFERING_STATE", "btBuffering"),
    ("CONNECTED", "UNKNOWN", "btPlayerMissing"),
    ("DISCOVERABLE", "PAUSE_STATE", "btNoLink"),
    ("DISCONNECTED", "PLAY_STATE", "btDisagreement"),
    ("UNKNOWN", "PLAY_STATE", "btLinkMissing"),
])
def test_connection_and_playback_are_not_derived_from_paired_count(web, radio, link, state, hint):
    radio.responses.update({"/now_playing": playing(link, state), "/bluetoothInfo": COUNT})
    result = web.post(BT, json=CONSENT)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert PRIVATE not in result.text and ROOM not in result.text
    hint_result, count, connection, player = result.json()["readings"]
    assert hint_result == {"topic": hint, "state": "HINT_ONLY", "values": {}}
    assert count["values"] == {"count": 2}
    assert connection["values"] == ({} if link == "UNKNOWN" else {"status": link})
    assert player["values"] == ({} if state == "UNKNOWN" else {"playStatus": state})
    assert radio.calls == ["client", "/info", "/now_playing", "/bluetoothInfo", "/now_playing", "/info"]


def test_unavailable_optional_count_does_not_hide_selected_bluetooth(web, radio):
    radio.responses.update({"/now_playing": playing(), "/bluetoothInfo": OSError(PRIVATE)})
    result = web.post(BT, json=CONSENT)
    assert PRIVATE not in result.text
    report = result.json()["readings"]
    assert report[0]["topic"] == "btPlaying" and report[1]["state"] == "UNCONFIRMED"


@pytest.mark.parametrize("source,hint", [("AIRPLAY", "btOtherSource"), ("INVALID_SOURCE", "btSourceMissing")])
def test_other_selection_cannot_confirm_bluetooth(web, radio, source, hint):
    radio.responses.update({"/now_playing": playing(source=source), "/bluetoothInfo": COUNT})
    data = web.post(BT, json=CONSENT).json()
    assert [r["topic"] for r in data["readings"]] == [hint, "paired"]


def test_selection_race_and_identity_race_discard_partial_readings(web, radio):
    radio.get_xml = AsyncMock(side_effect=[INFO, playing(), COUNT,
                                          playing().replace(PRIVATE, "different"), INFO])
    report = web.post(BT, json=CONSENT).json()
    assert report["status"] == "UNCONFIRMED" and [r["topic"] for r in report["readings"]] == ["btChanged"]
    for path, responses in [
        (BT, [INFO, playing(), COUNT.replace("Devices>2", 'Devices deviceID="FOREIGN">2')]),
        (BT, [INFO, playing(), COUNT, playing(), INFO.replace(ROOM, "FOREIGN")]),
        (REMOTE, [INFO, CAPS, INFO.replace(ROOM, "FOREIGN")]),
    ]:
        radio.get_xml = AsyncMock(side_effect=responses)
        assert web.post(path, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
        assert radio.get_xml.await_count == len(responses)


@pytest.mark.parametrize("flag,serial,populated", [("true", PRIVATE, True), ("true", "", False), ("false", "", False)])
def test_controller_support_is_not_pairing(web, radio, flag, serial, populated):
    radio.responses.update({"/info": INFO.replace(PRIVATE, serial), "/capabilities": CAPS.replace("true", flag)})
    response = web.post(REMOTE, json=CONSENT)
    assert PRIVATE not in response.text and ROOM not in response.text
    advertised, record, status = response.json()["readings"]
    assert advertised["values"] == {"supported": flag == "true"}
    assert record["values"] == {"remoteRecordPopulated": populated}
    assert status["topic"] == "remoteUnknown" and status["state"] == "UNCONFIRMED"
    assert radio.calls == ["client", "/info", "/capabilities", "/info"]


def test_controller_ambiguous_or_changing_data_unconfirmed(web, radio):
    duplicate = CAPS.replace("true", "true</lightswitch><lightswitch>false")
    radio.get_xml = AsyncMock(side_effect=[INFO, duplicate, INFO.replace(PRIVATE, "OTHER")])
    report = web.post(REMOTE, json=CONSENT).json()
    assert report["status"] == "UNCONFIRMED"
    assert all(not r["values"] and r["state"] == "UNCONFIRMED" for r in report["readings"])


def test_nested_conflict_stops_at_first_identity_check(web, radio):
    radio.responses["/info"] = INFO.replace("<component>", '<component deviceID="FOREIGN">')
    assert web.post(REMOTE, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    assert radio.calls == ["client", "/info"]
