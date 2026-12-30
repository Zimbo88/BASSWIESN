"""Evidence-bound, offline classification of noisy native radio logs."""

import asyncio
from datetime import datetime
import json

import pytest
from fastapi import HTTPException

from basswiesn.app.services.native_log_analysis import (
    NativeLogLimitError,
    aggregate_native_log_analyses,
    analyze_native_log,
    analyze_native_log_lines,
    compact_native_log_summary,
    native_log_analysis_has_evidence,
)
from basswiesn.app import db as app_db
from basswiesn.app.models import Device, TelemetryEvent
from basswiesn.app.routers import telemetry
from basswiesn.app.services import telemetry_analysis
from basswiesn.app.services.catalogs import (
    RADIO_LOG_SSH_CLASSIFICATION_COMMANDS,
    RADIO_LOG_SSH_PLAN,
)


pytestmark = pytest.mark.unit


def codes(result):
    return {item["code"]: item for item in result["signals"]}


def test_native_classification_capture_commands_are_fixed_read_only_and_bounded():
    assert RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
    assert RADIO_LOG_SSH_CLASSIFICATION_COMMANDS.issubset(RADIO_LOG_SSH_PLAN)
    for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS:
        assert command.startswith("logread | grep -E ")
        assert "| tail -" in command and "| tail -c 524288" in command
        assert not any(token in command for token in (">", "rm ", "kill ", "reboot", "sed -i", "tee "))


def test_native_capture_includes_complete_high_level_network_lifecycle_markers():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "NetworkStatus:INFO\\]Link state is" in command
    ]
    assert len(commands) == 1
    command = commands[0]
    for marker in (
        "Link state is (02|06)",
        "Callback: (delete|new) IP address",
        "EVT_SYSTEM_NETWORK_UP",
        "EVT_SYSTEM_HOLD_CTRLKEY_TO_LOWPOWER",
        "network\\.sh: (remove|ifdown) eth0",
    ):
        assert marker in command


def test_native_capture_can_coalesce_routine_spotify_volume_warnings():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "SpotifyStateTop:WARNING" in command
    ]
    assert len(commands) == 1
    assert "STSCertified.*SpotifyStateTop" in commands[0]
    assert "HandleVolumeStatus\\(vol:[0-9]+\\)" in commands[0]


def test_native_capture_includes_exact_spotify_event_pump_cadence_warning():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "SpPumpEvents\\(\\) is called too slowly" in command
    ]
    assert len(commands) == 1
    assert "STSCertified.*SpotifyLibrary:INFO" in commands[0]
    assert "[0-9]+ ms for 100 calls" in commands[0]


def test_native_capture_includes_zone_clock_buffer_failure_markers():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "MasterClientLow:WARNING\\]Previous packet dropped" in command
    ]
    assert len(commands) == 1
    command = commands[0]
    for marker in (
        "ClockSyncController:INFO\\]PingReturned:.*success: 0",
        "RBDecodedBehavior:INFO\\]FrameRead: sending BufferingLow",
        "convert to STMEvtBufferUnderrun",
        "Sync Element too far behind\\. Breaking down and reconnecting to master",
        "ERROR_SLAVE_PLAYBACK_FAILURE",
    ):
        assert marker in command


def test_native_capture_includes_exact_zone_slave_transport_timestamp_marker():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "SlaveTransportProxy_[01]:WARNING" in command
    ]
    assert len(commands) == 1
    assert "SendTransportState, time is [0-9]+ in the past!" in commands[0]


def test_native_capture_includes_exact_repeated_set_zone_marker():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "APZoneControl:ERROR\\]Repeated Set Zone called" in command
    ]
    assert len(commands) == 1


def test_native_capture_includes_exact_zone_slave_data_short_header_marker():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "Expected Bose Frame Header Size but received LESSER" in command
    ]
    assert len(commands) == 1
    assert "APServer.*APSlaveDataProxy:ERROR" in commands[0]
    assert "received LESSER  rbrd status: 1" in commands[0]


def test_native_capture_includes_exact_ap_task_callback_budget_marker():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "APServer.*CTimeMeasurer:WARNING\\]Time [0-9]+ exceeded 100000 : -" in command
    ]
    assert len(commands) == 1


def test_native_capture_includes_media_renderer_visibility_markers():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "MediaRendererLogHandler: Set Media Renderer Availability" in command
    ]
    assert len(commands) == 1
    assert "(unavailable|available) for ip" in commands[0]


def test_native_capture_includes_exact_shepherd_process_restart_markers():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "Shepherd:WARNING\\]ReapChild" in command
    ]
    assert len(commands) == 1
    command = commands[0]
    assert "Shepherd:WARNING\\]ReapChild: [A-Za-z0-9._-]+ is gone -" in command
    assert (
        "Shepherd:WARNING\\]RecoverRestart: Will restart [A-Za-z0-9._-]+" in command
    )


def test_native_capture_includes_exact_cli_telnet_session_end_pair():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "CLIServer.*Network:INFO\\]Received EOS" in command
    ]
    assert len(commands) == 1
    command = commands[0]
    assert "Received EOS \\(fd [0-9]+\\)" in command
    assert (
        "CLIServer.*CLIServerTask:WARNING\\]Failed to read from telnet socket"
        in command
    )


def test_native_capture_includes_exact_spotify_transition_context_markers():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "SetGroupStatusAction: Unrecognized groupState received" in command
    ]
    assert len(commands) == 1
    command = commands[0]
    assert "SetGroupStatusAction: Unrecognized groupState received: [01]" in command
    assert "GetAccount: HandleNetworkStatusEvent: empty accountId specified" in command


def test_native_capture_includes_wall_clock_ntp_status_markers():
    commands = [
        command
        for command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
        if "Unable to resolve NTP Server" in command
    ]
    assert len(commands) == 1
    command = commands[0]
    assert "NTPClient:WARNING\\]" in command
    assert "Unable to resolve NTP Server" in command
    assert "Failed to send - socket not set" in command
    assert "ReceiveHeader failed - socket not set!" in command
    assert "NTPServer:INFO\\]NTPStatusChanged [01]" in command
    assert "Number of Clients:" in command


def test_spotify_group_and_empty_account_logs_remain_passive_context():
    result = analyze_native_log(
        "\n".join(
            [
                "STSCertified[1815]: [(2):SpotifyLibraryInterface:ERROR]"
                "SetGroupStatusAction: Unrecognized groupState received: 1",
                "STSCertified[1815]: [(2):SpotifyLibraryInterface:ERROR]"
                "SetGroupStatusAction: Unrecognized groupState received: 0",
                "STSCertified[1815]: [(2):SpotifyController:ERROR]GetAccount: "
                "HandleNetworkStatusEvent: empty accountId specified",
            ]
        )
    )
    found = codes(result)
    assert found["SPOTIFY_GROUP_STATE_LOGGING_FALSE_POSITIVE"]["count"] == 2
    assert found["SPOTIFY_GROUP_STATE_LOGGING_FALSE_POSITIVE"]["severity"] == "INFO"
    assert found["SPOTIFY_ACCOUNT_ABSENT_ON_NETWORK_EVENT"]["count"] == 1
    assert result["health_separation"]["diagnostic_context_markers"] == 3
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["diagnostic_context_markers"] == 3
    assert summary["automatic_action"] == "NONE"


def test_spotify_unknown_state_and_unresolved_cne_text_are_not_reclassified():
    result = analyze_native_log(
        "\n".join(
            [
                "STSCertified[1815]: [(2):SpotifyLibraryInterface:ERROR]"
                "SetGroupStatusAction: Unrecognized groupState received: 2",
                "BoseApp[1826]: [(2):AirplayCne:ERROR]Failed verification (0): "
                'CNE path: "Networking/mDNS/mDNS_CustomService_2/name" '
                'expected: "_spotify-connect._tcp" read back: ""',
                "BoseApp[1826]: [(2):AirPlay Mdns Service:ERROR]BUG: Removed service "
                "'Previous Group' (8200) does not match 'Current Name' (8200)",
            ]
        )
    )
    assert result["signals"] == []
    assert result["automatic_action"] == "NONE"


def test_optional_service_loops_are_coalesced_without_poisoning_playback_health():
    result = analyze_native_log(
        "\n".join(
            [
                "Nov 26 21:38:25 unit local0.err TPDA[1938]: [(2):Network:ERROR]"
                "Failed connect call for 127.0.0.1:30034 (fd 54): Connection refused",
                "Nov 26 21:38:25 unit local0.err TPDA[1938]: [(2):Network:ERROR]"
                "Failed connect call for 127.0.0.1:30034 (fd 54): Connection refused",
                "Nov 26 21:38:25 unit local0.err STSCertified[1936]: [(2):Network:ERROR]"
                "Failed connect call for 127.0.0.1:40087 (fd 240): Connection refused",
            ]
        )
    )
    found = codes(result)
    assert found["VOICE_IOT_IPC_UNAVAILABLE"]["count"] == 2
    assert found["ALEXA_MUSIC_IPC_UNAVAILABLE"]["count"] == 1
    assert result["health_separation"]["optional_plane_markers"] == 3
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["health_separation"]["diagnostic_context_markers"] == 0
    assert result["health_separation"]["network_or_provider_markers"] == 0
    assert result["health_separation"]["optional_markers_change_playback_health"] is False
    assert result["automatic_action"] == "NONE"


def test_generic_errors_do_not_acquire_a_firmware_specific_meaning():
    result = analyze_native_log(
        "\n".join(
            [
                "service: Connection refused",
                "Other[1]: Failed connect call for 127.0.0.1:30034: Connection refused",
                "TPDA[1]: Failed connect call for 127.0.0.1:9999: Connection refused",
                "IoT[1]: GetPdo: No PDO found for name=SomethingElse",
                "APServer[1]: synchronization issue",
                # Retained runtime shows this warning only after an audible-sync
                # correction has already returned the player to PLAYING.  It is
                # downstream state-machine noise, not an independent failure.
                "APServer[1]: AP-STATE-MACHINE:WARNING]DEBUG : transition "
                "STMEvtURLPlaybackResumed not expected; in PLAYING state",
            ]
        )
    )
    assert result["signals"] == []
    assert result["input"]["matched_lines"] == 0


