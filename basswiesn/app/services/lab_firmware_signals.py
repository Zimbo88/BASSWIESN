"""Passive LAB hints from complete native messages, never device state or commands."""
from __future__ import annotations

from basswiesn.app.services.native_audio_signals import _CONTROLLER, _HEADER, native_prefix

# 27.0.6 BoseApp: an event names a controller input, not a visible clock,
# a physical key, a preset number or a successful preset write.
_EVENTS = {
    ("SysCtlr", "KEY_PRESET_PRESS"): "PRESET",
    ("SysCtlr", "KEY_PRESET_PRESS_AND_HOLD"): "PRESET_HOLD",
    ("DisplayController", "DISPLAY_STANDBY_CLOCK"): "CLOCK",
    ("DisplayController", "DISPLAY_STANDBY_NO_CLOCK"): "NO_CLOCK",
}

# BatteryMonitor strings identify the process and exact message, not a
# particular log component. A transition request is not a state report.
_CHARGE = {
    "ChargeMonitor::MonitorCharge: state is Charging": "CHARGING",
    "ChargeMonitor::MonitorCharge: state is Discharging": "DISCHARGING",
    "ChargeMonitor::MonitorCharge: state is FullyCharged": "FULL",
}

# These short strings are ambiguous outside the clock component. Convergence
# describes the clock model, not synchronized loudspeakers or audible sound.
_CLOCK = {
    "Sync loss": "SYNC_LOSS",
    "Drifting": "DRIFT",
    "Drifting, adjust loops > stat samples": "DRIFT",
    "CONVERGED": "CONVERGED",
}


def firmware_signal(line: str) -> str | None:
    """Return one allowlisted code for a single saved radio log line."""
    if len(line) > 2048:
        return None
    header = _HEADER.search(line)
    if not header or not native_prefix(line[:header.start()]):
        return None
    message = line[header.end():].rstrip(" \t")
    if header["process"] == "BatteryMonitor":
        return _CHARGE.get(message)
    if header["process"] == "APServer" and header["component"] in ("ClockSync", "BClockSyncAlgorithm"):
        return _CLOCK.get(message)
    if (header["process"] == "BoseApp" and header["component"] == "NetworkStatus"
            and message == "NetworkStatus::ExecuteStateMachine - NETWORK_RECONNECTING_STATE"):
        # A request to reconnect is not evidence that the state was entered.
        return "WIFI_RECONNECTING"
    if header["process"] != "BoseApp" or header["component"] != "HSM":
        return None
    event = _CONTROLLER.fullmatch(message)
    return _EVENTS.get((event[1], event[2])) if event else None
