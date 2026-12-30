"""Offline evidence from a single radio capture. Never return free-form fields."""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.native_audio_signals import audio_marker, controller_family, native_prefix
from basswiesn.app.services.native_log_analysis import (
    MAX_NATIVE_LOG_LINES,
    MAX_NATIVE_LOG_LINE_CHARACTERS,
    analyze_native_log_lines,
)
from basswiesn.app.services.smart_diagnostics import inspect as inspect_diagnostic
from basswiesn.app.services.wifi_history import summarize_wifi
from basswiesn.app.services.wifi_inspection import descriptor as _enum, interfaces
from basswiesn.app.services.wireless_diagnostics import NETWORK_SIGNALS, NETWORK_STATES
from basswiesn.app.services.zone_buffer_analysis import ZoneBufferAnalysis

MAX_BYTES = 256 * 1024
MAX_EVENTS = 512
Event = dict[str, Any]

# SoundTouchInterface/NetworkService.proto, Updates.proto and ClockSyncMsgDefinitions.proto.
# These are categorical states. Neither the signal index nor the latency delta is a unit.
_CLOCK = ("CHECKING_SYNC", "SYNC_REQUIRED", "SYNC_OK", "COMM_FAILURE")
_FRAME = re.compile(
    r"<(?:updates|networkInfo|connectionStateUpdated|volume|criticalErrorUpdate|powerManagement(?:Response)?)(?=[\s/>])"
)
_STAMP = re.compile(
    r"^\[?([0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?)\]?(?=\s)"
)
_SYSLOG = re.compile(
    r"^((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) {1,2}[0-9]{1,2} "
    r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9])(?=\s)"
)
_AP = re.compile(
    r"\bAPServer\[([0-9]{1,10})\]:\s*(?:\[\([0-9]+\):)?"
    r"([A-Za-z-]+):[A-Z]+\]\s*(.*)"
)
_WPA = re.compile(
    r"\bwpa_supplicant(?:\[[0-9]+\])?:\s*(?:[a-zA-Z0-9_.-]+:\s+)?CTRL-EVENT-"
    r"(DISCONNECTED bssid=\S+ reason=[0-9]+|CONNECTED - Connection to \S+ completed)(?:\s|$)"
)
_LINK = re.compile(
    r"\bNetManager\[[0-9]+\]: (?:\[\([0-9]+\):)?NetworkStatus:INFO\]Link state is (02|06)$"
)
_WIFI_STATE = re.compile(
    r"\bBoseApp\[[0-9]{1,10}\]: (?:\[\([0-9]{1,10}\):)?WebClientTO:INFO\]"
    r"SendConnectionState: Update ([0-8])=([A-Z_]{1,40}) (UP|DOWN) ([0-4])=([A-Z_]{1,30})$"
)
_END = {"NETWORK_WIFI_CONNECTED": "wifi", "PLAYBACK_STABLE": "audio",
        "SYNC_OK": "clock", "RTSP_ACTIVITY": "rtsp"}


def _check_identity(node: Element, identities: set[str]) -> None:
    if identity := node.get("deviceID", "").strip():
        identities.add(identity.upper())
        if len(identities) > 1:
            raise ValueError("MIXED_CAPTURE")


def _network(frame: Element, identities: set[str]) -> list[Event]:
    if frame.tag == "networkInfo":
        for node in frame.iter():
            _check_identity(node, identities)
        return [
            {"code": row.state or "CONNECTION_SAMPLE", "medium": row.medium,
             "signal": row.signal, "up": None, "ambiguous": row.ambiguous}
            for row in interfaces(frame) if row.state or row.signal
        ]
    elif frame.tag == "updates":
        nodes = frame.findall("./connectionStateUpdated")
    elif frame.tag == "connectionStateUpdated":
        nodes = [frame]
    else:
        return []
    events: list[Event] = []
    for node in [frame, *nodes]:
        _check_identity(node, identities)
    for node in nodes:
        state = _enum(node.get("state", ""), NETWORK_STATES)
        signal = _enum(node.get("signal", ""), NETWORK_SIGNALS)
        if state and state.startswith("NETWORK_ETHERNET_"):
            signal = None
        up = {"true": True, "false": False, "1": True, "0": False}.get(node.get("up", ""))
        if state or signal or up is not None:
            events.append({"code": state or "CONNECTION_SAMPLE", "signal": signal, "up": up})
    return events


