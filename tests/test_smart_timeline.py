"""Synthetic, privacy-safe versions of the documented native signatures."""
import json

import pytest

from basswiesn.app.services.smart_timeline import MAX_BYTES, MAX_EVENTS, inspect

pytestmark = pytest.mark.unit


def ap(message, component="APSyncElement", pid=9):
    return f"APServer[{pid}]: [(1):{component}:INFO]{message}"


def test_wifi_sample_order_reconnection_and_privacy():
    report = inspect(
        '2026-04-04T10:00:00Z STSCertified[1]: <updates deviceID="hidden">'
        '<connectionStateUpdated state="NETWORK_WIFI_DISCONNECTED" up="false" signal="POOR_SIGNAL"/></updates>\n'
        '2026-04-04T10:00:01Z <connectionStateUpdated state="2" signal="2"/>\n'
        '2026-04-04T10:00:01.250Z <networkInfo deviceID="hidden"><interfaces>'
        '<interface type="WIFI_INTERFACE" ssid="hidden" state="NETWORK_WIFI_CONNECTED" signal="GOOD_SIGNAL"/>'
        '<interface type="ETHERNET_INTERFACE" signal="EXCELLENT_SIGNAL" state="NETWORK_ETHERNET_DISCONNECTED"/>'
        '</interfaces></networkInfo>\n'
        '<connectionStateUpdated state="NETWORK_WIFI_CONNECTED" up="true" signal="hidden"/>'
    )
    lost, connecting, joined, wired, repeated = report["events"]
    assert lost["signal"] == "POOR_SIGNAL" and lost["up"] is False
    assert connecting["signal"] == "MARGINAL_SIGNAL"
    assert joined["from_line"] == 1 and joined["marker_gap_seconds"] == 1.25
    assert joined["signal"] == "GOOD_SIGNAL" and wired["signal"] is None
    assert repeated["signal"] is None and "from_line" not in repeated
    assert report["wifi_losses"] == report["wifi_rejoins"] == 1
    assert "hidden" not in json.dumps(report)


def test_clock_descriptor_and_ntp_are_distinct():
    logs = [
        ap("ClockSyncStateUpdate CHECKING_SYNC", "ClockSync"),
        ap("ClockSyncStateUpdate state: 1 m_masterSetRequest: 1", "ClockSyncServer"),
        ap("ClockSyncStateUpdate COMM_FAILURE", "ClockSync"),
        ap("SendClockSyncState 2", "ClockSyncServer"),
        ap("NTPStatusChanged 0, Number of Clients: 8", "NTPServer"),
        ap("ClockSyncStateUpdate COMM_FAILURE", "NTPServer"),
        "SYNC_OK", "COMM_FAILURE", "APServer[2]: APSyncElement:WARNING]NoDataAvailable",
    ]
    report = inspect("\n".join(logs))
    assert [row["code"] for row in report["events"]] == [
        "CHECKING_SYNC", "SYNC_REQUIRED", "COMM_FAILURE", "SYNC_OK",
    ]
    assert report["last_clock"] == {"line": 4, "code": "SYNC_OK", "at": None, "from_line": 2}
    assert report["automatic_action"] == "NONE"
    assert report["group_sync_verified"] is False


def test_audio_gap_uses_log_stamps_only_and_keeps_raw_units():
    report = inspect("\n".join([
        "2026-04-04T10:00:00.900Z " + ap("Latency Changed during Stable Streaming - PAUSE"),
        ap("NODATA + OOS -> INCREASE LATENCY delta: 18446744073709551615  Current latency after Inc: 480"),
        ap("FrameRead: sending BufferingLow: 0.1, minBuffer: 0.5", "RBDecodedBehavior"),
        ap("convert to STMEvtBufferUnderrun", "AP-STATE-MACHINE"),
        ap("FrameWritten: Going BUFFERED: 0.1, CD: 0.02", "RBDecodedBehavior"),
        "2026-04-04T10:00:01.100Z " + ap("PLAYBACK STABLE!!!!!!!"),
    ]))
    assert [event["code"] for event in report["events"]] == [
        "LATENCY_PAUSE", "LATENCY_INCREASE", "BUFFER_LOW", "BUFFER_UNDERRUN", "BUFFERED", "PLAYBACK_STABLE",
    ]
    assert report["events"][1]["delta_raw"] == "18446744073709551615"
    assert report["events"][1]["latency_raw"] == "480"
    assert report["events"][-1]["marker_gap_seconds"] == 0.2
    assert report["audio_stabilizations"] == 1


