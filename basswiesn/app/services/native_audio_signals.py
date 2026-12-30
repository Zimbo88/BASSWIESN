"""Passive audio-path and zone evidence shared by both native-log views.

The 27.0.6 APControlMsgMuteEvent has separate usermute and internalmute
fields. Neither an unqualified control request nor a BDSP gain transition
identifies that field. Only retain the distinction where the message does.
"""
from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class AudioMarker:
    code: str
    plane: str
    explanation: str
    # False: a firmware format string only, not a retained hardware sample.
    observed: bool = False
    possible_impact: bool = False


RECOMMENDATIONS = {
    "AUDIO_OUTPUT": "Compare the next mute and volume readback with playback and an actual listening check.",
    "AMPLIFIER": "Check amplifier and power reports separately; do not turn up the volume to diagnose silence.",
    "BATTERY": "Check power and battery fault readback. A power-source change alone is not a failure.",
    "MULTIROOM_CONTROL": "Compare /getZone on all participants. A local mode is not proof of group membership.",
    "MULTIROOM_AUDIO_TIMING": "Check the new clock reference and subsequent sync reports on each member.",
    "PLAYBACK_BUFFER": "Compare adjacent buffer and timing events. A size setting alone is not an underrun.",
}

# All patterns match the *whole* message after a native process header.
# Never interpret a keyword in a stream title, command help or unknown XML.
_HEADER = re.compile(
    r"(?P<process>APServer|BoseApp|BatteryMonitor|LegacyProduct)\[[0-9]{1,10}\]:[ \t]*"
    r"(?:\[\([0-9]{1,10}\):)?(?P<component>[a-zA-Z0-9_-]{1,64}):[A-Z]{1,12}\][ \t]*"
)
_PREFIX = re.compile(
    r"(?:\[?[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9:]{8}(?:\.[0-9]+)?(?:Z|[+-][0-9:]{5})?\]?"
    r"|[A-Z][a-z]{2} {1,2}[0-9]{1,2} [0-9:]{8})(?: [a-zA-Z0-9_.:-]+){0,2} "
)
_INDEX: dict[tuple[str, str], list[tuple[re.Pattern[str], AudioMarker]]] = {}


def _rule(process: str, component: str, pattern: str, marker: AudioMarker) -> AudioMarker:
    # Component "" is used only for distinctive firmware strings with no
    # captured log header. Do not invent a component or a severity for them.
    compiled = re.compile(pattern)
    for owner in process.split():
        _INDEX.setdefault((owner, component), []).append((compiled, marker))
    return marker


_HSM = r"SysCtlr: HandleMessage\({}\)(?: >> [A-Za-z0-9_ >-]+)?"
_CONTROLLER = re.compile(
    r"(SysCtlr|DisplayController|WifiConfig): HandleMessage\(EVT_([A-Z][A-Z0-9_]{0,95})\)"
    r"(?: >> [A-Za-z0-9_-]+(?: > [A-Za-z0-9_-]+)*"
    r"(?: \[ChangeState\([A-Za-z0-9_ >-]+\)(?:, [A-Za-z0-9_-]+\(EXIT\))*\]"
    r" \[[A-Za-z0-9_-]+\((?:ENTER|START)\)(?:, [A-Za-z0-9_-]+\((?:ENTER|START)\))*\])?)?"
)
_FAMILIES = frozenset({"BATTERY", "NETWORK", "SYSTEM", "KEY", "SOURCE", "DISPLAY", "AIRPLAY", "PRESET", "AUDIO"})
_INTERNAL = r"(?:Sending internal {} to ABL @ [0-9]+ sec [0-9]+ usec|APDigitalAudioDeviceAPProductMute {} internal mute)"
_ADDRESS = r"[0-9A-Fa-f:.]{1,45}"
_INT = r"[0-9]{1,10}"
_READ_ERROR = rf"; rc=-?{_INT}, LastError\(\)=-?{_INT}"
_RING_TIME = r"[0-9]+\.[0-9]+"

