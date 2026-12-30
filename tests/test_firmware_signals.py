"""Radio messages, cached safety evidence and topology remain separate."""
from datetime import UTC, datetime, timedelta

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services.radio_signals import ERRORS
from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, radio as radio, web as web

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("number,name", ERRORS.items())
def test_internal_log_is_not_a_websocket_receipt(number, name):
    from basswiesn.app.services.native_log_analysis import analyze_native_log
    raw = (f'LegacyProduct[99]: OnMessage: <errorUpdate deviceID="{PRIVATE}">'
           f'<error value="{number}" name="{name}">{PRIVATE}</error></errorUpdate>')
    result = analyze_native_log(raw)
    codes = [item["code"] for item in result["signals"]]
    assert ("SOURCE_DISCONNECTED_REPORTED" if number == 1041 else name) in codes
    assert PRIVATE not in str(result)
    assert not analyze_native_log(f"unrelated {number} {name}")["signals"]


@pytest.mark.parametrize("number,name", ERRORS.items())
def test_error_hints_not_verbatim_or_proof_of_safety_gate(web, radio, number, name):
    radio.frames = [
        f'<updates deviceID="{ROOM}"><err value="{number}" name="{name}">{PRIVATE}</err>'
        f'<errorNotification deviceID="{ROOM}"><error value="{number}"/></errorNotification>'
        '<unrelated><err value="4501"/></unrelated></updates>'
    ]
    assert web.post(BASE+"/events", json=CONSENT).json() == {"status": "OBSERVED", "readings": [
        {"topic": name, "state": "HINT_ONLY", "values": {"code": number}}]}
    assert radio.calls == ["client", "/info", "listen", "close"]


def test_foreign_or_conflicting_error_not_attributed(web, radio):
    radio.frames = [f'<updates deviceID="{ROOM}"><errorNotification deviceID="OTHER">'
                    '<error value="3101"/></errorNotification></updates>']
    assert web.post(BASE+"/events", json=CONSENT).json()["status"] == "IDENTITY_MISMATCH"
    radio.frames = [f'<updates deviceID="{ROOM}"><err value="3103" name="BMX_HTTP_ERROR"/></updates>']
    assert web.post(BASE+"/events", json=CONSENT).json()["readings"] == [
        {"topic": "radio_error", "state": "HINT_ONLY", "values": {}}]


@pytest.mark.parametrize("marker,reported", [
    ("", False), ("<inactivityTimeoutExpired/>", True),
    ("<inactivityTimeoutExpired>false</inactivityTimeoutExpired>", False),
    ("<inactivityTimeoutExpired/><inactivityTimeoutExpired/>", False),
    ("<invalid><inactivityTimeoutExpired/></invalid>", False),
])
def test_inactivity_hint_triggers_one_separate_read(web, radio, marker, reported):
    radio.frames = [f'<updates deviceID="{ROOM}"><inactivityUpdated/><nowPlayingUpdated/></updates>']
    radio.responses["/now_playing"] = (
        f'<nowPlaying deviceID="{ROOM}">{marker}<playStatus>STOP_STATE</playStatus></nowPlaying>')
    readings = web.post(BASE+"/events", json=CONSENT).json()["readings"]
    assert any(r["topic"] == "RADIO_INACTIVITY_EXPIRED" for r in readings) == reported
    assert any(r["topic"] == "inactivity" and r["state"] == "HINT_ONLY" for r in readings)
    assert radio.calls == ["client", "/info", "listen", "close", "/now_playing"]


@pytest.mark.parametrize("room,seconds,visible", [
    (ROOM, 20, True), ("OTHER", 1, False), (ROOM, 301, False), (ROOM, -30, False),
])
def test_recent_hold_is_room_bound_and_never_a_cause(web, radio, room, seconds, visible):
    with app_db.SessionLocal() as db:
        ResearchStateRepository(db).record_event(
            domain="PLAYBACK", code="PROVIDER_AUDIO_WITHHELD", device_id=room,
            occurred_at=datetime.now(UTC)-timedelta(seconds=seconds), message=PRIVATE,
        )
        db.commit()
    radio.responses["/now_playing"] = (
        f'<nowPlaying deviceID="{ROOM}" source="STANDBY"><userAccountSuspended/></nowPlaying>')
    response = web.post(BASE+"/recovery", json=CONSENT)
    assert PRIVATE not in response.text
    rows = {r["topic"]: r for r in response.json()["readings"]}
    assert rows["RADIO_ACCOUNT_SUSPENDED"]["state"] == "READ_BACK"
    assert ("recentGate" in rows) == visible
    if visible:
        assert rows["recentGate"]["state"] == "HINT_ONLY"
    assert radio.calls == ["client", "/info", "/now_playing"]