_FAULT_MESSAGES = {
    "ERROR_AMP_FAULT": "AMPLIFIER_FAULT",
    "ERROR_BATTERY_EXTREME_TEMP": "BATTERY_TEMPERATURE_FAULT",
    "ERROR_BATTERY_PRECHARGE": "BATTERY_PRECHARGE",
    "Precharge": "BATTERY_PRECHARGE",
    "Failed": "BATTERY_FAULT",
    "CannotCharge": "BATTERY_CHARGE_FAILED",
    "TempOutOfRange": "BATTERY_TEMPERATURE_FAULT",
    "VoltageTooHigh": "BATTERY_OVERVOLTAGE",
    "BatteryCommError": "BATTERY_COMM_ERROR",
    "AudioDisabled": "BATTERY_AUDIO_DISABLED",
}


def _output_samples(frame: Element, xml: str, identities: set[str]) -> list[Event]:
    if frame.tag in {"criticalErrorUpdate", "powerManagementResponse", "powerManagement"}:
        _check_identity(frame, identities)
        codes = inspect_diagnostic(xml)["codes"]
        if isinstance(codes, list):
            return [{"code": _FAULT_MESSAGES[code]} for code in codes if code in _FAULT_MESSAGES]
        return []
    if frame.tag == "updates":
        wrappers = frame.findall("volumeUpdated")
        if not wrappers:
            return []
        if len(wrappers) != 1 or len(wrappers[0].findall("volume")) > 1:
            raise ValueError("CONFLICTING_VOLUME")
        _check_identity(wrappers[0], identities)
        volume = wrappers[0].find("volume")
        if volume is None:
            return []
    elif frame.tag == "volume":
        volume = frame
    else:
        return []
    _check_identity(volume, identities)
    rows: list[Event] = []
    # A volume snapshot is not the APControlMsgMuteEvent IPC message.
    # Only the actual level counts here, not the requested target.
    for field in ("muteenabled", "actualvolume"):
        nodes = volume.findall(field)
        if len(nodes) > 1 or (field in volume.attrib and nodes):
            raise ValueError("CONFLICTING_VOLUME")
        if not nodes or len(nodes[0]):
            continue
        value = (nodes[0].text or "").strip()
        if field == "muteenabled" and value in ("true", "false"):
            rows.append({"code": "VOLUME_MUTED" if value == "true" else "VOLUME_UNMUTED"})
        elif field == "actualvolume" and value == "0":
            rows.append({"code": "VOLUME_ZERO"})
    return rows


def inspect(text: str) -> dict[str, Any]:
    """Capped, all-or-nothing analysis. An unknown marker is not a healthy state."""
    if not isinstance(text, str) or len(text) > MAX_BYTES:
        raise ValueError("INVALID_CAPTURE")
    text = text.removeprefix("\ufeff")
    if not text.strip() or "\0" in text or len(text.encode()) > MAX_BYTES:
        raise ValueError("INVALID_CAPTURE")
    lines = text.splitlines()
    if (len(lines) > MAX_NATIVE_LOG_LINES or any(len(line) > MAX_NATIVE_LOG_LINE_CHARACTERS for line in lines)
            or "<!DOCTYPE" in text or "<!ENTITY" in text):
        raise ValueError("INVALID_CAPTURE")
    buffers = ZoneBufferAnalysis()
    unclassified: dict[str, dict[str, int]] = {}
    try:
        events = _samples(lines, text, buffers, unclassified)
    except (ParseError, LookupError):
        raise ValueError("INVALID_XML") from None
    # Retain original positions but only pass short native lines to the existing
    # cross-line classifier. It separates intentional standby from a reconnect.
    native = analyze_native_log_lines(
        line if len(line) <= 1024 and "<" not in line else "" for line in lines
    )
    derived = native["derived"]
    assert isinstance(derived, dict)
    clock = next((e for e in reversed(events) if e["code"] in (
        *_CLOCK, "OUT_OF_SYNC", "NO_MASTER", "ZONE_CLOCK_MASTER_CHANGED",
    )), None)
    wifi = summarize_wifi(events)
    return {
        "events": events,
        "unclassified_controller": unclassified,
        "last_clock": clock,
        "zone_buffer": buffers.report(),
        "wifi_history": wifi,
        "wifi_rejoins": wifi["rejoins"],
        "wifi_losses": wifi["disconnect_reports"],
        "audio_stabilizations": sum(e["code"] == "PLAYBACK_STABLE" and "from_line" in e for e in events),
        "network_reconnections": len(derived["normal_network_reconnect_sequences"]),
        "standby_teardowns": len(derived["intentional_low_power_network_teardown_sequences"]),
        "member_failures": len(derived["zone_member_clock_buffer_failure_sequences"]),
        "group_sync_verified": False,
        "automatic_action": "NONE",
    }


