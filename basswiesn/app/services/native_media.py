"""SoundTouch library diagnostics and bounded, offline catalog projection."""
from typing import Literal
from xml.etree.ElementTree import Element, ParseError

import httpx
from pydantic import BaseModel

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.device_state import _status_ready
from basswiesn.app.services.firmware_lab import Reader, Reading, Report, bound_observation
from basswiesn.app.services.lab_workbench import text
from basswiesn.app.services.remote_playback import feedback


class CatalogItem(BaseModel):
    kind: str
    name: str
    artist: str
    album: str
    availability: str


class CatalogPage(BaseModel):
    kind: Literal["navigate", "search"]
    total: int
    items: list[CatalogItem]


def _leaf(node: Element, field: str, *, optional: bool = False) -> str:
    values = node.findall(field)
    if not values and optional:
        return ""
    if len(values) != 1 or len(values[0]) or not (value := (values[0].text or "").strip()):
        raise ValueError("Invalid catalog field")
    return value


_ITEM_TYPES = {
    "dir", "previous", "station", "track", "locale", "display", "playall", "album", "artist", "playlist",
    "user", "genre", "topAlbum", "topArtist", "topTrack", "chart", "recommendation", "artistHeader",
    "artistStation", "radio", "artistRadio", "themedRadio",
}


def _item(node: Element) -> CatalogItem:
    kind = _leaf(node, "type")
    availability = _leaf(node, "availability", optional=True)
    if kind not in _ITEM_TYPES or availability not in {
        "", "OK", "USER_RESTRICTION", "GEO_RESTRICTION", "LICENSE_RESTRICTION",
    }:
        raise ValueError("Invalid catalog entry")
    # Never export tokens, links, source accounts or playable ContentItems.
    return CatalogItem(
        kind=kind, availability=availability or "UNKNOWN", name=text(_leaf(node, "name"), 120),
        artist=text(_leaf(node, "artistName", optional=True), 120),
        album=text(_leaf(node, "albumName", optional=True), 120),
    )


def parse_catalog(xml: str) -> CatalogPage:
    """Decode one response page. An imported file is not a read-back."""
    if len(xml.encode()) > 65536:
        raise ValueError("Oversized catalog")
    try:
        root = parse_xml(xml)
    except (ParseError, LookupError):
        raise ValueError("Invalid catalog") from None
    return catalog_entries(root)[0]


def catalog_entries(root: Element) -> tuple[CatalogPage, list[Element]]:
    if root.tag not in {"navigateResponse", "navigateresponse", "searchResponse", "searchresponse"}:
        raise ValueError("Not a catalog response")
    if root.tag.startswith("search") and not root.get("source", "").strip():
        raise ValueError("Missing search source")
    count = _leaf(root, "totalItems")
    if len(count) > 10 or not count.isascii() or not count.isdecimal() or int(count) > 2**31 - 1:
        raise ValueError("Invalid catalog count")
    flat, grouped = root.findall("items"), root.findall("sections")
    if len(flat) + len(grouped) > 1:
        raise ValueError("Ambiguous page layout")
    if grouped:
        for section in grouped[0]:
            if section.tag != "section" or len(containers := section.findall("items")) != 1:
                raise ValueError("Invalid section")
            flat.extend(containers)
    nodes = [entry for group in flat for entry in group]
    if len(nodes) > min(250, int(count)) or (int(count) and not nodes) or any(row.tag != "item" for row in nodes):
        raise ValueError("Invalid page content")
    return CatalogPage(kind="navigate" if root.tag.startswith("navigate") else "search",
                       total=int(count), items=[_item(row) for row in nodes]), nodes


async def _routes(client: Reader, identity: str) -> Reading:
    # A captured radio listed these paths even when UPNP was unavailable.
    # Never dispatch to returned URLs, or count searchStation as generic search.
    try:
        root = bound_observation(await client.get_xml("/supportedURLs"), identity, "supportedURLs")
    except (OSError, httpx.HTTPError):
        return Reading(topic="routes", state="UNAVAILABLE")
    paths = [entry.get("location") for entry in root.findall("URL")]
    report = Reading(topic="routes", state="HINT_ONLY")
    for path in ("listMediaServers", "navigate", "search", "playbackRequest"):
        if paths.count("/" + path) == 1:
            report.values[path] = True
    if not report.values:
        report.state = "UNCONFIRMED"
    return report


async def inspect_media(client: Reader, identity: str) -> Report:
    sources = bound_observation(await client.get_xml("/sources"), identity, "sources")
    readings = []
    for source in ("UPNP", "STORED_MUSIC", "STORED_MUSIC_MEDIA_RENDERER", "MUSIC_LIBRARY", "LOCAL_MUSIC", "DLNA"):
        rows = [_status_ready(node.get("status", "")) for node in sources
                if node.tag in {"sourceItem", "source"} and node.get("source") == source]
        if rows:
            readings.append(Reading(topic=source, state="READ_BACK", values={
                "listed": len(rows), "ready": rows.count(True), "unknown": rows.count(None),
            }))
    if not readings:
        readings.append(Reading(topic="library", state="NOT_ADVERTISED"))
    readings.append(await _routes(client, identity))
    # /sources is independent of the player. A missing player response does
    # not invalidate its rows, but a conflicting identity invalidates everything.
    try:
        playback = await client.get_xml("/now_playing")
    except (OSError, httpx.HTTPError):
        readings.append(Reading(topic="selection", state="UNAVAILABLE"))
        return Report(status="OBSERVED", readings=readings)
    current = bound_observation(playback, identity, "nowPlaying")
    if current.get("source", "").strip() not in ("", "STANDBY", "INVALID_SOURCE"):
        title: dict[str, int | bool | str] = {}
        for field in ("track", "artist", "album", "stationName"):
            tags = current.findall(field)
            if len(tags) == 1 and not len(tags[0]) and (value := text(tags[0].text, limit=120)):
                title[field] = value
        if title:
            readings.append(Reading(topic="selection", state="READ_BACK", values=title))
        for field, observed in feedback(current).items():
            if field == "rating":
                readings.append(Reading(topic=field, state="READ_BACK", values={field: str(observed)}))
            else:
                readings.append(Reading(topic=field, state="READ_BACK"))
    return Report(status="OBSERVED", readings=readings)
