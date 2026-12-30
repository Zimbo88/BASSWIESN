"""Marge's streaming and ContentItem preset views share data, not wire formats."""

import hashlib
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from html import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Preset, Station
from basswiesn.app.services.orion import OrionLocationError, StationDescriptor, station_location_builder
from basswiesn.app.services.preset_transactions import active_delete_buttons
from basswiesn.app.services.provider_registry import normalize_source_name, provider
from basswiesn.app.services.station_artwork import ArtMode, station_art_modes

_TIMESTAMP = "2026-06-20T00:00:00.000+00:00"


@dataclass(frozen=True, slots=True)
class _Slot:
    preset: Preset
    station: Station | None
    mode: ArtMode
    location: str


def _read_slots(db: Session, device_ids: Collection[str]) -> list[tuple[Preset, Station | None]]:
    if not device_ids:
        return []
    # Keep unlinked presets and those whose station has disappeared: their
    # stored ContentItem can still identify a playable source.
    query = (
        select(Preset, Station)
        .outerjoin(Station, Station.id == Preset.station_id)
        .where(Preset.device_id.in_(device_ids))
        .order_by(Preset.device_id, Preset.button)
    )
    return [(preset, station if preset.station_id else None) for preset, station in db.execute(query)]


def _project(db: Session, rows: Sequence[tuple[Preset, Station | None]]) -> Iterator[_Slot]:
    modes = station_art_modes(db, {preset.device_id for preset, _ in rows})
    try:
        locate = station_location_builder(db) if any(station for _, station in rows) else None
    except OrionLocationError:
        # No safe server on the current LAN. Preserve each saved location.
        locate = None
    for preset, station in rows:
        mode = modes[preset.device_id]
        location = preset.location
        if station is not None and locate is not None:
            location = locate(StationDescriptor(
                name=station.name,
                stream_url=station.stream_url,
                image_url=station.image_url if mode == "station_logo" else "",
                tunein_id=station.provider_station_id,
                stream_url_resolved=station.stream_url_resolved,
                stream_format=station.stream_format,
                stream_mime=station.stream_mime,
                compatibility_warning=station.compatibility_warning,
            ))
        yield _Slot(preset, station, mode, location)


def _source_xml(source: str) -> str:
    name = normalize_source_name(source)
    service = provider(name)
    label = name.replace("_", " ").title()
    return (
        f'<source id="{service.get("source_id", "10003")}" type="Audio" displayName="">'
        f'<createdOn>{_TIMESTAMP}</createdOn><credential type="token">{service.get("credential", "")}</credential>'
        f'<name>{escape(name)}</name><sourceproviderid>{service["provider_id"]}</sourceproviderid>'
        f"<sourcename>{escape(label)}</sourcename><sourceSettings></sourceSettings>"
        f"<updatedOn>{_TIMESTAMP}</updatedOn><username></username></source>"
    )


def _streaming_row(slot: _Slot) -> str:
    preset, station = slot.preset, slot.station
    name = station.name if station else ""
    art = station.image_url if station and slot.mode == "station_logo" else ""
    item_type = "stationurl"
    if preset.content_item_xml:
        try:
            item = parse_xml(preset.content_item_xml)
            name = name or item.findtext("itemName") or ""
            if slot.mode == "station_logo":
                art = art or item.findtext("containerArt") or ""
            item_type = item.get("type") or item_type
        except ET.ParseError:
            pass
    # This schema always has a containerArt element, even for the radio glyph.
    return (
        f'<preset buttonNumber="{preset.button}">'
        f"<containerArt>{escape(art)}</containerArt>"
        f"<contentItemType>{escape(item_type)}</contentItemType>"
        f"<createdOn>{_TIMESTAMP}</createdOn><location>{escape(slot.location)}</location>"
        f"<name>{escape(name)}</name>{_source_xml(preset.source)}"
        f"<updatedOn>{_TIMESTAMP}</updatedOn><username>{escape(name)}</username></preset>"
    )


def _streaming_rows(db: Session, device_ids: Collection[str]) -> dict[str, list[str]]:
    parts: dict[str, list[str]] = {device_id: [] for device_id in device_ids}
    for slot in _project(db, _read_slots(db, device_ids)):
        if slot.location:
            parts[slot.preset.device_id].append(_streaming_row(slot))
    return parts


def marge_presets_xml(db: Session, device_id: str) -> str:
    body = "".join(_streaming_rows(db, [device_id])[device_id])
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><presets>{body}</presets>'


def embedded_presets_xml(db: Session, device_ids: Collection[str]) -> dict[str, str]:
    # The account document historically reserialized these fragments through
    # ElementTree. Its short empty tags and escaping are part of the ETag.
    return {
        device_id: "".join(ET.tostring(parse_xml(row), encoding="unicode") for row in rows)
        for device_id, rows in _streaming_rows(db, device_ids).items()
    }


def _content_item(slot: _Slot) -> str:
    preset, station = slot.preset, slot.station
    try:
        root = parse_xml(preset.content_item_xml or "")
    except ET.ParseError:
        root = ET.Element("ContentItem")
    root.attrib["source"] = normalize_source_name(preset.source or root.get("source"))
    root.attrib["type"] = root.get("type") or "stationurl"
    root.attrib["location"] = slot.location or root.get("location") or ""
    root.attrib["sourceAccount"] = preset.source_account or root.get("sourceAccount") or ""
    root.attrib["isPresetable"] = "true"

    item_name = root.find("{*}itemName")
    if item_name is None:
        item_name = ET.SubElement(root, "itemName")
    if station and station.name:
        item_name.text = station.name

    # ContentItem never revives cached art. Omit for the native glyph;
    # an explicit empty element requests text-only mode instead.
    for child in root.findall("{*}containerArt"):
        root.remove(child)
    if slot.mode == "station_logo" and station and station.image_url:
        ET.SubElement(root, "containerArt").text = station.image_url
    elif slot.mode == "no_station_logo":
        ET.SubElement(root, "containerArt").text = ""
    return ET.tostring(root, encoding="unicode")


def content_presets_fragment(db: Session, device_id: str) -> str:
    # Only the device-facing readback should hide staged deletes. The
    # streaming account still represents the last committed preset list.
    rows = _read_slots(db, [device_id])
    staged = active_delete_buttons(db, device_id)
    visible = [row for row in rows if row[0].button not in staged]
    body = "".join(
        f'<preset id="{slot.preset.button}" createdOn="" updatedOn="">{_content_item(slot)}</preset>'
        for slot in _project(db, visible)
    )
    return f"<presets>{body}</presets>"


def content_presets_xml(db: Session, device_id: str) -> str:
    return '<?xml version="1.0" encoding="UTF-8"?>' + content_presets_fragment(db, device_id)


def preset_etag(body: str) -> str:
    return '"' + hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] + '"'