def _time(line: str) -> tuple[str | None, datetime | None]:
    # Preserve the source's precision and timezone. Yearless syslog only supports ordering.
    if match := _STAMP.match(line):
        try:
            return match[1], datetime.fromisoformat(match[1])
        except ValueError:
            pass
    if match := _SYSLOG.match(line):
        return match[1], None
    return None, None


_AUDIO_MARKERS = {
    "APSyncElement": (
        ("Latency Changed during Stable Streaming - PAUSE", "LATENCY_PAUSE"),
        ("Audible Audio Synchronization issue target:", "AUDIO_SYNC_WARNING"),
        ("Sync Element too far behind. Breaking down and reconnecting to master ", "MASTER_RECONNECT"),
        ("PLAYBACK STABLE!", "PLAYBACK_STABLE"),
    ),
    "RBDecodedBehavior": (
        ("FrameRead: sending BufferingLow:", "BUFFER_LOW"),
        ("FrameRead, BUFFER EMPTY, SAMPLES!?!", "BUFFER_EMPTY"),
        ("FrameRead: Going BUFFERED:", "BUFFERED"),
        ("FrameWritten: Going BUFFERED:", "BUFFERED"),
    ),
    "AP-STATE-MACHINE": (("convert to STMEvtBufferUnderrun", "BUFFER_UNDERRUN"),),
    "APAudioControl": (("ElementRequested - PlaybackFailure ERROR_SLAVE_PLAYBACK_FAILURE", "MEMBER_FAILURE"),),
    "ClockSyncController": (("SyncCommFailure :(", "COMM_FAILURE"),),
    "ClockSync": (("OutOfSync!!", "OUT_OF_SYNC"), ("NO CLOCK MASTER", "NO_MASTER")),
}
_AUDIO_START = {"LATENCY_PAUSE", "LATENCY_INCREASE", "AUDIO_SYNC_WARNING",
                "BUFFER_EMPTY", "BUFFER_UNDERRUN", "MASTER_RECONNECT"}
_INCREASE = re.compile(
    r"NODATA \+ OOS -> INCREASE LATENCY delta: ([0-9]{1,20})\s+Current latency after Inc: ([0-9]{1,10})"
)


def _ap_event(component: str, message: str) -> Event | None:
    if component == "APRtspSrc":
        if re.fullmatch(r"Stalled counter = [1-9][0-9]*", message):
            return {"code": "RTSP_STALL"}
        if message == "Reset stalled counter because of activity":
            return {"code": "RTSP_ACTIVITY"}
        if re.fullmatch(r"Stalled > [0-9]+, returning -1", message):
            return {"code": "RTSP_ABORT"}
    if component in {"ClockSync", "ClockSyncClient", "ClockSyncServer", "ClockSyncController"}:
        match = re.fullmatch(
            r"(?:ClockSyncStateUpdate (?:state: )?|SendClockSyncState )([A-Z_]+|[0-3])"
            r"(?: m_masterSetRequest: [01])?", message,
        )
        if match and (clock := _enum(match[1], _CLOCK)):
            return {"code": clock}
        if component == "ClockSyncController" and message.startswith("PingReturned:") and message.endswith("success: 0"):
            return {"code": "CLOCK_PING_FAILED"}
    if component == "APSyncElement" and (match := _INCREASE.fullmatch(message)):
        delta, current = int(match[1]), int(match[2])
        if delta < 2**64 and current < 2**32:
            return {"code": "LATENCY_INCREASE", "delta_raw": str(delta), "latency_raw": str(current)}
    for prefix, code in _AUDIO_MARKERS.get(component, ()):
        if message.startswith(prefix):
            return {"code": code}
    return None


