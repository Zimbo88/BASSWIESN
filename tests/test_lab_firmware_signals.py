"""Only synthetic local messages; no firmware or radio access."""
import pytest

from basswiesn.app.services.lab_firmware_signals import firmware_signal

pytestmark = pytest.mark.unit

_HEADER = "BoseApp[5]: [(1):HSM:INFO]"
_PRESET = _HEADER + "SysCtlr: HandleMessage(EVT_KEY_PRESET_PRESS)"
_CLOCK = _HEADER + "DisplayController: HandleMessage(EVT_DISPLAY_STANDBY_CLOCK)"
_BATTERY = "BatteryMonitor[9]: [(5):Fixture:DEBUG] ChargeMonitor::MonitorCharge: state is "
_TIMING = "APServer[7]: [(1):ClockSync:INFO] "
_LINK = "BoseApp[8]: [(1):NetworkStatus:INFO] NetworkStatus::ExecuteStateMachine - "


@pytest.mark.parametrize(("line", "expected"), [
    (_PRESET, "PRESET"),
    ("Dec  9 10:11:12 local local0.info " + _HEADER
     + "SysCtlr: HandleMessage(EVT_KEY_PRESET_PRESS_AND_HOLD) >> On > StdOpOn > StdOp > Top", "PRESET_HOLD"),
    ("2026-12-27T09:00:00Z " + _CLOCK, "CLOCK"),
    (_HEADER + "DisplayController: HandleMessage(EVT_DISPLAY_STANDBY_NO_CLOCK) >> Standby "
     "[ChangeState(Standby >> StandbyNoClock), Standby(EXIT)] "
     "[StandbyNoClock(ENTER), StandbyNoClock(START)]", "NO_CLOCK"),
    (_BATTERY + "Charging ", "CHARGING"),
    (_BATTERY + "Discharging", "DISCHARGING"),
    (_BATTERY + "FullyCharged", "FULL"),
    (_LINK + "NETWORK_RECONNECTING_STATE", "WIFI_RECONNECTING"),
    (_TIMING + "Sync loss", "SYNC_LOSS"),
    (_TIMING + "Drifting", "DRIFT"),
    (_TIMING + "Drifting, adjust loops > stat samples", "DRIFT"),
    (_TIMING + "CONVERGED", "CONVERGED"),
])
def test_recognizes_only_the_bounded_signal(line: str, expected: str) -> None:
    assert firmware_signal(line) == expected


@pytest.mark.parametrize("line", [
    "EVT_KEY_PRESET_PRESS",
    _LINK + "NETWORK_CONNECTING_STATE",
    _LINK + "MSG_ID_BCO_RECONNECTING_WIFI",
    _LINK.replace(":NetworkStatus:", ":Title:") + "NETWORK_RECONNECTING_STATE",
    _TIMING.replace("ClockSync", "Player") + "Drifting",
    _TIMING.replace("APServer", "BoseApp") + "CONVERGED",
    _TIMING + "Sync loss reported?",
    "ChargeMonitor::MonitorCharge: state is Charging",
    "Title: " + _PRESET,
    "<title>" + _CLOCK + "</title>",
    _HEADER + "Now playing: " + _BATTERY + "Charging",
    _CLOCK.replace("BoseApp", "APServer"),
    _CLOCK.replace("HSM", "Player"),
    _CLOCK.replace("DisplayController", "SysCtlr"),
    _PRESET.replace("SysCtlr", "DisplayController"),
    _PRESET.replace("PRESS", "PRESS_AND_HOLD_CANCELLED"),
    _PRESET + " trailing text",
    _PRESET + " >> On [ChangeState(",
    _PRESET + "\n" + _CLOCK,
    _PRESET + " " * 2048,
    _BATTERY.replace("BatteryMonitor", "BoseApp") + "Charging",
    _BATTERY + "Charging soon",
    _BATTERY + "PoweringOn",
    "BatteryMonitor[9]: [(5):Fixture:INFO]DC present - going to Charging state",
])
def test_rejects_other_emitters_fragments_and_inferences(line: str) -> None:
    assert firmware_signal(line) is None
