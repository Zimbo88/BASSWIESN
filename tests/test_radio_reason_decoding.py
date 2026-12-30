"""Synthetic 27.0.6 status messages; no sound source or radio is contacted."""
from __future__ import annotations

import json

import pytest

from basswiesn.app.services.native_log_analysis import aggregate_native_log_analyses, analyze_native_log
from basswiesn.app.services.radio_notifications import observation
from basswiesn.app.services.radio_signals import REASONS, radio_reason, reason_code
from test_firmware_lab_api import CONSENT, EVENTS, PRIVATE, ROOM, radio as radio, web as web

pytestmark = pytest.mark.unit


def test_service_reasons_use_canonical_names_not_http_status_or_arbitrary_text() -> None:
    assert reason_code("INVALID_SOURCE_TYPE") == 1023
    assert reason_code("PANDORA_GEO_RESTRICTION_ERROR") == 1009
    assert reason_code("NETWORK_ANALYSIS_WAITING_FOR_DHCP_SERVER") == 5060
    assert reason_code("STORED_MUSIC_SERVER_IS_INDEXING") == 1620
    for unsupported in (None, "", "HTTP 503", "SOURCE_DISCONNECTED ", "NO_ERROR", "123", PRIVATE):
        assert reason_code(unsupported) is None
    assert len({r.name for r in REASONS}) == len(REASONS)
    for entry in REASONS:
        assert reason_code(entry.name) == entry.number
        assert radio_reason(str(entry.number), entry.name) == entry


@pytest.mark.parametrize("value,names", [
    (1003, ("CLIENT_JSON_ERROR", "MARGE_UNAUTHORIZED_ERROR")),
    (1004, ("SERVER_JSON_ERROR", "MARGE_WRONG_PASSWORD_ERROR")),
    (3908, ("SIRIUSXM_PRESETS_REQUEST_ERROR", "SIRIUSXM_FAVORITES_REQUEST_ERROR")),
])
def test_event_hints_keep_the_alias_name_or_stay_generic(web, radio, value, names):
    for name in names:
        radio.frames = [
            f'<updates deviceID="{ROOM}"><errorUpdate><error name="{name}" value="{value}">'
            f'{PRIVATE}</error></errorUpdate></updates>'
        ]
        assert web.post(EVENTS, json=CONSENT).json()["readings"] == [
            {"topic": name, "state": "HINT_ONLY", "values": {"code": value}}]
    radio.frames = [f'<updates deviceID="{ROOM}"><err value="{value}"/></updates>']
    assert web.post(EVENTS, json=CONSENT).json()["readings"] == [
        {"topic": "radio_error", "state": "HINT_ONLY", "values": {}}]
    assert radio.calls == ["client", "/info", "listen", "close"] * 3


def test_unknown_or_unattributable_event_does_not_imply_a_diagnosis() -> None:
    for attrs in ('value="1004"', 'value="0"', 'value="9999"', 'value="03103"',
                  'value="3001" name=""', 'value="1607" name="STORED_MUSIC_SERVER_NOT_FOUND"',
                  'value="5040" name="SOURCE_DISCONNECTED"'):
        assert observation(f'<updates deviceID="A"><err {attrs}/></updates>', "A") == (("radio_error",), ())
    with pytest.raises(ValueError, match="IDENTITY_MISMATCH"):
        observation('<updates deviceID="A"><errorNotification><error value="5060" deviceID="B"/>'
                    '</errorNotification></updates>', "A")


def test_network_and_group_reasons_do_not_claim_playback_loss_or_export_raw_data() -> None:
    group = '<errorUpdate><error value="3001" name="OPERATION_NOT_COMPLETED_NOT_MASTER"/></errorUpdate>'
    dns = (f'<errorUpdate deviceID="{PRIVATE}"><error name="NETWORK_ANALYSIS_INTERMITTENT_DNS" '
           f'value="5040">{PRIVATE}</error></errorUpdate>')
    result = analyze_native_log(f"BoseApp[9]: {dns} {group} {dns}")
    assert PRIVATE not in str(result)
    assert {(item["health_plane"], item["count"]) for item in result["signals"]} == {
        ("NETWORK_SESSION", 1), ("MULTIROOM_CONTROL", 1),
    }
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["terminal_playback_sequences"] == 0


def test_untrusted_or_contradictory_log_entries_are_not_error_reports() -> None:
    for attrs in ('value="3003"', 'name="STORED_MUSIC_AP_DECODER" value="1607"',
                  'value="3101" name="SOURCE_DISCONNECTED"', 'value="1004" name="CLIENT_JSON_ERROR"',
                  'value="3003" name="OPERATION_NOT_COMPLETED_NOT_IN_ZONE_MODE" deviceID="B"',
                  'value="5040" name="NETWORK_ANALYSIS_INTERMITTENT_DNS" value="5100"'):
        line = f'LegacyProduct[2]: <errorUpdate deviceID="A"><error {attrs}/></errorUpdate>'
        assert not analyze_native_log(line)["signals"]
    assert not analyze_native_log(
        'Other[1]: <errorUpdate><error name="STORED_MUSIC_SERVER_IS_INDEXING" value="1620"/></errorUpdate>'
    )["signals"]
