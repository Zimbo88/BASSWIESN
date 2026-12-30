"""One manual diagnostic at a time; responses contain no raw event data."""
from __future__ import annotations

import re
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from xml.etree.ElementTree import Element

from pydantic import BaseModel, ConfigDict

from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.firmware_measurements import Reader as Reader, measure
from basswiesn.app.services.radio_notifications import bound_xml, check_observation_ids, update_details, update_envelope
from basswiesn.app.services.radio_signals import stop_signals
from basswiesn.app.services.remote_playback import selected_preset, transport
from basswiesn.app.services.setup_rebuild.profiles.base import DeviceFacts


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str
    state: str
    values: dict[str, int | bool | str] = {}


class Report(BaseModel):
    status: str
    readings: list[Reading]


def bound_observation(xml: str, identity: str, tag: str) -> Element:
    """For single-device observations only: a zone can legitimately name other rooms."""
    node = bound_xml(xml, identity, tag)
    check_observation_ids(node, identity)
    return node


def player_selection(xml: str, identity: str) -> tuple[Selection, Element]:
    node = bound_observation(xml, identity, "nowPlaying")
    selection = Selection.read(xml, identity)
    if any(len(status) for status in node.findall("playStatus")):
        raise ValueError("INVALID_PLAYBACK")
    account = node.get("sourceAccount", "")
    if account and selection.source_account and account != selection.source_account:
        raise ValueError("CONFLICTING_ACCOUNT")
    return selection, node


def radio_item_name(node: Element) -> str | None:
    """Only a station source can use the selection label as a station fallback."""
    if node.get("source") not in {"LOCAL_INTERNET_RADIO", "INTERNET_RADIO", "TUNEIN", "RADIO_BROWSER"}:
        return None
    names = node.findall("ContentItem/itemName")
    if len(names) != 1 or len(names[0]):
        return None
    name = " ".join((names[0].text or "").split())
    return name if 0 < len(name) <= 256 and name.isprintable() else None


def playback_reading(node: Element) -> Reading:
    status = node.findall("playStatus")
    if len(status) != 1 or len(status[0]) or status[0].text not in {
        "PLAY_STATE", "PAUSE_STATE", "STOP_STATE", "BUFFERING_STATE", "INVALID_PLAY_STATUS",
    }:
        raise ValueError("UNEXPECTED_RADIO_FORMAT")
    entry = Reading(topic="playback", state="READ_BACK", values={"playStatus": str(status[0].text)})
    if transport(node).get("isAdvertisement") is True:
        entry.values["isAdvertisement"] = True
    return entry


def readback(topic: str, xml: str, identity: str) -> Reading:
    if topic == "volume":
        node = bound_xml(xml, identity, "volume")
        level = node.findall("actualvolume")
        mute = node.findall("muteenabled")
        if len(level) == len(mute) == 1 and mute[0].text in ("true", "false"):
            value = int(level[0].text or "")
            if 0 <= value <= 100:
                return Reading(topic=topic, state="READ_BACK",
                               values={"volume": value, "mute": mute[0].text == "true"})
    elif topic == "playback":
        return playback_reading(bound_xml(xml, identity, "nowPlaying"))
    raise ValueError("UNEXPECTED_RADIO_FORMAT")