AUDIO_MARKERS = (
    _rule("APServer LegacyProduct", "", "Sending User Mute",
          AudioMarker("AUDIO_USER_MUTE_MESSAGE", "AUDIO_OUTPUT",
                      "A user-mute message was sent; the log does not include its value or initiator.")),
    _rule("APServer", "", "Sending Internal Mute",
          AudioMarker("AUDIO_INTERNAL_MUTE_MESSAGE", "AUDIO_OUTPUT",
                      "An internal mute message was sent without a direction or confirmed output state.")),
    _rule("APServer", "", _INTERNAL.format("mute", "ENABLING"),
          AudioMarker("AUDIO_INTERNAL_MUTE", "AUDIO_OUTPUT",
                      "The product audio path requested internal mute. This is not a user-mute readback.")),
    _rule("APServer", "", _INTERNAL.format("unmute", "DISABLING"),
          AudioMarker("AUDIO_INTERNAL_UNMUTE", "AUDIO_OUTPUT",
                      "The product audio path requested removal of internal mute; output remains unverified.")),
    _rule("APServer", "APAudioParameterControl", "REQUEST: mute Control val=1",
          AudioMarker("AUDIO_MUTE_REQUESTED", "AUDIO_OUTPUT",
                      "APServer received a mute request. Neither its origin nor success is shown.", observed=True)),
    _rule("APServer", "APAudioParameterControl", "REQUEST: mute Control val=0",
          AudioMarker("AUDIO_UNMUTE_REQUESTED", "AUDIO_OUTPUT",
                      "APServer received an unmute request. This does not establish audible output.", observed=True)),
    _rule("APServer", "APAudioParameterControl", "MuteChanged: 1",
          AudioMarker("AUDIO_MUTE_REPORTED", "AUDIO_OUTPUT",
                      "The audio controller reported mute on; its origin is not specified.", observed=True)),
    _rule("APServer", "APAudioParameterControl", "MuteChanged: 0",
          AudioMarker("AUDIO_UNMUTE_REPORTED", "AUDIO_OUTPUT",
                      "The audio controller reported mute off; other output gates remain independent.", observed=True)),
    _rule("APServer", "BDSP", r"BDSP Mute transition (?:0 to 1|1 to 0) @ [0-9]+\.[0-9]+ sec",
          AudioMarker("AUDIO_DSP_MUTE_TRANSITION", "AUDIO_OUTPUT",
                      "A DSP mute transition occurred. It does not imply a manual mute or an amplifier failure.",
                      observed=True)),
    _rule("APServer", "APDigitalAudioDeviceGeneric", "Enable AmpMute",
          AudioMarker("AMPLIFIER_MUTE_ENABLE", "AMPLIFIER",
                      "The audio path logged Enable AmpMute. This can occur during normal transitions.", observed=True)),
    _rule("APServer", "APDigitalAudioDeviceGeneric", "Disable AmpMute",
          AudioMarker("AMPLIFIER_MUTE_DISABLE", "AMPLIFIER",
                      "The audio path logged Disable AmpMute. This is not an acoustic check.", observed=True)),
    _rule("BoseApp", "HSM", _HSM.format("EVT_HARDWARE_MUTED"),
          AudioMarker("AUDIO_HARDWARE_MUTED", "AUDIO_OUTPUT",
                      "The system controller received a hardware mute event, not a reason for that event.")),
    _rule("BoseApp", "HSM", _HSM.format("EVT_SYSTEM_AMP_FAULT"),
          AudioMarker("AMPLIFIER_FAULT", "AMPLIFIER",
                      "The system controller received an amplifier fault; permanent damage is not established.",
                      possible_impact=True)),
    _rule("APServer", "", r"ALSA PLAYBACK cannot (?:open audio device|set sample format|set sample rate) \([^()]+\)",
          AudioMarker("AUDIO_OUTPUT_INIT_FAILED", "AUDIO_OUTPUT",
                      "APServer could not open or configure its audio playback device.", possible_impact=True)),
    _rule("APServer", "", r"write to audio interface failed \([A-F0-9]+\)\([^()]+\) - avail=[0-9]+ delay=[0-9]+",
          AudioMarker("AUDIO_OUTPUT_WRITE_FAILED", "AUDIO_OUTPUT",
                      "A playback device write failed. This does not identify a permanent fault.", possible_impact=True)),
    _rule("BoseApp", "HSM", _HSM.format("EVT_BATTERY_RUNNING_ON_BATTERY"),
          AudioMarker("BATTERY_POWER_REPORTED", "BATTERY",
                      "The system controller received a battery-power event, not a voltage reading.", observed=True)),
    _rule("BoseApp", "HSM", _HSM.format("EVT_BATTERY_RUNNING_ON_AC_POWER"),
          AudioMarker("AC_POWER_REPORTED", "BATTERY",
                      "The system controller received an external-power event. Charging is not established.", observed=True)),
    _rule("BatteryMonitor", "", "ChargeMonitor::MonitorFaultCodes: state is SmBusCommError",
          AudioMarker("BATTERY_COMM_ERROR", "BATTERY",
                      "The battery monitor reported an SMBus communication error.")),
    _rule("BatteryMonitor", "", "ChargeMonitor::MonitorFaultCodes: state is TemperatureFault; Fault-Code=0x[A-F0-9]{4}",
          AudioMarker("BATTERY_TEMPERATURE_FAULT", "BATTERY",
                      "The battery monitor reported a temperature fault.")),
    _rule("BatteryMonitor", "", "ChargeMonitor::MonitorFaultCodes: state is CriticalFault; Fault-Code=0x[A-F0-9]{4}",
          AudioMarker("BATTERY_FAULT", "BATTERY",
                      "The battery monitor reported a critical fault. This does not establish audio loss.")),
    _rule("BatteryMonitor", "", "ChargeMonitor::MonitorVoltage: state is HighVoltageFault",
          AudioMarker("BATTERY_OVERVOLTAGE", "BATTERY",
                      "The monitor reports its high-voltage fault state, not a measured voltage.")),
    _rule("BatteryMonitor", "", "Failed to read (?:Atmel )?temperature" + _READ_ERROR,
          AudioMarker("BATTERY_TEMPERATURE_UNREADABLE", "BATTERY",
                      "Temperature could not be read. This is not a temperature measurement.")),
    _rule("BatteryMonitor", "", "Failed to read voltage" + _READ_ERROR,
          AudioMarker("BATTERY_VOLTAGE_UNREADABLE", "BATTERY",
                      "The voltage measurement failed. This does not indicate high or low voltage.")),
    _rule("BatteryMonitor", "", "Failed to read RSOC" + _READ_ERROR,
          AudioMarker("BATTERY_CHARGE_UNREADABLE", "BATTERY",
                      "Relative charge could not be read. The battery is not necessarily empty.")),
    _rule("BatteryMonitor", "", "Failed to read manufacturer string" + _READ_ERROR,
          AudioMarker("BATTERY_ID_UNREADABLE", "BATTERY",
                      "Manufacturer lookup failed. No pack identity can be inferred.")),
    _rule("BatteryMonitor", "", "Failed to read fault code" + _READ_ERROR,
          AudioMarker("BATTERY_FAULT_UNREADABLE", "BATTERY",
                      "Fault lookup failed. Neither a fault nor an all-clear is established.")),
    _rule("BatteryMonitor", "", rf"Failed to read DC present level; errno=-?{_INT}",
          AudioMarker("BATTERY_DC_UNREADABLE", "BATTERY",
                      "The external power input could not be read. This does not establish a disconnection.")),
    _rule("APServer", "APZoneControl", "SETZONE: I am master",
          AudioMarker("ZONE_MASTER_MODE", "MULTIROOM_CONTROL",
                      "APServer entered the local master path, possibly without any attached members.", observed=True)),
    _rule("APServer", "APZoneControl",
          rf"SETZONE: Going into slave mode - old control master IP = (?:{_ADDRESS})?, "
          rf"new audio master IP = {_ADDRESS} connTimeout: {_INT}, buffTimeout: {_INT}, ROLE: {_INT}",
          AudioMarker("ZONE_MEMBER_MODE", "MULTIROOM_CONTROL",
                      "APServer began switching to member mode. The join is not verified.", observed=True)),
    _rule("APServer", "APClockSyncClient", "STATE IS SET CLOCK MASTER CHANGED",
          AudioMarker("ZONE_CLOCK_MASTER_CHANGED", "MULTIROOM_AUDIO_TIMING",
                      "The clock reference changed. The previous clock status is no longer sufficient.", observed=True)),
    _rule("APServer", "APLatencyManager",
          rf"First slave joined; (?:ringBufferMinTime={_RING_TIME}|latency={_INT}, RedistributionMode {_INT})",
          AudioMarker("ZONE_FIRST_MEMBER_JOINED", "PLAYBACK_BUFFER",
                      "The latency manager processed a first-member event. This is not a count of joins.")),
    _rule("APServer", "APLatencyManager", rf"Last slave left; ringBufferMinTime={_RING_TIME}",
          AudioMarker("ZONE_LAST_MEMBER_LEFT", "PLAYBACK_BUFFER",
                      "The latency manager processed a last-member event and reported a minimum ring-buffer time.")),
    _rule("APServer", "APAsyncRBDecoded", rf"SetBufferCapSize: {_INT}, minFree: {_INT}",
          AudioMarker("BUFFER_CAPACITY_SET", "PLAYBACK_BUFFER",
                      "The decoded buffer capacity was set; neither occupancy nor audible latency is measured.",
                      observed=True)),
)