def test_spotify_volume_warning_is_routine_state_fanout_not_playback_failure():
    result = analyze_native_log(
        "\n".join(
            [
                "Nov 26 unit local0.warn STSCertified[1936]: "
                "[(2198):SpotifyStateTop:WARNING]HandleVolumeStatus(vol:7)",
                "Nov 26 unit local0.warn STSCertified[1936]: "
                "[(2206):SpotifyStateTop:WARNING]HandleVolumeStatus(vol:7)",
                # Process, component and exact shape are part of the boundary.
                "Other[1936]: [(2198):SpotifyStateTop:WARNING]HandleVolumeStatus(vol:7)",
                "STSCertified[1936]: [(2198):Other:WARNING]HandleVolumeStatus(vol:7)",
                "STSCertified[1936]: [(2198):SpotifyStateTop:WARNING]"
                "HandleVolumeStatus(vol:unknown)",
            ]
        )
    )
    signal = codes(result)["SPOTIFY_VOLUME_STATUS_PROPAGATED"]
    assert signal["count"] == 2
    assert signal["health_plane"] == "EXTERNAL_MEDIA_CONTROL"
    assert signal["severity"] == "INFO"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert result["health_separation"]["optional_plane_markers"] == 2
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"


def test_cli_telnet_eos_pair_is_passive_session_context_only():
    result = analyze_native_log(
        "\n".join(
            [
                "Sep 19 16:57:03 unit local0.info CLIServer[1830]: "
                "[(001850):Network:INFO]Received EOS (fd 30)",
                "Sep 19 16:57:03 unit local0.warn CLIServer[1830]: "
                "[(001850):CLIServerTask:WARNING]Failed to read from telnet socket",
            ]
        )
    )

    assert result["signals"] == []
    sequences = result["derived"]["cli_telnet_session_eos_sequences"]
    assert len(sequences) == 1
    assert sequences[0]["code"] == "CLI_TELNET_SESSION_EOS_OBSERVED"
    assert sequences[0]["start_line"] == 1
    assert sequences[0]["end_line"] == 2
    assert sequences[0]["command_outcome"] == "UNKNOWN"
    assert sequences[0]["radio_failure_established"] is False
    assert result["input"]["matched_lines"] == 2
    assert result["health_separation"]["diagnostic_context_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"
    assert native_log_analysis_has_evidence(result) is True
    assert "1 CLI session end(s)" in compact_native_log_summary(result)

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["cli_telnet_session_eos_sequences"] == 1
    assert summary["diagnostic_context_markers"] == 1
    assert summary["playback_or_timing_markers"] == 0
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "lines",
    [
        [
            "CLIServer[1830]: [(001850):CLIServerTask:WARNING]"
            "Failed to read from telnet socket"
        ],
        ["CLIServer[1830]: [(001850):Network:INFO]Received EOS (fd 30)"],
        [
            "CLIServer[1830]: [(001850):Network:INFO]Received EOS (fd 30)",
            "CLIServer[1831]: [(001850):CLIServerTask:WARNING]"
            "Failed to read from telnet socket",
        ],
        [
            "CLIServer[1830]: [(001850):Network:INFO]Received EOS (fd 30)",
            "CLIServer[1830]: [(001851):CLIServerTask:WARNING]"
            "Failed to read from telnet socket",
        ],
        [
            "CLIServer[1830]: [(001850):CLIServerTask:WARNING]"
            "Failed to read from telnet socket",
            "CLIServer[1830]: [(001850):Network:INFO]Received EOS (fd 30)",
        ],
        [
            "Other[1830]: [(001850):Network:INFO]Received EOS (fd 30)",
            "Other[1830]: [(001850):CLIServerTask:WARNING]"
            "Failed to read from telnet socket",
        ],
    ],
)
def test_cli_telnet_generic_or_unpaired_lines_remain_unknown(lines):
    result = analyze_native_log("\n".join(lines))

    assert result["signals"] == []
    assert result["derived"]["cli_telnet_session_eos_sequences"] == []
    assert result["input"]["matched_lines"] == 0
    assert native_log_analysis_has_evidence(result) is False
    assert result["automatic_action"] == "NONE"


def test_spotify_event_pump_warning_is_optional_context_not_playback_failure():
    result = analyze_native_log(
        "\n".join(
            [
                "Nov 27 unit local0.info STSCertified[1936]: "
                "[(2105):SpotifyLibrary:INFO]SpotifyDebugMessage: numCalls 0 W "
                "SpPumpEvents() is called too slowly: 5557 ms for 100 calls",
                "Nov 27 unit local0.info STSCertified[1936]: "
                "[(2105):SpotifyLibrary:INFO]SpotifyDebugMessage: numCalls 12 W "
                "SpPumpEvents() is called too slowly: 15458 ms for 100 calls",
                # Process, component, warning level and exact 100-call shape are required.
                "Other[1936]: [(2105):SpotifyLibrary:INFO]SpotifyDebugMessage: numCalls 0 W "
                "SpPumpEvents() is called too slowly: 5557 ms for 100 calls",
                "STSCertified[1936]: [(2105):Other:INFO]SpotifyDebugMessage: numCalls 0 W "
                "SpPumpEvents() is called too slowly: 5557 ms for 100 calls",
                "STSCertified[1936]: [(2105):SpotifyLibrary:INFO]"
                "SpotifyDebugMessage: numCalls 0 E SpPumpEvents() is called too slowly: "
                "5557 ms for 100 calls",
                "STSCertified[1936]: [(2105):SpotifyLibrary:INFO]"
                "SpotifyDebugMessage: numCalls 0 W SpPumpEvents() is called too slowly: "
                "5557 ms for 50 calls",
            ]
        )
    )
    signal = codes(result)["SPOTIFY_EVENT_PUMP_CADENCE_WARNING"]
    assert signal["count"] == 2
    assert signal["health_plane"] == "EXTERNAL_MEDIA_CONTROL"
    assert signal["severity"] == "WARNING"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert result["health_separation"]["optional_plane_markers"] == 2
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"


def test_iot_lifecycle_pair_is_counted_but_never_called_playback_failure():
    result = analyze_native_log(
        "\n".join(
            [
                "Nov 26 unit local0.err IoT[1937]: [(1):PDORegistry:ERROR]"
                "GetPdo: No PDO found for name=SystemConfigurationDB",
                "Nov 26 unit local0.info IoT[1937]: loading SystemConfigurationDB.xml",
                "Nov 26 unit local0.err IoT[1937]: [(1):StoredKey:ERROR]Decrypt: "
                "Error Decrypting. Result is empty.  KeyStatus:key check failed",
                "Nov 26 unit local0.crit IoT[1937]: [(1):IoT:CRITICAL]"
                "Device registration failed after 12 tries.",
            ]
        )
    )
    assert result["derived"]["iot_registration_cycles"] == 1
    assert result["derived"]["iot_registration_exhaustions"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert all(item["health_plane"] == "IOT_REGISTRATION" for item in result["signals"])
    exhausted = codes(result)["IOT_DEVICE_REGISTRATION_EXHAUSTED"]
    assert exhausted["count"] == 1
    assert exhausted["playback_relevance"] == "NONE_ESTABLISHED"
    assert result["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "BoseApp[1]: [(1):IoT:CRITICAL]Device registration failed after 12 tries.",
        "IoT[1]: [(1):IoT:CRITICAL]Device registration failed after 11 tries.",
        "IoT[1]: Device registration failed after 12 tries.",
    ],
)
def test_iot_registration_terminal_near_misses_stay_unclassified(line):
    assert analyze_native_log(line)["signals"] == []


def test_audio_timing_warning_is_not_misreported_as_a_known_root_cause():
    result = analyze_native_log(
        "Nov 26 unit local0.warn APServer[1821]: [(1):APSyncElement:WARNING]"
        "Audible Audio Synchronization issue target: 1.0, actual: 0.9, OOS: 30000"
    )
    item = codes(result)["AUDIO_SYNCHRONIZATION_DISTURBANCE"]
    assert item["playback_relevance"] == "POSSIBLE_AUDIBLE_IMPACT"
    assert "initiating cause" in item["explanation"]
    assert "auto-reboot" in item["recommendation"]


def test_ap_task_callback_budget_warning_remains_passive_context():
    result = analyze_native_log(
        "Sep 22 unit local0.warn APServer[1821]: [(1872):CTimeMeasurer:WARNING]"
        "Time 511933 exceeded 100000 : -"
    )
    item = codes(result)["AP_TASK_CALLBACK_BUDGET_EXCEEDED"]
    assert item["health_plane"] == "APSERVER_EVENT_LOOP"
    assert item["severity"] == "WARNING"
    assert item["evidence_class"] == "CONFIRMED"
    assert item["playback_relevance"] == "NONE_ESTABLISHED"
    assert "no callback label" in item["explanation"]
    assert result["health_separation"]["diagnostic_context_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"


def test_generic_or_differently_scoped_time_measurements_are_not_reclassified():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1]: CTimeMeasurer:WARNING Time 511933 exceeded 100000 : -",
                "Other[1]: [(2):CTimeMeasurer:WARNING]Time 511933 exceeded 100000 : -",
                "APServer[1]: [(2):CTimeMeasurer:WARNING]Time 511933 exceeded 200000 : -",
                "APServer[1]: [(2):CTimeMeasurer:WARNING]Time 511933 exceeded 100000 : callback",
            ]
        )
    )
    assert "AP_TASK_CALLBACK_BUDGET_EXCEEDED" not in codes(result)


def test_playing_state_resume_warning_is_coalesced_under_the_prior_sync_disturbance():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1821]: [(1):APSyncElement:WARNING]Audible Audio "
                "Synchronization issue target: 1.0, actual: 0.9, OOS: 30000",
                "APServer[1821]: [(1):APSyncElement:INFO]m_currentState = "
                "SET_STATE_PLAYING at syncCount 2",
                "APServer[1821]: [(1):AP-STATE-MACHINE:INFO]"
                "APServerStateMachineOwner::STMEvtURLPlaybackResumed( 3 )",
                "APServer[1821]: [(1):AP-STATE-MACHINE:WARNING]DEBUG : transition "
                "STMEvtURLPlaybackResumed not expected; in PLAYING state",
                "APServer[1821]: [(1):BDSP:INFO]Changing upstream valid to 1.000000",
                "APServer[1821]: [(1):APAudioControl:INFO]EVENT: Sending state to "
                "application STATE_PLAYING STATE_REASON_NOT_APPLICABLE",
            ]
        )
    )

    # Static 27.0.6 control flow drops the redundant resume event without a
    # state transition.  The retained runtime pair therefore contributes one
    # timing disturbance, not a second failure or a terminal playback path.
    assert list(codes(result)) == ["AUDIO_SYNCHRONIZATION_DISTURBANCE"]
    assert result["input"]["matched_lines"] == 1
    assert result["derived"]["live_stream_terminal_sequences"] == []
    assert result["automatic_action"] == "NONE"