def test_full_member_failure_needs_one_process():
    lines = [
        "APServer[9]: MasterClientLow:WARNING]Previous packet dropped, don't use refinement t1: 0",
        ap("PingReturned: m_sync: 0, m_tracking: 1, success: 0", "ClockSyncController"),
        ap("FrameRead: sending BufferingLow: 0.1", "RBDecodedBehavior"),
        ap("convert to STMEvtBufferUnderrun", "AP-STATE-MACHINE"),
        "APServer[9]: APSyncElement:ERROR]Sync Element too far behind. Breaking down and reconnecting to master 77",
        ap("ElementRequested - PlaybackFailure ERROR_SLAVE_PLAYBACK_FAILURE : session 1", "APAudioControl"),
    ]
    assert inspect("\n".join(lines))["member_failures"] == 1
    lines[-1] = lines[-1].replace("APServer[9]", "APServer[100]")
    assert inspect("\n".join(lines))["member_failures"] == 0


def test_process_changes_stops_failure_and_unknown_clocks_break_inferences():
    pause = ap("Latency Changed during Stable Streaming - PAUSE")
    stable = ap("PLAYBACK STABLE!!!!!!!")
    report = inspect("\n".join([
        pause, ap("PLAYBACK STABLE!!!!!!!", pid=11),
        pause, ap("PipelineStoppedAction: session 1", "APAudioControl"), stable,
        pause, ap("ElementRequested - PlaybackFailure ERROR_SLAVE_PLAYBACK_FAILURE : session 1", "APAudioControl"),
        stable,
        "Nov 25 12:00:01 " + pause, "Nov 25 12:00:00 " + stable,
    ]))
    assert report["audio_stabilizations"] == 1
    assert report["events"][-1]["at"] == "Nov 25 12:00:00"
    assert all("marker_gap_seconds" not in row for row in report["events"])


def test_higher_level_reconnect_is_not_necessarily_wireless():
    report = inspect("\n".join([
        "NetManager[1]: [(1):NetworkStatus:INFO]Link state is 02",
        "NetManager[1]: [(1):NetworkStatus:INFO]Callback: delete IP address 192.0.2.42",
        "NetManager[1]: [(1):NetworkStatus:INFO]Link state is 06",
        "NetManager[1]: [(1):NetworkStatus:INFO]Callback: new IP address 192.0.2.42",
        "BoseApp[2]: [(1):HSM:INFO]SysCtlr: HandleMessage(EVT_SYSTEM_NETWORK_UP) >> Standby",
    ]))
    assert report["network_reconnections"] == 1
    assert report["wifi_losses"] == report["wifi_rejoins"] == 0
    assert "192.0.2" not in json.dumps(report)


def test_supplicant_and_rtsp_activity_are_not_proof_of_stable_playback():
    report = inspect("\n".join([
        "wpa_supplicant[3]: wlan0: CTRL-EVENT-DISCONNECTED bssid=private reason=3 locally_generated=1",
        "wpa_supplicant[3]: wlan0: CTRL-EVENT-CONNECTED - Connection to private completed [id=2 id_str=private]",
        ap("Stalled counter = 3", "APRtspSrc"),
        ap("Reset stalled counter because of activity", "APRtspSrc"),
        ap("Stalled counter = 5", "APRtspSrc"),
        ap("Stalled > 5, returning -1", "APRtspSrc"),
        ap("Reset stalled counter because of activity", "APRtspSrc"),
    ]))
    assert "private" not in json.dumps(report)
    assert report["wifi_rejoins"] == 1
    assert report["audio_stabilizations"] == 0
    assert report["events"][3]["from_line"] == 3
    assert "from_line" not in report["events"][-1]


