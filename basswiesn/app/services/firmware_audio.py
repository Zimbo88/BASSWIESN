"""Only read explicitly advertised tone controls; the UI preview is local."""
from __future__ import annotations

import re
from xml.etree.ElementTree import Element, ParseError

import httpx

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.firmware_lab import Reader, Reading, Report
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.zone_changes import Zone

_CONTROLS = {
    "audiodspcontrols": (),
    "audioproducttonecontrols": ("bass", "treble"),
    "audioproductlevelcontrols": ("frontCenterSpeakerLevel", "rearSurroundSpeakersLevel"),
}


def range_reading(root: Element, field: str) -> Reading:
    nodes = root.findall(field)
    if len(nodes) == 1:
        try:
            value, minimum, maximum, step = (
                int(nodes[0].attrib[k]) for k in ("value", "minValue", "maxValue", "step")
            )
            if (-32768 <= minimum <= value <= maximum <= 32767 and 0 < step <= 65535
                    and (value - minimum) % step == 0 and (maximum - minimum) % step == 0):
                return Reading(topic=field, state="READ_BACK",
                               values={"value": value, "minValue": minimum, "maxValue": maximum, "step": step})
        except (KeyError, ValueError):
            pass
    return Reading(topic=field, state="UNCONFIRMED")


def dsp(root: Element) -> Reading:
    mode = root.get("audiomode", "")
    options = root.get("supportedaudiomodes", "").split("|")
    if mode in options and len(options) <= 32 and all(re.fullmatch(r"[a-zA-Z0-9_ -]{1,48}", s) for s in options):
        result = Reading(topic=root.tag, state="READ_BACK",
                         values={"audiomode": mode, "supportedaudiomodes": ", ".join(options)})
        delay = root.get("videosyncaudiodelay", "")
        if re.fullmatch(r"[0-9]{1,5}", delay):
            result.values["videosyncaudiodelay"] = int(delay)
        return result
    return Reading(topic=root.tag, state="UNCONFIRMED")


async def inspect_audio(client: Reader, identity: str) -> Report:
    caps = bound_xml(await client.get_xml("/capabilities"), identity, "capabilities")
    urls = [node.get("url", "") for node in caps.findall("capability")]
    readings = []
    for name, fields in _CONTROLS.items():
        path = "/" + name
        if urls.count(path) != 1:
            readings.append(Reading(topic=name, state="UNCONFIRMED" if path in urls else "NOT_ADVERTISED"))
            continue
        try:
            xml = await client.get_xml(path)
            if len(xml) > 65536:
                raise ValueError
            root = parse_xml(xml)
            if root.tag != name:
                raise ValueError
        except (ParseError, ValueError, LookupError, httpx.HTTPError, OSError):
            readings.append(Reading(topic=name, state="UNCONFIRMED"))
            continue
        # The documented control roots do not require deviceID. If present,
        # it must agree with the surrounding identity checks.
        if root.get("deviceID", identity).upper() != identity.upper():
            raise ValueError("IDENTITY_MISMATCH")
        if fields:
            readings.extend(range_reading(root, field) for field in fields)
        else:
            readings.append(dsp(root))
    if "/balance" in urls:
        readings.append(await read_balance(client, identity, urls))
    if any(entry.state == "READ_BACK" for entry in readings):
        bound_xml(await client.get_xml("/info"), identity, "info")
    return Report(status="OBSERVED", readings=readings)


async def read_balance(client: Reader, identity: str, urls: list[str] | None = None) -> Reading:
    try:
        # Some receivers only advertise balance in the operations directory.
        if urls is None:
            supported = bound_xml(await client.get_xml("/supportedURLs"), identity, "supportedURLs")
            urls = [e.get("location", "") for e in supported.findall("URL")]
        if "/balance" not in urls:
            return Reading(topic="balance", state="NOT_ADVERTISED")
        if urls.count("/balance") == 1:
            return balance_reading(bound_xml(await client.get_xml("/balance"), identity, "balance"))
    except (ValueError, httpx.HTTPError, OSError) as exc:
        if str(exc) == "IDENTITY_MISMATCH":
            raise
    return Reading(topic="balance", state="UNCONFIRMED")


def balance_reading(root: Element) -> Reading:
    def field(name: str) -> str:
        children = root.findall(name)
        if len(children) != 1 or len(children[0]):
            raise ValueError("AMBIGUOUS_BALANCE")
        return (children[0].text or "").strip()

    offered = field("balanceAvailable")
    if offered == "false":
        return Reading(topic="balance", state="NOT_AVAILABLE")
    # Do not fill missing limits with protocol defaults. Target is not actual.
    raw = [field(name) for name in ("balanceMin", "balanceMax", "actualBalance")]
    if offered != "true" or not all(re.fullmatch(r"-?[0-9]{1,5}", s) for s in raw):
        return Reading(topic="balance", state="UNCONFIRMED")
    low, high, value = map(int, raw)
    if not (-32768 <= low < high <= 32767 and low <= value <= high):
        return Reading(topic="balance", state="UNCONFIRMED")
    return Reading(topic="balance", state="READ_BACK",
                   values={"minValue": low, "maxValue": high, "value": value})


def member_channel(xml: str, identity: str) -> Reading:
    """The coordinator role does not imply a left/right channel assignment."""
    unknown = Reading(topic="channel", state="UNCONFIRMED")
    if len(xml.encode()) > 65536:
        return unknown
    root = parse_xml(xml)
    if root.get("deviceID", identity).strip().upper() != identity.upper():
        raise ValueError("IDENTITY_MISMATCH")
    topology = Zone.parse(xml, device_id=identity)
    if not topology.master:
        return unknown
    for member in root.findall("member"):
        if (member.text or "").strip().upper() == identity.upper():
            role = member.get("role")
            if not len(member) and role in ("LEFT", "RIGHT", "NORMAL"):
                return Reading(topic="channel", state="READ_BACK", values={"role": role})
    return unknown


def bluetooth_status(player: Element) -> Reading:
    bt = Reading(topic="btStatus", state="UNCONFIRMED")
    statuses = player.findall("connectionStatusInfo")
    if player.get("source") == "BLUETOOTH" and len(statuses) == 1 and not len(statuses[0]):
        value = statuses[0].get("status")
        if value in ("CONNECTED", "CONNECTING", "DISCONNECTED", "DISCOVERABLE"):
            bt = Reading(topic="btStatus", state="READ_BACK", values={"status": value})
    return bt


async def connections(client: Reader, identity: str) -> Report:
    player = bound_xml(await client.get_xml("/now_playing"), identity, "nowPlaying")
    bt = bluetooth_status(player)
    try:
        channel = member_channel(await client.get_xml("/getZone"), identity)
    except (ValueError, ParseError, LookupError, httpx.HTTPError, OSError) as exc:
        if str(exc) == "IDENTITY_MISMATCH":
            raise
        channel = Reading(topic="channel", state="UNCONFIRMED")
    # Some zone responses have no identity of their own.
    bound_xml(await client.get_xml("/info"), identity, "info")
    return Report(status="OBSERVED", readings=[bt, channel])