def test_ordered_terminal_sequence_preserves_unknown_transport_cause():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1927]: [(1):AudioPathHttpStream:INFO]Found the easy one...1",
                "unrelated line",
                "APServer[1927]: [(1):APAudioControl:INFO]EVENT: Sending state to application "
                "STATE_STOPPED STATE_REASON_END_OF_TRACK",
                "STSCertified[1936]: [(1):BMX:INFO]GetNextStream: returning END_OF_LIST = ",
                "STSCertified[1936]: [(1):STS:INFO]error: SOURCE_DISCONNECTED, desc: Audio error",
                "TPDA[1938]: [(1):Reporter:INFO]source: INVALID_SOURCE ContentItem",
            ]
        )
    )
    chains = result["derived"]["live_stream_terminal_sequences"]
    assert len(chains) == 1
    assert chains[0]["invalid_source_observed"] is True
    assert "remain unknown" in chains[0]["explanation"]
    assert chains[0]["start_line"] == 1 and chains[0]["end_line"] == 6
    assert result["automatic_action"] == "NONE"
    assert "1 terminal playback sequence" in compact_native_log_summary(result)


def test_terminal_sequence_does_not_cross_apserver_pid_boundary():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1927]: [(1):AudioPathHttpStream:INFO]Found the easy one...1",
                "APServer[2001]: [(1):APAudioControl:INFO]EVENT: Sending state to application "
                "STATE_STOPPED STATE_REASON_END_OF_TRACK",
                "STSCertified[1936]: [(1):BMX:INFO]GetNextStream: returning END_OF_LIST = ",
                "STSCertified[1936]: [(1):STS:INFO]error: SOURCE_DISCONNECTED, desc: Audio error",
            ]
        )
    )

    assert result["derived"]["live_stream_terminal_sequences"] == []
    assert result["automatic_action"] == "NONE"


def test_terminal_sequence_does_not_cross_apserver_shepherd_reap_boundary():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1927]: [(1):AudioPathHttpStream:INFO]Found the easy one...1",
                "shepherdd[1811]: [(1811):Shepherd:WARNING]"
                "ReapChild: APServer is gone - Segmentation fault",
                # Deliberately reuse the old numeric PID: the explicit reap still
                # separates two process generations.
                "APServer[1927]: [(1):APAudioControl:INFO]EVENT: Sending state to application "
                "STATE_STOPPED STATE_REASON_END_OF_TRACK",
                "STSCertified[1936]: [(1):BMX:INFO]GetNextStream: returning END_OF_LIST = ",
                "STSCertified[1936]: [(1):STS:INFO]error: SOURCE_DISCONNECTED, desc: Audio error",
            ]
        )
    )

    assert result["derived"]["live_stream_terminal_sequences"] == []
    assert result["automatic_action"] == "NONE"


def test_missing_or_reordered_markers_do_not_create_a_terminal_sequence():
    result = analyze_native_log(
        "\n".join(
            [
                "STSCertified[1]: [(1):BMX:INFO]GetNextStream: returning END_OF_LIST = ",
                "APServer[1]: [(1):AudioPathHttpStream:INFO]Found the easy one...1",
                "APServer[1]: [(1):APAudioControl:INFO]EVENT: Sending state to application "
                "STATE_STOPPED STATE_REASON_END_OF_TRACK",
            ]
        )
    )
    assert result["derived"]["live_stream_terminal_sequences"] == []


def test_invalid_source_between_selection_acks_is_marked_transitional():
    result = analyze_native_log(
        "\n".join(
            [
                "BoseApp[1822]: [(1):HSM:INFO]SysCtlr: HandleMessage(EVT_SOURCE_DEACTIVATE_ACK) "
                ">> SrcDeactivate [ChangeState(SrcDeactivate >> SrcActivate)]",
                "IoT[1828]: [(1):IoT:INFO]CanRebroadcast source: INVALID_SOURCE",
                "TPDA[1829]: [(1):Reporter:INFO]source: INVALID_SOURCE ContentItem",
                "BoseApp[1822]: [(1):HSM:INFO]SysCtlr: HandleMessage(EVT_SOURCE_ACTIVATE_ACK) "
                ">> SrcActivate [ChangeState(SrcActivate >> On)]",
            ]
        )
    )
    transitions = result["derived"]["source_selection_ack_sequences"]
    assert len(transitions) == 1
    assert transitions[0]["transient_invalid_source_observed"] is True
    assert transitions[0]["start_line"] == 1
    assert transitions[0]["end_line"] == 4
    item = codes(result)["INVALID_SOURCE_OBSERVED"]
    assert item["playback_relevance"] == "STATE_OBSERVATION"
    assert "transient" in item["explanation"]
    assert result["automatic_action"] == "NONE"


def test_known_transition_noise_is_context_not_playback_failure():
    result = analyze_native_log(
        "\n".join(
            [
                "STSCertified[1815]: [(2):MediaRenderer:ERROR]"
                "MediaRendererErrHandler: Bad GUPnP service pointer",
                "APServer[1844]: [(1):MP3 Decoder:INFO]Found -73 error while decoding",
                "APServer[1844]: [(1):RBDecoded:WARNING]ReadyToWrite Interrupted, bufferDepth: 1",
                "APServer[1927]: [(1):Parser:ERROR]APAudioParser::Sub parser's "
                "ProvideDataFrame returned false. ProxyContainer lastReturnStatus: 1",
            ]
        )
    )
    assert set(codes(result)) == {
        "UPNP_RENDERER_SERVICE_POINTER_INVALID",
        "MP3_DECODER_PRIMING_ERROR_73",
        "DECODED_BUFFER_WRITE_INTERRUPTED",
        "SUBPARSER_DATA_FRAME_UNAVAILABLE",
    }
    health = result["health_separation"]
    assert health["optional_plane_markers"] == 0
    assert health["diagnostic_context_markers"] == 4
    assert health["network_or_provider_markers"] == 0
    assert health["playback_or_timing_markers"] == 0
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


def test_noncurrent_apserver_session_event_is_dropped_as_transition_context():
    result = analyze_native_log(
        "Sep 22 unit local0.warn APServer[1821]: "
        "[(1879):AP-STATE-MACHINE:WARNING]Dropping event for session = 5, "
        "current session = 6"
    )

    item = codes(result)["APSERVER_NONCURRENT_SESSION_EVENT_DROPPED"]
    assert item["count"] == 1
    assert item["severity"] == "INFO"
    assert item["evidence_class"] == "CONFIRMED"
    assert item["playback_relevance"] == "NONE_ESTABLISHED"
    assert result["health_separation"]["diagnostic_context_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


def test_early_resume_event_while_connecting_is_passive_startup_context():
    result = analyze_native_log(
        "Sep 22 unit local0.warn APServer[1821]: "
        "[(1879):AP-STATE-MACHINE:WARNING]DEBUG : transition "
        "STMEvtResumeURLPlayback not expected; in CONNECTING state"
    )

    item = codes(result)["APSERVER_EARLY_RESUME_EVENT_IGNORED"]
    assert item["count"] == 1
    assert item["health_plane"] == "PLAYBACK_STATE_MACHINE"
    assert item["severity"] == "INFO"
    assert item["evidence_class"] == "CONFIRMED"
    assert item["playback_relevance"] == "NONE_ESTABLISHED"
    assert "returns without dispatching" in item["explanation"]
    assert result["health_separation"]["diagnostic_context_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1821]: [(1879):AP-STATE-MACHINE:WARNING]DEBUG : transition "
        "STMEvtResumeURLPlayback not expected; in CONNECTING state",
        "APServer[1821]: [(1879):Other:WARNING]DEBUG : transition "
        "STMEvtResumeURLPlayback not expected; in CONNECTING state",
        "APServer[1821]: [(1879):AP-STATE-MACHINE:INFO]DEBUG : transition "
        "STMEvtResumeURLPlayback not expected; in CONNECTING state",
        "APServer[1821]: [(1879):AP-STATE-MACHINE:WARNING]DEBUG : transition "
        "STMEvtResumeURLPlayback not expected; in BUFFERING state",
        "APServer[1821]: [(1879):AP-STATE-MACHINE:WARNING]DEBUG : transition "
        "STMEvtURLPlaybackResumed not expected; in CONNECTING state",
    ],
)
def test_early_resume_event_near_misses_remain_unknown(line):
    result = analyze_native_log(line)

    assert "APSERVER_EARLY_RESUME_EVENT_IGNORED" not in codes(result)
    assert result["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1821]: [(1879):AP-STATE-MACHINE:WARNING]"
        "Dropping event for session = 5, current session = 6",
        "APServer[1821]: [(1879):Other:WARNING]"
        "Dropping event for session = 5, current session = 6",
        "APServer[1821]: [(1879):AP-STATE-MACHINE:WARNING]"
        "Dropping event for session = old, current session = new",
        "APServer[1821]: [(1879):AP-STATE-MACHINE:WARNING]"
        "Dropping unrelated event for session = 5, current session = 6",
        "APServer[1821]: [(1879):AP-STATE-MACHINE:WARNING]"
        "Dropping event for session = 5, current session = 5",
    ],
)
def test_generic_or_malformed_session_drop_text_remains_unknown(line):
    result = analyze_native_log(line)

    assert result["signals"] == []
    assert result["automatic_action"] == "NONE"


def test_media_renderer_withdrawal_and_restoration_are_passive_readvertisement_context():
    result = analyze_native_log(
        "\n".join(
            [
                "Sep 14 unit local0.info STSCertified[1844]: "
                "[(2):MediaRenderer:INFO]MediaRendererLogHandler: Set Media Renderer "
                "Availability = unavailable for ip 192.0.2.42",
                "Sep 14 unit local0.info STSCertified[1844]: "
                "[(2):MediaRenderer:INFO]MediaRendererLogHandler: Set Media Renderer "
                "Availability = available for ip 192.0.2.42",
            ]
        )
    )
    found = codes(result)
    assert found["UPNP_MEDIA_RENDERER_WITHDRAWN"]["severity"] == "INFO"
    assert found["UPNP_MEDIA_RENDERER_WITHDRAWN"]["playback_relevance"] == "NONE_ESTABLISHED"
    assert found["UPNP_MEDIA_RENDERER_AVAILABLE"]["severity"] == "INFO"
    visibility = result["derived"]["upnp_media_renderer_visibility"]
    assert visibility == {
        "withdrawn_markers": 1,
        "available_markers": 1,
        "paired_withdrawal_restorations": 1,
        "unpaired_withdrawals_in_capture": 0,
        "unpaired_available_markers_in_capture": 0,
        "interface_addresses_included": False,
        "persistent_outage_established": False,
        "interpretation": (
            "A matched pair is a MediaRenderer SSDP re-advertisement transition. An "
            "unpaired marker in a bounded capture does not by itself establish an outage."
        ),
    }
    assert result["health_separation"]["diagnostic_context_markers"] == 2
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"


