"""One local capture. Neither the API nor its errors may return private data."""
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting
from basswiesn.app.services.accessory_history import MAX_BYTES, MAX_EVENTS, inspect
from test_firmware_lab_api import PRIVATE, radio as radio, web as web
from test_native_audio_signals import MESSAGES

pytestmark = pytest.mark.unit
URL = "/api/lab/firmware/accessory-history"
PRESS = '<key sender="IrRemote" state="press">VOLUME_UP</key>'
RELEASE = PRESS.replace("press", "release")


def sample(charge: int, power: str = "true", present: str = "true") -> str:
    return (f'<powerManagementResponse deviceID="{PRIVATE}"><powerState>FullPower</powerState>'
            f'<battery capable="true" present="{present}" runningOnBattery="{power}" percentCharge="{charge}">'
            '<faults/></battery></powerManagementResponse>')


def test_comparison_resets_across_gaps_and_source_changes():
    report = inspect("\n".join([
        sample(50), sample(39), MESSAGES["AC_POWER_REPORTED"], sample(33, "false"), sample(36, "false"),
        sample(110, "false"), sample(29, "false"), MESSAGES["BATTERY_POWER_REPORTED"],
        sample(19), sample(18, present="false"), sample(17), sample(16, "unknown"), sample(12), sample(0),
    ]))
    assert report.source_changes == 2 and report.skipped == 0
    assert [(e.line, e.delta) for e in report.events if e.delta is not None] == [(2, -11), (5, 3), (14, -12)]
    assert report.events[5].charge is None and report.events[13].charge == 0
    assert report.events[0].power_mode == "FullPower"
    assert report.events[2].codes == ["AC_POWER_REPORTED"]
    assert report.events[7].codes == ["BATTERY_POWER_REPORTED"]
    assert report.events[7].format_only is False


def test_native_format_clues_and_real_battery_fields_are_distinct():
    pretty = sample(10).replace("<faults/>", "<faults>\n<fault>AudioDisabled</fault>\n"
                                          "<fault>BatteryCommError</fault>\n</faults>")
    assert inspect(pretty).events[0].codes == ["AudioDisabled", "BatteryCommError"]
    report = inspect("\n".join([
        MESSAGES["BATTERY_TEMPERATURE_FAULT"], MESSAGES["BATTERY_COMM_ERROR"],
        '<criticalErrorUpdate><criticalError type="ERROR_AMP_FAULT"/></criticalErrorUpdate>',
        'track name ' + MESSAGES["BATTERY_COMM_ERROR"], 'Now playing ' + PRESS,
        'Dec  9 10:11:12 local local0.info ' + sample(42),
    ]))
    assert [row.codes for row in report.events] == [
        ["BATTERY_TEMPERATURE_FAULT"], ["BATTERY_COMM_ERROR"], ["ERROR_AMP_FAULT"], ["FAULTS_EMPTY"],
    ]
    assert [row.format_only for row in report.events] == [True, True, False, False]
    assert report.skipped == 2


def test_repeat_and_other_senders_cannot_complete_an_unrelated_press():
    report = inspect("\n".join([
        PRESS, PRESS.replace("press", "repeat"), RELEASE.replace("IrRemote", "LightswitchRemote"),
        RELEASE, PRESS, PRESS.replace("press", "timeout"), RELEASE, PRESS,
        PRESS.replace("IrRemote", "Console"), RELEASE.replace("IrRemote", "Gabbo"),
        PRESS.replace("VOLUME_UP", PRIVATE), PRESS.replace("press", PRIVATE),
    ]))
    assert report.completed_keys == 1
    assert report.events[3].paired_line == 1
    assert report.incomplete_keys == 2 and report.unmatched_releases == 2
    assert report.skipped == 4 and PRIVATE not in report.model_dump_json()


def test_pairing_notices_require_actual_code_match_and_strip_names(web, radio):
    body = "\n".join([
        f'<updates deviceID="{PRIVATE}"><err value="2007" name="LIGHTSWITCH_PAIRING_FAILED_ERROR" '
        f'url="{PRIVATE}"/></updates>',
        f'LegacyProduct[5]: OnMessage: <errorUpdate deviceID="{PRIVATE}">'
        '<error value="2013" name="LIGHTSWITCH_UPDATING"/></errorUpdate>',
        '<updates><err name="LIGHTSWITCH_UPDATING" value="2007"/></updates>',
        '<updates><err name="BAD_BLUETOOTH_CHIP" value="2014"/></updates>',
        '<updates><err name="MARGE_UNAUTHORIZED_ERROR" value="2007"/></updates>',
        '<updates><err value="20070"/></updates>',
        f'<key sender="LightswitchRemote" state="press">{PRIVATE}</key>',
    ])
    result = web.post(URL, json={"text": body})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json()["skipped"] == 4 and PRIVATE not in result.text
    assert [r["number"] for r in result.json()["events"]] == [2007, 2013, 2014]
    assert not radio.calls


def test_limits_mixed_identity_and_private_input_fail_closed(web, radio):
    for body in [
        {"text": [PRIVATE]}, {"text": PRESS, "path": PRIVATE}, {"text": PRIVATE + "x" * MAX_BYTES},
        {"text": "é" * (MAX_BYTES // 2 + 1)}, {"text": "  "},
        {"text": sample(10) + "\n" + sample(20).replace(PRIVATE, "OTHER")},
        {"text": sample(9).replace("<battery ", '<battery deviceID="OTHER" ')},
        {"text": f'<!DOCTYPE key [<!ENTITY x "{PRIVATE}">]>{PRESS}'},
        {"text": "<key>" + PRIVATE}, {"text": (PRESS + "\n") * (MAX_EVENTS + 1)},
    ]:
        response = web.post(URL, json=body)
        assert response.status_code == 422 and PRIVATE not in response.text
    with app_db.SessionLocal() as db:
        db.query(Setting).filter_by(key="ui_mode").one().value = "easy"
        db.commit()
    assert web.post(URL, json={"text": sample(12)}).status_code == 409
    assert not radio.calls
