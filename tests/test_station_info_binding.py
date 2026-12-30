"""Cloud stationInfo: never infer a listener's station from arbitrary catalog rows."""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Request
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, MetadataState, Station
from basswiesn.app.routers.cloud import station_info
from basswiesn.app.services.orion import StationDescriptor, station_contract_key

pytestmark = pytest.mark.unit
IP = "192.0.2.42"
ROOM = "ROOM-A"
SOURCE = "LOCAL_INTERNET_RADIO"
CURRENT = "Example FM"
NEUTRAL = {
    "stationId": "basswiesn_radio", "name": "BassWiesn Radio", "description": "Local Internet Radio",
    "logo": "", "genre": "Mixed",
}


@pytest.fixture
def catalog() -> Iterator[Session]:
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id=ROOM, ip_address=IP),
            Device(device_id="ROOM-B", ip_address="192.0.2.43"),
            Station(id=71, name="Unrelated", stream_url="https://example.invalid/first"),
            Station(id=72, name=CURRENT, stream_url="https://example.invalid/fm?token=private",
                    image_url="https://example.invalid/logo", provider=SOURCE),
        ])
        db.commit()
        yield db


def _bind(db: Session, provider_id: str = "") -> MetadataState:
    station = db.query(Station).filter_by(id=72).one()
    station.provider_station_id = provider_id
    descriptor = StationDescriptor(station.name, station.stream_url, station.image_url, provider_id)
    state = MetadataState(
        device_id=ROOM, provider=SOURCE, source=SOURCE, provenance="PROVIDER",
        updated_at=datetime.now(UTC), stale=False, station_name=station.name,
        station_id=station_contract_key(descriptor), track="Private listening detail",
        artwork_url="https://example.invalid/current",
    )
    db.add(state)
    return state


def _read(db: Session, host: str | None = IP, headers: tuple[tuple[bytes, bytes], ...] = ()) -> dict[str, str]:
    db.commit()
    request = Request({
        "type": "http", "method": "GET", "scheme": "http", "path": "/stationInfo",
        "client": (host, 54321) if host else None, "headers": list(headers), "query_string": b"",
    })
    response = asyncio.run(station_info(request, db))
    assert response.status_code == 200 and response.media_type == "application/json"
    data = json.loads(bytes(response.body))
    assert set(data) == set(NEUTRAL)
    assert "://" not in str(data) and "Private listening detail" not in str(data)
    return data


def test_catalog_is_not_evidence_of_a_station_for_this_peer(catalog: Session) -> None:
    assert _read(catalog) == NEUTRAL
    _bind(catalog)
    assert _read(catalog, "192.0.2.43") == NEUTRAL


@pytest.mark.parametrize("provider_id", ["", "provider-72"])
def test_fresh_peer_metadata_selects_the_exact_public_station(catalog: Session, provider_id: str) -> None:
    _bind(catalog, provider_id)
    assert _read(catalog) == {**NEUTRAL, "stationId": "72", "name": CURRENT}


@pytest.mark.parametrize("host", [None, "not-an-address", "192.0.2.99"])
def test_headers_cannot_replace_the_actual_peer(catalog: Session, host: str | None) -> None:
    _bind(catalog)
    headers = ((b"x-bose-device-id", ROOM.encode()), (b"x-forwarded-for", IP.encode()))
    assert _read(catalog, host, headers) == NEUTRAL


@pytest.mark.parametrize("headers", [
    ((b"x-device-id", b"ROOM-B"),),
    ((b"x-bose-device-id", b"UNKNOWN"),),
    ((b"x-basswiesn-device-id", b"ROOM-A"), (b"x-device-id", b"ROOM-B")),
    ((b"x-device-id", b"ROOM-A"), (b"x-device-id", b"ROOM-B")),
])
def test_conflicting_device_claims_are_neutral(catalog: Session, headers: tuple[tuple[bytes, bytes], ...]) -> None:
    _bind(catalog)
    assert _read(catalog, headers=headers) == NEUTRAL


@pytest.mark.parametrize("field,value", [
    ("stale", True), ("updated_at", None), ("updated_at", datetime.now(UTC) - timedelta(days=1)),
    ("station_name", "Unrelated"), ("station_id", "72"), ("station_id", None),
    ("provider", "OTHER"), ("source", "AUX"), ("provenance", "UNKNOWN"),
])
def test_incomplete_or_stale_binding_is_neutral(catalog: Session, field: str, value: object) -> None:
    setattr(_bind(catalog), field, value)
    assert _read(catalog) == NEUTRAL


@pytest.mark.parametrize("flag", ["internal", "lab_only"])
def test_private_catalog_entries_are_never_returned(catalog: Session, flag: str) -> None:
    _bind(catalog)
    setattr(catalog.query(Station).filter_by(id=72).one(), flag, True)
    assert _read(catalog) == NEUTRAL


def test_shared_inventory_address_is_not_an_identity(catalog: Session) -> None:
    _bind(catalog)
    catalog.add(Device(device_id="ROOM-C", ip_address=IP))
    assert _read(catalog) == NEUTRAL


def test_duplicate_contract_keys_cannot_select_an_arbitrary_variant(catalog: Session) -> None:
    _bind(catalog, "same-key")
    catalog.add(Station(name=CURRENT, stream_url="https://example.invalid/other", provider_station_id="same-key"))
    assert _read(catalog) == NEUTRAL


def test_provider_key_colliding_with_another_catalog_row_id_is_ambiguous(catalog: Session) -> None:
    _bind(catalog, "71")
    assert _read(catalog) == NEUTRAL
