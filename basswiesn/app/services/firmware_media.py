"""On-demand selection summaries. Never import these into confirmed history."""
from __future__ import annotations

from xml.etree.ElementTree import Element, ParseError

import httpx

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.firmware_lab import Reader, Reading, Report
from basswiesn.app.services.lab_workbench import text
from basswiesn.app.services.radio_notifications import bound_xml

_SOURCES = {"LOCAL_INTERNET_RADIO", "INTERNET_RADIO", "TUNEIN", "SPOTIFY", "BLUETOOTH",
            "AUX", "AIRPLAY", "STORED_MUSIC", "MUSIC_LIBRARY", "DLNA", "TV"}


def field(node: Element, key: str) -> str:
    fields = node.findall(key)
    if len(fields) != 1 or len(fields[0]):
        return ""
    return text(fields[0].text, limit=120)


async def recent_selections(client: Reader, identity: str) -> Report:
    xml = await client.get_xml("/recents")
    try:
        if len(xml.encode()) > 65536:
            raise ValueError
        root = parse_xml(xml)
    except (ParseError, LookupError, ValueError):
        raise ValueError("INVALID_RADIO_XML") from None
    if root.tag != "recents" or any(row.tag != "recent" for row in root):
        raise ValueError("UNEXPECTED_RADIO_FORMAT")
    # Radios can share a household. Do not mix in other rooms' selections,
    # even outside the first page. The collection itself may lack deviceID.
    if root.get("deviceID", identity).upper() != identity.upper() or any(
        row.get("deviceID", "").upper() != identity.upper() for row in root
    ):
        raise ValueError("IDENTITY_MISMATCH")
    items = []
    for row in root[:10]:
        candidates = [child for child in row if child.tag in {"contentItem", "ContentItem"}]
        if len(candidates) != 1:
            raise ValueError("UNEXPECTED_RADIO_FORMAT")
        item = candidates[0]
        source = item.get("source", "")
        items.append(Reading(topic="selection", state="READ_BACK",
                             values={"source": source if source in _SOURCES else "UNKNOWN",
                                     "name": field(item, "itemName") or "—"}))
    bound_xml(await client.get_xml("/info"), identity, "info")
    return Report(status="OBSERVED" if items else "EMPTY", readings=items)


_FIELDS = ("stationName", "track", "artist", "album")
_CONTEXT = (*_FIELDS, "playStatus", "trackID", "sessionID")


def selection(node: Element) -> tuple[tuple[str, str, str], tuple[str, ...]] | None:
    items = [child for child in node if child.tag in {"contentItem", "ContentItem"}]
    source = node.get("source", "")
    if len(items) != 1 or not source or items[0].get("source") != source:
        return None
    item = items[0]
    if not item.get("location", "").strip() or any(len(node.findall(key)) > 1 for key in _CONTEXT):
        return None
    account = item.get("sourceAccount", node.get("sourceAccount", ""))
    if node.get("sourceAccount", account) != account:
        return None
    # Compare original values in memory, not shortened labels or redacted URLs.
    identity = (source, account, item.get("location", ""))
    context = (item.get("type", ""), item.findtext("itemName", ""), *(node.findtext(key, "") for key in _CONTEXT))
    return identity, context


def _supplement(extra: Element, current: Element, data: Reading) -> Reading | None:
    # The firmware's text field is opaque. It may be a presenter or a news
    # headline, not an artist-title pair. Never split it at punctuation.
    if extra.tag == "trackInfo":
        if value := field(extra, "text"):
            return Reading(topic="extra", state="READ_BACK", values={"text": value})
        return None

    # The published Web API (§12.11) also describes a nowPlaying response.
    # Its optional fields are sparse. Never let a different station/account
    # or a delayed title contribute even a single field to the current track.
    observed, baseline = selection(extra), selection(current)
    if not observed or not baseline or observed[0] != baseline[0] or any(
        left and right and left != right for left, right in zip(observed[1], baseline[1], strict=True)
    ):
        return Reading(topic="extra", state="UNCONFIRMED")
    # An explicit empty field clears a prior title on live radio. It is not
    # missing data; the supplementary response may still carry an old song.
    for key in _FIELDS:
        if current.find(key) is None and (value := field(extra, key)):
            data.values[key] = value
    return None


async def track(client: Reader, identity: str) -> Report:
    current = bound_xml(await client.get_xml("/now_playing"), identity, "nowPlaying")
    if current.get("source") in (None, "", "STANDBY", "INVALID_SOURCE"):
        return Report(status="EMPTY", readings=[])
    data = Reading(topic="metadata", state="READ_BACK")
    for key in _FIELDS:
        if value := field(current, key):
            data.values[key] = value
    items = [data] if data.values else []
    baseline = selection(current)
    if baseline is not None:
        try:
            caps = bound_xml(await client.get_xml("/capabilities"), identity, "capabilities")
            advertised = [e.get("url") for e in caps.findall("capability")]
            if advertised.count("/trackInfo") != 1:
                return Report(status="OBSERVED" if items else "EMPTY", readings=items)
            extra = bound_xml(await client.get_xml("/trackInfo"), identity, ("trackInfo", "nowPlaying"))
            supplemental = _supplement(extra, current, data)
            if data.values and not items:
                items.append(data)
            if supplemental:
                items.append(supplemental)
        except ValueError as exc:
            if str(exc) == "IDENTITY_MISMATCH":
                raise
            items.append(Reading(topic="extra", state="UNCONFIRMED"))
        except (OSError, httpx.HTTPError):
            items.append(Reading(topic="extra", state="UNAVAILABLE"))
        after = bound_xml(await client.get_xml("/now_playing"), identity, "nowPlaying")
        if baseline != selection(after):
            return Report(status="CHANGED", readings=[])
    return Report(status="OBSERVED" if items else "EMPTY", readings=items)
