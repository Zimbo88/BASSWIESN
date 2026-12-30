"""Bounded event sequences. Never merge independent processes into a single failure."""
from __future__ import annotations


def _next_position(positions: list[int], after: int, within: int) -> int | None:
    for position in positions:
        if position > after and position - after <= within:
            return position
        if position - after > within:
            break
    return None


def _next_position_for_pid(
    positions: list[int],
    after: int,
    within: int,
    apserver_pids: dict[int, str],
    expected_pid: str,
) -> int | None:
    """Return the next nearby marker emitted by the same APServer process."""

    for position in positions:
        if position > after and position - after <= within:
            if apserver_pids.get(position) == expected_pid:
                return position
            continue
        if position - after > within:
            break
    return None


def terminal_chains(
    positions: dict[str, list[int]],
    apserver_pids: dict[int, str],
    apserver_reap_lines: list[int],
) -> list[dict[str, object]]:
    """Find ordered completion -> stop -> exhausted -> disconnect chains.

    Line-distance windows are deliberately generous and describe correlation,
    not a claim that the completion's unknown CURL result caused the first
    network close.
    """

    chains: list[dict[str, object]] = []
    consumed_until = -1
    for completion in positions.get("HTTP_STREAM_COMPLETION_MARKER", []):
        if completion <= consumed_until:
            continue
        completion_pid = apserver_pids.get(completion)
        if completion_pid is None:
            continue
        stopped = _next_position_for_pid(
            positions.get("PLAYER_END_OF_TRACK", []),
            completion,
            500,
            apserver_pids,
            completion_pid,
        )
        if stopped is None:
            continue
        exhausted = _next_position(positions.get("BMX_STREAM_CANDIDATES_EXHAUSTED", []), stopped, 250)
        if exhausted is None:
            continue
        disconnected = _next_position(positions.get("SOURCE_DISCONNECTED_REPORTED", []), exhausted, 120)
        if disconnected is None:
            continue
        invalid = _next_position(positions.get("INVALID_SOURCE_OBSERVED", []), disconnected, 120)
        end = invalid if invalid is not None else disconnected
        if any(completion < reap_line <= end for reap_line in apserver_reap_lines):
            # A Shepherd reap is an APServer process-generation boundary.  Even
            # if the operating system later reuses the same numeric PID, markers
            # on opposite sides must never be presented as one playback chain.
            continue
        chains.append(
            {
                "code": "LIVE_STREAM_TERMINAL_SEQUENCE",
                "health_plane": "PLAYBACK",
                "severity": "ERROR",
                "evidence_class": "STRONG EVIDENCE",
                "playback_relevance": "DIRECT_TERMINAL_PATH",
                "start_line": completion,
                "end_line": end,
                "invalid_source_observed": invalid is not None,
                "explanation": (
                    "Ordered native markers show stream completion, player end-of-track, "
                    "candidate exhaustion and source disconnection. The original connection "
                    "closer and terminal CURL result remain unknown."
                ),
                "recommendation": (
                    "Confirm identity and INVALID_SOURCE by HTTP/XML readback before one guarded "
                    "reselection; never treat this sequence as permission for blind retries."
                ),
            }
        )
        consumed_until = end
    return chains


def iot_registration_cycles(positions: dict[str, list[int]]) -> int:
    key_failures = positions.get("IOT_STORED_KEY_DECRYPT_FAILED", [])
    return sum(
        1
        for pdo in positions.get("IOT_CONFIGURATION_PDO_LIFECYCLE_MISS", [])
        if _next_position(key_failures, pdo, 5) is not None
    )


