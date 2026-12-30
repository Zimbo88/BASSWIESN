"""Bounded classification of known SoundTouch firmware log signatures.

The classifier is intentionally passive.  It neither contacts a radio nor
turns a log marker into an automatic recovery action.  Its purpose is to keep
optional cloud/voice failures separate from playback and audio-timing evidence
while coalescing very noisy native logs into a small, privacy-safe summary.

Raw evidence remains private and is not returned by this module.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from re import Pattern
from typing import Iterable
from xml.etree.ElementTree import ParseError

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services import native_log_sequences as sequences
from basswiesn.app.services.native_audio_signals import audio_marker
from basswiesn.app.services.native_log_catalog import (
    KNOWN_NATIVE_LOG_CODES as KNOWN_NATIVE_LOG_CODES,
    NativeLogSignature as NativeLogSignature,
    SIGNATURES, TEXT_PATTERNS, compile_pattern,
)
from basswiesn.app.services.radio_signals import radio_reason


MAX_NATIVE_LOG_LINES = 20_000
MAX_NATIVE_LOG_CHARACTERS = 8 * 1024 * 1024
MAX_NATIVE_LOG_LINE_CHARACTERS = 32 * 1024


class NativeLogLimitError(ValueError):
    """Raised instead of silently classifying an incomplete oversized input."""


_ERROR_REPORTER = compile_pattern(r"\b(?:STSCertified|BoseApp|LegacyProduct|TPDA)\[\d+\]")


def _error_updates(line: str) -> set[str]:
    """Classify a process-scoped report, never a bare number, URL or free text."""
    codes: set[str] = set()
    prefix, *frames = line.split("<errorUpdate")
    if not _ERROR_REPORTER.search(prefix):
        return codes
    for frame in frames:
        body, end, _ = frame.partition("</errorUpdate>")
        if not end:
            continue
        try:
            update = parse_xml("<errorUpdate" + body + end)
        except ParseError:
            continue
        if update.tag != "errorUpdate" or len(update) != 1 or update[0].tag != "error":
            continue
        error = update[0]
        if "deviceID" in error.attrib and error.get("deviceID") != update.get("deviceID"):
            continue
        # A log line lacks the identity-bound event channel. As before, only
        # credit a complete number/name pair from the firmware itself.
        reason = radio_reason(error.get("value", ""), error.get("name", ""))
        if reason is not None:
            codes.add("SOURCE_DISCONNECTED_REPORTED" if reason.number == 1041 else reason.name)
    return codes

_SOURCE_DEACTIVATE_ACK = compile_pattern(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SOURCE_DEACTIVATE_ACK\)"
)
_SOURCE_ACTIVATE_ACK = compile_pattern(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SOURCE_ACTIVATE_ACK\)"
)
_SETUP_LANGUAGE_ZERO = compile_pattern(
    r"\bBoseApp\[\d+\].*CSysCtlrHsm:INFO\]NeedsToBeSetup::\. lang=0\b"
)
_POWER_WAKE_ENTERED_SETUP = compile_pattern(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_KEY_POWER\).*"
    r"ChangeState\(Standby >> Setup\)"
)
_BMX_SELECT_INACTIVE = compile_pattern(
    r"\bSTSCertified\[\d+\].*BMX\(\): HandleSelectContentItem\(\) >> Inactive\b"
)
_BMX_DEACTIVATE_INACTIVE = compile_pattern(
    r"\bSTSCertified\[\d+\].*BMX\(\): HandleDeactivateRequest\(\) >> Inactive\b"
)
_BMX_ACTIVATE_NO_VALID_REQUEST = compile_pattern(
    r"\bSTSCertified\[\d+\].*BMX:INFO\]"
    r"HandleActivateRequest \[LOGGED_IN\], no valid request\b"
)
_NETWORK_LINK_DOWN = compile_pattern(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Link state is 02(?:\s|$)"
)
_NETWORK_IP_DELETED = compile_pattern(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Callback: delete IP address\s+\S+"
)
_NETWORK_LINK_UP = compile_pattern(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Link state is 06(?:\s|$)"
)
_NETWORK_IP_ADDED = compile_pattern(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Callback: new IP address\s+\S+"
)
_SYSTEM_NETWORK_UP = compile_pattern(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SYSTEM_NETWORK_UP\)"
)
_LOW_POWER_ENTERED = compile_pattern(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SYSTEM_HOLD_CTRLKEY_TO_LOWPOWER\).*"
    r"ChangeState\(On >> LoPwrStandby\)"
)
_NETWORK_REMOVE_ETH0 = compile_pattern(r"\bnetwork\.sh: remove eth0(?:\s|$)")
_NETWORK_IFDOWN_ETH0 = compile_pattern(r"\bnetwork\.sh: ifdown eth0(?:\s|$)")
_ZONE_MASTER_PACKET_DROPPED = compile_pattern(
    r"\bAPServer\[\d+\].*MasterClientLow:WARNING\]Previous packet dropped, "
    r"don't use refinement\b"
)
_ZONE_CLOCK_SYNC_FAILED = compile_pattern(
    r"\bAPServer\[\d+\].*ClockSyncController:INFO\]PingReturned:.*\bsuccess: 0(?:\s|$)"
)
_ZONE_DECODED_BUFFER_LOW = compile_pattern(
    r"\bAPServer\[\d+\].*RBDecodedBehavior:INFO\]"
    r"FrameRead: sending BufferingLow:"
)
_ZONE_BUFFER_UNDERRUN = compile_pattern(
    r"\bAPServer\[\d+\].*AP-STATE-MACHINE:INFO\]\s*"
    r"convert to STMEvtBufferUnderrun(?:\s|$)"
)
_APSERVER_PID = compile_pattern(r"\bAPServer\[(\d+)\]")
_SHEPHERD_REAP_CHILD = compile_pattern(
    r"\bshepherdd\[(\d+)\].*Shepherd:WARNING\]ReapChild: "
    r"([A-Za-z0-9._-]+) is gone - .+"
)
_SHEPHERD_RECOVER_RESTART = compile_pattern(
    r"\bshepherdd\[(\d+)\].*Shepherd:WARNING\]RecoverRestart: "
    r"Will restart ([A-Za-z0-9._-]+)(?:\s|$)"
)
_UPNP_MEDIA_RENDERER_AVAILABILITY = compile_pattern(
    r"\bSTSCertified\[\d+\].*MediaRenderer:INFO\]"
    r"MediaRendererLogHandler: Set Media Renderer Availability = "
    r"(unavailable|available) for ip (\S+)(?:\s|$)"
)
_CLI_TELNET_RECEIVED_EOS = compile_pattern(
    r"\bCLIServer\[(\d+)\].*\[\((\d+)\):Network:INFO\]"
    r"Received EOS \(fd (\d+)\)(?:\s|$)"
)
_CLI_TELNET_READ_FAILED = compile_pattern(
    r"\bCLIServer\[(\d+)\].*\[\((\d+)\):CLIServerTask:WARNING\]"
    r"Failed to read from telnet socket(?:\s|$)"
)

# Exact daemon names extracted from the 27.0.6 Shepherd XML set.  Restricting
# derived output to this public, static allow-list prevents arbitrary text in a
# captured log from becoming an exported daemon identifier.
_SHEPHERD_27_0_6_DAEMONS = frozenset(
    {
        "A4VServer",
        "A4VServer_linus",
        "ABLServer",
        "APServer",
        "BTLESetup",
        "BatteryMonitor",
        "Binky",
        "Bluetooth",
        "BoseApp",
        "CLIServer",
        "Firewall",
        "IoT",
        "LegacyProduct",
        "NetManager",
        "PtsServer",
        "Rhino",
        "STSCertified",
        "SoftwareUpdate",
        "TPDA",
        "Upnp",
        "UpnpSource",
        "WebServer",
        "avahi-daemon",
        "scm_finalize",
        "scmmond",
    }
)

_OPTIONAL_HEALTH_PLANES = frozenset(
    {
        "VOICE_IOT",
        "EXTERNAL_MEDIA_CONTROL",
        "IOT_REGISTRATION",
        "GROUP_CONFIGURATION",
        "LISTENING_HISTORY",
    }
)
# An optional-plane marker is not automatically evidence that the plane is
# degraded.  In particular, Spotify volume fan-out, the SDK event-pump cadence
# warning and the documented 0/1 group-state logging false positive all occur
# during otherwise healthy operation.  Keep the small set of markers that do
# establish a failed optional operation explicit instead of inferring health
# from the plane name or native log severity.
_OPTIONAL_DEGRADATION_CODES = frozenset(
    {
        "VOICE_IOT_IPC_UNAVAILABLE",
        "ALEXA_MUSIC_IPC_UNAVAILABLE",
        "IOT_STORED_KEY_DECRYPT_FAILED",
        "IOT_DEVICE_REGISTRATION_EXHAUSTED",
        "MARGE_ADD_RECENT_RESPONSE_REJECTED",
    }
)
_NETWORK_OR_PROVIDER_CODES = frozenset(
    {
        "BMX_REPORTING_CONNECT_FAILED",
        "BMX_SERVICE_DISCOVERY_CURL7",
        "WALL_CLOCK_DNS_RESOLUTION_FAILED",
    }
)
_PROVIDER_CONNECT_FAILURE_CODES = frozenset(
    {"BMX_REPORTING_CONNECT_FAILED", "BMX_SERVICE_DISCOVERY_CURL7"}
)
_WALL_CLOCK_FAILURE_CODES = frozenset(
    {
        "WALL_CLOCK_DNS_RESOLUTION_FAILED",
        "WALL_CLOCK_NTP_SOCKET_UNAVAILABLE",
        "WALL_CLOCK_NTP_RESPONSE_TIMEOUT",
    }
)
_WALL_CLOCK_CODES = frozenset(
    {
        "WALL_CLOCK_DNS_RESOLUTION_FAILED",
        "WALL_CLOCK_NTP_SOCKET_UNAVAILABLE",
        "WALL_CLOCK_NTP_RESPONSE_TIMEOUT",
        "WALL_CLOCK_NTP_SYNC_LOST",
        "WALL_CLOCK_NTP_SYNC_RESTORED",
    }
)


def _health_counts(totals: dict[str, int], cli_ends: int) -> dict[str, int]:
    """Apply one health classification to both single captures and stored batches."""
    return {
        "optional_plane_markers": sum(
            totals[s.code] for s in SIGNATURES if s.health_plane in _OPTIONAL_HEALTH_PLANES
        ),
        "optional_plane_degradation_markers": sum(totals[code] for code in _OPTIONAL_DEGRADATION_CODES),
        "diagnostic_context_markers": cli_ends + sum(
            totals[s.code] for s in SIGNATURES
            if s.playback_relevance == "NONE_ESTABLISHED" and s.code not in _OPTIONAL_DEGRADATION_CODES
        ),
        "network_or_provider_markers": sum(totals[code] for code in _NETWORK_OR_PROVIDER_CODES),
        "provider_connect_failure_markers": sum(totals[code] for code in _PROVIDER_CONNECT_FAILURE_CODES),
        "wall_clock_markers": sum(totals[code] for code in _WALL_CLOCK_CODES),
        "wall_clock_failure_markers": sum(totals[code] for code in _WALL_CLOCK_FAILURE_CODES),
        "playback_or_timing_markers": sum(
            totals[s.code] for s in SIGNATURES if s.playback_relevance != "NONE_ESTABLISHED"
        ),
    }


def _upnp_renderer_visibility_summary(
    observations: list[tuple[int, str, str]],
) -> dict[str, object]:
    """Summarize interface withdrawal/restoration without exporting addresses.

    A bounded capture can start or end in the middle of a transition. Consequently an
    unpaired marker means only "not paired in this capture", never a persistent outage.
    """

    pending: dict[str, list[int]] = {}
    withdrawn = 0
    available = 0
    paired = 0
    unmatched_available = 0
    for line_number, state, interface in observations:
        if state == "unavailable":
            withdrawn += 1
            pending.setdefault(interface, []).append(line_number)
            continue
        available += 1
        interface_pending = pending.get(interface)
        if interface_pending:
            interface_pending.pop(0)
            paired += 1
        else:
            unmatched_available += 1
    unmatched_withdrawn = sum(len(lines) for lines in pending.values())
    return {
        "withdrawn_markers": withdrawn,
        "available_markers": available,
        "paired_withdrawal_restorations": paired,
        "unpaired_withdrawals_in_capture": unmatched_withdrawn,
        "unpaired_available_markers_in_capture": unmatched_available,
        "interface_addresses_included": False,
        "persistent_outage_established": False,
        "interpretation": (
            "A matched pair is a MediaRenderer SSDP re-advertisement transition. An "
            "unpaired marker in a bounded capture does not by itself establish an outage."
        ),
    }


_SEQUENCE_MARKERS = (
    _SOURCE_DEACTIVATE_ACK, _SOURCE_ACTIVATE_ACK,
    _SETUP_LANGUAGE_ZERO, _POWER_WAKE_ENTERED_SETUP,
    _BMX_SELECT_INACTIVE, _BMX_DEACTIVATE_INACTIVE, _BMX_ACTIVATE_NO_VALID_REQUEST,
    _NETWORK_LINK_DOWN, _NETWORK_IP_DELETED, _NETWORK_LINK_UP, _NETWORK_IP_ADDED, _SYSTEM_NETWORK_UP,
    _LOW_POWER_ENTERED, _NETWORK_REMOVE_ETH0, _NETWORK_IFDOWN_ETH0,
    _ZONE_MASTER_PACKET_DROPPED, _ZONE_CLOCK_SYNC_FAILED, _ZONE_DECODED_BUFFER_LOW, _ZONE_BUFFER_UNDERRUN,
)


@dataclass(slots=True, repr=False)
class _Capture:
    """Only keep bounded evidence needed for correlations, never raw messages."""

    positions: dict[str, list[int]] = field(default_factory=lambda: {s.code: [] for s in SIGNATURES})
    markers: dict[Pattern[str], list[int]] = field(default_factory=lambda: {p: [] for p in _SEQUENCE_MARKERS})
    apserver_pids: dict[int, str] = field(default_factory=dict)
    shepherd_reaped_daemons: list[tuple[int, str, str]] = field(default_factory=list)
    shepherd_restart_requests: list[tuple[int, str, str]] = field(default_factory=list)
    upnp_renderer_availability: list[tuple[int, str, str]] = field(default_factory=list)
    cli_telnet_end_of_stream: list[tuple[int, str, str, str]] = field(default_factory=list)
    cli_telnet_failed_reads: list[tuple[int, str, str]] = field(default_factory=list)
    matched_lines: int = 0

    def observe(self, number: int, line: str) -> None:
        # A single line can supply independent evidence to several sequences.
        # Do not short-circuit matching, but count the line only once.
        matched = self._observe_processes(number, line)
        for code in _signal_codes(line):
            self.positions[code].append(number)
            matched = True
        for pattern, locations in self.markers.items():
            if pattern.search(line):
                locations.append(number)
                matched = True
        if matched:
            self.matched_lines += 1

    def _observe_processes(self, number: int, line: str) -> bool:
        if pid := _APSERVER_PID.search(line):
            self.apserver_pids[number] = pid.group(1)
        matched = False
        for pattern, events in (
            (_SHEPHERD_REAP_CHILD, self.shepherd_reaped_daemons),
            (_SHEPHERD_RECOVER_RESTART, self.shepherd_restart_requests),
        ):
            match = pattern.search(line)
            if match and match.group(2) in _SHEPHERD_27_0_6_DAEMONS:
                events.append((number, match.group(1), match.group(2)))
                matched = True
        if renderer := _UPNP_MEDIA_RENDERER_AVAILABILITY.search(line):
            self.upnp_renderer_availability.append((number, renderer.group(1), renderer.group(2)))
            matched = True
        # A CLI socket ending means nothing without a same-process/thread pair.
        if eos := _CLI_TELNET_RECEIVED_EOS.search(line):
            self.cli_telnet_end_of_stream.append((number, eos.group(1), eos.group(2), eos.group(3)))
        if failed := _CLI_TELNET_READ_FAILED.search(line):
            self.cli_telnet_failed_reads.append((number, failed.group(1), failed.group(2)))
        return matched


def _signal_codes(line: str) -> Iterable[str]:
    if marker := audio_marker(line):
        yield marker.code
    has_frame = "<errorUpdate" in line
    if has_frame:
        yield from _error_updates(line)
    for code, pattern in TEXT_PATTERNS:
        if has_frame and code == "SOURCE_DISCONNECTED_REPORTED":
            # Never reinterpret a conflicting XML number/name as a plain-text report.
            continue
        if pattern.search(line):
            yield code


def _correlate(capture: _Capture) -> tuple[dict[str, object], int]:
    positions, markers = capture.positions, capture.markers
    terminal_chains = sequences.terminal_chains(
        positions,
        capture.apserver_pids,
        [
            line_number
            for line_number, _shepherd_pid, daemon in capture.shepherd_reaped_daemons
            if daemon == "APServer"
        ],
    )
    registration_cycles = sequences.iot_registration_cycles(positions)
    registration_exhaustions = len(
        positions.get("IOT_DEVICE_REGISTRATION_EXHAUSTED", [])
    )
    source_transitions = sequences.source_selection_transitions(
        positions,
        markers[_SOURCE_DEACTIVATE_ACK],
        markers[_SOURCE_ACTIVATE_ACK],
    )
    setup_request_losses = sequences.setup_request_loss_sequences(
        markers[_SETUP_LANGUAGE_ZERO],
        markers[_POWER_WAKE_ENTERED_SETUP],
        markers[_BMX_SELECT_INACTIVE],
        markers[_BMX_DEACTIVATE_INACTIVE],
        markers[_BMX_ACTIVATE_NO_VALID_REQUEST],
    )
    intentional_low_power_teardowns = sequences.intentional_low_power_network_teardowns(
        markers[_LOW_POWER_ENTERED],
        markers[_NETWORK_LINK_DOWN],
        markers[_NETWORK_IP_DELETED],
        markers[_NETWORK_REMOVE_ETH0],
        markers[_NETWORK_IFDOWN_ETH0],
    )
    normal_network_reconnects = sequences.normal_network_reconnects(
        markers[_NETWORK_LINK_DOWN],
        markers[_NETWORK_IP_DELETED],
        markers[_NETWORK_LINK_UP],
        markers[_NETWORK_IP_ADDED],
        markers[_SYSTEM_NETWORK_UP],
        intentional_low_power_teardowns,
    )
    zone_member_failures = sequences.zone_member_clock_buffer_failures(
        markers[_ZONE_MASTER_PACKET_DROPPED],
        markers[_ZONE_CLOCK_SYNC_FAILED],
        markers[_ZONE_DECODED_BUFFER_LOW],
        markers[_ZONE_BUFFER_UNDERRUN],
        positions,
        capture.apserver_pids,
    )
    supervised_daemon_restarts = sequences.supervised_daemon_restart_requests(
        capture.shepherd_reaped_daemons,
        capture.shepherd_restart_requests,
    )
    cli_telnet_session_eos = sequences.cli_telnet_session_eos_sequences(
        capture.cli_telnet_end_of_stream,
        capture.cli_telnet_failed_reads,
    )
    return (
        {
            "iot_registration_cycles": registration_cycles,
            "iot_registration_exhaustions": registration_exhaustions,
            "live_stream_terminal_sequences": terminal_chains,
            "source_selection_ack_sequences": source_transitions,
            "setup_incomplete_request_loss_sequences": setup_request_losses,
            "normal_network_reconnect_sequences": normal_network_reconnects,
            "intentional_low_power_network_teardown_sequences": intentional_low_power_teardowns,
            "zone_member_clock_buffer_failure_sequences": zone_member_failures,
            "supervised_daemon_restart_requests": supervised_daemon_restarts,
            "cli_telnet_session_eos_sequences": cli_telnet_session_eos,
            "upnp_media_renderer_visibility": _upnp_renderer_visibility_summary(
                capture.upnp_renderer_availability
            ),
        },
        len(cli_telnet_session_eos),
    )


def analyze_native_log_lines(
    lines: Iterable[str],
    *,
    max_lines: int = MAX_NATIVE_LOG_LINES,
    max_characters: int = MAX_NATIVE_LOG_CHARACTERS,
) -> dict[str, object]:
    """Classify an iterable without returning its raw or redacted text."""

    if max_lines <= 0 or max_characters <= 0:
        raise ValueError("native log limits must be positive")
    capture = _Capture()
    total_characters = 0
    total_lines = 0
    for total_lines, raw_line in enumerate(lines, start=1):
        if total_lines > max_lines:
            raise NativeLogLimitError("native log exceeds the configured line limit")
        line = str(raw_line).rstrip("\r\n")
        if len(line) > MAX_NATIVE_LOG_LINE_CHARACTERS:
            raise NativeLogLimitError("native log contains an oversized line")
        total_characters += len(line) + 1
        if total_characters > max_characters:
            raise NativeLogLimitError("native log exceeds the configured character limit")
        capture.observe(total_lines, line)

    positions = capture.positions
    signals: list[dict[str, object]] = []
    for signature in SIGNATURES:
        observed = positions[signature.code]
        if not observed:
            continue
        signals.append(
            {
                "code": signature.code,
                "health_plane": signature.health_plane,
                "severity": signature.severity,
                "evidence_class": signature.evidence_class,
                "playback_relevance": signature.playback_relevance,
                "count": len(observed),
                "first_line": observed[0],
                "last_line": observed[-1],
                "explanation": signature.explanation,
                "recommendation": signature.recommendation,
            }
        )

    derived, cli_ends = _correlate(capture)
    totals = {code: len(items) for code, items in positions.items()}
    return {
        "schema": "basswiesn-native-log-analysis-v1",
        "input": {
            "lines": total_lines,
            "characters": total_characters,
            "matched_lines": capture.matched_lines + 2 * cli_ends,
            "raw_evidence_included": False,
            "input_scope": "provided_lines_only",
            "complete_supplied_input": True,
            "counts_are": "captured_sample_not_device_lifetime",
        },
        "signals": signals,
        "derived": derived,
        "health_separation": {
            **_health_counts(totals, cli_ends),
            "optional_markers_change_playback_health": False,
        },
        "automatic_action": "NONE",
    }


def analyze_native_log(
    text: str,
    *,
    max_lines: int = MAX_NATIVE_LOG_LINES,
    max_characters: int = MAX_NATIVE_LOG_CHARACTERS,
) -> dict[str, object]:
    """Convenience wrapper for bounded captured text."""

    return analyze_native_log_lines(
        str(text).splitlines(),
        max_lines=max_lines,
        max_characters=max_characters,
    )


def compact_native_log_summary(analysis: dict[str, object]) -> str:
    """Return a small UI-safe summary containing counts only."""

    signals = analysis.get("signals")
    derived = analysis.get("derived")
    input_summary = analysis.get("input")
    signal_count = len(signals) if isinstance(signals, list) else 0
    matched = int(input_summary.get("matched_lines", 0)) if isinstance(input_summary, dict) else 0

    def sequence_count(key: str) -> int:
        entries = derived.get(key) if isinstance(derived, dict) else None
        return len(entries) if isinstance(entries, list) else 0

    terminal = sequence_count("live_stream_terminal_sequences")
    setup_losses = sequence_count("setup_incomplete_request_loss_sequences")
    reconnects = sequence_count("normal_network_reconnect_sequences")
    low_power_teardowns = sequence_count("intentional_low_power_network_teardown_sequences")
    zone_member_failures = sequence_count("zone_member_clock_buffer_failure_sequences")
    supervised_daemon_restarts = sequence_count("supervised_daemon_restart_requests")
    cli_telnet_session_eos = sequence_count("cli_telnet_session_eos_sequences")
    return (
        f"native log: {signal_count} known signature(s), {matched} matched line(s), "
        f"{terminal} terminal playback sequence(s), {setup_losses} setup request-loss sequence(s); "
        f"{reconnects} completed reconnect(s), {low_power_teardowns} low-power teardown(s), "
        f"{zone_member_failures} zone member clock/buffer failure(s), "
        f"{supervised_daemon_restarts} supervised daemon restart request(s), "
        f"{cli_telnet_session_eos} CLI session end(s); "
        "automatic action: NONE"
    )


def native_log_analysis_has_evidence(analysis: dict[str, object]) -> bool:
    """Return whether a trusted local analysis contains any classified fact."""

    signals = analysis.get("signals")
    if isinstance(signals, list) and bool(signals):
        return True
    derived = analysis.get("derived")
    if not isinstance(derived, dict):
        return False
    for value in derived.values():
        if isinstance(value, list) and value:
            return True
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return True
    return False


def _parse_sample(raw: str, limit: int) -> tuple[dict[str, int], dict[str, object]] | None:
    if not isinstance(raw, str) or len(raw) > limit:
        return None
    try:
        sample = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(sample, dict) or sample.get("schema") != "basswiesn-native-log-analysis-v1":
        return None
    signals = sample.get("signals")
    if not isinstance(signals, list) or len(signals) > len(KNOWN_NATIVE_LOG_CODES):
        return None
    counts: dict[str, int] = {}
    for item in signals:
        if not isinstance(item, dict):
            continue
        code, count = item.get("code"), item.get("count")
        if (isinstance(code, str) and code in KNOWN_NATIVE_LOG_CODES
                and type(count) is int and 0 < count <= MAX_NATIVE_LOG_LINES):
            counts[code] = max(counts.get(code, 0), count)
    derived = sample.get("derived")
    return counts, derived if isinstance(derived, dict) else {}


def _observations(derived: dict[str, object], key: str, code: str) -> Iterable[dict[str, object]]:
    entries = derived.get(key)
    if isinstance(entries, list) and len(entries) <= 64:
        for entry in entries:
            if isinstance(entry, dict) and entry.get("code") == code:
                yield entry


@dataclass(slots=True)
class _SequenceCounts:
    terminal_playback_sequences: int = 0
    setup_incomplete_request_loss_sequences: int = 0
    setup_failed_selection_attempts: int = 0
    normal_network_reconnect_sequences: int = 0
    intentional_low_power_network_teardown_sequences: int = 0
    zone_member_clock_buffer_failure_sequences: int = 0
    supervised_daemon_restart_requests: int = 0
    cli_telnet_session_eos_sequences: int = 0

    def add(self, derived: dict[str, object]) -> None:
        self.terminal_playback_sequences += sum(
            1 for _ in _observations(derived, "live_stream_terminal_sequences", "LIVE_STREAM_TERMINAL_SEQUENCE")
        )
        for item in _observations(
            derived, "setup_incomplete_request_loss_sequences", "SETUP_INCOMPLETE_SELECTION_REQUEST_LOSS"
        ):
            attempts = item.get("failed_selection_attempts")
            if type(attempts) is int and 0 < attempts <= 256:
                self.setup_incomplete_request_loss_sequences += 1
                self.setup_failed_selection_attempts += attempts
        self.normal_network_reconnect_sequences += sum(
            1 for event in _observations(
                derived, "normal_network_reconnect_sequences", "NORMAL_NETWORK_RECONNECT_OBSERVED"
            ) if event.get("network_path_stalled") == "NOT_ESTABLISHED"
        )
        self.intentional_low_power_network_teardown_sequences += sum(
            1 for event in _observations(
                derived, "intentional_low_power_network_teardown_sequences",
                "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED",
            ) if event.get("network_path_stalled") == "NOT_ESTABLISHED"
        )
        self.zone_member_clock_buffer_failure_sequences += sum(
            1 for event in _observations(
                derived, "zone_member_clock_buffer_failure_sequences", "ZONE_MEMBER_CLOCK_BUFFER_FAILURE_SEQUENCE"
            ) if event.get("upstream_cause") == "UNKNOWN"
        )
        for event in _observations(
            derived, "supervised_daemon_restart_requests", "SUPERVISED_DAEMON_RESTART_REQUESTED"
        ):
            daemon = event.get("daemon")
            if (isinstance(daemon, str) and daemon in _SHEPHERD_27_0_6_DAEMONS
                    and event.get("component_generation_boundary") is True
                    and event.get("radio_reboot_established") == "NOT_ESTABLISHED"):
                self.supervised_daemon_restart_requests += 1
        self.cli_telnet_session_eos_sequences += sum(
            1 for event in _observations(
                derived, "cli_telnet_session_eos_sequences", "CLI_TELNET_SESSION_EOS_OBSERVED"
            ) if event.get("command_outcome") == "UNKNOWN" and event.get("radio_failure_established") is False
        )

    def status(self, counts: dict[str, int], health: dict[str, int]) -> str:
        # Keep impact evidence ahead of diagnostics and recovery context.
        priority = (
            (self.zone_member_clock_buffer_failure_sequences, "ZONE_MEMBER_CLOCK_BUFFER_FAILURE_OBSERVED"),
            (self.terminal_playback_sequences, "TERMINAL_PLAYBACK_SEQUENCE_OBSERVED"),
            (self.setup_incomplete_request_loss_sequences, "SETUP_INCOMPLETE_REQUEST_LOSS_OBSERVED"),
            (self.supervised_daemon_restart_requests, "SUPERVISED_DAEMON_RESTART_REQUESTED"),
            (counts["AUDIO_SYNCHRONIZATION_DISTURBANCE"], "AUDIO_TIMING_EVIDENCE_OBSERVED"),
            (health["playback_or_timing_markers"], "PARTIAL_PLAYBACK_MARKERS_OBSERVED"),
            (health["provider_connect_failure_markers"], "NETWORK_OR_PROVIDER_CONNECT_FAILURE_OBSERVED"),
            (health["wall_clock_failure_markers"], "WALL_CLOCK_SYNCHRONIZATION_FAILURE_OBSERVED"),
            (health["optional_plane_degradation_markers"], "OPTIONAL_PLANES_DEGRADED"),
            (self.normal_network_reconnect_sequences, "NORMAL_NETWORK_RECONNECT_OBSERVED"),
            (self.intentional_low_power_network_teardown_sequences, "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED"),
            (health["diagnostic_context_markers"], "CONTEXT_ONLY_MARKERS_OBSERVED"),
        )
        return next((label for count, label in priority if count), "NO_KNOWN_MARKERS")


def aggregate_native_log_analyses(
    payloads: Iterable[str],
    *,
    max_payloads: int = 500,
    max_payload_characters: int = 256 * 1024,
) -> dict[str, object]:
    """Aggregate trusted schema fields without reflecting stored payload text.

    Telemetry storage can also receive manually submitted rows.  Consequently
    neither codes, descriptions nor counts are trusted just because a JSON
    document claims the classifier schema.  Canonical metadata always comes
    from this module and duplicate codes in one payload use their maximum count
    instead of inflating the summary.
    """

    if max_payloads <= 0 or max_payload_characters <= 0:
        raise ValueError("native analysis aggregation limits must be positive")
    totals = {code: 0 for code in KNOWN_NATIVE_LOG_CODES}
    analysis_events = 0
    ignored_payloads = 0
    sequences_seen = _SequenceCounts()
    truncated = False
    for index, raw in enumerate(payloads, start=1):
        if index > max_payloads:
            truncated = True
            break
        sample = _parse_sample(raw, max_payload_characters)
        if sample is None:
            ignored_payloads += 1
            continue
        counts, derived = sample
        for code, count in counts.items():
            totals[code] += count
        sequences_seen.add(derived)
        analysis_events += 1

    by_code: list[dict[str, object]] = []
    for signature in SIGNATURES:
        count = totals[signature.code]
        if not count:
            continue
        by_code.append(
            {
                "code": signature.code,
                "count": count,
                "health_plane": signature.health_plane,
                "severity": signature.severity,
                "evidence_class": signature.evidence_class,
                "playback_relevance": signature.playback_relevance,
            }
        )
    health = _health_counts(totals, sequences_seen.cli_telnet_session_eos_sequences)
    return {
        "status": sequences_seen.status(totals, health),
        "analysis_events": analysis_events,
        "ignored_payloads": ignored_payloads,
        "truncated": truncated,
        "by_code": by_code,
        **asdict(sequences_seen),
        **health,
        "counts_are": "captured_samples_not_unique_device_lifetime_events",
        "optional_markers_change_playback_health": False,
        "automatic_action": "NONE",
    }
