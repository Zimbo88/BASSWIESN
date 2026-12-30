"""Native message catalogue. A match is evidence, never authority to act."""
from __future__ import annotations

from dataclasses import dataclass
import re

from basswiesn.app.services.native_audio_signals import AUDIO_MARKERS, RECOMMENDATIONS
from basswiesn.app.services.radio_signals import REASONS


@dataclass(frozen=True, slots=True)
class NativeLogSignature:
    code: str
    health_plane: str
    severity: str
    evidence_class: str
    playback_relevance: str
    explanation: str
    recommendation: str
    pattern: re.Pattern[str] | None = None


def compile_pattern(value: str) -> re.Pattern[str]:
    return re.compile(value)


# Patterns deliberately include the process and component context.  A generic
# "Connection refused" or "No PDO found" must never be assigned a meaning by
# itself.
SIGNATURES = (
    *(NativeLogSignature(
        code=marker.code, health_plane=marker.plane,
        severity="WARNING" if marker.possible_impact or (
            marker.plane == "BATTERY" and marker.code not in {"BATTERY_POWER_REPORTED", "AC_POWER_REPORTED"}
        ) else "INFO",
        evidence_class="CONFIRMED" if marker.observed else "STRONG EVIDENCE",
        playback_relevance="POSSIBLE_AUDIBLE_IMPACT" if marker.possible_impact else "NONE_ESTABLISHED",
        explanation=marker.explanation, recommendation=RECOMMENDATIONS[marker.plane],
    ) for marker in AUDIO_MARKERS),
    # Internal errorUpdate frames are observed in device logs. Their public
    # event-channel availability is separate and not assumed here. Network and
    # group reports by themselves do not establish a playback failure.
    *(NativeLogSignature(
        code=reason.name, health_plane=reason.plane,
        severity="WARNING", evidence_class="CONFIRMED",
        playback_relevance=("STATE_OBSERVATION" if reason.plane in {
            "PLAYBACK", "PROVIDER_PLAYBACK", "PLAYBACK_BUFFER", "PLAYBACK_DECODER",
        } else "NONE_ESTABLISHED"),
        explanation=f"The receiver reported {reason.number} / {reason.name}.",
        recommendation=reason.recommendation,
    ) for reason in REASONS if reason.number != 1041),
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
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
        pattern=compile_pattern(
            r"\bSTSCertified\[\d+\].*SpotifyController:ERROR\]GetAccount: "
            r"HandleNetworkStatusEvent: empty accountId specified(?:\s|$)"
        ),
    ),
)

SIGNATURE_BY_CODE = {signature.code: signature for signature in SIGNATURES}
KNOWN_NATIVE_LOG_CODES = frozenset(SIGNATURE_BY_CODE)
TEXT_PATTERNS = tuple((s.code, s.pattern) for s in SIGNATURES if s.pattern is not None)