def test_unpaired_media_renderer_marker_does_not_claim_a_persistent_outage():
    result = analyze_native_log(
        "STSCertified[1844]: [(2):MediaRenderer:INFO]"
        "MediaRendererLogHandler: Set Media Renderer Availability = unavailable "
        "for ip 2001:db8::42"
    )
    visibility = result["derived"]["upnp_media_renderer_visibility"]
    assert visibility["unpaired_withdrawals_in_capture"] == 1
    assert visibility["persistent_outage_established"] is False
    assert result["automatic_action"] == "NONE"


def test_generic_renderer_availability_text_is_not_firmware_classified():
    result = analyze_native_log(
        "Other[1]: MediaRendererLogHandler: Set Media Renderer Availability = "
        "unavailable for ip 192.0.2.42"
    )
    assert result["signals"] == []


def test_complete_zone_member_clock_buffer_failure_is_correlated_conservatively():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1850]: [(1):MasterClientLow:WARNING]Previous packet dropped, "
                "don't use refinement t1: 0, t2: 0, t3: 0",
                "APServer[1850]: [(1):ClockSyncController:INFO]PingReturned: "
                "m_sync: 0, m_tracking: 1, success: 0",
                "APServer[1850]: [(1):RBDecodedBehavior:INFO]FrameRead: sending "
                "BufferingLow: 0.150000, minBuffer: 4.500000, CD: 0.144000",
                "APServer[1850]: [(1):AP-STATE-MACHINE:INFO]    "
                "convert to STMEvtBufferUnderrun",
                "APServer[1850]: [(1):APSyncElement:ERROR]Sync Element too far behind. "
                "Breaking down and reconnecting to master 5406713",
                "APServer[1850]: [(1):APAudioControl:INFO]ElementRequested - "
                "PlaybackFailure ERROR_SLAVE_PLAYBACK_FAILURE : session 1",
                "APServer[1850]: [(1):Parser:ERROR]APAudioParser::Sub parser's "
                "ProvideDataFrame returned false. ProxyContainer lastReturnStatus: 1",
            ]
        )
    )
    sequence = result["derived"]["zone_member_clock_buffer_failure_sequences"]
    assert len(sequence) == 1
    assert sequence[0]["code"] == "ZONE_MEMBER_CLOCK_BUFFER_FAILURE_SEQUENCE"
    assert sequence[0]["upstream_cause"] == "UNKNOWN"
    assert sequence[0]["elapsed_time_seconds"] == "NOT_ESTABLISHED_FROM_LINE_ORDER"
    assert sequence[0]["start_line"] == 1 and sequence[0]["end_line"] == 6
    found = codes(result)
    assert found["ZONE_CLOCK_DIVERGENCE_RECONNECT"]["count"] == 1
    assert found["ZONE_SLAVE_PLAYBACK_FAILURE"]["count"] == 1
    assert found["PLAYBACK_BUFFER_UNDERRUN"]["count"] == 1
    assert found["SUBPARSER_DATA_FRAME_UNAVAILABLE"]["playback_relevance"] == "NONE_ESTABLISHED"
    assert result["automatic_action"] == "NONE"
    assert "1 zone member clock/buffer failure" in compact_native_log_summary(result)
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "ZONE_MEMBER_CLOCK_BUFFER_FAILURE_OBSERVED"
    assert summary["zone_member_clock_buffer_failure_sequences"] == 1


def test_zone_slave_transport_timestamp_past_is_passive_transition_context():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1821]: [(1879):SlaveTransportProxy_0:WARNING]"
                "SendTransportState, time is 1151963027 in the past!",
                "APServer[1821]: [(1879):SlaveTransportProxy_1:WARNING]"
                "SendTransportState, time is 232440639514 in the past!",
            ]
        )
    )

    signal = codes(result)["ZONE_SLAVE_TRANSPORT_TIMESTAMP_PAST"]
    assert signal["count"] == 2
    assert signal["health_plane"] == "MULTIROOM_TRANSPORT"
    assert signal["severity"] == "INFO"
    assert signal["evidence_class"] == "CONFIRMED"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert "does not establish failed delivery" in signal["explanation"]
    assert result["health_separation"]["diagnostic_context_markers"] == 2
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1821]: [(1879):SlaveTransportProxy_0:WARNING]"
        "SendTransportState, time is 42 in the past!",
        "APServer[1821]: [(1879):Other:WARNING]"
        "SendTransportState, time is 42 in the past!",
        "APServer[1821]: [(1879):SlaveTransportProxy_2:WARNING]"
        "SendTransportState, time is 42 in the past!",
        "APServer[1821]: [(1879):SlaveTransportProxy_0:INFO]"
        "SendTransportState, time is 42 in the past!",
        "APServer[1821]: [(1879):SlaveTransportProxy_0:WARNING]"
        "SendTransportState, time is -42 in the past!",
        "APServer[1821]: [(1879):SlaveTransportProxy_0:WARNING]"
        "SendTransportState, time is 42 in the past",
    ],
)
def test_zone_slave_transport_timestamp_near_misses_remain_unknown(line):
    assert analyze_native_log(line)["signals"] == []


def test_zone_master_already_set_is_passive_idempotent_context():
    result = analyze_native_log(
        "APServer[1821]: [(1879):APZoneControl:ERROR]Repeated Set Zone called"
    )

    signal = codes(result)["ZONE_MASTER_ALREADY_SET"]
    assert signal["count"] == 1
    assert signal["health_plane"] == "MULTIROOM_CONTROL"
    assert signal["severity"] == "INFO"
    assert signal["evidence_class"] == "CONFIRMED"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert "idempotent branch" in signal["explanation"]
    assert result["health_separation"]["diagnostic_context_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1821]: [(1879):APZoneControl:ERROR]Repeated Set Zone called",
        "APServer[1821]: [(1879):Other:ERROR]Repeated Set Zone called",
        "APServer[1821]: [(1879):APZoneControl:WARNING]Repeated Set Zone called",
        "APServer[1821]: [(1879):APZoneControl:ERROR]Repeated Set Zone request",
        "APServer[1821]: [(1879):APZoneControl:ERROR]Repeated Set Zone called again",
    ],
)
def test_zone_master_already_set_near_misses_remain_unknown(line):
    assert analyze_native_log(line)["signals"] == []


def test_zone_slave_data_short_header_is_passive_teardown_context():
    result = analyze_native_log(
        "APServer[1821]: [(001891):APSlaveDataProxy:ERROR]"
        "Expected Bose Frame Header Size but received LESSER  rbrd status: 1"
    )

    signal = codes(result)["ZONE_SLAVE_DATA_HEADER_SHORT_READ"]
    assert signal["count"] == 1
    assert signal["health_plane"] == "MULTIROOM_TRANSPORT"
    assert signal["severity"] == "INFO"
    assert signal["evidence_class"] == "CONFIRMED"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert "all four retained 27.0.6 observations" in signal["explanation"]
    assert "does not prove malformed network data" in signal["explanation"]
    assert result["health_separation"]["diagnostic_context_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1821]: [(001891):APSlaveDataProxy:ERROR]"
        "Expected Bose Frame Header Size but received LESSER  rbrd status: 1",
        "APServer[1821]: [(001891):Other:ERROR]"
        "Expected Bose Frame Header Size but received LESSER  rbrd status: 1",
        "APServer[1821]: [(001891):APSlaveDataProxy:INFO]"
        "Expected Bose Frame Header Size but received LESSER  rbrd status: 1",
        "APServer[1821]: [(001891):APSlaveDataProxy:ERROR]"
        "Expected Bose Frame Header Size but received LESSER  rbrd status: 0",
        "APServer[1821]: [(001891):APSlaveDataProxy:ERROR]"
        "Expected Bose Frame Header Size but received LESSER rbrd status: 1",
        "APServer[1821]: [(001891):APSlaveDataProxy:ERROR]"
        "Expected Bose Frame Header Size but received LESSER  rbrd status: 1 trailing",
    ],
)
def test_zone_slave_data_short_header_near_misses_remain_unknown(line):
    assert analyze_native_log(line)["signals"] == []


def test_standalone_buffer_underrun_is_impact_evidence_not_terminal_failure():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1821]: RBDecodedBehavior:INFO]FrameRead: sending BufferingLow: "
                "0.150000, minBuffer: 4.500000, CD: 0.144000",
                "APServer[1821]: AP-STATE-MACHINE:INFO] convert to STMEvtBufferUnderrun",
                "APServer[1821]: RBDecodedBehavior:INFO]FrameWritten: Going BUFFERED: "
                "4.500000, CD: 4.512000",
                "APServer[1821]: APAudioControl:INFO]EVENT: Sending state to application "
                "STATE_PLAYING STATE_REASON_NOT_APPLICABLE",
            ]
        )
    )

    item = codes(result)["PLAYBACK_BUFFER_UNDERRUN"]
    assert item["evidence_class"] == "CONFIRMED"
    assert item["playback_relevance"] == "POSSIBLE_AUDIBLE_IMPACT"
    assert "not a terminal player failure" in item["explanation"]
    assert result["derived"]["zone_member_clock_buffer_failure_sequences"] == []
    assert result["automatic_action"] == "NONE"
    assert aggregate_native_log_analyses([json.dumps(result)])["status"] == (
        "PARTIAL_PLAYBACK_MARKERS_OBSERVED"
    )


