"""A repeated disconnect snapshot is neither another outage nor another recovery."""
from __future__ import annotations

import json

import pytest

from basswiesn.app.services.smart_timeline import inspect
from basswiesn.app.services.wifi_history import summarize_wifi

pytestmark = pytest.mark.unit


def test_native_association_and_ip_readiness_are_different_events() -> None:
    prefix = "BoseApp[7]: [(1):WebClientTO:INFO]SendConnectionState: Update "
    connected = prefix + "1=NETWORK_WIFI_CONNECTED DOWN 4=EXCELLENT_SIGNAL"
    lost = '<connectionStateUpdated state="3" up="false"/>'
    lines = [
        "2026-04-04T10:00:00Z " + lost,
        "2026-04-04T10:00:01Z " + lost,
        prefix + "2=NETWORK_WIFI_CONNECTING UP 4=EXCELLENT_SIGNAL",
        connected,
    ]
    report = inspect("\n".join(lines))
    assert report["wifi_losses"] == 2 and report["wifi_history"]["disconnect_episodes"] == 1
    assert report["wifi_history"]["last_up"] is False
    assert report["wifi_rejoins"] == 0 and "from_line" not in report["events"][-1]
    lines.append("2026-04-04T10:00:05Z " + connected.replace(" DOWN ", " UP "))
    report = inspect("\n".join(lines))
    assert report["wifi_rejoins"] == 1 and report["events"][-1]["from_line"] == 1
    assert report["wifi_history"]["last_rejoin_gap_seconds"] == 5
    assert report["wifi_history"]["last_up"] is True


def test_repeated_firmware_signals_do_not_invent_network_events() -> None:
    prefix = "BoseApp[7]: [(1):WebClientTO:INFO]SendConnectionState: Update "
    update = prefix + "1=NETWORK_WIFI_CONNECTED UP 3=GOOD_SIGNAL"
    report = inspect("\n".join([
        update, update.replace("3=GOOD", "2=MARGINAL"), update.replace("3=GOOD", "1=GOOD"),
        update.replace("1=NETWORK", "3=NETWORK"), "Title: " + update,
        "Title: APServer[3]: RBDecodedBehavior:INFO]FrameRead: sending BufferingLow: 0.1",
        "IoT[1]: [(2):IoT:INFO]updates_ConnectionStateUpdate message: private",
    ]))
    assert len(report["events"]) == 2 and report["wifi_rejoins"] == 0
    assert report["wifi_history"]["weak_samples"] == 1
    assert report["wifi_history"]["signal_change"] == "DOWN"
    assert report["zone_buffer"]["low_warnings"] == 0
    unknown = inspect(prefix + "0=NETWORK_UNKNOWN UP 4=EXCELLENT_SIGNAL")
    assert unknown["wifi_history"]["last_state"] == "NETWORK_UNKNOWN"
    assert unknown["wifi_history"]["last_up"] is True and unknown["wifi_rejoins"] == 0


def test_timeline_preserves_comparable_marker_gap_and_omits_raw_text() -> None:
    logs = "\n".join([
        "2026-03-01T02:03:04.500Z wpa_supplicant[3]: wlan0: CTRL-EVENT-DISCONNECTED bssid=private reason=3",
        '<connectionStateUpdated state="NETWORK_WIFI_CONNECTING" signal="MARGINAL_SIGNAL"/>',
        '2026-03-01T02:03:06Z <connectionStateUpdated state="1" signal="4" ssid="private"/>',
        '<connectionStateUpdated state="NETWORK_WIFI_CONNECTED" signal="GOOD_SIGNAL"/>',
        '<connectionStateUpdated state="NETWORK_ETHERNET_DISCONNECTED"/>',
    ])
    report = summarize_wifi(inspect(logs)["events"])
    assert report == {
        "last_state": "NETWORK_WIFI_CONNECTED", "last_up": None,
        "disconnect_reports": 1, "disconnect_episodes": 1,
        "rejoins": 1, "last_rejoin_gap_seconds": 1.5, "signal_samples": 3, "weak_samples": 1,
        "last_signal": "GOOD_SIGNAL", "signal_change": "DOWN",
    }