def test_pretty_xml_and_unrelated_frames():
    xml = """<?xml version="1.0"?>
    <networkInfo>
      <interfaces>
        <interface type="WIFI_INTERFACE" signal="4"/>
      </interfaces>
    </networkInfo>"""
    assert inspect(xml)["events"][0]["signal"] == "EXCELLENT_SIGNAL"
    assert inspect('<updates><note>SYNC_OK</note></updates>')["events"] == []
    assert inspect('<note><connectionStateUpdated state="1"/></note>')["events"] == []
    assert inspect('no known markers')["last_clock"] is None


def test_output_chain_distinguishes_volume_readback_amp_and_battery_without_leaking_values():
    sample = "\n".join([
        '<volume deviceID="hidden"><targetvolume>0</targetvolume><actualvolume>7</actualvolume>'
        '<muteenabled>true</muteenabled></volume>',
        '<updates deviceID="hidden"><volumeUpdated><volume deviceID="hidden"><actualvolume>0</actualvolume>'
        '<muteenabled>false</muteenabled></volume></volumeUpdated></updates>',
        '<criticalErrorUpdate deviceID="hidden"><criticalError type="ERROR_AMP_FAULT" desc="secret"/></criticalErrorUpdate>',
        '<powerManagementResponse><battery><faults><fault>AudioDisabled</fault><fault>BatteryCommError</fault>'
        '<fault>unknown</fault></faults></battery></powerManagementResponse>',
    ])
    report = inspect(sample)
    assert [row["code"] for row in report["events"]] == [
        "VOLUME_MUTED", "VOLUME_UNMUTED", "VOLUME_ZERO", "AMPLIFIER_FAULT",
        "BATTERY_AUDIO_DISABLED", "BATTERY_COMM_ERROR",
    ]
    assert "secret" not in json.dumps(report)
    assert "hidden" not in json.dumps(report)
    assert report["automatic_action"] == "NONE"


def test_no_mute_inferred_from_unsupported_or_unbound_values():
    assert not inspect("\n".join([
        '<volume><actualvolume>x</actualvolume><muteenabled>unknown</muteenabled></volume>',
        '<updates><volumeUpdated>0</volumeUpdated></updates>',
        '<criticalErrorUpdate><criticalError type="ERROR_NONE" desc="ERROR_AMP_FAULT"/></criticalErrorUpdate>',
        '<powerManagement><battery><faults><fault>ERROR_AMP_FAULT</fault></faults></battery></powerManagement>',
    ]))["events"]


@pytest.mark.parametrize("capture", [
    '<volume deviceID="hidden"/>\n<criticalErrorUpdate deviceID="other"/>',
    '<updates deviceID="hidden"><volumeUpdated><volume deviceID="other"/></volumeUpdated></updates>',
    '<volume><muteenabled>true</muteenabled><muteenabled>false</muteenabled></volume>',
    '<updates><volumeUpdated/><volumeUpdated/></updates>',
    '<volume actualvolume="50"><actualvolume>0</actualvolume></volume>',
])
def test_mixed_devices_and_conflicting_mute_state_fail_closed(capture):
    with pytest.raises(ValueError, match="^(MIXED_CAPTURE|CONFLICTING_VOLUME)$"):
        inspect(capture)


@pytest.mark.parametrize("capture", [
    None, "  ", "\x00private", "<networkInfo secret='hidden'>",
    '<!DOCTYPE updates><updates><connectionStateUpdated up="true"/></updates>',
    '<updates deviceID="hidden"><connectionStateUpdated deviceID="other" state="1"/></updates>',
    '<updates deviceID="hidden"/>\n<updates deviceID="other"/>',
    '<connectionStateUpdated state="1"/>\n' * (MAX_EVENTS + 1),
    ("ä" * 1024 + "\n") * (MAX_BYTES // 2048),
], ids=["type", "empty", "binary", "malformed", "dtd", "nested", "mixed", "events", "bytes"])
def test_invalid_or_mixed_input_fails_without_echo(capture):
    with pytest.raises(ValueError) as caught:
        inspect(capture)
    assert "hidden" not in str(caught.value)