def native_prefix(prefix: str) -> bool:
    """Reject log-like text inside a title or a message from another process."""
    return not prefix or _PREFIX.fullmatch(prefix) is not None


def controller_family(line: str) -> str | None:
    """Group unclassified messages without reflecting input data or guessing outcomes."""
    header = _HEADER.search(line)
    if not header or header["process"] != "BoseApp" or header["component"] != "HSM":
        return None
    if not native_prefix(line[:header.start()]):
        return None
    event = _CONTROLLER.fullmatch(line[header.end():].rstrip())
    if not event:
        return None
    if event[1] != "SysCtlr":
        return "DISPLAY_CONTROLLER" if event[1] == "DisplayController" else "WIFI_CONFIG"
    if event[2] == "CURRENT_SOURCE":
        return "SOURCE"
    if event[2] == "NOW_PLAYING_UPDATED":
        return "NOW_PLAYING"
    prefix = event[2].partition("_")[0]
    return prefix if prefix in _FAMILIES else "OTHER"


def audio_marker(line: str) -> AudioMarker | None:
    """Capture only the known marker; the message may contain private endpoints."""
    header = _HEADER.search(line)
    if not header or not native_prefix(line[:header.start()]):
        return None
    message = line[header.end():].rstrip()
    for component in (header["component"], ""):
        for pattern, marker in _INDEX.get((header["process"], component), ()):
            if pattern.fullmatch(message):
                return marker
    return None