@pytest.mark.parametrize(
    "omitted",
    [
        "packet",
        "clock",
        "buffer_low",
        "underrun",
        "divergence",
        "failure",
    ],
)
def test_partial_zone_markers_never_establish_full_member_failure(omitted):
    lines = {
        "packet": "APServer[1]: MasterClientLow:WARNING]Previous packet dropped, don't use refinement",
        "clock": "APServer[1]: ClockSyncController:INFO]PingReturned: success: 0",
        "buffer_low": "APServer[1]: RBDecodedBehavior:INFO]FrameRead: sending BufferingLow:",
        "underrun": "APServer[1]: AP-STATE-MACHINE:INFO] convert to STMEvtBufferUnderrun",
        "divergence": (
            "APServer[1]: APSyncElement:ERROR]Sync Element too far behind. "
            "Breaking down and reconnecting to master 5000001"
        ),
        "failure": "APServer[1]: APAudioControl:INFO]PlaybackFailure ERROR_SLAVE_PLAYBACK_FAILURE",
    }
    result = analyze_native_log("\n".join(value for key, value in lines.items() if key != omitted))
    assert result["derived"]["zone_member_clock_buffer_failure_sequences"] == []
    assert result["automatic_action"] == "NONE"


def test_zone_member_markers_are_not_correlated_across_apserver_restart():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1850]: MasterClientLow:WARNING]Previous packet dropped, "
                "don't use refinement",
                "APServer[1850]: ClockSyncController:INFO]PingReturned: success: 0",
                "APServer[1850]: RBDecodedBehavior:INFO]FrameRead: sending BufferingLow:",
                "APServer[1850]: AP-STATE-MACHINE:INFO] convert to STMEvtBufferUnderrun",
                # A new PID is process-restart evidence. Its later explicit failures
                # must not complete the earlier process's partial chain.
                "APServer[1826]: APSyncElement:ERROR]Sync Element too far behind. "
                "Breaking down and reconnecting to master 5000001",
                "APServer[1826]: APAudioControl:INFO]PlaybackFailure "
                "ERROR_SLAVE_PLAYBACK_FAILURE",
            ]
        )
    )

    assert result["derived"]["zone_member_clock_buffer_failure_sequences"] == []
    assert result["automatic_action"] == "NONE"


def test_exact_shepherd_reap_restart_pair_is_a_component_generation_boundary():
    result = analyze_native_log(
        "\n".join(
            [
                "Sep 1 unit local0.warn shepherdd[1811]: [(001811):Shepherd:WARNING]"
                "ReapChild: STSCertified is gone - Segmentation fault opaque-private-canary",
                "Sep 1 unit local0.warn shepherdd[1811]: [(001811):Shepherd:WARNING]"
                "RecoverRestart: Will restart STSCertified",
            ]
        )
    )
    restarts = result["derived"]["supervised_daemon_restart_requests"]
    assert len(restarts) == 1
    assert restarts[0] == {
        "code": "SUPERVISED_DAEMON_RESTART_REQUESTED",
        "health_plane": "PROCESS_SUPERVISION",
        "severity": "WARNING",
        "evidence_class": "CONFIRMED",
        "start_line": 1,
        "end_line": 2,
        "daemon": "STSCertified",
        "replacement_process_initialized": "NOT_ESTABLISHED",
        "radio_reboot_established": "NOT_ESTABLISHED",
        "component_generation_boundary": True,
        "explanation": (
            "Shepherd reaped the daemon and selected its restart policy. This is "
            "a component process-generation boundary, not evidence of a radio reboot "
            "or of successful replacement initialization."
        ),
        "recommendation": (
            "Discard component observations captured before this boundary and obtain "
            "fresh authoritative readback. Do not repeat a write or reboot the radio "
            "from this sequence alone."
        ),
    }
    assert result["input"]["matched_lines"] == 2
    assert result["automatic_action"] == "NONE"
    assert "opaque-private-canary" not in json.dumps(result)
    assert "1 supervised daemon restart request" in compact_native_log_summary(result)

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "SUPERVISED_DAEMON_RESTART_REQUESTED"
    assert summary["supervised_daemon_restart_requests"] == 1
    assert summary["automatic_action"] == "NONE"


def test_shepherd_restart_correlation_rejects_partial_mismatched_and_unknown_pairs():
    result = analyze_native_log(
        "\n".join(
            [
                "shepherdd[1]: [(1):Shepherd:WARNING]ReapChild: "
                "STSCertified is gone - Segmentation fault",
                "shepherdd[2]: [(2):Shepherd:WARNING]RecoverRestart: "
                "Will restart STSCertified",
                "shepherdd[3]: [(3):Shepherd:WARNING]ReapChild: "
                "APServer is gone - Segmentation fault",
                "shepherdd[3]: [(3):Shepherd:WARNING]RecoverRestart: Will restart BoseApp",
                "shepherdd[4]: [(4):Shepherd:WARNING]ReapChild: "
                "UnknownService is gone - Segmentation fault",
                "shepherdd[4]: [(4):Shepherd:WARNING]RecoverRestart: "
                "Will restart UnknownService",
                "shepherdd[5]: [(5):Shepherd:WARNING]RecoverReboot: Reboot for APServer",
                "shepherdd[6]: [(6):Shepherd:WARNING]RecoverIgnore: SoftwareUpdate",
            ]
        )
    )
    assert result["derived"]["supervised_daemon_restart_requests"] == []
    assert aggregate_native_log_analyses([json.dumps(result)])["status"] == "NO_KNOWN_MARKERS"
    assert result["automatic_action"] == "NONE"


def test_provider_connect_and_ntp_failures_stay_separate_from_playback():
    result = analyze_native_log(
        "\n".join(
            [
                "STSCertified[1815]: [(2):BMX:INFO]ReportCB: BMXReporting( id: 76355, resp: 0,  )",
                "STSCertified[1815]: [(2):BMX:INFO]GetServicesCB, curl error (7) "
                "getting service info, try again in 60 seconds",
                "APServer[1821]: [(1):NTPClient:WARNING]Unable to resolve NTP Server",
            ]
        )
    )
    assert set(codes(result)) == {
        "BMX_REPORTING_CONNECT_FAILED",
        "BMX_SERVICE_DISCOVERY_CURL7",
        "WALL_CLOCK_DNS_RESOLUTION_FAILED",
    }
    assert result["health_separation"]["network_or_provider_markers"] == 3
    assert result["health_separation"]["wall_clock_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "NETWORK_OR_PROVIDER_CONNECT_FAILURE_OBSERVED"
    assert summary["network_or_provider_markers"] == 3
    assert summary["automatic_action"] == "NONE"


def test_add_recent_200_rejection_is_history_contract_not_playback_failure():
    result = analyze_native_log(
        "BoseApp[1857]: [(2223):MargeClient:ERROR]"
        "AddRecentCB Failed with status=200"
    )

    signal = codes(result)["MARGE_ADD_RECENT_RESPONSE_REJECTED"]
    assert signal["count"] == 1
    assert signal["health_plane"] == "LISTENING_HISTORY"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert "HTTP status was 200" in signal["explanation"]
    assert result["health_separation"]["optional_plane_markers"] == 1
    assert result["health_separation"]["optional_plane_degradation_markers"] == 1
    assert result["health_separation"]["diagnostic_context_markers"] == 0
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "OPTIONAL_PLANES_DEGRADED"
    assert summary["optional_plane_markers"] == 1
    assert summary["optional_plane_degradation_markers"] == 1
    assert summary["diagnostic_context_markers"] == 0
    assert summary["playback_or_timing_markers"] == 0
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1857]: [(2223):MargeClient:ERROR]AddRecentCB Failed with status=200",
        "BoseApp[1857]: [(2223):Other:ERROR]AddRecentCB Failed with status=200",
        "BoseApp[1857]: [(2223):MargeClient:INFO]AddRecentCB Failed with status=200",
        "BoseApp[1857]: [(2223):MargeClient:ERROR]AddRecentCB Failed with status=201",
    ],
)
def test_add_recent_generic_or_success_forms_remain_unknown(line):
    assert analyze_native_log(line)["signals"] == []


def test_wall_clock_sync_loss_and_recovery_are_not_playback_or_zone_clock_state():
    result = analyze_native_log(
        "\n".join(
            [
                "Sep 26 08:47:52 unit local0.info APServer[1821]: "
                "[(1):NTPServer:INFO]NTPStatusChanged 0 , Number of Clients: 1",
                "Sep 27 09:00:00 unit local0.info APServer[1821]: "
                "[(1):NTPServer:INFO]NTPStatusChanged 1 , Number of Clients: 1",
            ]
        )
    )
    found = codes(result)
    assert set(found) == {
        "WALL_CLOCK_NTP_SYNC_LOST",
        "WALL_CLOCK_NTP_SYNC_RESTORED",
    }
    assert found["WALL_CLOCK_NTP_SYNC_LOST"]["severity"] == "WARNING"
    assert found["WALL_CLOCK_NTP_SYNC_RESTORED"]["severity"] == "INFO"
    assert all(item["health_plane"] == "WALL_CLOCK" for item in found.values())
    assert all(
        item["playback_relevance"] == "NONE_ESTABLISHED"
        for item in found.values()
    )
    assert result["health_separation"]["network_or_provider_markers"] == 0
    assert result["health_separation"]["wall_clock_markers"] == 2
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["network_or_provider_markers"] == 0
    assert summary["wall_clock_markers"] == 2
    assert summary["automatic_action"] == "NONE"


def test_ntp_lookup_marker_does_not_claim_broad_dns_or_link_failure():
    result = analyze_native_log(
        "APServer[1821]: [(1):NTPClient:WARNING]Unable to resolve NTP Server"
    )
    signal = codes(result)["WALL_CLOCK_DNS_RESOLUTION_FAILED"]
    assert "that NTP lookup only" in signal["explanation"]
    assert "other DNS queries" in signal["explanation"]
    assert "LAN link" in signal["explanation"]
    assert result["automatic_action"] == "NONE"

    unrelated = analyze_native_log(
        "\n".join(
            [
                "BoseApp[1826]: [(1):NTPServer:INFO]NTPStatusChanged 0 , "
                "Number of Clients: 1",
                "APServer[1821]: [(1):NTPClient:INFO]NTPStatusChanged 1 , "
                "Number of Clients: 1",
                "APServer[1821]: [(1):NTPServer:INFO]NTPStatusChanged 2 , "
                "Number of Clients: 1",
            ]
        )
    )
    assert unrelated["signals"] == []
    assert unrelated["automatic_action"] == "NONE"


