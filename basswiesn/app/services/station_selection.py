"""Resolve selection evidence locally. A selection does not imply playback."""
from __future__ import annotations

from datetime import UTC, datetime
import re

from fastapi import Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.models import Device, MetadataState, PlaybackState, Station
from basswiesn.app.services.orion import StationDescriptor, station_contract_key
from basswiesn.app.services.playback_connectivity import OBSERVATION_TTL
from basswiesn.app.services.protected_devices import is_device_access_protected


def display_station(db: Session, identity: str) -> Station | None:
    """Resolve only unambiguous local identities, never a station name alone."""
    meta = db.scalar(select(MetadataState).filter_by(device_id=identity))
    return matched_station(db, meta)


def matched_station(db: Session, meta: MetadataState | None) -> Station | None:
    if not meta or not meta.station_id or meta.provider not in (None, "", "LOCAL_INTERNET_RADIO"):
        return None
    key = meta.station_id
    candidates = [Station.provider_station_id == key]
    if re.fullmatch(r"[1-9][0-9]{0,17}", key):
        candidates.append(Station.id == int(key))
    if meta.station_name and re.fullmatch(r"[a-f0-9]{20}", key):
        # A generated key includes both name and stream URL. Narrow the set
        # before hashing: the visible LAB overview can auto-refresh.
        candidates.append(Station.name == meta.station_name)
    rows = list(db.scalars(select(Station).where(or_(*candidates)).limit(11)))
    if len(rows) > 10:
        return None
    matches = [
        row for row in rows
        if str(row.id) == key or station_contract_key(
            StationDescriptor(row.name, row.stream_url, tunein_id=row.provider_station_id)
        ) == key
    ]
    if len(matches) != 1:
        return None
    station = matches[0]
    if station.internal or station.lab_only or station.provider != "LOCAL_INTERNET_RADIO":
        return None
    return station if not meta.station_name or station.name == meta.station_name else None


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def peer_selection(db: Session, request: Request) -> Station | None:
    """Never infer identity solely from a header or an arbitrary query string."""
    if not request.client or request.query_params:
        return None
    address = canonical_peer(request.client.host)
    if not address:
        return None
    devices = list(db.scalars(select(Device).filter_by(ip_address=address).limit(2)))
    if len(devices) != 1:
        return None
    identity = devices[0].device_id
    if not identity or is_device_access_protected(address, identity):
        return None
    for name in ("x-basswiesn-device-id", "x-bose-device-id", "x-device-id"):
        if any(value.strip().upper() != identity.upper() for value in request.headers.getlist(name)):
            return None
    meta = db.scalar(select(MetadataState).filter_by(device_id=identity))
    if (not meta or meta.stale or not meta.updated_at or not meta.station_name
            or meta.source != "LOCAL_INTERNET_RADIO" or meta.provider != meta.source
            or meta.provenance != "PROVIDER"):
        return None
    observed = _utc(meta.updated_at)
    if not 0 <= (datetime.now(UTC) - observed).total_seconds() <= OBSERVATION_TTL:
        return None
    playback = db.scalar(select(PlaybackState).filter_by(device_id=identity))
    if playback and _utc(playback.updated_at) >= observed and (
        playback.source != meta.source or playback.status in {"STOPPED", "STANDBY", "INVALID_SOURCE"}
    ):
        return None
    resolved = matched_station(db, meta)
    if resolved is None or re.search(r"://|[\x00-\x1f]", resolved.name):
        return None
    # Unlike a local LAB preview, a device callback needs an exact provider
    # contract. A database row number by itself is not a provider identity.
    key = station_contract_key(StationDescriptor(
        resolved.name, resolved.stream_url, tunein_id=resolved.provider_station_id,
    ))
    return resolved if key == meta.station_id else None