def _samples(
    lines: list[str], text: str, buffers: ZoneBufferAnalysis, unclassified: dict[str, dict[str, int]]
) -> list[Event]:
    identities: set[str] = set()
    events: list[Event] = []
    pid = None
    pending: dict[str, tuple[int, datetime | None]] = {}
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        at, instant = _time(line)
        document = False
        rows: list[Event] = []
        frame = _FRAME.search(line)
        if line.startswith("<") or frame:
            offset = frame.start() if frame and not line.startswith("<") else 0
            try:
                root = parse_xml(line[offset:])
            except ParseError:
                if offset or events:
                    raise
                root = parse_xml(text.strip())
                document = True
            rows = _network(root, identities)
            rows.extend(_output_samples(root, text.strip() if document else line[offset:], identities))
        elif (match := _AP.search(line)) and native_prefix(line[:match.start()]):
            if pid != match[1]:
                pending.pop("audio", None)
                pending.pop("clock", None)
                pending.pop("rtsp", None)
                pid = match[1]
            if match[2] == "APAudioControl" and match[3].startswith(
                ("PipelineStoppedAction:", "ElementRequested - DownloadStarted:")
            ):
                pending.pop("audio", None)
                pending.pop("rtsp", None)
            if event := _ap_event(match[2], match[3]):
                rows.append(event)
            elif marker := audio_marker(line):
                rows.append({"code": marker.code, "format_only": not marker.observed})
            buffers.observe(pid=match[1], component=match[2], message=match[3], line=number,
                            code=rows[0]["code"] if rows else None)
        elif marker := audio_marker(line):
            rows.append({"code": marker.code, "format_only": not marker.observed})
        elif "HandleMessage(EVT_" in line and (family := controller_family(line)):
            # Not a timeline event. A separate cross-line analysis may still
            # recognize this message in context (e.g. intentional standby).
            group = unclassified.setdefault(family, {"count": 0, "first": number, "last": number})
            group["count"] += 1
            group["last"] = number
        elif (update := _WIFI_STATE.search(line)) and native_prefix(line[:update.start()]):
            # The IoT service mirrors this message. Only count the original,
            # and require both enum numbers to agree with their labels.
            if NETWORK_STATES[int(update[1])] == update[2] and NETWORK_SIGNALS[int(update[4])] == update[5]:
                rows.append({"code": update[2], "up": update[3] == "UP",
                             "signal": None if update[2].startswith("NETWORK_ETHERNET_") else update[5]})
        elif (link := _LINK.search(line)) and native_prefix(line[:link.start()]):
            rows.append({"code": "LINK_DOWN" if link[1] == "02" else "LINK_UP"})
        elif (wifi := _WPA.search(line)) and native_prefix(line[:wifi.start()]):
            disconnected = wifi[1].startswith("DISCONNECTED")
            rows.append({"code": "NETWORK_WIFI_DISCONNECTED" if disconnected else "NETWORK_WIFI_CONNECTED"})

        for row in rows:
            code = row["code"]
            if code in {"ZONE_MASTER_MODE", "ZONE_MEMBER_MODE", "ZONE_CLOCK_MASTER_CHANGED"}:
                # Do not attribute a new role's stabilization to the old one.
                pending.pop("clock", None)
                pending.pop("audio", None)
            if code == "NETWORK_WIFI_DISCONNECTED":
                pending.setdefault("wifi", (number, instant))
            elif code in {"NETWORK_WIFI_RADIO_OFF", "NETWORK_ENTERED_AP_MODE", "NETWORK_EXITED_AP_MODE",
                          "NETWORK_UNKNOWN"} and row.get("medium") != "ETHERNET_INTERFACE":
                pending.pop("wifi", None)
            elif code in _AUDIO_START:
                pending.setdefault("audio", (number, instant))
            elif code == "MEMBER_FAILURE":
                pending.pop("audio", None)
            elif code == "RTSP_STALL":
                pending.setdefault("rtsp", (number, instant))
            elif code == "RTSP_ABORT":
                pending.pop("rtsp", None)
            elif code in {"SYNC_REQUIRED", "COMM_FAILURE", "OUT_OF_SYNC"}:
                pending.setdefault("clock", (number, instant))

            end = _END.get(code)
            # Captures show WIFI_CONNECTED together with DOWN. Association
            # alone cannot close a disconnect while the link still reports down.
            if end == "wifi" and row.get("up") is False:
                end = None
            if end and end in pending:
                start_line, start = pending.pop(end)
                if start_line != number:
                    row["from_line"] = start_line
                    if start and instant and start.tzinfo == instant.tzinfo and start < instant:
                        row["marker_gap_seconds"] = (instant - start).total_seconds()
            events.append({"line": number, "at": at, **row})
            if len(events) > MAX_EVENTS:
                raise ValueError("TOO_MANY_EVENTS")
        if document:
            break
    return events
