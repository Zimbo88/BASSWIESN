"""Bounded classification of known SoundTouch firmware log signatures.

The classifier is intentionally passive.  It neither contacts a radio nor
turns a log marker into an automatic recovery action.  Its purpose is to keep
optional cloud/voice failures separate from playback and audio-timing evidence
while coalescing very noisy native logs into a small, privacy-safe summary.

Raw evidence remains private and is not returned by this module.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Iterable


MAX_NATIVE_LOG_LINES = 20_000
MAX_NATIVE_LOG_CHARACTERS = 8 * 1024 * 1024
MAX_NATIVE_LOG_LINE_CHARACTERS = 32 * 1024


class NativeLogLimitError(ValueError):
    """Raised instead of silently classifying an incomplete oversized input."""


@dataclass(frozen=True, slots=True)
class NativeLogSignature:
    code: str
    health_plane: str
    severity: str
    evidence_class: str
    playback_relevance: str
    explanation: str
    recommendation: str
    pattern: re.Pattern[str]


def _rx(value: str) -> re.Pattern[str]:
    return re.compile(value)


# Patterns deliberately include the process and component context.  A generic
# "Connection refused" or "No PDO found" must never be assigned a meaning by
# itself.
_SIGNATURES = (
    NativeLogSignature(
        code="VOICE_IOT_IPC_UNAVAILABLE",
        health_plane="VOICE_IOT",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "TPDA cannot reach the local IoT IPC listener on port 30034. "
            "This is an optional voice/IoT-plane degradation, not playback failure evidence."
        ),
        recommendation="Coalesce for diagnostics; do not restart or disable firmware services automatically.",
        pattern=_rx(
            r"\bTPDA\[\d+\].*Failed connect call for 127\.0\.0\.1:30034\b.*Connection refused"
        ),
    ),
    NativeLogSignature(
        code="ALEXA_MUSIC_IPC_UNAVAILABLE",
        health_plane="EXTERNAL_MEDIA_CONTROL",
        severity="WARNING",
        evidence_class="STRONG EVIDENCE",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "STSCertified cannot reach the local service endpoint on port 40087. "
            "The endpoint is named AlexaToMusicServiceIPC in firmware service data; "
            "the exact active server owner and enablement gate remain unknown."
        ),
        recommendation="Coalesce separately from radio, provider and playback health.",
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*Failed connect call for 127\.0\.0\.1:40087\b.*Connection refused"
        ),
    ),
    NativeLogSignature(
        code="IOT_CONFIGURATION_PDO_LIFECYCLE_MISS",
        health_plane="IOT_REGISTRATION",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "IoT did not find the SystemConfigurationDB PDO during its retry lifecycle. "
            "This marker alone does not establish a missing database file."
        ),
        recommendation="Correlate with the StoredKey marker; do not rewrite persistent state automatically.",
        pattern=_rx(
            r"\bIoT\[\d+\].*GetPdo: No PDO found for name=SystemConfigurationDB(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="IOT_STORED_KEY_DECRYPT_FAILED",
        health_plane="IOT_REGISTRATION",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "The optional IoT registration path could not decrypt its stored account material. "
            "No causal playback edge is established."
        ),
        recommendation="Report optional registration degradation; never expose or regenerate credentials from diagnostics.",
        pattern=_rx(
            r"\bIoT\[\d+\].*StoredKey:ERROR\].*KeyStatus:key check failed(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="IOT_DEVICE_REGISTRATION_EXHAUSTED",
        health_plane="IOT_REGISTRATION",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "The optional IoT certificate/account registration cycle exhausted its 12 outer "
            "attempts. The exact cause requires adjacent credential or HTTP evidence; this "
            "marker does not establish a radio, network or playback failure."
        ),
        recommendation=(
            "Coalesce as one IoT registration-cycle boundary; never delete keys, restart the "
            "radio or replay audio from this marker."
        ),
        pattern=_rx(
            r"\bIoT\[\d+\].*IoT:CRITICAL\]Device registration failed after 12 tries\.(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="GROUP_CONFIGURATION_PDO_UNAVAILABLE",
        health_plane="GROUP_CONFIGURATION",
        severity="INFO",
        evidence_class="STRONG EVIDENCE",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "BoseApp did not find PDO 0x13000001 (decimal 318767105) in the observed lifecycle. "
            "The retained standalone playback path continued."
        ),
        recommendation="Treat as group-plane evidence and verify topology with /getZone before drawing conclusions.",
        pattern=_rx(
            r"\bBoseApp\[\d+\].*GetPdo: No PDO found for id=318767105(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="AUDIO_SYNCHRONIZATION_DISTURBANCE",
        health_plane="AUDIO_TIMING",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="POSSIBLE_AUDIBLE_IMPACT",
        explanation=(
            "APServer reported an audible audio synchronization issue. "
            "The log proves timing correction activity, not its initiating cause."
        ),
        recommendation="Correlate with audible symptoms and bounded host/radio evidence; do not auto-reboot.",
        pattern=_rx(
            r"\bAPServer\[\d+\].*APSyncElement:WARNING\]Audible Audio Synchronization issue\b"
        ),
    ),
    NativeLogSignature(
        code="AP_TASK_CALLBACK_BUDGET_EXCEEDED",
        health_plane="APSERVER_EVENT_LOOP",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer's shared libIPC APTask dispatcher measured one ready callback above "
            "its configured 100 ms budget. The firmware supplies no callback label, so this "
            "does not identify the delayed operation or establish a process-wide stall, "
            "network failure, buffer underrun or audible interruption."
        ),
        recommendation=(
            "Keep the marker as transition context and correlate adjacent same-thread logs "
            "with authoritative playback state; never restart or retry from this line alone."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*CTimeMeasurer:WARNING\]Time \d+ "
            r"exceeded 100000 : -(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="TCP_LISTENER_ACCEPT_SUCCEEDED",
        health_plane="NETWORK_SESSION",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer's shared libIPC listener accepted a TCP connection and returned a "
            "non-negative connector descriptor. The 27.0.6 library logs this successful "
            "branch at native ERROR level before constructing the connector; it is not an "
            "accept failure."
        ),
        recommendation=(
            "Keep as session-establishment context. Correlate the following protocol-specific "
            "registration/readback; never recover from this mislabeled native line."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*Network:ERROR\]TcpListenerSocket::Accept: "
            r"m_handle fd \d+ accept4 return sock \d+(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="HTTP_STREAM_COMPLETION_MARKER",
        health_plane="PLAYBACK_TRANSPORT",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="DIRECT_TERMINAL_PATH",
        explanation=(
            "APServer processed a CURLMSG_DONE marker. In the analyzed firmware family the "
            "terminal CURL result is not retained, so this marker does not identify the closer or error."
        ),
        recommendation="Preserve the surrounding timeline; do not infer clean EOF from the earlier HTTP status.",
        pattern=_rx(
            r"\bAPServer\[\d+\].*AudioPathHttpStream:INFO\]Found the easy one\.\.\.1(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="PLAYER_END_OF_TRACK",
        health_plane="PLAYBACK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="DIRECT_TERMINAL_PATH",
        explanation="APServer reported STATE_STOPPED with STATE_REASON_END_OF_TRACK.",
        recommendation="Correlate with transport completion and candidate exhaustion before recovery.",
        pattern=_rx(
            r"\bAPServer\[\d+\].*Sending state to application STATE_STOPPED STATE_REASON_END_OF_TRACK(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="BMX_STREAM_CANDIDATES_EXHAUSTED",
        health_plane="PROVIDER_PLAYBACK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="DIRECT_TERMINAL_PATH",
        explanation="BMX asked for another stream candidate and received END_OF_LIST.",
        recommendation="Do not blindly replay the same candidate; confirm live source state first.",
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*BMX:INFO\]GetNextStream: returning END_OF_LIST\b"
        ),
    ),
    NativeLogSignature(
        code="SOURCE_DISCONNECTED_REPORTED",
        health_plane="PLAYBACK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="DIRECT_TERMINAL_PATH",
        explanation="The firmware reported source error 1041 / SOURCE_DISCONNECTED.",
        recommendation="Read /now_playing and /sources before deciding whether guarded recovery is permitted.",
        pattern=_rx(
            r"\b(?:STSCertified|BoseApp|LegacyProduct|TPDA)\[\d+\].*\bSOURCE_DISCONNECTED\b"
        ),
    ),
    NativeLogSignature(
        code="INVALID_SOURCE_OBSERVED",
        health_plane="PLAYBACK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="STATE_OBSERVATION",
        explanation=(
            "A native component observed or published INVALID_SOURCE. This can be terminal after "
            "source loss or transient between a confirmed source-deactivate and source-activate ACK."
        ),
        recommendation=(
            "Wait for the source-selection ACK window, then use authoritative /now_playing and "
            "/sources readback; never recover from this log line alone."
        ),
        pattern=_rx(
            r"\b(?:TPDA|IoT|BoseApp|STSCertified)\[\d+\].*\bINVALID_SOURCE\b"
        ),
    ),
    NativeLogSignature(
        code="UPNP_RENDERER_SERVICE_POINTER_INVALID",
        health_plane="UPNP_RENDERER",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "STSCertified's media-renderer error handler received an invalid GUPnP service "
            "pointer. Retained bursts overlap rendering-control activity, but do not establish "
            "an audible interruption or a failed player."
        ),
        recommendation="Coalesce the burst and retain its transition context; do not recover from it alone.",
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*MediaRenderer:ERROR\]"
            r"MediaRendererErrHandler: Bad GUPnP service pointer\b"
        ),
    ),
    NativeLogSignature(
        code="UPNP_MEDIA_RENDERER_WITHDRAWN",
        health_plane="UPNP_RENDERER_ADVERTISEMENT",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "STSCertified marked one MediaRenderer SSDP resource group unavailable on "
            "one local interface. Static 27.0.6 control flow applies the value through "
            "gssdp_resource_group_set_available; this is an advertisement/visibility "
            "transition, not evidence that the audio player, Wi-Fi link or provider failed."
        ),
        recommendation=(
            "Correlate a later per-interface available marker and authoritative service "
            "readback. Never restart playback, a process or the radio from this line alone."
        ),
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*MediaRenderer:INFO\]"
            r"MediaRendererLogHandler: Set Media Renderer Availability = unavailable "
            r"for ip \S+(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="UPNP_MEDIA_RENDERER_AVAILABLE",
        health_plane="UPNP_RENDERER_ADVERTISEMENT",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "STSCertified marked one MediaRenderer SSDP resource group available on one "
            "local interface. In a withdrawal/available pair this confirms the UPnP "
            "advertisement was restored; it does not independently prove client discovery "
            "or audible playback."
        ),
        recommendation=(
            "Keep as passive re-advertisement context. Confirm externally relevant state "
            "through normal readback rather than issuing a recovery action."
        ),
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*MediaRenderer:INFO\]"
            r"MediaRendererLogHandler: Set Media Renderer Availability = available "
            r"for ip \S+(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="MP3_DECODER_PRIMING_ERROR_73",
        health_plane="PLAYBACK_DECODER",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer's MP3 decoder emitted error -73 during a decoder/source transition. "
            "Across retained Portable, SoundTouch 20 and SoundTouch 30 captures it was followed "
            "by valid format state and continuing playback."
        ),
        recommendation="Treat as transition context unless sustained parser or transport evidence follows.",
        pattern=_rx(
            r"\bAPServer\[\d+\].*MP3 Decoder:INFO\]Found -73 error while decoding\b"
        ),
    ),
    NativeLogSignature(
        code="DECODED_BUFFER_WRITE_INTERRUPTED",
        health_plane="PLAYBACK_BUFFER",
        severity="INFO",
        evidence_class="STRONG EVIDENCE",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer interrupted a decoded-ring-buffer write. In retained evidence this is "
            "downstream transition/backpressure context, not a standalone root-cause marker."
        ),
        recommendation="Escalate only with independently established underrun, timing or terminal-path evidence.",
        pattern=_rx(
            r"\bAPServer\[\d+\].*RBDecoded:WARNING\]ReadyToWrite Interrupted\b"
        ),
    ),
    NativeLogSignature(
        code="APSERVER_NONCURRENT_SESSION_EVENT_DROPPED",
        health_plane="PLAYBACK_STATE_MACHINE",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer rejected an event whose session ID did not match the current "
            "player session. The 27.0.6 handler logs and returns before dispatching the "
            "event; retained examples are old BufferingLow callbacks while a newer "
            "session continues to PLAYING."
        ),
        recommendation=(
            "Keep as stale-callback transition context. Diagnose the current session "
            "from authoritative playback readback; do not retry, restart or replay "
            "from this marker."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*AP-STATE-MACHINE:WARNING\]"
            r"Dropping event for session = (?P<dropped_session>0|[1-9]\d*), "
            r"current session = (?!(?P=dropped_session)(?:\s|$))"
            r"(?:0|[1-9]\d*)(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="APSERVER_EARLY_RESUME_EVENT_IGNORED",
        health_plane="PLAYBACK_STATE_MACHINE",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer received a ResumeURLPlayback event while the player was still "
            "CONNECTING. In firmware 27.0.6 that state has no handler for the event, "
            "so the event wrapper logs the warning and returns without dispatching it. "
            "All retained continuations subsequently reached PLAYING."
        ),
        recommendation=(
            "Keep as asynchronous-startup context and use authoritative playback readback. "
            "Do not resend PLAY, replace the stream, restart a process or reboot the radio "
            "from this marker."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*AP-STATE-MACHINE:WARNING\]"
            r"DEBUG : transition STMEvtResumeURLPlayback not expected; "
            r"in CONNECTING state(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="PLAYBACK_BUFFER_UNDERRUN",
        health_plane="PLAYBACK_BUFFER",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="POSSIBLE_AUDIBLE_IMPACT",
        explanation=(
            "APServer converted a decoded-buffer-low event into STMEvtBufferUnderrun. "
            "This proves temporary buffer depletion, not a terminal player failure or "
            "its upstream cause; a retained standalone case returned to PLAYING after rebuffering."
        ),
        recommendation=(
            "Observe authoritative playback readback and later recovery markers. Do not restart "
            "the source from one underrun or blindly repeat the preceding write."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*AP-STATE-MACHINE:INFO\]\s*"
            r"convert to STMEvtBufferUnderrun(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="SUBPARSER_DATA_FRAME_UNAVAILABLE",
        health_plane="PLAYBACK_PARSER",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APAudioParser could not obtain a frame from its sub-parser. All retained examples "
            "occur after EOS or a group/teardown failure, so the line is downstream evidence."
        ),
        recommendation="Do not retry or replace a stream based on this line without earlier causal evidence.",
        pattern=_rx(
            r"\bAPServer\[\d+\].*Parser:ERROR\]"
            r"APAudioParser::Sub parser's ProvideDataFrame returned false\b"
        ),
    ),
    NativeLogSignature(
        code="ZONE_SLAVE_TRANSPORT_TIMESTAMP_PAST",
        health_plane="MULTIROOM_TRANSPORT",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer's zone-master slave transport proxy received a transport-state "
            "timestamp earlier than its local monotonic time. The 27.0.6 send path logs "
            "the difference and continues into message construction and dispatch; retained "
            "examples occur while attaching members or preparing a new zone session. The "
            "marker alone does not establish failed delivery, desynchronization or "
            "audible impact."
        ),
        recommendation=(
            "Keep as zone-transition context and correlate with distributed /getZone plus "
            "explicit member clock, buffer and playback evidence. Never rebuild or retry a "
            "zone from this marker alone."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*SlaveTransportProxy_[01]:WARNING\]"
            r"SendTransportState, time is \d+ in the past!(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="ZONE_MASTER_ALREADY_SET",
        health_plane="MULTIROOM_CONTROL",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer received a set-master request whose master-address string already "
            "matched its stored value. Firmware 27.0.6 logs this idempotent branch at "
            "native ERROR level and skips the unnecessary master-router replacement; "
            "the marker does not prove that the distributed zone transaction succeeded."
        ),
        recommendation=(
            "Keep as zone-transition context and verify the complete topology through "
            "distributed /getZone readback. Never repeat, rebuild or tear down a zone "
            "from this marker alone."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*APZoneControl:ERROR\]"
            r"Repeated Set Zone called(?=[ \t]*(?:\r?\n|$))"
        ),
    ),
    NativeLogSignature(
        code="ZONE_SLAVE_DATA_HEADER_SHORT_READ",
        health_plane="MULTIROOM_TRANSPORT",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer's slave-data proxy received fewer bytes than one Bose frame "
            "header with ring-buffer read status 1. In all four retained 27.0.6 "
            "observations this immediately followed an explicit ReadClient EOS during "
            "source/session teardown and was followed by status-not-OK 1 plus master "
            "EOS. The line alone does not prove malformed network data, zone failure, "
            "desynchronization or audible impact."
        ),
        recommendation=(
            "Keep as teardown/read-boundary context and correlate with explicit EOS and "
            "distributed /getZone readback. Never retry playback, rebuild or rejoin a "
            "zone from this marker."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*APSlaveDataProxy:ERROR\]"
            r"Expected Bose Frame Header Size but received LESSER  "
            r"rbrd status: 1\s*$"
        ),
    ),
    NativeLogSignature(
        code="ZONE_CLOCK_DIVERGENCE_RECONNECT",
        health_plane="MULTIROOM_AUDIO_TIMING",
        severity="ERROR",
        evidence_class="CONFIRMED",
        playback_relevance="DIRECT_FAILURE_PATH",
        explanation=(
            "A zone member's AP sync element exceeded its internal lag boundary and "
            "started reconnecting to the master. The marker proves clock divergence, "
            "not whether the master, transport or member initiated it."
        ),
        recommendation=(
            "Read the complete zone from every reachable member and preserve per-device "
            "state; do not report group recovery from one coordinator response."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*APSyncElement:ERROR\]Sync Element too far behind\. "
            r"Breaking down and reconnecting to master \d+(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="ZONE_SLAVE_PLAYBACK_FAILURE",
        health_plane="MULTIROOM_PLAYBACK",
        severity="ERROR",
        evidence_class="CONFIRMED",
        playback_relevance="DIRECT_FAILURE_PATH",
        explanation=(
            "APServer emitted ERROR_SLAVE_PLAYBACK_FAILURE for a zone-member session. "
            "The marker proves member playback failure but not its upstream cause."
        ),
        recommendation=(
            "Treat the member as degraded and reconcile distributed /getZone and playback "
            "readback before offering a bounded rejoin."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*APAudioControl:INFO\].*"
            r"\bERROR_SLAVE_PLAYBACK_FAILURE\b"
        ),
    ),
    NativeLogSignature(
        code="BMX_REPORTING_CONNECT_FAILED",
        health_plane="REPORTING",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "STSCertified completed a BMX reporting request with transport response 0. "
            "Reporting health is independent from audible playback health."
        ),
        recommendation="Correlate with provider, peer and direct-radio reachability; do not replay audio.",
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*BMX:INFO\]ReportCB: BMXReporting"
            r"\( id: \d+, resp: 0(?:,|\s)"
        ),
    ),
    NativeLogSignature(
        code="MARGE_ADD_RECENT_RESPONSE_REJECTED",
        health_plane="LISTENING_HISTORY",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "BoseApp rejected an AddRecent response even though the HTTP status was 200. "
            "All retained paired examples contain the obsolete plural empty <recents/> "
            "response; this is a listening-history contract failure, not playback failure."
        ),
        recommendation=(
            "Verify the singular POST /recent contract returns HTTP 201 and a singular "
            "<recent> document. Do not restart or replay audio from this marker."
        ),
        pattern=_rx(
            r"\bBoseApp\[\d+\].*MargeClient:ERROR\]"
            r"AddRecentCB Failed with status=200(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="BMX_SERVICE_DISCOVERY_CURL7",
        health_plane="PROVIDER_CONTROL",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "BMX service discovery could not connect to its HTTP endpoint (libcurl result 7). "
            "This proves a connection failure, not whether Wi-Fi, routing, the server or another "
            "network layer initiated it."
        ),
        recommendation="Use peer/provider comparison and direct readback before classifying a radio path as stalled.",
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*BMX:INFO\]GetServicesCB, curl error "
            r"\(7\) getting service info, try again in 60 seconds\b"
        ),
    ),
    NativeLogSignature(
        code="WALL_CLOCK_DNS_RESOLUTION_FAILED",
        health_plane="WALL_CLOCK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer could not resolve the selected NTP server hostname. This establishes "
            "failure of that NTP lookup only; the state of other DNS queries, the LAN link "
            "and Internet reachability remains unknown. Wall-clock synchronization is "
            "separate from media playback."
        ),
        recommendation=(
            "Correlate with explicit NTP status and independent link/DNS evidence. Keep clock, "
            "provider and playback health separate; never restart playback from this marker alone."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*NTPClient:WARNING\]Unable to resolve NTP Server\b"
        ),
    ),
    NativeLogSignature(
        code="WALL_CLOCK_NTP_SOCKET_UNAVAILABLE",
        health_plane="WALL_CLOCK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer's NTP client attempted its send or receive step without an open "
            "socket. This establishes a failed wall-clock synchronization attempt, not "
            "why the socket was absent and not a media, Bose-zone-clock or AirPlay-PTP "
            "failure. In the retained Sideboard archive both markers are downstream of "
            "the explicit NTP hostname-resolution failure."
        ),
        recommendation=(
            "Coalesce with adjacent NTP lookup, ping and status markers. Do not treat the "
            "send and receive lines as two independent outages and do not restart playback."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*NTPClient:(?:WARNING\]Failed to send - socket not set|"
            r"ERROR\]ReceiveHeader failed - socket not set!)(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="WALL_CLOCK_NTP_RESPONSE_TIMEOUT",
        health_plane="WALL_CLOCK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer's BNTP ping did not receive an accepted response before its timeout. "
            "This establishes a failed wall-clock synchronization attempt, but not the "
            "transport cause and not a media, SoundTouch-zone-clock or AirPlay-PTP failure."
        ),
        recommendation=(
            "Keep with the surrounding NTP retry/server-rotation evidence. Do not infer "
            "radio reachability or restart playback from this marker."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*NTPClient:ERROR\]"
            r"Timeout or other such error\.(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="WALL_CLOCK_NTP_SYNC_LOST",
        health_plane="WALL_CLOCK",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer published wall-clock NTP status 0 (NO_SYNC) to its registered clients. "
            "This confirms loss of the Bose NTP synchronization state at that point, but does "
            "not establish its cause or a failure of playback, Bose-zone clocking or AirPlay PTP."
        ),
        recommendation=(
            "Keep the clock configuration and visible-clock result separate. Correlate with "
            "timeout, lookup and link evidence; do not restart playback or the radio."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*NTPServer:INFO\]NTPStatusChanged 0\s*,\s*"
            r"Number of Clients:\s*\d+(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="WALL_CLOCK_NTP_SYNC_RESTORED",
        health_plane="WALL_CLOCK",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "APServer published wall-clock NTP status 1 (NTP_SYNC) to its registered clients. "
            "This confirms restoration of the Bose wall-clock synchronization state, not "
            "Bose-zone clock lock, AirPlay PTP lock or audible playback."
        ),
        recommendation=(
            "Record wall-clock recovery independently. A configured standby clock can still "
            "require visual confirmation; no playback action follows from this marker."
        ),
        pattern=_rx(
            r"\bAPServer\[\d+\].*NTPServer:INFO\]NTPStatusChanged 1\s*,\s*"
            r"Number of Clients:\s*\d+(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="SPOTIFY_VOLUME_STATUS_PROPAGATED",
        health_plane="EXTERNAL_MEDIA_CONTROL",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "STSCertified propagated a radio volume update through a Spotify state "
            "object. Although the firmware logs this callback at WARNING level, "
            "the analyzed handler only records the value and returns success."
        ),
        recommendation=(
            "Treat as ordinary volume-state fan-out. Use /volume readback for the actual "
            "radio state; do not diagnose Spotify, playback or audio failure from this line."
        ),
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*SpotifyStateTop:WARNING\]"
            r"HandleVolumeStatus\(vol:\d+\)(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="SPOTIFY_EVENT_PUMP_CADENCE_WARNING",
        health_plane="EXTERNAL_MEDIA_CONTROL",
        severity="WARNING",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "Spotify's embedded SDK reported that 100 event-pump calls exceeded its "
            "expected cadence. In the retained long-run capture the warning repeated "
            "throughout confirmed local-radio PLAYING; it does not establish CPU "
            "starvation, a Spotify session fault or an audible playback failure."
        ),
        recommendation=(
            "Coalesce as optional Spotify-plane scheduling context. Correlate an unusual "
            "duration with independent resource and playback evidence; never restart a "
            "process, the radio or playback from this marker alone."
        ),
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*SpotifyLibrary:INFO\]"
            r"SpotifyDebugMessage: numCalls \d+ W SpPumpEvents\(\) is called too slowly: "
            r"\d+ ms for 100 calls(?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="SPOTIFY_GROUP_STATE_LOGGING_FALSE_POSITIVE",
        health_plane="SPOTIFY_GROUP_ADVERTISEMENT",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "Firmware 27.0.6 logs accepted Spotify group states 0 and 1 as "
            "unrecognized after applying them. Static control flow calls "
            "SpSetDeviceIsGroup for both values before falling through to this log."
        ),
        recommendation=(
            "Treat as group-transition context. Verify /getZone and current service state; "
            "do not infer a Spotify or mDNS outage and do not recover automatically."
        ),
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*SpotifyLibraryInterface:ERROR\]"
            r"SetGroupStatusAction: Unrecognized groupState received: [01](?:\s|$)"
        ),
    ),
    NativeLogSignature(
        code="SPOTIFY_ACCOUNT_ABSENT_ON_NETWORK_EVENT",
        health_plane="SPOTIFY_ACCOUNT",
        severity="INFO",
        evidence_class="CONFIRMED",
        playback_relevance="NONE_ESTABLISHED",
        explanation=(
            "SpotifyController had no account ID while handling a network-status event. "
            "This proves only that account-scoped handling was skipped for that event; "
            "it does not test local Zeroconf/mDNS publication or audible playback."
        ),
        recommendation=(
            "Keep as account-plane context. Escalate only when an account is expected and "
            "authoritative source or account readback independently shows a failure."
        ),
        pattern=_rx(
            r"\bSTSCertified\[\d+\].*SpotifyController:ERROR\]GetAccount: "
            r"HandleNetworkStatusEvent: empty accountId specified(?:\s|$)"
        ),
    ),
)

_SIGNATURE_BY_CODE = {signature.code: signature for signature in _SIGNATURES}
KNOWN_NATIVE_LOG_CODES = frozenset(_SIGNATURE_BY_CODE)

_SOURCE_DEACTIVATE_ACK = _rx(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SOURCE_DEACTIVATE_ACK\)"
)
_SOURCE_ACTIVATE_ACK = _rx(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SOURCE_ACTIVATE_ACK\)"
)
_SETUP_LANGUAGE_ZERO = _rx(
    r"\bBoseApp\[\d+\].*CSysCtlrHsm:INFO\]NeedsToBeSetup::\. lang=0\b"
)
_POWER_WAKE_ENTERED_SETUP = _rx(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_KEY_POWER\).*"
    r"ChangeState\(Standby >> Setup\)"
)
_BMX_SELECT_INACTIVE = _rx(
    r"\bSTSCertified\[\d+\].*BMX\(\): HandleSelectContentItem\(\) >> Inactive\b"
)
_BMX_DEACTIVATE_INACTIVE = _rx(
    r"\bSTSCertified\[\d+\].*BMX\(\): HandleDeactivateRequest\(\) >> Inactive\b"
)
_BMX_ACTIVATE_NO_VALID_REQUEST = _rx(
    r"\bSTSCertified\[\d+\].*BMX:INFO\]"
    r"HandleActivateRequest \[LOGGED_IN\], no valid request\b"
)
_NETWORK_LINK_DOWN = _rx(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Link state is 02(?:\s|$)"
)
_NETWORK_IP_DELETED = _rx(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Callback: delete IP address\s+\S+"
)
_NETWORK_LINK_UP = _rx(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Link state is 06(?:\s|$)"
)
_NETWORK_IP_ADDED = _rx(
    r"\bNetManager\[\d+\].*NetworkStatus:INFO\]Callback: new IP address\s+\S+"
)
_SYSTEM_NETWORK_UP = _rx(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SYSTEM_NETWORK_UP\)"
)
_LOW_POWER_ENTERED = _rx(
    r"\bBoseApp\[\d+\].*SysCtlr: HandleMessage\(EVT_SYSTEM_HOLD_CTRLKEY_TO_LOWPOWER\).*"
    r"ChangeState\(On >> LoPwrStandby\)"
)
_NETWORK_REMOVE_ETH0 = _rx(r"\bnetwork\.sh: remove eth0(?:\s|$)")
_NETWORK_IFDOWN_ETH0 = _rx(r"\bnetwork\.sh: ifdown eth0(?:\s|$)")
_ZONE_MASTER_PACKET_DROPPED = _rx(
    r"\bAPServer\[\d+\].*MasterClientLow:WARNING\]Previous packet dropped, "
    r"don't use refinement\b"
)
_ZONE_CLOCK_SYNC_FAILED = _rx(
    r"\bAPServer\[\d+\].*ClockSyncController:INFO\]PingReturned:.*\bsuccess: 0(?:\s|$)"
)
_ZONE_DECODED_BUFFER_LOW = _rx(
    r"\bAPServer\[\d+\].*RBDecodedBehavior:INFO\]"
    r"FrameRead: sending BufferingLow:"
)
_ZONE_BUFFER_UNDERRUN = _rx(
    r"\bAPServer\[\d+\].*AP-STATE-MACHINE:INFO\]\s*"
    r"convert to STMEvtBufferUnderrun(?:\s|$)"
)
_APSERVER_PID = _rx(r"\bAPServer\[(\d+)\]")
_SHEPHERD_REAP_CHILD = _rx(
    r"\bshepherdd\[(\d+)\].*Shepherd:WARNING\]ReapChild: "
    r"([A-Za-z0-9._-]+) is gone - .+"
)
_SHEPHERD_RECOVER_RESTART = _rx(
    r"\bshepherdd\[(\d+)\].*Shepherd:WARNING\]RecoverRestart: "
    r"Will restart ([A-Za-z0-9._-]+)(?:\s|$)"
)
_UPNP_MEDIA_RENDERER_AVAILABILITY = _rx(
    r"\bSTSCertified\[\d+\].*MediaRenderer:INFO\]"
    r"MediaRendererLogHandler: Set Media Renderer Availability = "
    r"(unavailable|available) for ip (\S+)(?:\s|$)"
)
_CLI_TELNET_RECEIVED_EOS = _rx(
    r"\bCLIServer\[(\d+)\].*\[\((\d+)\):Network:INFO\]"
    r"Received EOS \(fd (\d+)\)(?:\s|$)"
)
_CLI_TELNET_READ_FAILED = _rx(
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


def _terminal_chains(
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


def _iot_registration_cycles(positions: dict[str, list[int]]) -> int:
    key_failures = positions.get("IOT_STORED_KEY_DECRYPT_FAILED", [])
    return sum(
        1
        for pdo in positions.get("IOT_CONFIGURATION_PDO_LIFECYCLE_MISS", [])
        if _next_position(key_failures, pdo, 5) is not None
    )


def _source_selection_transitions(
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


def _setup_request_loss_sequences(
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


def _intentional_low_power_network_teardowns(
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


def _normal_network_reconnects(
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


def _zone_member_clock_buffer_failures(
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


def _supervised_daemon_restart_requests(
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


def _cli_telnet_session_eos_sequences(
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


def _signal_count(signal: dict[str, object]) -> int:
    value = signal.get("count")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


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


def analyze_native_log_lines(
    lines: Iterable[str],
    *,
    max_lines: int = MAX_NATIVE_LOG_LINES,
    max_characters: int = MAX_NATIVE_LOG_CHARACTERS,
) -> dict[str, object]:
    """Classify an iterable without returning its raw or redacted text."""

    if max_lines <= 0 or max_characters <= 0:
        raise ValueError("native log limits must be positive")
    positions: dict[str, list[int]] = {signature.code: [] for signature in _SIGNATURES}
    source_deactivate_acks: list[int] = []
    source_activate_acks: list[int] = []
    setup_language_zero: list[int] = []
    power_wake_setup: list[int] = []
    bmx_select_inactive: list[int] = []
    bmx_deactivate_inactive: list[int] = []
    bmx_activate_no_request: list[int] = []
    network_link_downs: list[int] = []
    network_deleted_ips: list[int] = []
    network_link_ups: list[int] = []
    network_added_ips: list[int] = []
    system_network_ups: list[int] = []
    low_power_enters: list[int] = []
    network_remove_eth0: list[int] = []
    network_ifdown_eth0: list[int] = []
    zone_master_packet_drops: list[int] = []
    zone_clock_sync_failures: list[int] = []
    zone_decoded_buffer_lows: list[int] = []
    zone_buffer_underruns: list[int] = []
    apserver_pids: dict[int, str] = {}
    shepherd_reaped_daemons: list[tuple[int, str, str]] = []
    shepherd_restart_requests: list[tuple[int, str, str]] = []
    upnp_renderer_availability: list[tuple[int, str, str]] = []
    cli_telnet_end_of_stream: list[tuple[int, str, str, str]] = []
    cli_telnet_failed_reads: list[tuple[int, str, str]] = []
    total_characters = 0
    total_lines = 0
    matched_lines = 0
    for total_lines, raw_line in enumerate(lines, start=1):
        if total_lines > max_lines:
            raise NativeLogLimitError("native log exceeds the configured line limit")
        line = str(raw_line).rstrip("\r\n")
        if len(line) > MAX_NATIVE_LOG_LINE_CHARACTERS:
            raise NativeLogLimitError("native log contains an oversized line")
        total_characters += len(line) + 1
        if total_characters > max_characters:
            raise NativeLogLimitError("native log exceeds the configured character limit")
        apserver_pid = _APSERVER_PID.search(line)
        if apserver_pid is not None:
            apserver_pids[total_lines] = apserver_pid.group(1)
        matched = False
        shepherd_reap = _SHEPHERD_REAP_CHILD.search(line)
        if shepherd_reap is not None and shepherd_reap.group(2) in _SHEPHERD_27_0_6_DAEMONS:
            shepherd_reaped_daemons.append(
                (total_lines, shepherd_reap.group(1), shepherd_reap.group(2))
            )
            matched = True
        shepherd_restart = _SHEPHERD_RECOVER_RESTART.search(line)
        if (
            shepherd_restart is not None
            and shepherd_restart.group(2) in _SHEPHERD_27_0_6_DAEMONS
        ):
            shepherd_restart_requests.append(
                (total_lines, shepherd_restart.group(1), shepherd_restart.group(2))
            )
            matched = True
        renderer_availability = _UPNP_MEDIA_RENDERER_AVAILABILITY.search(line)
        if renderer_availability is not None:
            upnp_renderer_availability.append(
                (
                    total_lines,
                    renderer_availability.group(1),
                    renderer_availability.group(2),
                )
            )
            matched = True
        cli_eos = _CLI_TELNET_RECEIVED_EOS.search(line)
        if cli_eos is not None:
            cli_telnet_end_of_stream.append(
                (total_lines, cli_eos.group(1), cli_eos.group(2), cli_eos.group(3))
            )
        cli_failed_read = _CLI_TELNET_READ_FAILED.search(line)
        if cli_failed_read is not None:
            cli_telnet_failed_reads.append(
                (total_lines, cli_failed_read.group(1), cli_failed_read.group(2))
            )
        for signature in _SIGNATURES:
            if signature.pattern.search(line):
                positions[signature.code].append(total_lines)
                matched = True
        if _SOURCE_DEACTIVATE_ACK.search(line):
            source_deactivate_acks.append(total_lines)
            matched = True
        if _SOURCE_ACTIVATE_ACK.search(line):
            source_activate_acks.append(total_lines)
            matched = True
        if _SETUP_LANGUAGE_ZERO.search(line):
            setup_language_zero.append(total_lines)
            matched = True
        if _POWER_WAKE_ENTERED_SETUP.search(line):
            power_wake_setup.append(total_lines)
            matched = True
        if _BMX_SELECT_INACTIVE.search(line):
            bmx_select_inactive.append(total_lines)
            matched = True
        if _BMX_DEACTIVATE_INACTIVE.search(line):
            bmx_deactivate_inactive.append(total_lines)
            matched = True
        if _BMX_ACTIVATE_NO_VALID_REQUEST.search(line):
            bmx_activate_no_request.append(total_lines)
            matched = True
        if _NETWORK_LINK_DOWN.search(line):
            network_link_downs.append(total_lines)
            matched = True
        if _NETWORK_IP_DELETED.search(line):
            network_deleted_ips.append(total_lines)
            matched = True
        if _NETWORK_LINK_UP.search(line):
            network_link_ups.append(total_lines)
            matched = True
        if _NETWORK_IP_ADDED.search(line):
            network_added_ips.append(total_lines)
            matched = True
        if _SYSTEM_NETWORK_UP.search(line):
            system_network_ups.append(total_lines)
            matched = True
        if _LOW_POWER_ENTERED.search(line):
            low_power_enters.append(total_lines)
            matched = True
        if _NETWORK_REMOVE_ETH0.search(line):
            network_remove_eth0.append(total_lines)
            matched = True
        if _NETWORK_IFDOWN_ETH0.search(line):
            network_ifdown_eth0.append(total_lines)
            matched = True
        if _ZONE_MASTER_PACKET_DROPPED.search(line):
            zone_master_packet_drops.append(total_lines)
            matched = True
        if _ZONE_CLOCK_SYNC_FAILED.search(line):
            zone_clock_sync_failures.append(total_lines)
            matched = True
        if _ZONE_DECODED_BUFFER_LOW.search(line):
            zone_decoded_buffer_lows.append(total_lines)
            matched = True
        if _ZONE_BUFFER_UNDERRUN.search(line):
            zone_buffer_underruns.append(total_lines)
            matched = True
        if matched:
            matched_lines += 1

    signals: list[dict[str, object]] = []
    for signature in _SIGNATURES:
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

    terminal_chains = _terminal_chains(
        positions,
        apserver_pids,
        [
            line_number
            for line_number, _shepherd_pid, daemon in shepherd_reaped_daemons
            if daemon == "APServer"
        ],
    )
    registration_cycles = _iot_registration_cycles(positions)
    registration_exhaustions = len(
        positions.get("IOT_DEVICE_REGISTRATION_EXHAUSTED", [])
    )
    source_transitions = _source_selection_transitions(
        positions,
        source_deactivate_acks,
        source_activate_acks,
    )
    setup_request_losses = _setup_request_loss_sequences(
        setup_language_zero,
        power_wake_setup,
        bmx_select_inactive,
        bmx_deactivate_inactive,
        bmx_activate_no_request,
    )
    intentional_low_power_teardowns = _intentional_low_power_network_teardowns(
        low_power_enters,
        network_link_downs,
        network_deleted_ips,
        network_remove_eth0,
        network_ifdown_eth0,
    )
    normal_network_reconnects = _normal_network_reconnects(
        network_link_downs,
        network_deleted_ips,
        network_link_ups,
        network_added_ips,
        system_network_ups,
        intentional_low_power_teardowns,
    )
    zone_member_failures = _zone_member_clock_buffer_failures(
        zone_master_packet_drops,
        zone_clock_sync_failures,
        zone_decoded_buffer_lows,
        zone_buffer_underruns,
        positions,
        apserver_pids,
    )
    supervised_daemon_restarts = _supervised_daemon_restart_requests(
        shepherd_reaped_daemons,
        shepherd_restart_requests,
    )
    cli_telnet_session_eos = _cli_telnet_session_eos_sequences(
        cli_telnet_end_of_stream,
        cli_telnet_failed_reads,
    )
    # These exact lines have no standalone meaning in this classifier. Count
    # them only after the same-process/same-thread ordered pair is established.
    matched_lines += 2 * len(cli_telnet_session_eos)
    optional_count = sum(
        _signal_count(signal)
        for signal in signals
        if signal["health_plane"] in _OPTIONAL_HEALTH_PLANES
    )
    optional_degradation_count = sum(
        len(positions[code]) for code in _OPTIONAL_DEGRADATION_CODES
    )
    context_count = sum(
        _signal_count(signal)
        for signal in signals
        if signal["playback_relevance"] == "NONE_ESTABLISHED"
        and signal["code"] not in _OPTIONAL_DEGRADATION_CODES
    ) + len(cli_telnet_session_eos)
    network_or_provider_count = sum(
        len(positions[code]) for code in _NETWORK_OR_PROVIDER_CODES
    )
    provider_connect_failure_count = sum(
        len(positions[code]) for code in _PROVIDER_CONNECT_FAILURE_CODES
    )
    wall_clock_count = sum(len(positions[code]) for code in _WALL_CLOCK_CODES)
    wall_clock_failure_count = sum(
        len(positions[code]) for code in _WALL_CLOCK_FAILURE_CODES
    )
    playback_count = sum(
        _signal_count(signal)
        for signal in signals
        if signal["playback_relevance"] != "NONE_ESTABLISHED"
    )
    return {
        "schema": "basswiesn-native-log-analysis-v1",
        "input": {
            "lines": total_lines,
            "characters": total_characters,
            "matched_lines": matched_lines,
            "raw_evidence_included": False,
            "input_scope": "provided_lines_only",
            "complete_supplied_input": True,
            "counts_are": "captured_sample_not_device_lifetime",
        },
        "signals": signals,
        "derived": {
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
                upnp_renderer_availability
            ),
        },
        "health_separation": {
            "optional_plane_markers": optional_count,
            "optional_plane_degradation_markers": optional_degradation_count,
            "diagnostic_context_markers": context_count,
            "network_or_provider_markers": network_or_provider_count,
            "provider_connect_failure_markers": provider_connect_failure_count,
            "wall_clock_markers": wall_clock_count,
            "wall_clock_failure_markers": wall_clock_failure_count,
            "playback_or_timing_markers": playback_count,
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
    sequences = 0
    setup_losses = 0
    reconnects = 0
    low_power_teardowns = 0
    zone_member_failures = 0
    supervised_daemon_restarts = 0
    cli_telnet_session_eos = 0
    if isinstance(derived, dict) and isinstance(derived.get("live_stream_terminal_sequences"), list):
        sequences = len(derived["live_stream_terminal_sequences"])
    if isinstance(derived, dict) and isinstance(derived.get("setup_incomplete_request_loss_sequences"), list):
        setup_losses = len(derived["setup_incomplete_request_loss_sequences"])
    if isinstance(derived, dict) and isinstance(derived.get("normal_network_reconnect_sequences"), list):
        reconnects = len(derived["normal_network_reconnect_sequences"])
    if isinstance(derived, dict) and isinstance(
        derived.get("intentional_low_power_network_teardown_sequences"), list
    ):
        low_power_teardowns = len(derived["intentional_low_power_network_teardown_sequences"])
    if isinstance(derived, dict) and isinstance(
        derived.get("zone_member_clock_buffer_failure_sequences"), list
    ):
        zone_member_failures = len(derived["zone_member_clock_buffer_failure_sequences"])
    if isinstance(derived, dict) and isinstance(
        derived.get("supervised_daemon_restart_requests"), list
    ):
        supervised_daemon_restarts = len(derived["supervised_daemon_restart_requests"])
    if isinstance(derived, dict) and isinstance(
        derived.get("cli_telnet_session_eos_sequences"), list
    ):
        cli_telnet_session_eos = len(derived["cli_telnet_session_eos_sequences"])
    return (
        f"native log: {signal_count} known signature(s), {matched} matched line(s), "
        f"{sequences} terminal playback sequence(s), {setup_losses} setup request-loss sequence(s); "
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
    terminal_sequences = 0
    setup_request_loss_sequences = 0
    setup_failed_attempts = 0
    normal_network_reconnect_sequences = 0
    intentional_low_power_network_teardown_sequences = 0
    zone_member_clock_buffer_failure_sequences = 0
    supervised_daemon_restart_requests = 0
    cli_telnet_session_eos_sequences = 0
    truncated = False
    for index, raw in enumerate(payloads, start=1):
        if index > max_payloads:
            truncated = True
            break
        if not isinstance(raw, str) or len(raw) > max_payload_characters:
            ignored_payloads += 1
            continue
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            ignored_payloads += 1
            continue
        if not isinstance(parsed, dict) or parsed.get("schema") != "basswiesn-native-log-analysis-v1":
            ignored_payloads += 1
            continue
        signals = parsed.get("signals")
        if not isinstance(signals, list) or len(signals) > len(KNOWN_NATIVE_LOG_CODES):
            ignored_payloads += 1
            continue
        per_payload: dict[str, int] = {}
        for item in signals:
            if not isinstance(item, dict):
                continue
            code = item.get("code")
            count = item.get("count")
            if (
                isinstance(code, str)
                and code in KNOWN_NATIVE_LOG_CODES
                and isinstance(count, int)
                and not isinstance(count, bool)
                and 0 < count <= MAX_NATIVE_LOG_LINES
            ):
                per_payload[code] = max(per_payload.get(code, 0), count)
        for code, count in per_payload.items():
            totals[code] += count
        derived = parsed.get("derived")
        if isinstance(derived, dict):
            chains = derived.get("live_stream_terminal_sequences")
            if isinstance(chains, list) and len(chains) <= 64:
                terminal_sequences += sum(
                    1 for item in chains
                    if isinstance(item, dict) and item.get("code") == "LIVE_STREAM_TERMINAL_SEQUENCE"
                )
            setup_losses = derived.get("setup_incomplete_request_loss_sequences")
            if isinstance(setup_losses, list) and len(setup_losses) <= 64:
                for item in setup_losses:
                    if not isinstance(item, dict) or item.get("code") != "SETUP_INCOMPLETE_SELECTION_REQUEST_LOSS":
                        continue
                    attempts = item.get("failed_selection_attempts")
                    if not isinstance(attempts, int) or isinstance(attempts, bool) or not 0 < attempts <= 256:
                        continue
                    setup_request_loss_sequences += 1
                    setup_failed_attempts += attempts
            reconnects = derived.get("normal_network_reconnect_sequences")
            if isinstance(reconnects, list) and len(reconnects) <= 64:
                normal_network_reconnect_sequences += sum(
                    1
                    for item in reconnects
                    if isinstance(item, dict)
                    and item.get("code") == "NORMAL_NETWORK_RECONNECT_OBSERVED"
                    and item.get("network_path_stalled") == "NOT_ESTABLISHED"
                )
            low_power_teardowns = derived.get(
                "intentional_low_power_network_teardown_sequences"
            )
            if isinstance(low_power_teardowns, list) and len(low_power_teardowns) <= 64:
                intentional_low_power_network_teardown_sequences += sum(
                    1
                    for item in low_power_teardowns
                    if isinstance(item, dict)
                    and item.get("code")
                    == "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED"
                    and item.get("network_path_stalled") == "NOT_ESTABLISHED"
                )
            zone_failures = derived.get("zone_member_clock_buffer_failure_sequences")
            if isinstance(zone_failures, list) and len(zone_failures) <= 64:
                zone_member_clock_buffer_failure_sequences += sum(
                    1
                    for item in zone_failures
                    if isinstance(item, dict)
                    and item.get("code") == "ZONE_MEMBER_CLOCK_BUFFER_FAILURE_SEQUENCE"
                    and item.get("upstream_cause") == "UNKNOWN"
                )
            supervised_restarts = derived.get("supervised_daemon_restart_requests")
            if isinstance(supervised_restarts, list) and len(supervised_restarts) <= 64:
                supervised_daemon_restart_requests += sum(
                    1
                    for item in supervised_restarts
                    if isinstance(item, dict)
                    and item.get("code") == "SUPERVISED_DAEMON_RESTART_REQUESTED"
                    and item.get("daemon") in _SHEPHERD_27_0_6_DAEMONS
                    and item.get("component_generation_boundary") is True
                    and item.get("radio_reboot_established") == "NOT_ESTABLISHED"
                )
            cli_session_ends = derived.get("cli_telnet_session_eos_sequences")
            if isinstance(cli_session_ends, list) and len(cli_session_ends) <= 64:
                cli_telnet_session_eos_sequences += sum(
                    1
                    for item in cli_session_ends
                    if isinstance(item, dict)
                    and item.get("code") == "CLI_TELNET_SESSION_EOS_OBSERVED"
                    and item.get("command_outcome") == "UNKNOWN"
                    and item.get("radio_failure_established") is False
                )
        analysis_events += 1

    by_code: list[dict[str, object]] = []
    for signature in _SIGNATURES:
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
    optional_markers = sum(
        totals[signature.code]
        for signature in _SIGNATURES
        if signature.health_plane in _OPTIONAL_HEALTH_PLANES
    )
    optional_degradation_markers = sum(
        totals[code] for code in _OPTIONAL_DEGRADATION_CODES
    )
    context_markers = sum(
        totals[signature.code]
        for signature in _SIGNATURES
        if signature.playback_relevance == "NONE_ESTABLISHED"
        and signature.code not in _OPTIONAL_DEGRADATION_CODES
    ) + cli_telnet_session_eos_sequences
    network_or_provider_markers = sum(
        totals[code] for code in _NETWORK_OR_PROVIDER_CODES
    )
    provider_connect_failure_markers = sum(
        totals[code] for code in _PROVIDER_CONNECT_FAILURE_CODES
    )
    wall_clock_markers = sum(totals[code] for code in _WALL_CLOCK_CODES)
    wall_clock_failure_markers = sum(
        totals[code] for code in _WALL_CLOCK_FAILURE_CODES
    )
    playback_markers = sum(
        totals[signature.code]
        for signature in _SIGNATURES
        if signature.playback_relevance != "NONE_ESTABLISHED"
    )
    if zone_member_clock_buffer_failure_sequences:
        status = "ZONE_MEMBER_CLOCK_BUFFER_FAILURE_OBSERVED"
    elif terminal_sequences:
        status = "TERMINAL_PLAYBACK_SEQUENCE_OBSERVED"
    elif setup_request_loss_sequences:
        status = "SETUP_INCOMPLETE_REQUEST_LOSS_OBSERVED"
    elif supervised_daemon_restart_requests:
        status = "SUPERVISED_DAEMON_RESTART_REQUESTED"
    elif totals["AUDIO_SYNCHRONIZATION_DISTURBANCE"]:
        status = "AUDIO_TIMING_EVIDENCE_OBSERVED"
    elif playback_markers:
        status = "PARTIAL_PLAYBACK_MARKERS_OBSERVED"
    elif provider_connect_failure_markers:
        status = "NETWORK_OR_PROVIDER_CONNECT_FAILURE_OBSERVED"
    elif wall_clock_failure_markers:
        status = "WALL_CLOCK_SYNCHRONIZATION_FAILURE_OBSERVED"
    elif optional_degradation_markers:
        status = "OPTIONAL_PLANES_DEGRADED"
    elif normal_network_reconnect_sequences:
        status = "NORMAL_NETWORK_RECONNECT_OBSERVED"
    elif intentional_low_power_network_teardown_sequences:
        status = "INTENTIONAL_LOW_POWER_NETWORK_TEARDOWN_OBSERVED"
    elif context_markers:
        status = "CONTEXT_ONLY_MARKERS_OBSERVED"
    else:
        status = "NO_KNOWN_MARKERS"
    return {
        "status": status,
        "analysis_events": analysis_events,
        "ignored_payloads": ignored_payloads,
        "truncated": truncated,
        "by_code": by_code,
        "terminal_playback_sequences": terminal_sequences,
        "setup_incomplete_request_loss_sequences": setup_request_loss_sequences,
        "setup_failed_selection_attempts": setup_failed_attempts,
        "normal_network_reconnect_sequences": normal_network_reconnect_sequences,
        "intentional_low_power_network_teardown_sequences": (
            intentional_low_power_network_teardown_sequences
        ),
        "zone_member_clock_buffer_failure_sequences": (
            zone_member_clock_buffer_failure_sequences
        ),
        "supervised_daemon_restart_requests": supervised_daemon_restart_requests,
        "cli_telnet_session_eos_sequences": cli_telnet_session_eos_sequences,
        "optional_plane_markers": optional_markers,
        "optional_plane_degradation_markers": optional_degradation_markers,
        "diagnostic_context_markers": context_markers,
        "network_or_provider_markers": network_or_provider_markers,
        "provider_connect_failure_markers": provider_connect_failure_markers,
        "wall_clock_markers": wall_clock_markers,
        "wall_clock_failure_markers": wall_clock_failure_markers,
        "playback_or_timing_markers": playback_markers,
        "counts_are": "captured_samples_not_unique_device_lifetime_events",
        "optional_markers_change_playback_health": False,
        "automatic_action": "NONE",
    }
