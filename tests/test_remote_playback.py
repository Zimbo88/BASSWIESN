"""Use the real remote route and a single offline fixture radio."""

import pytest
from fastapi.testclient import TestClient

from basswiesn.app.routers import telemetry
from test_firmware_lab_api import PRIVATE, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit
URL = f"/api/devices/{ROOM}/remote-state"
ITEM = f'<ContentItem source="MUSIC_LIBRARY" sourceAccount="Account" location="{PRIVATE}"/>'
NOW = (f'<nowPlaying source="MUSIC_LIBRARY" deviceID="{ROOM}">{ITEM}'
       '<playStatus>PAUSE_STATE</playStatus><time total="160">155</time>'
       '<skipEnabled/><skipPreviousEnabled/><skipPreviousSupported value="true"/>'
       '<seekSupported value="false"/><shuffleSetting>SHUFFLE_OFF</shuffleSetting>'
       '<repeatSetting>REPEAT_ALL</repeatSetting></nowPlaying>')
PRESET = f'<preset id="3">{ITEM}<extra>{PRIVATE}-other</extra></preset>'


@pytest.fixture(autouse=True)
def remote_target(monkeypatch: pytest.MonkeyPatch, radio: Radio) -> None:
    monkeypatch.setattr(telemetry, "SoundTouchClient", radio.client)
    radio.responses["/now_playing"] = NOW
    radio.responses["/presets"] = f"<presets>{PRESET}</presets>"


@pytest.mark.parametrize(("field", "expected"), [
    ("", None), ("<muteenabled>unknown</muteenabled>", None),
    ("<muteenabled>true</muteenabled><muteenabled>false</muteenabled>", None),
    ("<muteenabled>true</muteenabled>", True), ("<muteenabled>false</muteenabled>", False),
])
def test_remote_read_only_reports_unambiguous_mute(
    web: TestClient, radio: Radio, field: str, expected: bool | None,
) -> None:
    radio.responses["/volume"] = f"<volume><actualvolume>17</actualvolume>{field}</volume>"
    result = web.get(URL).json()
    assert result["volume"] == 17 and result["muted"] is expected


@pytest.mark.parametrize(("first", "last"), [("PLAY_STATE", "STOP_STATE"), ("STOP_STATE", "PLAY_STATE")])
def test_remote_conflicting_play_status_is_unknown_in_both_display_fields(
    web: TestClient, radio: Radio, first: str, last: str,
) -> None:
    xml = NOW.replace("<playStatus>PAUSE_STATE</playStatus>",
                      f"<playStatus>{first}</playStatus><playStatus>{last}</playStatus>")
    radio.responses["/now_playing"] = xml
    result = web.get(URL).json()
    assert result["play_status"] == ""
    assert "playStatus" not in result["now_playing"]
    assert result["transport"] == {} and result["selected_preset"] is None
    assert result["volume"] == 17 and result["raw"]["/now_playing"] == xml
    assert radio.calls == ["client", "/info", "/now_playing", "/info", "/volume"]


@pytest.mark.parametrize(("attributes", "source", "status"), [
    ('source="STANDBY"', "STANDBY", ""),
    ('source="AUX" playStatus="PLAY_STATE"', "AUX", "PLAY_STATE"),
])
def test_remote_preserves_sparse_playback_reports(
    web: TestClient, radio: Radio, attributes: str, source: str, status: str,
) -> None:
    radio.responses["/now_playing"] = f'<nowPlaying deviceID="{ROOM}" {attributes}/>'
    result = web.get(URL).json()
    assert (result["source"], result["play_status"]) == (source, status)
    assert result["volume"] == 17


def test_one_snapshot_uses_the_actual_slot_and_does_not_infer_seek(web: TestClient, radio: Radio) -> None:
    response = web.get(URL)
    assert response.status_code == 200
    result = response.json()
    assert result["play_status"] == result["now_playing"]["playStatus"] == "PAUSE_STATE"
    assert result["selected_preset"] == 3
    assert result["transport"] == {
        "elapsed": 155, "total": 160, "previous": True, "next": True,
        "shuffleSetting": "SHUFFLE_OFF", "repeatSetting": "REPEAT_ALL",
    }
    assert radio.calls == ["client", "/info", "/now_playing", "/info", "/presets", "/info", "/volume"]
    assert PRIVATE + "-other" not in response.text