def test_ntp_socket_markers_are_wall_clock_context_not_playback_failure():
    result = analyze_native_log(
        "\n".join(
            [
                "APServer[1821]: [(1):NTPClient:WARNING]Unable to resolve NTP Server",
                "APServer[1821]: [(1):NTPClient:WARNING]"
                "Failed to send - socket not set",
                "APServer[1821]: [(1):NTPClient:ERROR]"
                "ReceiveHeader failed - socket not set!",
            ]
        )
    )
    found = codes(result)

    socket = found["WALL_CLOCK_NTP_SOCKET_UNAVAILABLE"]
    assert socket["count"] == 2
    assert socket["health_plane"] == "WALL_CLOCK"
    assert socket["playback_relevance"] == "NONE_ESTABLISHED"
    assert "not a media" in socket["explanation"]
    assert result["health_separation"]["wall_clock_markers"] == 3
    # Only the explicit lookup failure establishes a network-facing failure;
    # the two socket lines are downstream markers from the same attempt.
    assert result["health_separation"]["network_or_provider_markers"] == 1
    assert result["health_separation"]["provider_connect_failure_markers"] == 0
    assert result["health_separation"]["wall_clock_failure_markers"] == 3
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "WALL_CLOCK_SYNCHRONIZATION_FAILURE_OBSERVED"
    assert summary["network_or_provider_markers"] == 1
    assert summary["provider_connect_failure_markers"] == 0
    assert summary["wall_clock_failure_markers"] == 3
    assert summary["playback_or_timing_markers"] == 0
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "ClockSync[1821]: [(1):NTPClient:WARNING]Failed to send - socket not set",
        "APServer[1821]: [(1):Network:WARNING]Failed to send - socket not set",
        "APServer[1821]: [(1):NTPClient:INFO]Failed to send - socket not set",
        "APServer[1821]: [(1):NTPClient:ERROR]ReceiveHeader failed - socket not set",
        "APServer[1821]: [(1):NTPClient:ERROR]ReceiveHeader failed - socket closed!",
    ],
)
def test_ntp_socket_near_misses_remain_unclassified(line):
    assert analyze_native_log(line)["signals"] == []


def test_ntp_response_timeout_is_wall_clock_failure_not_playback_failure():
    result = analyze_native_log(
        "APServer[1821]: [(1879):NTPClient:ERROR]Timeout or other such error."
    )

    signal = codes(result)["WALL_CLOCK_NTP_RESPONSE_TIMEOUT"]
    assert signal["health_plane"] == "WALL_CLOCK"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert "transport cause" in signal["explanation"]
    health = result["health_separation"]
    assert health["wall_clock_markers"] == 1
    assert health["wall_clock_failure_markers"] == 1
    assert health["playback_or_timing_markers"] == 0
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "WALL_CLOCK_SYNCHRONIZATION_FAILURE_OBSERVED"
    assert summary["wall_clock_failure_markers"] == 1
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1821]: [(1879):NTPClient:ERROR]Timeout or other such error.",
        "APServer[1821]: [(1879):Other:ERROR]Timeout or other such error.",
        "APServer[1821]: [(1879):NTPClient:WARNING]Timeout or other such error.",
        "APServer[1821]: [(1879):NTPClient:ERROR]Timeout or other such error",
    ],
)
def test_ntp_response_timeout_near_misses_remain_unknown(line):
    assert analyze_native_log(line)["signals"] == []


def test_apserver_positive_accept_is_context_despite_native_error_level():
    result = analyze_native_log(
        "APServer[1821]: [(1879):Network:ERROR]TcpListenerSocket::Accept: "
        "m_handle fd 107 accept4 return sock 121"
    )

    signal = codes(result)["TCP_LISTENER_ACCEPT_SUCCEEDED"]
    assert signal["count"] == 1
    assert signal["health_plane"] == "NETWORK_SESSION"
    assert signal["severity"] == "INFO"
    assert signal["playback_relevance"] == "NONE_ESTABLISHED"
    assert "not an accept failure" in signal["explanation"]
    assert result["health_separation"]["diagnostic_context_markers"] == 1
    assert result["health_separation"]["playback_or_timing_markers"] == 0
    assert result["automatic_action"] == "NONE"

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["automatic_action"] == "NONE"


@pytest.mark.parametrize(
    "line",
    [
        "Other[1821]: [(1879):Network:ERROR]TcpListenerSocket::Accept: "
        "m_handle fd 107 accept4 return sock 121",
        "APServer[1821]: [(1879):Network:INFO]TcpListenerSocket::Accept: "
        "m_handle fd 107 accept4 return sock 121",
        "APServer[1821]: [(1879):Network:ERROR]TcpListenerSocket::Accept: "
        "m_handle fd 107 accept4 return sock -1",
        "APServer[1821]: [(1879):Network:ERROR]accept4 return sock 121",
    ],
)
def test_apserver_accept_near_misses_remain_unknown(line):
    assert analyze_native_log(line)["signals"] == []


def test_complete_high_level_network_lifecycle_is_a_normal_reconnect():
    result = analyze_native_log(
        "\n".join(
            [
                "NetManager[1827]: [(1):NetworkStatus:INFO]Link state is 02",
                "NetManager[1827]: [(1):NetworkStatus:INFO]"
                "Callback: delete IP address 192.0.2.42",
                "udhcpc-50[1]: DHCP lease unchanged",
                "STSCertified[1815]: [(2):BMX:INFO]GetServicesCB, curl error (7) "
                "getting service info, try again in 60 seconds",
                "NetManager[1827]: [(1):NetworkStatus:INFO]Link state is 06",
                "NetManager[1827]: [(1):NetworkStatus:INFO]"
                "Callback: new IP address 192.0.2.42",
                "BoseApp[1826]: [(1):HSM:INFO]SysCtlr: "
                "HandleMessage(EVT_SYSTEM_NETWORK_UP) >> Standby > StdOp > Top",
            ]
        )
    )
    reconnects = result["derived"]["normal_network_reconnect_sequences"]
    assert len(reconnects) == 1
    assert reconnects[0]["code"] == "NORMAL_NETWORK_RECONNECT_OBSERVED"
    assert reconnects[0]["network_path_stalled"] == "NOT_ESTABLISHED"
    assert reconnects[0]["start_line"] == 1 and reconnects[0]["end_line"] == 7
    assert result["derived"]["intentional_low_power_network_teardown_sequences"] == []
    assert result["automatic_action"] == "NONE"
    assert "1 completed reconnect" in compact_native_log_summary(result)
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["normal_network_reconnect_sequences"] == 1
    assert summary["automatic_action"] == "NONE"


def test_normal_reconnect_status_is_not_hidden_by_success_context_marker():
    result = analyze_native_log(
        "\n".join(
            [
                "NetManager[1827]: [(1):NetworkStatus:INFO]Link state is 02",
                "NetManager[1827]: [(1):NetworkStatus:INFO]"
                "Callback: delete IP address 192.0.2.42",
                "NetManager[1827]: [(1):NetworkStatus:INFO]Link state is 06",
                "NetManager[1827]: [(1):NetworkStatus:INFO]"
                "Callback: new IP address 192.0.2.42",
                "BoseApp[1826]: [(1):HSM:INFO]SysCtlr: "
                "HandleMessage(EVT_SYSTEM_NETWORK_UP) >> Standby > StdOp > Top",
                "APServer[1821]: [(1879):Network:ERROR]TcpListenerSocket::Accept: "
                "m_handle fd 107 accept4 return sock 121",
            ]
        )
    )

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["normal_network_reconnect_sequences"] == 1
    assert summary["diagnostic_context_markers"] == 1
    assert summary["status"] == "NORMAL_NETWORK_RECONNECT_OBSERVED"
    assert summary["automatic_action"] == "NONE"


def test_low_power_teardown_is_not_misclassified_as_network_fault_or_reconnect():
    result = analyze_native_log(
        "\n".join(
            [
                "BoseApp[1857]: [(1):HSM:INFO]SysCtlr: "
                "HandleMessage(EVT_SYSTEM_HOLD_CTRLKEY_TO_LOWPOWER) >> On > StdOpOn > StdOp "
                "[ChangeState(On >> LoPwrStandby)]",
                "NetManager[1858]: [(1):NetworkStatus:INFO]Link state is 02",
                "NetManager[1858]: [(1):NetworkStatus:INFO]"
                "Callback: delete IP address 192.0.2.42",
                "network.sh: remove eth0",
                "network.sh: ifdown eth0",
                # A later wake in one capture must not retroactively turn the intentional
                # teardown into a failed/recovered Wi-Fi incident.
                "NetManager[1858]: [(1):NetworkStatus:INFO]Link state is 06",
                "NetManager[1858]: [(1):NetworkStatus:INFO]"
                "Callback: new IP address 192.0.2.42",
                "BoseApp[1857]: [(1):HSM:INFO]SysCtlr: "
                "HandleMessage(EVT_SYSTEM_NETWORK_UP) >> Standby > StdOp > Top",
            ]
        )
    )
    teardowns = result["derived"]["intentional_low_power_network_teardown_sequences"]
    assert len(teardowns) == 1
    assert teardowns[0]["code"] == "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED"
    assert teardowns[0]["network_path_stalled"] == "NOT_ESTABLISHED"
    assert result["derived"]["normal_network_reconnect_sequences"] == []
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED"
    assert summary["intentional_low_power_network_teardown_sequences"] == 1
    assert summary["automatic_action"] == "NONE"


def test_low_power_teardown_status_is_not_hidden_by_success_context_marker():
    result = analyze_native_log(
        "\n".join(
            [
                "BoseApp[1857]: [(1):HSM:INFO]SysCtlr: "
                "HandleMessage(EVT_SYSTEM_HOLD_CTRLKEY_TO_LOWPOWER) >> On > StdOpOn > "
                "StdOp [ChangeState(On >> LoPwrStandby)]",
                "NetManager[1858]: [(1):NetworkStatus:INFO]Link state is 02",
                "NetManager[1858]: [(1):NetworkStatus:INFO]"
                "Callback: delete IP address 192.0.2.42",
                "network.sh: remove eth0",
                "network.sh: ifdown eth0",
                "APServer[1821]: [(1879):Network:ERROR]TcpListenerSocket::Accept: "
                "m_handle fd 107 accept4 return sock 121",
            ]
        )
    )

    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["intentional_low_power_network_teardown_sequences"] == 1
    assert summary["diagnostic_context_markers"] == 1
    assert summary["status"] == "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED"
    assert summary["automatic_action"] == "NONE"


