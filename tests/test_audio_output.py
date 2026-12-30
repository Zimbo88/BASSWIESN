"""Exercise the no-sound check through the UI API without any real device."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting
from basswiesn.app.services.playback_safety_gate import (
    arm_playback_safety_gate,
    fail_playback_safety_gate,
    load_playback_safety_gate,
)
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety, lock_audio_safety
from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit
ENDPOINT = BASE + "/silence"


def player(status: str = "PLAY_STATE", source: str = "LOCAL_INTERNET_RADIO", location: str = PRIVATE) -> str:
    return (f'<nowPlaying deviceID="{ROOM}" source="{source}">'
            f'<ContentItem source="{source}" location="{location}" sourceAccount="{PRIVATE}"/>'
            f'<playStatus>{status}</playStatus><track>{PRIVATE}</track></nowPlaying>')


def level(actual: int = 22, muted: bool = False, target: int | None = None) -> str:
    return (f'<volume deviceID="{ROOM}"><actualvolume>{actual}</actualvolume>'
            f'<targetvolume>{actual if target is None else target}</targetvolume>'
            f'<muteenabled>{str(muted).lower()}</muteenabled></volume>')


@pytest.mark.parametrize("now,volume,result", [
    (player(), level(), "outputUnexplained"),
    (player("PAUSE_STATE"), level(0), "outputIdle"),
    (player("STOP_STATE", "STANDBY"), level(), "STANDBY"),
    (player("BUFFERING_STATE"), level(), "outputBuffering"),
    (player("STOP_STATE", "INVALID_SOURCE"), level(), "INVALID_SOURCE"),
    (player("INVALID_PLAY_STATUS"), level(), "outputUnknown"),
    (player(), level(0), "outputZero"),
    (player(), level(50, True), "outputMuted"),
    (player(), level(10, False, 32), "outputTransition"),
    (player(), TimeoutError(PRIVATE), "outputLevelMissing"),
    (player(), level(-1), "outputLevelMissing"),
    (player(), level().replace("</volume>", "<muteenabled>true</muteenabled></volume>"), "outputLevelMissing"),
    (player(), level().replace("</volume>", "<internalmute>true</internalmute></volume>"), "outputUnexplained"),
])
def test_player_status_is_not_audible_output(web: TestClient, radio: Radio, now, volume, result) -> None:
    radio.responses.update({"/now_playing": now, "/volume": volume})
    reply = web.post(ENDPOINT, json=CONSENT)
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    assert PRIVATE not in reply.text
    rows = reply.json()["readings"]
    assert rows[0] == {"topic": result, "state": "HINT_ONLY", "values": {}}
    assert rows[-1] == {"topic": "internalMuteUnknown", "state": "UNCONFIRMED", "values": {}}
    assert radio.calls == ["client", "/info", "/now_playing", "/volume", "/now_playing", "/info"]


@pytest.mark.parametrize("change", ["account", "station", "status", "foreign", "nested"])
def test_mixed_samples_do_not_explain_silence(web: TestClient, radio: Radio, change: str, monkeypatch) -> None:
    radio.responses.update({"/now_playing": player(), "/volume": level(0)})
    read = radio.get_xml

    async def switched(path: str) -> str:
        xml = await read(path)
        if path == "/info" and change == "foreign" and radio.calls.count(path) == 2:
            return xml.replace(ROOM, "OTHER")
        if path != "/now_playing" or radio.calls.count(path) != 2:
            return xml
        return {
            "account": xml.replace('sourceAccount="' + PRIVATE, 'sourceAccount="OTHER'),
            "station": player(location="OTHER"), "status": player("PAUSE_STATE"),
            "nested": xml.replace("<ContentItem ", '<ContentItem deviceID="OTHER" '),
        }.get(change, xml)

    monkeypatch.setattr(radio, "get_xml", switched)
    data = web.post(ENDPOINT, json=CONSENT).json()
    if change in {"foreign", "nested"}:
        assert data == {"status": "IDENTITY_MISMATCH", "readings": []}
    else:
        assert data == {"status": "UNCONFIRMED", "readings": [
            {"topic": "outputChanged", "state": "UNCONFIRMED", "values": {}}]}


@pytest.mark.parametrize("failed,topic", [(False, "providerWaiting"), (True, "providerHold")])
def test_local_start_locks_are_read_only_context(web: TestClient, radio: Radio, failed: bool, topic: str) -> None:
    with app_db.SessionLocal() as db:
        lock_audio_safety(db, ROOM, PRIVATE)
        original = arm_playback_safety_gate(db, ROOM, safe_volume=1, station_id=12)
        if failed:
            fail_playback_safety_gate(db, ROOM, PRIVATE)
    radio.responses.update({"/now_playing": player(), "/volume": level(1, True)})
    response = web.post(ENDPOINT, json=CONSENT)
    assert PRIVATE not in response.text and str(original["gate_id"]) not in response.text
    rows = response.json()["readings"]
    assert {topic, "setupAudioLock", "outputMuted"} <= {r["topic"] for r in rows if r["state"] == "HINT_ONLY"}
    with app_db.SessionLocal() as db:
        assert load_audio_safety(db, ROOM).locked
        gate = load_playback_safety_gate(db, ROOM)
        assert gate["gate_id"] == original["gate_id"]
        assert gate["state"] == ("FAILED" if failed else "ARMED")


def test_no_contacts_without_permission(web: TestClient, radio: Radio) -> None:
    assert web.post(ENDPOINT, json={"confirm": False}).status_code == 422
    with app_db.SessionLocal() as db:
        db.add(Setting(key="protected_device_ids", value=ROOM))
        db.commit()
    assert web.post(ENDPOINT, json=CONSENT).status_code == 403
    assert not radio.calls