def source_selection_transitions(
    positions: dict[str, list[int]],
    deactivate_acks: list[int],
    activate_acks: list[int],
) -> list[dict[str, object]]:
    """Correlate the two ACK phases without calling a transition an error.

    Firmware control flow gives each phase a five-second timer, but captured
    text does not provide a trustworthy monotonic timestamp.  The bounded line
    window therefore establishes ordering only; it deliberately does not
    claim that the transaction completed within the firmware timeout.
    """

    transitions: list[dict[str, object]] = []
    used_until = -1
    invalid_positions = positions.get("INVALID_SOURCE_OBSERVED", [])
    for deactivated in deactivate_acks:
        if deactivated <= used_until:
            continue
        activated = _next_position(activate_acks, deactivated, 500)
        if activated is None:
            continue
        transient_invalid = any(deactivated < line < activated for line in invalid_positions)
        transitions.append(
            {
                "code": "SOURCE_SELECTION_ACK_SEQUENCE",
                "start_line": deactivated,
                "end_line": activated,
                "transient_invalid_source_observed": transient_invalid,
                "evidence_class": "STRONG EVIDENCE",
                "explanation": (
                    "Ordered source-deactivate and source-activate ACK markers were captured. "
                    "Any INVALID_SOURCE marker between them is transitional evidence, not by "
                    "itself a durable provider failure."
                ),
            }
        )
        used_until = activated
    return transitions


def setup_request_loss_sequences(
    language_zero: list[int],
    power_setup: list[int],
    selects: list[int],
    deactivates: list[int],
    no_valid_requests: list[int],
) -> list[dict[str, object]]:
    """Find the exact retained language-zero / Power-wake request-loss chain.

    ``no valid request`` occurs in other BMX lifecycles, so it is deliberately
    ignored unless the same bounded capture first proves uninitialized
    language, Power wake from Standby into Setup, then select/deactivate in
    order.  This is diagnosis only: the public language readback remains the
    authoritative precondition for any setup repair.
    """

    sequences: list[dict[str, object]] = []
    consumed_until = -1
    for language in language_zero:
        if language <= consumed_until:
            continue
        power = _next_position(power_setup, language, 100)
        if power is None:
            continue
        attempts = 0
        last = power
        for selected in selects:
            if selected <= power or selected - power > 2_000:
                continue
            deactivated = _next_position(deactivates, selected, 20)
            if deactivated is None:
                continue
            no_request = _next_position(no_valid_requests, deactivated, 20)
            if no_request is None:
                continue
            attempts += 1
            last = max(last, no_request)
        if not attempts:
            continue
        sequences.append(
            {
                "code": "SETUP_INCOMPLETE_SELECTION_REQUEST_LOSS",
                "health_plane": "SETUP_PLAYBACK_BOUNDARY",
                "severity": "ERROR",
                "evidence_class": "CONFIRMED",
                "start_line": language,
                "end_line": last,
                "failed_selection_attempts": attempts,
                "explanation": (
                    "Language zero caused Power wake to enter Setup; subsequent BMX selection "
                    "attempts were deactivated and reached activation with no valid request."
                ),
                "recommendation": (
                    "Read /language and setup state. Do not repeat the preset, send a Power macro, "
                    "kill a process or reset the radio automatically."
                ),
            }
        )
        consumed_until = last
    return sequences


def intentional_low_power_network_teardowns(
    low_power_enters: list[int],
    link_downs: list[int],
    deleted_ips: list[int],
    remove_eth0: list[int],
    ifdown_eth0: list[int],
) -> list[dict[str, object]]:
    """Recognize only the complete retained low-power network teardown.

    A link-down or deleted address by itself is ambiguous.  The sequence is
    therefore emitted only when the radio first enters LowPowerStandby and
    subsequently removes and takes down ``eth0`` in the observed order.
    """

    sequences: list[dict[str, object]] = []
    consumed_until = -1
    for low_power in low_power_enters:
        if low_power <= consumed_until:
            continue
        link_down = _next_position(link_downs, low_power, 300)
        if link_down is None:
            continue
        deleted = _next_position(deleted_ips, link_down, 200)
        if deleted is None:
            continue
        removed = _next_position(remove_eth0, deleted, 1_000)
        if removed is None:
            continue
        ifdown = _next_position(ifdown_eth0, removed, 100)
        if ifdown is None:
            continue
        sequences.append(
            {
                "code": "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED",
                "health_plane": "RADIO_NETWORK_CONTROL",
                "severity": "INFO",
                "evidence_class": "CONFIRMED",
                "start_line": low_power,
                "link_down_line": link_down,
                "end_line": ifdown,
                "network_path_stalled": "NOT_ESTABLISHED",
                "explanation": (
                    "The radio entered LowPowerStandby before NetManager removed its IP "
                    "address and network.sh removed and took down eth0. This is an "
                    "intentional power-state transition, not evidence of a Wi-Fi fault."
                ),
                "recommendation": (
                    "Record the transition as context only. Do not rediscover, reconnect, "
                    "restart playback or classify the radio as faulted from this sequence."
                ),
            }
        )
        consumed_until = ifdown
    return sequences


