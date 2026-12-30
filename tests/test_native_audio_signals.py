"""Synthetic messages for the shared native classifier and saved-file timeline."""
import json

import pytest

from basswiesn.app.services.native_audio_signals import AUDIO_MARKERS, audio_marker
from basswiesn.app.services.native_log_analysis import aggregate_native_log_analyses, analyze_native_log
from basswiesn.app.services.smart_timeline import inspect

pytestmark = pytest.mark.unit


def native(message: str, component: str = "APAudioParameterControl", process: str = "APServer") -> str:
    return f"Dec  9 10:11:12 local local0.info {process}[5]: [(1):{component}:INFO]{message}"


def controller(event: str) -> str:
    return native(f"SysCtlr: HandleMessage({event}) >> On > StdOpOn > StdOp > Top", "HSM", "BoseApp")


MEMBER = native(
    "SETZONE: Going into slave mode - old control master IP = , new audio master IP = "
    "192.0.2.42 connTimeout: 0, buffTimeout: 0, ROLE: 0", "APZoneControl",
)
CLOCK = native("STATE IS SET CLOCK MASTER CHANGED ", "APClockSyncClient")
BATTERY = "ChargeMonitor::MonitorFaultCodes: state is "


def failed_read(field: str) -> str:
    return native(f"Failed to read {field}; rc=-1, LastError()=2", "Fixture", "BatteryMonitor")


MESSAGES = {
    "AUDIO_USER_MUTE_MESSAGE": native("Sending User Mute", "Fixture", "LegacyProduct"),
    "AUDIO_INTERNAL_MUTE_MESSAGE": native("Sending Internal Mute", "Fixture"),
    "AUDIO_INTERNAL_MUTE": native("Sending internal mute to ABL @ 1 sec 2 usec", "Fixture"),
    "AUDIO_INTERNAL_UNMUTE": native("APDigitalAudioDeviceAPProductMute DISABLING internal mute", "Fixture"),
    "AUDIO_MUTE_REQUESTED": native("REQUEST: mute Control val=1"),
    "AUDIO_UNMUTE_REQUESTED": native("REQUEST: mute Control val=0"),
    "AUDIO_MUTE_REPORTED": native("MuteChanged: 1"),
    "AUDIO_UNMUTE_REPORTED": native("MuteChanged: 0"),
    "AUDIO_DSP_MUTE_TRANSITION": native("BDSP Mute transition 1 to 0 @ 0.024 sec", "BDSP"),
    "AMPLIFIER_MUTE_ENABLE": native("Enable AmpMute", "APDigitalAudioDeviceGeneric"),
    "AMPLIFIER_MUTE_DISABLE": native("Disable AmpMute", "APDigitalAudioDeviceGeneric"),
    "AUDIO_HARDWARE_MUTED": controller("EVT_HARDWARE_MUTED"),
    "AMPLIFIER_FAULT": controller("EVT_SYSTEM_AMP_FAULT"),
    "AUDIO_OUTPUT_INIT_FAILED": native("ALSA PLAYBACK cannot open audio device (private-canary)", "Fixture"),
    "AUDIO_OUTPUT_WRITE_FAILED": native(
        "write to audio interface failed (C)(private-canary) - avail=32 delay=0", "Fixture"),
    "BATTERY_POWER_REPORTED": controller("EVT_BATTERY_RUNNING_ON_BATTERY"),
    "AC_POWER_REPORTED": controller("EVT_BATTERY_RUNNING_ON_AC_POWER"),
    "BATTERY_COMM_ERROR": native(BATTERY + "SmBusCommError", "Fixture", "BatteryMonitor"),
    "BATTERY_TEMPERATURE_FAULT": native(
        BATTERY + "TemperatureFault; Fault-Code=0x0001", "Fixture", "BatteryMonitor"),
    "BATTERY_FAULT": native(BATTERY + "CriticalFault; Fault-Code=0x0001", "Fixture", "BatteryMonitor"),
    "BATTERY_OVERVOLTAGE": native("ChargeMonitor::MonitorVoltage: state is HighVoltageFault ", "Fixture", "BatteryMonitor"),
    "BATTERY_TEMPERATURE_UNREADABLE": failed_read("temperature"),
    "BATTERY_VOLTAGE_UNREADABLE": failed_read("voltage"),
    "BATTERY_CHARGE_UNREADABLE": failed_read("RSOC"),
    "BATTERY_ID_UNREADABLE": failed_read("manufacturer string"),
    "BATTERY_FAULT_UNREADABLE": failed_read("fault code"),
    "BATTERY_DC_UNREADABLE": native("Failed to read DC present level; errno=5", "Fixture", "BatteryMonitor"),
    "ZONE_MASTER_MODE": native("SETZONE: I am master", "APZoneControl"),
    "ZONE_MEMBER_MODE": MEMBER,
    "ZONE_CLOCK_MASTER_CHANGED": CLOCK,
    "ZONE_FIRST_MEMBER_JOINED": native("First slave joined; ringBufferMinTime=0.250000", "APLatencyManager"),
    "ZONE_LAST_MEMBER_LEFT": native("Last slave left; ringBufferMinTime=0.250000", "APLatencyManager"),
    "BUFFER_CAPACITY_SET": native("SetBufferCapSize: 960000, minFree: 612864", "APAsyncRBDecoded"),
}