@pytest.mark.parametrize("source,role,observed", [
    ("BLUETOOTH", "LEFT", True), ("AUX", "RIGHT", False), ("BLUETOOTH", "NORMAL", True),
])
def test_stereo_reports_own_channel_not_master_and_bluetooth_requires_active_source(
    web, radio, source, role, observed,
):
    radio.responses["/now_playing"] = (
        f'<nowPlaying deviceID="{ROOM}" source="{source}">'
        f'<connectionStatusInfo status="CONNECTED" deviceName="{PRIVATE}"/></nowPlaying>')
    radio.responses["/getZone"] = (f'<zone master="{PRIVATE}"><member role="RIGHT">{PRIVATE}</member>'
                                   f'<member role="{role}">{ROOM}</member></zone>')
    response = web.post(BASE+"/connections", json=CONSENT)
    assert PRIVATE not in response.text
    bt, channel = response.json()["readings"]
    assert bt["values"] == ({"status": "CONNECTED"} if observed else {})
    assert channel["values"] == {"role": role}
    assert radio.calls == ["client", "/info", "/now_playing", "/getZone", "/info"]


@pytest.mark.parametrize("zone,status", [
    ('<zone deviceID="OTHER"/>', "IDENTITY_MISMATCH"),
    (f'<zone master="A"><member role="RIGHT">{ROOM}</member><member>{ROOM}</member></zone>', "OBSERVED"),
    ('<zone master="A"><member role="LEFT">A</member></zone>', "OBSERVED"),
])
def test_no_stereo_guess(web, radio, zone, status):
    radio.responses["/getZone"] = zone
    response = web.post(BASE+"/connections", json=CONSENT).json()
    assert response["status"] == status
    assert all(not row["values"] for row in response["readings"])


@pytest.mark.parametrize("value,ok", [("-2", True), ("-8", False), ("2.0", False), ("", False)])
def test_balance_requires_advertisement_and_actual_value(web, radio, value, ok):
    radio.responses["/capabilities"] = f'<capabilities deviceID="{ROOM}"><capability url="/balance"/></capabilities>'
    radio.responses["/balance"] = (
        f'<balance deviceID="{ROOM}"><balanceAvailable>true</balanceAvailable>'
        '<balanceMin>-7</balanceMin><balanceMax>7</balanceMax><targetBalance>5</targetBalance>'
        f'<actualBalance>{value}</actualBalance></balance>')
    balance = web.post(BASE+"/audio", json=CONSENT).json()["readings"][-1]
    assert balance["topic"] == "balance"
    assert balance["values"] == ({"minValue": -7, "maxValue": 7, "value": -2} if ok else {})


@pytest.mark.parametrize("paths,expected", [
    (["/balance"], "NOT_AVAILABLE"), (["/balance", "/balance"], "UNCONFIRMED"),
    (["http://example.invalid/balance", "/balanceChanged"], "NOT_ADVERTISED"),
])
def test_balance_route_is_not_evidence_of_available_hardware(web, radio, paths, expected):
    entries = "".join(f'<URL location="{path}"/>' for path in paths)
    radio.responses["/supportedURLs"] = f'<supportedURLs deviceID="{ROOM}">{entries}</supportedURLs>'
    radio.responses["/balance"] = (
        f'<balance deviceID="{ROOM}"><balanceAvailable>false</balanceAvailable>'
        '<targetBalance>0</targetBalance><actualBalance>0</actualBalance></balance>')
    assert web.post(BASE+"/balance", json=CONSENT).json()["readings"] == [
        {"topic": "balance", "state": expected, "values": {}}]
    assert ("/balance" in radio.calls) == (paths == ["/balance"])