def normal_network_reconnects(
    link_downs: list[int],
    deleted_ips: list[int],
    link_ups: list[int],
    added_ips: list[int],
    system_network_ups: list[int],
    intentional_teardowns: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Recognize a complete high-level down-to-up network lifecycle.

    The retained logs provide reliable ordering but not a monotonic timestamp,
    so the conservative windows are expressed in captured lines.  Low-power
    teardowns are excluded even if a later wake-up occurs in the same capture.
    """

    intentional_down_lines = {
        item.get("link_down_line")
        for item in intentional_teardowns
        if isinstance(item.get("link_down_line"), int)
    }
    sequences: list[dict[str, object]] = []
    consumed_until = -1
    for link_down in link_downs:
        if link_down <= consumed_until or link_down in intentional_down_lines:
            continue
        deleted = _next_position(deleted_ips, link_down, 200)
        if deleted is None:
            continue
        link_up = _next_position(link_ups, deleted, 2_000)
        if link_up is None:
            continue
        added = _next_position(added_ips, link_up, 200)
        if added is None:
            continue
        network_up = _next_position(system_network_ups, added, 200)
        if network_up is None:
            continue
        sequences.append(
            {
                "code": "NORMAL_NETWORK_RECONNECT_OBSERVED",
                "health_plane": "RADIO_NETWORK_CONTROL",
                "severity": "INFO",
                "evidence_class": "CONFIRMED",
                "start_line": link_down,
                "end_line": network_up,
                "network_path_stalled": "NOT_ESTABLISHED",
                "elapsed_time_seconds": "NOT_ESTABLISHED_FROM_LINE_ORDER",
                "explanation": (
                    "NetManager reported link loss and IP removal, followed by link recovery, "
                    "a new IP callback and BoseApp EVT_SYSTEM_NETWORK_UP. The supplied sample "
                    "therefore contains a completed reconnect, not proof of a stalled path."
                ),
                "recommendation": (
                    "Treat isolated provider, NTP or CURL errors inside this transition as "
                    "context. Verify identity and current state before any later write."
                ),
            }
        )
        consumed_until = network_up
    return sequences


def zone_member_clock_buffer_failures(
    packet_drops: list[int],
    clock_sync_failures: list[int],
    decoded_buffer_lows: list[int],
    buffer_underruns: list[int],
    positions: dict[str, list[int]],
    apserver_pids: dict[int, str],
) -> list[dict[str, object]]:
    """Recognize the complete retained zone-member clock/buffer failure.

    Individual packet loss, failed clock probes and low-buffer markers can be
    transient.  The derived failure is emitted only when they occur in order
    before APServer's explicit lag-reconnect and slave-playback-failure markers.
    Every stage must come from the same APServer PID, preventing correlation
    across a process restart. Line windows establish ordering only; they are
    not elapsed-time claims.
    """

    sequences: list[dict[str, object]] = []
    consumed_until = -1
    divergences = positions.get("ZONE_CLOCK_DIVERGENCE_RECONNECT", [])
    failures = positions.get("ZONE_SLAVE_PLAYBACK_FAILURE", [])
    for packet_drop in packet_drops:
        if packet_drop <= consumed_until:
            continue
        pid = apserver_pids.get(packet_drop)
        if pid is None:
            continue
        clock_failed = _next_position_for_pid(
            clock_sync_failures, packet_drop, 400, apserver_pids, pid
        )
        if clock_failed is None:
            continue
        buffer_low = _next_position_for_pid(
            decoded_buffer_lows, clock_failed, 200, apserver_pids, pid
        )
        if buffer_low is None:
            continue
        underrun = _next_position_for_pid(
            buffer_underruns, buffer_low, 40, apserver_pids, pid
        )
        if underrun is None:
            continue
        divergence = _next_position_for_pid(
            divergences, underrun, 1_000, apserver_pids, pid
        )
        if divergence is None:
            continue
        failure = _next_position_for_pid(failures, divergence, 100, apserver_pids, pid)
        if failure is None:
            continue
        sequences.append(
            {
                "code": "ZONE_MEMBER_CLOCK_BUFFER_FAILURE_SEQUENCE",
                "health_plane": "MULTIROOM_PLAYBACK",
                "severity": "ERROR",
                "evidence_class": "CONFIRMED",
                "start_line": packet_drop,
                "end_line": failure,
                "elapsed_time_seconds": "NOT_ESTABLISHED_FROM_LINE_ORDER",
                "upstream_cause": "UNKNOWN",
                "explanation": (
                    "Ordered native markers show a dropped master clock packet, a failed "
                    "clock-sync probe, decoded-buffer starvation, an underrun, excessive "
                    "member lag and ERROR_SLAVE_PLAYBACK_FAILURE."
                ),
                "recommendation": (
                    "Mark this member degraded, read topology and playback state from all "
                    "reachable zone devices, and require explicit confirmation before rejoin."
                ),
            }
        )
        consumed_until = failure
    return sequences


def supervised_daemon_restart_requests(
    reaped: list[tuple[int, str, str]],
    restart_requests: list[tuple[int, str, str]],
) -> list[dict[str, object]]:
    """Correlate Shepherd's exact reap/restart messages.

    The pair proves that Shepherd observed one configured daemon exit and
    selected its process-restart policy.  It does *not* prove that the new
    process initialized successfully, that component state survived, or that
    the radio rebooted.  Matching both daemon name and Shepherd PID prevents
    unrelated boot generations from being joined.
    """

    sequences: list[dict[str, object]] = []
    used_requests: set[int] = set()
    for reap_line, supervisor_pid, daemon in reaped:
        for index, (restart_line, request_pid, request_daemon) in enumerate(restart_requests):
            if index in used_requests or restart_line <= reap_line:
                continue
            if restart_line - reap_line > 8:
                break
            if request_pid != supervisor_pid or request_daemon != daemon:
                continue
            sequences.append(
                {
                    "code": "SUPERVISED_DAEMON_RESTART_REQUESTED",
                    "health_plane": "PROCESS_SUPERVISION",
                    "severity": "WARNING",
                    "evidence_class": "CONFIRMED",
                    "start_line": reap_line,
                    "end_line": restart_line,
                    "daemon": daemon,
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
            )
            used_requests.add(index)
            break
    return sequences


def cli_telnet_session_eos_sequences(
    end_of_stream: list[tuple[int, str, str, str]],
    failed_reads: list[tuple[int, str, str]],
) -> list[dict[str, object]]:
    """Recognize only the exact same-session EOS/read-warning pair.

    The warning by itself does not identify whether a peer closed, a transport
    failed, or a command was incomplete.  Firmware 27.0.6 takes the same
    failed-read branch for the socket callback and removes the session.  The
    preceding same-PID/same-thread ``Received EOS`` marker is therefore a
    required part of this passive classification.
    """

    sequences: list[dict[str, object]] = []
    used_failures: set[int] = set()
    for eos_line, process_pid, thread_id, _socket_fd in end_of_stream:
        for index, (failed_line, failed_pid, failed_thread) in enumerate(failed_reads):
            if index in used_failures or failed_line <= eos_line:
                continue
            if failed_line - eos_line > 3:
                break
            if failed_pid != process_pid or failed_thread != thread_id:
                continue
            sequences.append(
                {
                    "code": "CLI_TELNET_SESSION_EOS_OBSERVED",
                    "health_plane": "CLI_SESSION",
                    "severity": "INFO",
                    "evidence_class": "CONFIRMED",
                    "playback_relevance": "NONE_ESTABLISHED",
                    "start_line": eos_line,
                    "end_line": failed_line,
                    "command_outcome": "UNKNOWN",
                    "radio_failure_established": False,
                    "explanation": (
                        "CLIServer received end-of-stream and then entered its failed-read "
                        "cleanup branch for the same process and callback thread. This is a "
                        "port-17000 session boundary, not evidence that playback, the radio "
                        "network path or CLIServer failed."
                    ),
                    "recommendation": (
                        "Keep as passive CLI-session context. Do not retry a command, restart "
                        "a process, replay audio or reboot the radio from this pair."
                    ),
                }
            )
            used_failures.add(index)
            break
    return sequences