def test_complete_catalog_is_shared_privacy_safe_and_explicit_about_evidence():
    assert len(MESSAGES) == len(AUDIO_MARKERS)
    sample = "\n".join(MESSAGES.values())
    analysis = analyze_native_log(sample)
    timeline = inspect(sample)
    for report in (analysis, timeline):
        assert report["automatic_action"] == "NONE"
        assert "192.0.2." not in json.dumps(report)
        assert "private-canary" not in json.dumps(report)
    assert timeline["group_sync_verified"] is False
    assert [row["code"] for row in timeline["events"]] == list(MESSAGES)
    assert [row["code"] for row in analysis["signals"]] == list(MESSAGES)
    for event, signature in zip(timeline["events"], analysis["signals"], strict=True):
        assert event["format_only"] == (signature["evidence_class"] == "STRONG EVIDENCE")
        assert signature["count"] == 1
    assert timeline["events"][0]["format_only"] is True
    assert timeline["events"][-1]["format_only"] is False


@pytest.mark.parametrize("line", [
    "usermute=1 internalmute=0",
    "BatteryCommError AudioDisabled ERROR_AMP_FAULT",
    "SpeakerName: " + MESSAGES["AUDIO_MUTE_REQUESTED"],
    native("REQUEST: mute Control val=10"),
    native("MuteChanged: 0 extra"),
    native("MuteChanged: 1", "BDSP"),
    native("Enable AmpMute", "APDigitalAudioDeviceGeneric", "BoseApp"),
    native("APDigitalAudioDeviceAPProductMute already ENABLED internal mute"),
    native("Sending User Mute", "Fixture", "BatteryMonitor"),
    native("Mute changing to 0.000000", "BDSP"),
    native("Current battery voltage is 42.000000", "BDSP"),
    native("ChargeMonitor::MonitorFaultCodes: state is 'no faults' (0)", "Fixture", "BatteryMonitor"),
    native("exiting CriticalFault state due to 'faults' cleared", "Fixture", "BatteryMonitor"),
    native("exiting HighVoltageFault state", "Fixture", "BatteryMonitor"),
    failed_read("temperature").replace("BatteryMonitor", "APServer"),
    failed_read("voltage") + " extra",
    failed_read("RSOC").split(";")[0],
    native("SysCtlr: HandleMessage(EVT_SYSTEM_AMP_FAULT_RECOVERED)", "HSM", "BoseApp"),
    native("DisplayController: HandleMessage(EVT_BATTERY_RUNNING_ON_AC_POWER)", "HSM", "BoseApp"),
    MEMBER.split("connTimeout")[0],
    native("SetUrl for MASTER", "APAudioControl"),
    native("First slave joined; ringBufferMinTime=", "APLatencyManager"),
])
def test_words_in_metadata_wrong_owners_and_other_events_are_not_silence_or_zone_evidence(line):
    assert audio_marker(line) is None
    assert not analyze_native_log(line)["signals"]
    assert not inspect(line)["events"]