def test_partial_network_markers_never_establish_reconnect_stall_or_auth_failure():
    result = analyze_native_log(
        "\n".join(
            [
                "NetManager[1827]: [(1):NetworkStatus:INFO]Link state is 02",
                "NetManager[1827]: [(1):NetworkStatus:INFO]"
                "Callback: delete IP address 192.0.2.42",
                "udhcpc-50[1]: DHCP lease unchanged",
                "STSCertified[1815]: [(2):BMX:INFO]GetServicesCB, curl error (7) "
                "getting service info, try again in 60 seconds",
                "APServer[1821]: [(1):NTPClient:WARNING]Unable to resolve NTP Server",
                # Wrong order and incomplete: no link-up and no EVT_SYSTEM_NETWORK_UP.
                "NetManager[1827]: [(1):NetworkStatus:INFO]"
                "Callback: new IP address 192.0.2.42",
            ]
        )
    )
    assert result["derived"]["normal_network_reconnect_sequences"] == []
    assert result["derived"]["intentional_low_power_network_teardown_sequences"] == []
    serialized = json.dumps(result)
    assert "NETWORK_PATH_STALLED" not in serialized
    assert "AUTH_FAILURE" not in serialized
    assert result["automatic_action"] == "NONE"


def test_language_zero_power_wake_selection_loss_requires_complete_chain():
    result = analyze_native_log(
        "\n".join(
            [
                "BoseApp[1927]: [(1):CSysCtlrHsm:INFO]NeedsToBeSetup::. lang=0 "
                "keyCombo=0 wifiProfiles=1 isWired=0 m_isoutofboxenabled=1",
                "BoseApp[1927]: [(1):SYSCTRL-SETUP:INFO]send EVT_SYSTEM_SETUP_LANG_NOT_SET",
                "BoseApp[1927]: [(1):HSM:INFO]SysCtlr: HandleMessage(EVT_KEY_POWER) >> Standby "
                "[ChangeState(Standby >> Setup)]",
                "STSCertified[1932]: [(1):HSM:INFO]BMX(): HandleSelectContentItem() >> Inactive",
                "STSCertified[1932]: [(1):HSM:INFO]BMX(): HandleDeactivateRequest() >> Inactive > Top",
                "STSCertified[1932]: [(1):BMX:INFO]HandleActivateRequest [LOGGED_IN], no valid request",
                "STSCertified[1932]: [(1):HSM:INFO]BMX(): HandleSelectContentItem() >> Inactive",
                "STSCertified[1932]: [(1):HSM:INFO]BMX(): HandleDeactivateRequest() >> Inactive > Top",
                "STSCertified[1932]: [(1):BMX:INFO]HandleActivateRequest [LOGGED_IN], no valid request",
            ]
        )
    )
    losses = result["derived"]["setup_incomplete_request_loss_sequences"]
    assert len(losses) == 1
    assert losses[0]["failed_selection_attempts"] == 2
    assert losses[0]["start_line"] == 1 and losses[0]["end_line"] == 9
    assert "setup request-loss sequence" in compact_native_log_summary(result)
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "SETUP_INCOMPLETE_REQUEST_LOSS_OBSERVED"
    assert summary["setup_incomplete_request_loss_sequences"] == 1
    assert summary["setup_failed_selection_attempts"] == 2


def test_no_valid_request_alone_never_becomes_setup_request_loss():
    result = analyze_native_log(
        "STSCertified[1932]: [(1):BMX:INFO]"
        "HandleActivateRequest [LOGGED_IN], no valid request"
    )
    assert result["derived"]["setup_incomplete_request_loss_sequences"] == []
    assert aggregate_native_log_analyses([json.dumps(result)])["status"] == "NO_KNOWN_MARKERS"


def test_result_contains_no_raw_line_or_sensitive_canaries():
    private_value = "opaque-private-canary"
    result = analyze_native_log(
        "APServer[1]: [(1):APSyncElement:WARNING]Audible Audio Synchronization issue "
        f"token={private_value} peer=192.0.2.42"
    )
    serialized = json.dumps(result)
    assert private_value not in serialized
    assert "192.0.2.42" not in serialized
    assert "raw_evidence_included\": false" in serialized
    assert result["input"]["counts_are"] == "captured_sample_not_device_lifetime"


def test_manual_radio_file_inventory_is_mount_depth_and_output_bounded():
    find_commands = [command for command in RADIO_LOG_SSH_PLAN if command.startswith("find ")]
    assert find_commands
    for command in find_commands:
        assert " -xdev " in command
        assert " -maxdepth " in command
        assert " | head -" in command
        assert "| sort" not in command


@pytest.mark.parametrize(
    "lines,kwargs,message",
    [
        (["a", "b"], {"max_lines": 1}, "line limit"),
        (["1234"], {"max_characters": 3}, "character limit"),
        (["x" * (32 * 1024 + 1)], {}, "oversized line"),
    ],
)
def test_oversized_inputs_fail_closed(lines, kwargs, message):
    with pytest.raises(NativeLogLimitError, match=message):
        analyze_native_log_lines(lines, **kwargs)


@pytest.mark.parametrize("kwargs", [{"max_lines": 0}, {"max_characters": 0}])
def test_non_positive_limits_are_rejected(kwargs):
    with pytest.raises(ValueError, match="positive"):
        analyze_native_log_lines([], **kwargs)


def test_ssh_capture_persists_one_derived_summary_without_network(monkeypatch):
    commands = ("bounded optional sample", "bounded playback sample")
    monkeypatch.setattr(telemetry, "RADIO_LOG_SSH_PLAN", list(commands))
    monkeypatch.setattr(telemetry, "RADIO_LOG_SSH_CLASSIFICATION_COMMANDS", frozenset(commands))

    async def offline_result(_ip, _username, command):
        if command == commands[0]:
            stdout = (
                "TPDA[1938]: [(2):Network:ERROR]Failed connect call for "
                "127.0.0.1:30034 (fd 54): Connection refused"
            )
        else:
            stdout = (
                "APServer[1821]: [(1):APSyncElement:WARNING]"
                "Audible Audio Synchronization issue target: 1, actual: 0"
            )
        return {"returncode": 0, "stdout": stdout, "stderr": ""}

    monkeypatch.setattr(telemetry, "run_ssh_readonly_command", offline_result)
    with app_db.SessionLocal() as db:
        device = Device(device_id="AA11BB22CC33", ip_address="192.0.2.42", name="Fixture")
        db.add(device)
        db.flush()
        result = asyncio.run(
            telemetry.capture_ssh_readonly_logs(device, db, reason="fixture", username="root")
        )
        db.flush()
        rows = db.query(TelemetryEvent).filter_by(event_type="radio_log_analysis:fixture").all()

    assert len(rows) == 1
    payload = json.loads(rows[0].payload)
    assert set(codes(payload)) == {
        "VOICE_IOT_IPC_UNAVAILABLE",
        "AUDIO_SYNCHRONIZATION_DISTURBANCE",
    }
    assert result["native_log_analysis"]["automatic_action"] == "NONE"
    assert "192.0.2.42" not in rows[0].payload
    assert "AA11BB22CC33" not in rows[0].payload


def test_ssh_capture_has_no_analysis_event_when_no_known_marker(monkeypatch):
    monkeypatch.setattr(telemetry, "RADIO_LOG_SSH_PLAN", ["bounded sample"])
    monkeypatch.setattr(
        telemetry,
        "RADIO_LOG_SSH_CLASSIFICATION_COMMANDS",
        frozenset({"bounded sample"}),
    )

    async def offline_result(*_args):
        return {"returncode": 0, "stdout": "ordinary firmware line", "stderr": ""}

    monkeypatch.setattr(telemetry, "run_ssh_readonly_command", offline_result)
    with app_db.SessionLocal() as db:
        device = Device(device_id="AA11BB22CC33", ip_address="192.0.2.42", name="Fixture")
        db.add(device)
        db.flush()
        result = asyncio.run(telemetry.capture_ssh_readonly_logs(device, db))
        count = db.query(TelemetryEvent).filter(
            TelemetryEvent.event_type.like("radio_log_analysis:%")
        ).count()
    assert count == 0
    assert result["native_log_analysis"]["signals"] == []


def test_derived_only_network_lifecycle_is_persisted_as_evidence(monkeypatch):
    command = "bounded network lifecycle"
    monkeypatch.setattr(telemetry, "RADIO_LOG_SSH_PLAN", [command])
    monkeypatch.setattr(
        telemetry,
        "RADIO_LOG_SSH_CLASSIFICATION_COMMANDS",
        frozenset({command}),
    )
    lines = [
        "NetManager[1827]: [(1):NetworkStatus:INFO]Link state is 02",
        "NetManager[1827]: [(1):NetworkStatus:INFO]Callback: delete IP address 192.0.2.42",
        "NetManager[1827]: [(1):NetworkStatus:INFO]Link state is 06",
        "NetManager[1827]: [(1):NetworkStatus:INFO]Callback: new IP address 192.0.2.42",
        "BoseApp[1820]: SysCtlr: HandleMessage(EVT_SYSTEM_NETWORK_UP)",
    ]

    async def offline_result(*_args):
        return {"returncode": 0, "stdout": "\n".join(lines), "stderr": ""}

    monkeypatch.setattr(telemetry, "run_ssh_readonly_command", offline_result)
    with app_db.SessionLocal() as db:
        device = Device(device_id="AA11BB22CC33", ip_address="192.0.2.42", name="Fixture")
        db.add(device)
        db.flush()
        result = asyncio.run(telemetry.capture_ssh_readonly_logs(device, db))
        db.flush()
        rows = db.query(TelemetryEvent).filter(
            TelemetryEvent.event_type.like("radio_log_analysis:%")
        ).all()

    assert result["native_log_analysis"]["signals"] == []
    assert native_log_analysis_has_evidence(result["native_log_analysis"]) is True
    assert len(rows) == 1
    assert len(
        json.loads(rows[0].payload)["derived"]["normal_network_reconnect_sequences"]
    ) == 1


def test_failed_ssh_capture_does_not_fabricate_last_seen(monkeypatch):
    monkeypatch.setattr(telemetry, "RADIO_LOG_SSH_PLAN", ["bounded sample"])
    monkeypatch.setattr(
        telemetry,
        "RADIO_LOG_SSH_CLASSIFICATION_COMMANDS",
        frozenset({"bounded sample"}),
    )

    async def offline_failure(*_args):
        return {"returncode": 255, "stdout": "", "stderr": "offline"}

    monkeypatch.setattr(telemetry, "run_ssh_readonly_command", offline_failure)
    observed = datetime(2020, 1, 2, 3, 4, 5)
    with app_db.SessionLocal() as db:
        device = Device(
            device_id="AA11BB22CC33",
            ip_address="192.0.2.42",
            name="Fixture",
            last_seen=observed,
        )
        db.add(device)
        db.flush()
        result = asyncio.run(telemetry.capture_ssh_readonly_logs(device, db))
        assert device.last_seen == observed

    assert result["captured"] == []
    assert len(result["failed"]) == 1