async def events(client: Reader, identity: str,
                 stream: Callable[[], AsyncGenerator[str | bytes, None]]) -> Report:
    async with aclosing(stream()) as frames:
        activity_seen = False
        async for message in frames:
            envelope = update_envelope(message, identity)
            if envelope is None:
                # Permit one leading activity marker, not an unbounded wait.
                if activity_seen:
                    return Report(status="UNKNOWN_EVENT", readings=[])
                activity_seen = True
                continue
            topics, reasons, preset = update_details(envelope, identity)
            break
        else:
            return Report(status="DISCONNECTED", readings=[])
    # Close before any read-back. Even a burst of notifications cannot produce
    # more than one read per supported state in a single user action.
    hints = [Reading(topic=r.name, state="HINT_ONLY", values={"code": r.number}) for r in reasons]
    readings: list[Reading] = []
    if reasons:
        topics = tuple(topic for topic in topics if topic != "radio_error")
    if "inactivity" in topics and "playback" not in topics:
        topics += ("playback",)
    paths = {"volume": "/volume", "playback": "/now_playing"}
    for topic in topics:
        if topic in paths:
            try:
                xml = await client.get_xml(paths[topic])
                if topic == "playback":
                    node = bound_xml(xml, identity, "nowPlaying")
                    hints.extend(signal_readings(node, identity))
                    entry = playback_reading(node)
                    if preset is not None:
                        slot = await selected_preset(client, node, identity, event=preset)
                        readings.append(Reading(topic="reportedPreset", state="READ_BACK" if slot else "UNCONFIRMED",
                                                values={"slot": slot} if slot else {}))
                else:
                    entry = readback(topic, xml, identity)
            except IdentityMismatch:
                raise ValueError("IDENTITY_MISMATCH") from None
            except (OSError, ValueError) as exc:
                if str(exc) == "IDENTITY_MISMATCH":
                    raise
                return Report(status="UNCONFIRMED", readings=[*hints, Reading(topic=topic, state="UNCONFIRMED")])
        else:
            entry = Reading(topic=topic, state="HINT_ONLY")
        readings.append(entry)
    return Report(status="OBSERVED" if readings or hints else "UNKNOWN_EVENT", readings=hints + readings)


def signal_readings(node: Element, identity: str) -> list[Reading]:
    return [Reading(topic=code, state="READ_BACK") for code in stop_signals(node, identity)]


async def recovery(client: Reader, identity: str) -> Report:
    xml = await client.get_xml("/now_playing")
    player = bound_xml(xml, identity, "nowPlaying")
    items = signal_readings(player, identity)
    if not items:
        items.append(Reading(topic="noStopSignal", state="UNCONFIRMED"))
    if player.get("source") in {"INVALID_SOURCE", "STANDBY"}:
        items.append(Reading(topic=str(player.get("source")), state="READ_BACK"))
    try:
        items.append(playback_reading(player))
    except ValueError:
        # A standby radio can omit playStatus even with a valid identity.
        items.append(Reading(topic="playback", state="UNCONFIRMED"))
    return Report(status="OBSERVED", readings=items)


async def stereo(client: Reader, identity: str) -> Report:
    node = bound_xml(await client.get_xml("/capabilities"), identity, "capabilities")
    flags = node.findall("lrStereoCapable")
    result = Reading(topic="lrStereoCapable", state="UNCONFIRMED")
    if len(flags) == 1 and not len(flags[0]) and flags[0].text in ("true", "false"):
        result = Reading(topic="lrStereoCapable", state="READ_BACK",
                         values={"supported": flags[0].text == "true"})
    return Report(status="OBSERVED", readings=[result])


def _paired_count(xml: str, identity: str) -> int | None:
    # The internal interface declares a count, not a connected-device list.
    # Accept only identity-bound XML with an unambiguous counter. Do not copy
    # addresses, account fields or names into the diagnostic response.
    node = bound_observation(xml, identity, "bluetoothInfo")
    values = node.findall("NumberOfPairedDevices")
    if len(values) == 1 and not len(values[0]) and "NumberOfPairedDevices" not in node.attrib:
        value = (values[0].text or "").strip()
        if re.fullmatch(r"[0-9]{1,10}", value) and int(value) <= 2147483647:
            return int(value)
    return None


async def bluetooth(client: Reader, facts: DeviceFacts) -> Report:
    sample = await measure(client, facts, "/bluetoothInfo", _paired_count)
    if sample.value is not None:
        reading = Reading(topic="paired", state="READ_BACK", values={"count": sample.value})
        return Report(status="OBSERVED", readings=[reading])
    reading = Reading(topic="paired", state="UNCONFIRMED")
    if sample.state != "UNCONFIRMED":
        reading.values["cause"] = sample.state
    if sample.deferred:
        reading.values["deferred"] = True
    return Report(status="UNCONFIRMED", readings=[reading])
