"""Operator-initiated, bounded checks. A listed action is not permission to call it."""
from __future__ import annotations

from hashlib import sha256
import re
from xml.etree.ElementTree import Element, ParseError

import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Station
from basswiesn.app.services.firmware_lab import Reader
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.room_transfer_preview import station_location_matches
from basswiesn.app.services.smart_diagnostics import inspect
from basswiesn.app.services.station_reserve import catalog_revision


class Recall(BaseModel):
    station_id: int
    name: str
    revision: str


class Profile(BaseModel):
    configuration: str = "UNKNOWN"
    mono: str = "UNKNOWN"
    clock_enabled: bool | None = None
    brightness: int | None = None
    advertised_returns: list[str] = []
    recall: Recall | None = None


_RETURNS = {"wifi": "/selectLastWiFiSource", "soundtouch": "/selectLastSoundTouchSource",
            "general": "/selectLastSource"}


def _xml(xml: str, identity: str) -> Element:
    if len(xml.encode()) > 65536:
        raise ValueError("OVER_LIMIT")
    root = parse_xml(xml)
    if any(n.get("deviceID", identity).upper() != identity.upper() for n in root.iter()):
        raise ValueError("IDENTITY_MISMATCH")
    return root


def last_station(db: Session, xml: str, identity: str) -> Recall | None:
    """Only the unambiguous newest room-owned selection may be offered.

    Never hand a stored opaque URL to the transport. Look up an existing
    station in the current catalogue and rebuild its normal guarded start.
    """
    root = _xml(xml, identity)
    if root.tag != "recents" or not 1 <= len(root) <= 128:
        return None
    rows: list[tuple[int, Element]] = []
    for row in root:
        stamp = row.get("utcTime", "")
        if (row.tag != "recent" or row.get("deviceID", "").upper() != identity.upper()
                or not re.fullmatch(r"[1-9][0-9]{0,15}", stamp)):
            return None
        rows.append((int(stamp), row))
    rows.sort(key=lambda pair: pair[0], reverse=True)
    if len(rows) > 1 and rows[0][0] == rows[1][0]:
        return None
    newest = rows[0][1]
    candidates = [child for child in newest if child.tag in ("ContentItem", "contentItem")]
    if len(candidates) != 1:
        return None
    item = candidates[0]
    name = item.findtext("itemName", "")
    location = item.get("location", "")
    if (item.get("source") != "LOCAL_INTERNET_RADIO" or item.get("sourceAccount")
            or item.get("type", "stationurl") != "stationurl" or not location or not name.strip()
            or len(item.findall("itemName")) != 1 or len(name) > 120 or not name.isprintable()):
        return None
    matches = db.query(Station).filter_by(name=name, provider="LOCAL_INTERNET_RADIO",
                                          lab_only=False, internal=False, purpose="").limit(2).all()
    if len(matches) != 1 or not station_location_matches(location, matches[0]):
        return None
    station = matches[0]
    key = sha256(f"{identity}:{rows[0][0]}:{catalog_revision(station)}:{location}".encode()).hexdigest()
    return Recall(station_id=station.id, name=station.name, revision=key)


async def read_profile(db: Session, client: Reader, identity: str) -> Profile:
    directory = bound_xml(await client.get_xml("/supportedURLs"), identity, "supportedURLs")
    urls = [e.get("location") for e in directory.findall("URL")]
    report = Profile(advertised_returns=[name for name, path in _RETURNS.items() if urls.count(path) == 1])
    capabilities = bound_xml(await client.get_xml("/capabilities"), identity, "capabilities")
    dsp = capabilities.findall("./dspCapabilities/dspMonoStereo")
    available = dsp[0].get("available") if len(dsp) == 1 else None
    if available == "false":
        report.mono = "NOT_AVAILABLE"
    # Do not probe /powerManagement (disabled by runtime policy), /speaker or
    # /selectLast*. Some firmware GETs can start audio or change state.
    for path in ("/soundTouchConfigurationStatus", "/clockDisplay", "/DSPMonoStereo", "/recents"):
        if urls.count(path) != 1 or (path == "/DSPMonoStereo" and available != "true"):
            continue
        if path == "/clockDisplay" and capabilities.findtext("clockDisplay") != "true":
            continue
        try:
            xml = await client.get_xml(path)
            node = _xml(xml, identity)
            if path == "/soundTouchConfigurationStatus":
                result = inspect(xml)
                codes = result["codes"]
                if result["kind"] == "configuration" and isinstance(codes, list) and codes:
                    report.configuration = str(codes[0])
            elif path == "/clockDisplay":
                clock = inspect(xml)
                values = clock["values"]
                if clock["kind"] == "clock" and isinstance(values, dict):
                    report.clock_enabled = values["user_enable"]
                    report.brightness = values["brightness_level"]
            elif path == "/DSPMonoStereo":
                mono = node.findall("mono")
                if (node.tag == "DSPMonoStereo" and node.get("deviceID", "").upper() == identity.upper()
                        and len(mono) == 1 and not len(mono[0])):
                    report.mono = {"true": "MONO", "false": "STEREO"}.get(mono[0].get("enable", ""), "UNKNOWN")
            elif path == "/recents":
                report.recall = last_station(db, xml, identity)
        except (ParseError, ValueError, LookupError, httpx.HTTPError, OSError) as exc:
            if str(exc) == "IDENTITY_MISMATCH":
                raise
            # An optional endpoint on a particular model may not respond.
    return report
