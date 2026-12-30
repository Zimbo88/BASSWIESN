"""Use the same synthetic radio for the diagnostic and remote API projections."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from basswiesn.app.routers import telemetry
from basswiesn.app.services import device_state
from test_firmware_lab_api import ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.integration
BASE = f"/api/devices/{ROOM}"
ITEM = '<ContentItem source="LOCAL_INTERNET_RADIO" sourceAccount="radio" location="station:1"/>'
ONE = f'<preset id="1">{ITEM}</preset>'
THREE = f'<preset id="3">{ITEM}</preset>'


@pytest.fixture(autouse=True)
def endpoints(monkeypatch: pytest.MonkeyPatch, radio: Radio) -> None:
    monkeypatch.setattr(telemetry, "SoundTouchClient", radio.client)
    monkeypatch.setattr(device_state, "SoundTouchClient", radio.client)
    radio.responses.update({
        "/bass": "<bass><actualbass>0</actualbass></bass>",
        "/language": "<sysLanguage>2</sysLanguage>",
        "/clockDisplay": "<clockDisplay/>",
        "/systemtimeout": "<systemtimeout>20</systemtimeout>",
        "/sources": "<sources/>",
        "/serviceAvailability": "<serviceAvailability/>",
    })


def _playing(report: str = "", *, status: str = "PLAY_STATE") -> str:
    item = ITEM if not report else ITEM[:-2] + f">{report}</ContentItem>"
    return (f'<nowPlaying source="LOCAL_INTERNET_RADIO" deviceID="{ROOM}">{item}'
            f'<playStatus>{status}</playStatus><stationName>Station</stationName></nowPlaying>')


@pytest.mark.parametrize("now,slots,expected", [
    (_playing('<preset id="3"/>'), ONE + THREE, 3),
    (_playing('<preset id="3"/>'), THREE + ONE, 3),
    (_playing(), ONE + THREE, None),
    (_playing(), ONE.replace('sourceAccount="radio"', 'sourceAccount="other"') + THREE, 3),
    (_playing(), ONE.replace("LOCAL_INTERNET_RADIO", "SPOTIFY") + THREE, 3),
    (_playing(), THREE.replace('id="3"', 'buttonNumber="3"'), 3),
    (_playing(status="PAUSE_STATE"), THREE, 3),
    (_playing(status="BUFFERING_STATE"), THREE, 3),
    (_playing(status="STOP_STATE"), THREE, None),
    (_playing('<preset id="1"/>'), THREE, None),
    (_playing('<preset id="3"/>'), ONE + THREE.replace("station:1", "station:2"), None),
    (_playing('<preset id="3"/>'), ONE + THREE.replace('sourceAccount="radio"', 'sourceAccount="other"'), None),
    (_playing('<preset id="0"/>'), THREE, None),
    (_playing('<preset id="3"/><preset id="3"/>'), THREE, None),
    (_playing().replace("<nowPlaying ", '<nowPlaying sourceAccount="another" '), THREE, None),
    (_playing().replace("LOCAL_INTERNET_RADIO", "SPOTIFY", 1), THREE, None),
    (_playing(), THREE + THREE, None),
    (_playing(), THREE.replace('id="3"', 'id="x"'), None),
    (_playing(), THREE.replace('id="3"', 'id="3" buttonNumber="2"'), None),
    (_playing(), THREE.replace(ITEM, ITEM + ITEM), None),
    (_playing(), "<errors/>" + THREE, None),
])
def test_diagnostics_and_remote_agree_on_current_slot(
    web: TestClient, radio: Radio, now: str, slots: str, expected: int | None,
) -> None:
    radio.responses["/now_playing"] = now
    radio.responses["/presets"] = f"<presets>{slots}</presets>"
    state = web.get(BASE + "/state").json()["runtime_state"]
    assert state["current_preset"] == expected
    assert state["now_playing"]["stationName"] == "Station"
    assert state["selected_content_item"]["location"] == "station:1"
    assert radio.calls.count("/presets") == radio.calls.count("/now_playing") == 1
    assert web.get(BASE + "/remote-state").json()["selected_preset"] == expected


@pytest.mark.parametrize("path", ["/now_playing", "/presets"])
@pytest.mark.parametrize("nested", [False, True])
def test_foreign_readback_never_supplies_a_slot(web: TestClient, radio: Radio, path: str, nested: bool) -> None:
    radio.responses["/now_playing"] = _playing()
    radio.responses["/presets"] = f'<presets deviceID="{ROOM}">{THREE}</presets>'
    original = str(radio.responses[path])
    radio.responses[path] = (original.replace("<ContentItem ", '<ContentItem deviceID="OTHER" ') if nested
                             else original.replace(ROOM, "OTHER"))
    state = web.get(BASE + "/state").json()["runtime_state"]
    assert state["current_preset"] is None
    assert path in state["errors"]
    assert web.get(BASE + "/remote-state").status_code == 409
