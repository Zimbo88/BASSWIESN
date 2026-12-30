"""Synthetic, unbound XML snapshots only; no radio or transport fixture."""
import pytest

from basswiesn.app.services.smart_diagnostics import MAX_XML_BYTES, inspect

pytestmark = pytest.mark.unit


def power(fields: str) -> str:
    return f"<powerManagementResponse><battery>{fields}</battery></powerManagementResponse>"


def test_portable_faults_are_independent_of_charge_and_never_echo_unknown_values():
    faults = ["Precharge", "Failed", "CannotCharge", "TempOutOfRange",
              "VoltageTooHigh", "BatteryCommError", "AudioDisabled"]
    items = "".join(f"<fault>{code}</fault>" for code in [*faults, "private-token", "AudioDisabled"])
    report = inspect(power(
        "<capable>true</capable><present>true</present><runningOnBattery>false</runningOnBattery>"
        f"<percentCharge>100</percentCharge><faults>{items}</faults>"
    ))
    assert report == {
        "kind": "battery", "source": "saved_xml", "codes": [*faults, "UNKNOWN"],
        "values": {"percent_charge": 100, "running_on_battery": False, "present": True, "capable": True},
    }


@pytest.mark.parametrize("fields, code", [
    ("", "FAULTS_MISSING"),
    ("<faults/>", "FAULTS_EMPTY"),
    ("<faults>AudioDisabled</faults>", "UNKNOWN"),
    ("<faults><fault/></faults>", "UNKNOWN"),
    ("<faults><fault>AudioDisabled<other/></fault></faults>", "UNKNOWN"),
    ("<faults><fault>ERROR_AMP_FAULT</fault></faults>", "UNKNOWN"),
])
def test_incomplete_power_samples_never_infer_health_or_measurements(fields, code):
    report = inspect(power(f"<percentCharge>101</percentCharge><present>maybe</present>{fields}"))
    assert report["codes"] == [code]
    assert all(v is None for v in report["values"].values())


@pytest.mark.parametrize("event, code", [
    ('<criticalError type="ERROR_AMP_FAULT" desc="private-token"/>', "ERROR_AMP_FAULT"),
    ("<criticalError><type>ERROR_AMP_FAULT</type></criticalError>", "ERROR_AMP_FAULT"),
    ('<criticalError type="ERROR_NONE" desc="ERROR_AMP_FAULT"/>', "ERROR_NONE"),
    ('<criticalError type="private-token"/>', "UNKNOWN"),
    ("<criticalError><desc>ERROR_AMP_FAULT</desc></criticalError>", "UNKNOWN"),
    ("", "UNKNOWN"),
])
def test_only_structured_critical_event_types_count(event, code):
    report = inspect(f'<criticalErrorUpdate deviceID="private-token">{event}</criticalErrorUpdate>')
    assert report == {"source": "saved_xml", "kind": "critical", "codes": [code], "values": {}}


@pytest.mark.parametrize("code", [
    "SOUNDTOUCH_CONFIGURED", "SOUNDTOUCH_NOT_CONFIGURED", "SOUNDTOUCH_CONFIGURING", "private-token",
])
def test_configuration_response_and_saved_update_envelope(code):
    status = f'<soundTouchConfigurationStatus status="{code}"/>'
    update = f"<soundTouchConfigurationUpdated>{status}</soundTouchConfigurationUpdated>"
    for xml in (status, update, f'<updates deviceID="private-token">{update}</updates>',
                f"<SoundTouchConfigurationStatus><status>{code}</status></SoundTouchConfigurationStatus>"):
        assert inspect(xml) == {
            "source": "saved_xml", "kind": "configuration", "values": {},
            "codes": ["UNKNOWN" if code == "private-token" else code],
        }


@pytest.mark.parametrize("attr, level, code", [
    ('brightnessLevel="0"', 0, "BRIGHTNESS_ZERO"),
    ('brightnessLevel="70"', 70, "BRIGHTNESS_SET"),
    ("", None, "UNKNOWN"),
    ('brightnessLevel="-1"', None, "UNKNOWN"),
    ('brightnessLevel="101"', None, "UNKNOWN"),
    ('brightnessLevel="private-token"', None, "UNKNOWN"),
])
def test_clock_zero_is_distinct_from_missing_and_out_of_range(attr, level, code):
    clock = f'<clockConfig userEnable="false" timezoneInfo="private-token" {attr}/>'
    assert inspect(f"<clockDisplay>{clock}</clockDisplay>") == inspect(clock) == {
        "source": "saved_xml", "kind": "clock", "codes": [code],
        "values": {"brightness_level": level, "user_enable": False},
    }


@pytest.mark.parametrize("xml", [
    None, "", "<private-token>", "\ud800", "<clockConfig>" + "ä" * (MAX_XML_BYTES // 2) + "</clockConfig>",
    '<!DOCTYPE clockConfig [<!ENTITY token "private-token">]><clockConfig/>',
    '<criticalError type="ERROR_AMP_FAULT"/>', "<updates/>", "<powerManagement/>", "<clockDisplay/>",
    "<powerManagement><battery/><battery/></powerManagement>",
    power("<faults/><faults><fault>AudioDisabled</fault></faults>"),
    '<criticalErrorUpdate><criticalError type="ERROR_NONE"><type>ERROR_AMP_FAULT</type></criticalError></criticalErrorUpdate>',
    '<clockConfig brightnessLevel="70"><brightnessLevel>0</brightnessLevel></clockConfig>',
], ids=["null", "empty", "malformed", "bad-unicode", "utf8-limit", "dtd", "not-an-event",
        "unrelated-update", "missing-battery", "missing-clock", "duplicate-battery",
        "duplicate-faults", "duplicate-error", "duplicate-brightness"])
def test_untrusted_or_ambiguous_documents_fail_without_input_details(xml):
    with pytest.raises(ValueError, match="^INVALID_DIAGNOSTIC_XML$"):
        inspect(xml)