def test_disconnection_reports_do_not_count_repeated_failed_attempts_as_new_outages() -> None:
    events: list[dict[str, object]] = [
        {"line": 1, "code": "NETWORK_WIFI_DISCONNECTED"},
        {"line": 2, "code": "NETWORK_WIFI_CONNECTING"},
        {"line": 3, "code": "NETWORK_WIFI_DISCONNECTED"},
        {"line": 4, "code": "NETWORK_UNKNOWN", "medium": "ETHERNET_INTERFACE"},
        {"line": 5, "code": "NETWORK_WIFI_CONNECTED", "from_line": 1, "marker_gap_seconds": 2.5},
        {"line": 6, "code": "NETWORK_WIFI_CONNECTED", "from_line": 1},
        {"line": 7, "code": "NETWORK_WIFI_DISCONNECTED"},
    ]
    report = summarize_wifi(events)
    assert report["disconnect_reports"] == 3 and report["disconnect_episodes"] == 2
    assert report["rejoins"] == 1 and report["last_rejoin_gap_seconds"] == 2.5
    assert report["last_state"] == "NETWORK_WIFI_DISCONNECTED"
    # A later rejoin without comparable timestamps must not inherit the previous gap.
    events.append({"line": 8, "code": "NETWORK_WIFI_CONNECTED", "from_line": 7})
    report = summarize_wifi(events)
    assert report["rejoins"] == 2 and report["last_rejoin_gap_seconds"] is None


@pytest.mark.parametrize("cut", [
    "NETWORK_ENTERED_AP_MODE", "NETWORK_EXITED_AP_MODE", "NETWORK_WIFI_RADIO_OFF", "NETWORK_UNKNOWN",
])
def test_mode_switch_or_unknown_state_cancels_pending_disconnect(cut: str) -> None:
    events: list[dict[str, object]] = [
        {"line": 1, "code": "NETWORK_WIFI_DISCONNECTED", "signal": "POOR_SIGNAL"},
        {"line": 2, "code": cut},
    ]
    report = summarize_wifi(events)
    assert report["last_state"] == cut
    assert report["last_signal"] is None and report["signal_change"] == "UNKNOWN"
    events.append({"line": 3, "code": "NETWORK_WIFI_CONNECTED", "signal": "GOOD_SIGNAL", "from_line": 1})
    report = summarize_wifi(events)
    assert report["rejoins"] == 0 and report["last_rejoin_gap_seconds"] is None
    assert report["signal_change"] == "UNKNOWN"


@pytest.mark.parametrize(("level", "expected"), [
    ("GOOD_SIGNAL", "UP"), ("MARGINAL_SIGNAL", "SAME"), ("POOR_SIGNAL", "DOWN"),
    ("INVALID_SIGNAL", "UNKNOWN"),
])
def test_signal_samples_do_not_assert_a_connected_state(level: str, expected: str) -> None:
    report = summarize_wifi([
        {"line": 1, "code": "CONNECTION_SAMPLE", "signal": "MARGINAL_SIGNAL"},
        {"line": 2, "code": "CONNECTION_SAMPLE", "up": True, "signal": level},
    ])
    assert report["signal_change"] == expected
    assert report["last_state"] is None and report["last_signal"] == level
    assert report["signal_samples"] == (1 if level == "INVALID_SIGNAL" else 2)
    assert report["weak_samples"] == (2 if level in ("POOR_SIGNAL", "MARGINAL_SIGNAL") else 1)


@pytest.mark.parametrize("boundary", [
    {"code": "NETWORK_WIFI_DISCONNECTED", "signal": "POOR_SIGNAL"},
    {"code": "NETWORK_WIFI_CONNECTING"},
    {"code": "NETWORK_WIFI_CONNECTED", "signal": "INVALID_SIGNAL"},
])
def test_signal_direction_does_not_span_phases_or_invalid_readings(boundary: dict[str, str]) -> None:
    report = summarize_wifi([
        {"line": 1, "code": "NETWORK_WIFI_CONNECTED", "signal": "EXCELLENT_SIGNAL"},
        {"line": 2, **boundary},
        {"line": 3, "code": "NETWORK_WIFI_CONNECTED", "signal": "GOOD_SIGNAL"},
    ])
    assert report["signal_change"] == "UNKNOWN" and report["last_signal"] == "GOOD_SIGNAL"


def test_single_frame_does_not_establish_temporal_order() -> None:
    report = summarize_wifi([
        {"line": 1, "code": "CONNECTION_SAMPLE", "signal": "POOR_SIGNAL"},
        {"line": 1, "code": "CONNECTION_SAMPLE", "signal": "GOOD_SIGNAL"},
    ])
    assert report["signal_change"] == "UNKNOWN"


def test_unqualified_link_and_wired_or_unrecognized_samples_do_not_become_wifi_evidence() -> None:
    report = summarize_wifi([
        {"line": 1, "code": "LINK_DOWN"},
        {"line": 2, "code": "NETWORK_ETHERNET_CONNECTED", "signal": "GOOD_SIGNAL"},
        {"line": 3, "code": "CONNECTION_SAMPLE", "medium": "ETHERNET_INTERFACE", "signal": "POOR_SIGNAL"},
        {"line": 4, "code": "NETWORK_WIFI_private", "signal": "EXCELLENT_SIGNAL"},
        {"line": 5, "code": "CONNECTION_SAMPLE", "signal": "private", "ssid": "private"},
    ])
    assert report == summarize_wifi([])
    assert "private" not in json.dumps(report)
