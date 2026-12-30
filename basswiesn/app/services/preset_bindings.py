"""DB-backed ContentItem projection and shared write ports for preset transactions.

Location-only previews and cached diagnostics are not sufficient to authorize a
write. Bind the real policy and pass a lazy client to the existing writer,
which acquires ownership before opening a transport and verifies all slots.
"""
from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy.orm import Session

from basswiesn.app.models import Device, Preset, Station
from basswiesn.app.services.orion import OrionLocationError, station_location
from basswiesn.app.services.preset_contract import preset_summaries_from_xml
from basswiesn.app.services.preset_writer import PresetTransport, PresetWritePorts
from basswiesn.app.services.provider_registry import normalize_source_name
from basswiesn.app.services.station_activation import device_content_item_xml, device_station_descriptor
from basswiesn.app.services.write_guard import enforce_ip_write_guard


class PresetClient(Protocol):
    def __call__(self, device: Device, *, purpose: str, trigger: str) -> PresetTransport: ...


def preset_station(db: Session, preset: Preset) -> Station | None:
    return db.query(Station).filter(Station.id == preset.station_id).one_or_none() if preset.station_id else None


def effective_preset_location(db: Session, device_id: str, preset: Preset, *, request_host: str = "") -> str:
    station = preset_station(db, preset)
    if station is None:
        return preset.location
    try:
        return station_location(device_station_descriptor(db, device_id, station), db=db, request_host=request_host)
    except OrionLocationError:
        return preset.location


def effective_preset_content_item_xml(
    db: Session, device_id: str, preset: Preset, *, request_host: str = "", location_override: str = "",
) -> str:
    station = preset_station(db, preset)
    if station is None:
        return preset.content_item_xml
    location = location_override or effective_preset_location(db, device_id, preset, request_host=request_host)
    return device_content_item_xml(db, device_id, station, location, normalize_source_name(preset.source))


def expected_preset_summary(db: Session, device_id: str, button: int, location: str) -> dict[str, Any]:
    preset = db.query(Preset).filter(Preset.device_id == device_id, Preset.button == button).one_or_none()
    if preset is None or not preset.content_item_xml:
        return {"button": button, "location": location}
    effective_xml = effective_preset_content_item_xml(db, device_id, preset, location_override=location)
    rows = preset_summaries_from_xml(f'<presets><preset id="{button}">{effective_xml}</preset></presets>')
    if not rows:
        return {"button": button, "location": location}
    item = dict(rows[0])
    item["location"] = location
    return item


def preset_write_ports(*, client: PresetClient) -> PresetWritePorts:
    """One transport/policy adapter shared by explicit preset operations."""
    return PresetWritePorts(
        guard=enforce_ip_write_guard,
        client=lambda target: client(target, purpose="preset_sync", trigger="stations_presets"),
        expected_summary=expected_preset_summary,
        effective_item=lambda session, identity, preset, location: effective_preset_content_item_xml(
            session, identity, preset, location_override=location),
    )