def test_unknown_controller_reports_are_bounded_positions_not_faults_or_echoes():
    sample = "\n".join([
        controller("EVT_KEY_PRESET_PRESS"),
        controller("EVT_BATTERY_RUNNING_ON_AC_POWER"),
        controller("EVT_KEY_PRESET_PRESS_AND_HOLD"),
        controller("EVT_PRIVATE_CANARY"),
        controller("EVT_SYSTEM_NETWORK_UP").replace("BoseApp", "APServer"),
        "Title: " + controller("EVT_SYSTEM_NETWORK_UP"),
        controller("EVT_BATTERY_PERCENT_CHARGE") + " trailing text",
    ])
    report = inspect(sample)
    assert report["unclassified_controller"] == {
        "KEY": {"count": 2, "first": 1, "last": 3},
        "OTHER": {"count": 1, "first": 4, "last": 4},
    }
    assert [row["code"] for row in report["events"]] == ["AC_POWER_REPORTED"]
    assert "CANARY" not in json.dumps(report)
    assert report["automatic_action"] == "NONE"


def test_unreadable_temperature_does_not_establish_overheating():
    report = analyze_native_log(failed_read("Atmel temperature"))
    assert [r["code"] for r in report["signals"]] == ["BATTERY_TEMPERATURE_UNREADABLE"]
    assert report["signals"][0]["severity"] == "WARNING"
    assert report["signals"][0]["evidence_class"] == "STRONG EVIDENCE"


def test_controller_owners_and_transitions_do_not_imply_presets_or_output():
    transition = ("SysCtlr: HandleMessage(EVT_KEY_POWER) >> Standby "
                  "[ChangeState(Standby >> Setup), Standby(EXIT)] [Setup(ENTER), Setup(START)]")
    sample = "\n".join([
        native(transition, "HSM", "BoseApp"),
        controller("EVT_CURRENT_SOURCE"),
        controller("EVT_AUDIO_STATUS"),
        controller("EVT_PRESET_SET_OR_SELECT_STATUS").replace("SysCtlr", "DisplayController"),
        controller("EVT_SYSTEM_STATUS_STANDBY").replace("SysCtlr", "WifiConfig"),
    ])
    report = inspect(sample)
    assert not report["events"]
    assert list(report["unclassified_controller"]) == ["KEY", "SOURCE", "AUDIO", "DISPLAY_CONTROLLER", "WIFI_CONFIG"]


def test_mute_command_has_no_implicit_effect_and_battery_does_not_establish_audio_failure():
    sample = "\n".join(MESSAGES[key] for key in (
        "AUDIO_MUTE_REQUESTED", "AMPLIFIER_MUTE_ENABLE", "AUDIO_DSP_MUTE_TRANSITION",
        "BATTERY_POWER_REPORTED", "BATTERY_COMM_ERROR",
    ))
    report = analyze_native_log(sample)
    assert "AUDIO_MUTE_REPORTED" not in {r["code"] for r in report["signals"]}
    assert report["health_separation"]["playback_or_timing_markers"] == 0
    summary = aggregate_native_log_analyses([json.dumps(report)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


def test_new_clock_reference_cancels_stale_sync_and_audio_gap():
    log = [
        native("ClockSyncStateUpdate SYNC_REQUIRED", "ClockSync"),
        native("Latency Changed during Stable Streaming - PAUSE", "APSyncElement"),
        MEMBER, CLOCK,
    ]
    assert inspect("\n".join(log))["last_clock"]["code"] == "ZONE_CLOCK_MASTER_CHANGED"
    log.extend([
        native("ClockSyncStateUpdate SYNC_OK", "ClockSync"),
        native("PLAYBACK STABLE!!!!!!!", "APSyncElement"),
    ])
    report = inspect("\n".join(log))
    assert report["last_clock"]["code"] == "SYNC_OK"
    assert "from_line" not in report["last_clock"]
    assert report["audio_stabilizations"] == 0
