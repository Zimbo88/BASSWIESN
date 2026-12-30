"""One-shot LAB checks. A paired accessory is not necessarily connected or playing."""
from __future__ import annotations

from xml.etree.ElementTree import Element

from basswiesn.app.services.firmware_audio import bluetooth_status
from basswiesn.app.services.firmware_lab import (
    Reader, Reading, Report, bluetooth, bound_observation, playback_reading,
)
from basswiesn.app.services.provider_registry import RECOMMENDED_SOURCE_TYPES
from basswiesn.app.services.setup_rebuild.profiles.base import DeviceFacts


def _player(node: Element) -> Reading:
    try:
        reading = playback_reading(node)
    except ValueError:
        return Reading(topic="playback", state="UNCONFIRMED")
    status = reading.values["playStatus"]
    if status == "INVALID_PLAY_STATUS" or "playStatus" in node.attrib:
        return Reading(topic="playback", state="UNCONFIRMED")
    return Reading(topic="playback", state="READ_BACK", values={"playStatus": status})


def _bluetooth_hint(status: Reading, player: Reading) -> str:
    link = status.values.get("status")
    state = player.values.get("playStatus")
    if link == "CONNECTED":
        if state == "PLAY_STATE":
            return "btPlaying"
        if state in ("PAUSE_STATE", "STOP_STATE"):
            return "btIdle"
        if state == "BUFFERING_STATE":
            return "btBuffering"
        return "btPlayerMissing"
    if link is None:
        return "btLinkMissing"
    if state == "PLAY_STATE":
        return "btDisagreement"
    return "btNoLink"


def _context(player: Element) -> tuple[object, ...]:
    # Compare peer names in memory, but do not disclose names or account data.
    if any(player.find(name) is not None for name in ("source", "sourceAccount")):
        raise ValueError("AMBIGUOUS_SOURCE")
    return (player.get("source"), player.get("sourceAccount"),
            tuple((s.get("status"), s.get("deviceName")) for s in player.findall("connectionStatusInfo")),
            _player(player).values.get("playStatus"))


async def inspect_bluetooth(client: Reader, facts: DeviceFacts) -> Report:
    """The router checked /info. Bracket the pairing count to detect source/peer switches."""
    identity = facts.device_id
    initial = bound_observation(await client.get_xml("/now_playing"), identity, "nowPlaying")
    count = (await bluetooth(client, facts)).readings[0]
    player = bound_observation(await client.get_xml("/now_playing"), identity, "nowPlaying")
    bound_observation(await client.get_xml("/info"), identity, "info")
    if _context(initial) != _context(player):
        return Report(status="UNCONFIRMED", readings=[Reading(topic="btChanged", state="UNCONFIRMED")])
    source = player.get("source", "")
    if source != "BLUETOOTH":
        recognized = source in RECOMMENDED_SOURCE_TYPES or source in {"STANDBY", "TV", "MUSIC_LIBRARY", "DLNA"}
        reason = "btOtherSource" if recognized else "btSourceMissing"
        return Report(status="OBSERVED" if reason == "btOtherSource" else "UNCONFIRMED",
                      readings=[Reading(topic=reason, state="HINT_ONLY"), count])
    status = bluetooth_status(player)
    playback = _player(player)
    return Report(status="OBSERVED", readings=[
        Reading(topic=_bluetooth_hint(status, playback), state="HINT_ONLY"),
        count, status, playback,
    ])


def _remote_serial(info: Element) -> str | None:
    # A Lightswitch placeholder with an empty serial number is common, including
    # on radios that support the controller. It is not a negative pairing result.
    entries = [item for item in info.findall("./components/component")
               if any(n.text == "Lightswitch" for n in item.findall("componentCategory"))]
    if len(entries) != 1:
        return None
    category = entries[0].findall("componentCategory")
    if len(category) != 1 or len(category[0]) or "componentCategory" in entries[0].attrib:
        return None
    serial = entries[0].findall("serialNumber")
    if len(serial) != 1 or len(serial[0]) or "serialNumber" in entries[0].attrib:
        return None
    return (serial[0].text or "").strip()


async def inspect_remote(client: Reader, identity: str, initial: Element) -> Report:
    """Read advertised support, not /pairLightswitch or a private persistence file."""
    caps = bound_observation(await client.get_xml("/capabilities"), identity, "capabilities")
    info = bound_observation(await client.get_xml("/info"), identity, "info")
    flag = Reading(topic="lightswitch", state="UNCONFIRMED")
    nodes = caps.findall("lightswitch")
    if len(nodes) == 1 and not len(nodes[0]) and "lightswitch" not in caps.attrib:
        value = (nodes[0].text or "").strip()
        if value in ("true", "false"):
            flag = Reading(topic="lightswitch", state="READ_BACK", values={"supported": value == "true"})
    record = Reading(topic="remoteComponent", state="UNCONFIRMED")
    serial = _remote_serial(info)
    if serial is not None and _remote_serial(initial) == serial:
        record = Reading(topic="remoteComponent", state="READ_BACK", values={"remoteRecordPopulated": bool(serial)})
    observed = flag.state == "READ_BACK" or record.state == "READ_BACK"
    return Report(status="OBSERVED" if observed else "UNCONFIRMED", readings=[
        flag, record, Reading(topic="remoteUnknown", state="UNCONFIRMED"),
    ])