@pytest.mark.parametrize("slots", [
    PRESET + PRESET.replace('id="3"', 'id="4"'),
    PRESET + PRESET.replace(PRIVATE, "other"),
    PRESET.replace('id="3"', 'id="8"'),
    PRESET.replace("Account\"", "Other\""),
    PRESET.replace(PRIVATE, "another"),
    PRESET.replace("MUSIC_LIBRARY", "STORED_MUSIC"),
    PRESET.replace(ITEM, ITEM + ITEM),
    "<bad>",
])
def test_ambiguous_or_malformed_presets_never_guess_a_slot(
    web: TestClient, radio: Radio, slots: str,
) -> None:
    radio.responses["/presets"] = f"<presets>{slots}</presets>"
    result = web.get(URL).json()
    assert result["selected_preset"] is None
    assert result["volume"] == 17


def test_remote_read_releases_inventory_before_every_radio_wait(
    web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from basswiesn.app import db

    observed: list[tuple[str, bool]] = []
    original = radio.get_xml
    radio.responses["/now_playing"] = NOW.replace(
        '<seekSupported value="false"/>',
        '<streamType>TRACK_ONDEMAND</streamType><trackID>known-song</trackID><seekSupported value="true"/>',
    )
    with db.SessionLocal() as inventory:
        async def sample(path: str) -> str:
            observed.append((path, inventory.in_transaction()))
            return await original(path)

        monkeypatch.setattr(radio, "get_xml", sample)
        monkeypatch.setitem(web.app.dependency_overrides, telemetry.get_db, lambda: inventory)
        response = web.get(URL)
        assert response.status_code == 200 and response.json()["volume"] == 17
        assert response.json()["transport"]["seekSupported"] is True
        assert observed and all(not checked_out for _, checked_out in observed), observed


def test_remote_does_not_confirm_a_reassigned_endpoint(
    web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from basswiesn.app import db
    from basswiesn.app.models import Device

    original = radio.get_xml

    async def move_after_volume(path: str) -> str:
        xml = await original(path)
        if path == "/volume":
            with db.SessionLocal() as other:
                row = other.query(Device).filter_by(device_id=ROOM).one()
                row.ip_address = "192.0.2.212"
                other.commit()
        return xml

    monkeypatch.setattr(radio, "get_xml", move_after_volume)
    result = web.get(URL)
    assert result.status_code == 200
    assert result.json() == {"device_id": ROOM, "verified": False, "reason": "endpoint_changed"}
    assert radio.calls.count("client") == 1


def test_timeout_in_optional_preset_read_preserves_volume(web: TestClient, radio: Radio) -> None:
    radio.responses["/presets"] = TimeoutError()
    result = web.get(URL).json()
    assert result["selected_preset"] is None and result["volume"] == 17
    assert radio.calls.count("/presets") == 1


@pytest.mark.parametrize("path", ["/now_playing", "/presets", "/volume"])
def test_disagreement_with_info_blocks_even_optional_state(web: TestClient, radio: Radio, path: str) -> None:
    radio.responses[path] = str(radio.responses[path]).replace(ROOM, "OTHER").replace(
        "<presets>", '<presets deviceID="OTHER">'
    )
    assert web.get(URL).status_code == 409
    assert radio.calls[-1] == path


@pytest.mark.parametrize("fields", [
    '<time total="0">0</time><skipEnabled>false</skipEnabled>',
    '<time total="120">155</time><skipPreviousEnabled/><skipPreviousSupported value="false"/>',
    '<time total="120">NaN</time><skipEnabled/><skipEnabled/>',
    '<time total="120">-1</time><skipPreviousSupported value="true"/>',
    '<time total="120">20</time><time total="120">30</time><repeatSetting>REPEAT_?</repeatSetting>',
    '<streamType>NO_TRANSPORT_CONTROLS</streamType><skipEnabled/><skipPreviousEnabled/>',
])
def test_sparse_or_conflicting_readback_never_invents_controls(
    web: TestClient, radio: Radio, fields: str,
) -> None:
    radio.responses["/now_playing"] = (
        f'<nowPlaying deviceID="{ROOM}" source="AIRPLAY"><playStatus>PLAY_STATE</playStatus>'
        f'{fields}</nowPlaying>'
    )
    result = web.get(URL).json()
    assert result["transport"] == {"next": False, "previous": False}
    assert result["selected_preset"] is None and "/presets" not in radio.calls
