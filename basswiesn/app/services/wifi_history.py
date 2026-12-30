"""Summarize one ordered, redacted Wi-Fi capture; never infer a channel or outage cause."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, TypedDict


class WifiHistory(TypedDict):
    last_state: str | None
    last_up: bool | None
    disconnect_reports: int
    disconnect_episodes: int
    rejoins: int
    last_rejoin_gap_seconds: float | None
    signal_samples: int
    weak_samples: int
    last_signal: str | None
    signal_change: Literal["UP", "DOWN", "SAME", "UNKNOWN"]


_BOUNDARIES = {
    "NETWORK_UNKNOWN", "NETWORK_WIFI_RADIO_OFF", "NETWORK_ENTERED_AP_MODE", "NETWORK_EXITED_AP_MODE",
}
_WIFI = {"NETWORK_WIFI_CONNECTED", "NETWORK_WIFI_DISCONNECTED", "NETWORK_WIFI_CONNECTING"}
_LEVELS = ("POOR_SIGNAL", "MARGINAL_SIGNAL", "GOOD_SIGNAL", "EXCELLENT_SIGNAL")


def _record_signal(report: WifiHistory, signal: object, distinct_line: bool) -> None:
    if not isinstance(signal, str) or signal not in (*_LEVELS, "INVALID_SIGNAL"):
        return
    previous = report["last_signal"]
    report["last_signal"] = signal
    report["signal_change"] = "UNKNOWN"
    if signal == "INVALID_SIGNAL":
        return
    report["signal_samples"] += 1
    if signal in ("POOR_SIGNAL", "MARGINAL_SIGNAL"):
        report["weak_samples"] += 1
    # The firmware gives ordered labels, not a continuous scale. Compare only
    # adjacent valid observations within one state, not two rows of one snapshot.
    if distinct_line and previous in _LEVELS and report["last_state"] in (None, "NETWORK_WIFI_CONNECTED"):
        before, now = _LEVELS.index(previous), _LEVELS.index(signal)
        report["signal_change"] = "UP" if now > before else "DOWN" if now < before else "SAME"


def summarize_wifi(events: Sequence[Mapping[str, object]]) -> WifiHistory:
    """Count runs of disconnect reports, not the number of presumed physical failures."""
    report: WifiHistory = {
        "last_state": None, "last_up": None, "disconnect_reports": 0, "disconnect_episodes": 0,
        "rejoins": 0, "last_rejoin_gap_seconds": None, "signal_samples": 0,
        "weak_samples": 0, "last_signal": None, "signal_change": "UNKNOWN",
    }
    first_loss: int | None = None
    signal_line: int | None = None
    for event in events:
        code = event.get("code")
        line = event.get("line")
        if (event.get("medium") == "ETHERNET_INTERFACE" or not isinstance(code, str)
                or type(line) is not int or line < 1):
            continue
        if code in _BOUNDARIES or code in _WIFI:
            if code in _BOUNDARIES or code != report["last_state"]:
                report["last_signal"] = None
                report["signal_change"] = "UNKNOWN"
                signal_line = None
            report["last_state"] = code
            up = event.get("up")
            report["last_up"] = up if isinstance(up, bool) else None
        elif code != "CONNECTION_SAMPLE":
            continue

        if code in _BOUNDARIES:
            first_loss = None
            continue
        if code == "NETWORK_WIFI_DISCONNECTED":
            report["disconnect_reports"] += 1
            if first_loss is None:
                report["disconnect_episodes"] += 1
                first_loss = line
        elif code == "NETWORK_WIFI_CONNECTED" and event.get("up") is not False:
            # Use only a pair established by the timeline parser. A CONNECTED
            # snapshot on its own does not indicate a successful rejoin.
            if first_loss is not None and first_loss < line and event.get("from_line") == first_loss:
                report["rejoins"] += 1
                gap = event.get("marker_gap_seconds")
                report["last_rejoin_gap_seconds"] = (
                    gap if isinstance(gap, float) and 0 < gap < float("inf") else None
                )
            first_loss = None

        if event.get("signal") is not None:
            _record_signal(report, event["signal"], signal_line is not None and signal_line < line)
            signal_line = line
    return report