def test_aggregate_uses_canonical_metadata_and_does_not_reflect_payload_text():
    payload = analyze_native_log(
        "TPDA[1]: [(1):Network:ERROR]Failed connect call for "
        "127.0.0.1:30034 (fd 2): Connection refused"
    )
    payload["signals"][0].update(
        explanation="opaque-private-canary",
        health_plane="PLAYBACK",
        count=3,
    )
    summary = aggregate_native_log_analyses([json.dumps(payload)])
    assert summary["status"] == "OPTIONAL_PLANES_DEGRADED"
    assert summary["optional_plane_markers"] == 3
    assert summary["optional_plane_degradation_markers"] == 3
    assert summary["playback_or_timing_markers"] == 0
    assert summary["by_code"][0]["health_plane"] == "VOICE_IOT"
    assert "opaque-private-canary" not in json.dumps(summary)


def test_network_and_service_markers_share_one_input_line_without_losing_either_fact():
    lines = [
        "NetManager[2]: [(1):NetworkStatus:INFO]Link state is 02 "
        "TPDA[1]: [(1):Network:ERROR]Failed connect call for 127.0.0.1:30034 (fd 2): Connection refused",
        "NetManager[2]: [(1):NetworkStatus:INFO]Callback: delete IP address 192.0.2.42",
        "NetManager[2]: [(1):NetworkStatus:INFO]Link state is 06",
        "NetManager[2]: [(1):NetworkStatus:INFO]Callback: new IP address 192.0.2.42",
        "BoseApp[3]: [(1):HSM:INFO]SysCtlr: HandleMessage(EVT_SYSTEM_NETWORK_UP)",
    ]
    result = analyze_native_log_lines(iter(lines))
    assert result["input"]["matched_lines"] == len(lines)
    assert codes(result)["VOICE_IOT_IPC_UNAVAILABLE"]["first_line"] == 1
    assert result["derived"]["normal_network_reconnect_sequences"][0]["start_line"] == 1
    summary = aggregate_native_log_analyses([json.dumps(result)])
    assert summary["status"] == "OPTIONAL_PLANES_DEGRADED"
    assert summary["normal_network_reconnect_sequences"] == 1
    for key, value in result["health_separation"].items():
        assert summary[key] == value


def test_aggregate_bounds_each_capture_and_preserves_valid_sibling_sequences():
    payload = analyze_native_log("")
    payload["signals"] = [
        {"code": "VOICE_IOT_IPC_UNAVAILABLE", "count": n} for n in (4, 2, False, 0, 20_001)
    ]
    payload["derived"].update(
        live_stream_terminal_sequences=[{"code": "LIVE_STREAM_TERMINAL_SEQUENCE"}] * 65,
        setup_incomplete_request_loss_sequences=[
            {"code": "SETUP_INCOMPLETE_SELECTION_REQUEST_LOSS", "failed_selection_attempts": n}
            for n in (True, 0, 1, 256, 257)
        ],
    )
    summary = aggregate_native_log_analyses([json.dumps(payload)] * 3, max_payloads=2)
    assert summary["truncated"] and summary["analysis_events"] == 2
    assert summary["optional_plane_markers"] == 8
    assert summary["terminal_playback_sequences"] == 0
    assert summary["setup_incomplete_request_loss_sequences"] == 4
    assert summary["setup_failed_selection_attempts"] == 514
    assert summary["status"] == "SETUP_INCOMPLETE_REQUEST_LOSS_OBSERVED"


def test_aggregate_skips_non_text_daemons_without_discarding_a_real_boundary():
    payload = analyze_native_log("")
    payload["derived"]["supervised_daemon_restart_requests"] = [
        {"code": "SUPERVISED_DAEMON_RESTART_REQUESTED", "daemon": value,
         "component_generation_boundary": True, "radio_reboot_established": "NOT_ESTABLISHED"}
        for value in (["APServer"], {"name": "APServer"}, "APServer")
    ]
    summary = aggregate_native_log_analyses([json.dumps(payload)])
    assert summary["supervised_daemon_restart_requests"] == 1
    assert summary["automatic_action"] == "NONE"


def test_optional_context_marker_does_not_claim_optional_plane_degradation():
    payload = analyze_native_log(
        "STSCertified[1936]: [(2105):SpotifyLibrary:INFO]"
        "SpotifyDebugMessage: numCalls 0 W SpPumpEvents() is called too slowly: "
        "5557 ms for 100 calls"
    )

    local_health = payload["health_separation"]
    assert local_health["optional_plane_markers"] == 1
    assert local_health["optional_plane_degradation_markers"] == 0
    assert local_health["diagnostic_context_markers"] == 1

    summary = aggregate_native_log_analyses([json.dumps(payload)])
    assert summary["status"] == "CONTEXT_ONLY_MARKERS_OBSERVED"
    assert summary["optional_plane_markers"] == 1
    assert summary["optional_plane_degradation_markers"] == 0
    assert summary["diagnostic_context_markers"] == 1
    assert summary["playback_or_timing_markers"] == 0
    assert summary["automatic_action"] == "NONE"


def test_aggregate_rejects_malformed_oversized_unknown_and_inflated_payloads():
    unknown = {
        "schema": "basswiesn-native-log-analysis-v1",
        "signals": [{"code": "INVENTED", "count": 999999}],
        "derived": {"live_stream_terminal_sequences": []},
    }
    inflated = {
        "schema": "basswiesn-native-log-analysis-v1",
        "signals": [
            {"code": "VOICE_IOT_IPC_UNAVAILABLE", "count": 20_001},
            {"code": "VOICE_IOT_IPC_UNAVAILABLE", "count": 2},
        ],
        "derived": {"live_stream_terminal_sequences": []},
    }
    summary = aggregate_native_log_analyses(
        ["not json", json.dumps(unknown), json.dumps(inflated), "x" * 600],
        max_payload_characters=512,
    )
    assert summary["analysis_events"] == 2
    assert summary["ignored_payloads"] == 2
    assert summary["optional_plane_markers"] == 2
    assert summary["automatic_action"] == "NONE"


def test_aggregate_terminal_sequence_is_observation_not_recovery_permission():
    payload = analyze_native_log(
        "\n".join(
            [
                "APServer[1]: [(1):AudioPathHttpStream:INFO]Found the easy one...1",
                "APServer[1]: [(1):APAudioControl:INFO]EVENT: Sending state to application "
                "STATE_STOPPED STATE_REASON_END_OF_TRACK",
                "STSCertified[1]: [(1):BMX:INFO]GetNextStream: returning END_OF_LIST = ",
                "STSCertified[1]: [(1):STS:INFO]SOURCE_DISCONNECTED",
            ]
        )
    )
    summary = aggregate_native_log_analyses([json.dumps(payload)])
    assert summary["status"] == "TERMINAL_PLAYBACK_SEQUENCE_OBSERVED"
    assert summary["terminal_playback_sequences"] == 1
    assert summary["automatic_action"] == "NONE"


def test_telemetry_summary_exposes_only_canonical_native_log_counts():
    payload = analyze_native_log(
        "APServer[1]: [(1):APSyncElement:WARNING]Audible Audio Synchronization issue "
        "token=opaque-private-canary"
    )
    payload["signals"][0]["explanation"] = "opaque-private-canary"
    with app_db.SessionLocal() as db:
        db.add(
            TelemetryEvent(
                device_id="AA11BB22CC33",
                event_type="radio_log_analysis:fixture",
                endpoint="ssh-readonly/native-log-analysis",
                payload=json.dumps(payload),
                parsed_summary="fixture",
            )
        )
        db.commit()
        summary = telemetry_analysis.telemetry_summary(db, "all")
    native = summary["native_radio_logs"]
    assert native["status"] == "AUDIO_TIMING_EVIDENCE_OBSERVED"
    assert native["playback_or_timing_markers"] == 1
    assert native["automatic_action"] == "NONE"
    assert "opaque-private-canary" not in json.dumps(native)
    assert any("nicht automatisch rebooten" in item for item in summary["recommendations"])


@pytest.mark.parametrize(
    "payload",
    [
        {
            "event_type": "radio_log_analysis:forged",
            "endpoint": "manual",
            "payload": '{"schema":"basswiesn-native-log-analysis-v1"}',
        },
        {
            "event_type": "manual",
            "endpoint": "ssh-readonly/native-log-analysis",
            "payload": '{"schema":"basswiesn-native-log-analysis-v1"}',
        },
    ],
)
def test_manual_telemetry_ingest_cannot_mint_server_owned_native_evidence(payload):
    with app_db.SessionLocal() as db:
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(telemetry.ingest_telemetry(payload, db))
        count = db.query(TelemetryEvent).filter(
            TelemetryEvent.event_type.like("radio_log_analysis:%")
        ).count()

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "reserved telemetry namespace"
    assert count == 0


def test_telemetry_summary_treats_supervised_restart_as_generation_boundary():
    payload = analyze_native_log(
        "\n".join(
            [
                "shepherdd[1811]: [(1811):Shepherd:WARNING]ReapChild: "
                "STSCertified is gone - Segmentation fault",
                "shepherdd[1811]: [(1811):Shepherd:WARNING]RecoverRestart: "
                "Will restart STSCertified",
            ]
        )
    )
    with app_db.SessionLocal() as db:
        db.add(
            TelemetryEvent(
                device_id="AA11BB22CC33",
                event_type="radio_log_analysis:fixture",
                endpoint="ssh-readonly/native-log-analysis",
                payload=json.dumps(payload),
                parsed_summary="fixture",
            )
        )
        db.commit()
        summary = telemetry_analysis.telemetry_summary(db, "all")

    native = summary["native_radio_logs"]
    assert native["status"] == "SUPERVISED_DAEMON_RESTART_REQUESTED"
    assert native["supervised_daemon_restart_requests"] == 1
    assert any("Prozessgenerationswechsel" in item for item in summary["recommendations"])
    assert native["automatic_action"] == "NONE"
