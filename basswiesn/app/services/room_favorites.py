"""Server-side shortcuts and explicit, read-only inspection of saved rooms."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from hashlib import sha256
import json
from typing import Annotated, Any, NoReturn
from xml.etree import ElementTree as ET

from fastapi import HTTPException
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.core.rejections import OperationRejected, StateConflict
from basswiesn.app.models import Device, MultiroomScenario, RuntimeState, Station, utc_now
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.protected_devices import is_protected_device, require_unprotected_device
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.room_topology import Failure, RejoinApproval, Topology, checked_addresses, compare
from basswiesn.app.services.station_reserve import catalog_revision
from basswiesn.app.services.zone_changes import ZonePorts, read_zone

Identity = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")]
Version = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
SlotNumber = Annotated[int, Field(ge=7, le=12)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Assignment(Contract):
    station_id: int = Field(gt=0)
    catalog_revision: Version


class SlotRef(Contract):
    number: SlotNumber
    revision: Version


class SlotEdit(SlotRef):
    station: Assignment | None


class Slot(SlotEdit):
    available: bool


class Bank(Contract):
    device_id: Identity
    slots: list[Slot]


class GroupRef(Contract):
    id: int = Field(gt=0)
    revision: Version


class ReviewedGroup(GroupRef):
    observed_revision: Version


class GroupStatus(GroupRef):
    topology: Topology


class GroupInput(Contract):
    name: str = Field(min_length=1, max_length=60)
    master_device_id: Identity
    member_device_ids: list[Identity] = Field(min_length=1, max_length=15)


class SavedGroup(GroupRef, GroupInput):
    pass


def _conflict() -> NoReturn:
    raise StateConflict({"code": "FAVORITE_CHANGED"})


def _radio(db: Session, identity: str) -> Device:
    device = db.query(Device).filter_by(device_id=identity).one_or_none()
    if not device or device.device_id != identity:
        _conflict()
    require_unprotected_device(device, action="room_favorite", requester="room_favorites")
    return device


def _hash(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def _key(identity: str, number: int) -> str:
    return f"lab:room-slot:{_hash(identity)}:{number}"


def _matches(item: Assignment, station: Station | None) -> bool:
    return bool(
        station
        and not (station.internal or station.purpose or station.lab_only)
        and item.station_id == station.id
        and item.catalog_revision == catalog_revision(station)
    )


def _slot(db: Session, key: str, number: int, raw: str | None) -> Slot:
    # Each new value includes the prior revision. Clearing and reassigning
    # the same station must not revive an old tab's approval.
    station = None
    if raw is not None:
        try:
            edit = SlotEdit.model_validate_json(raw)
        except ValidationError:
            _conflict()
        if edit.number != number:
            _conflict()
        station = edit.station
    return Slot(
        number=number,
        station=station,
        revision=_hash(key + ":" + (raw or "")),
        available=station is not None and _matches(station, db.get(Station, station.station_id)),
    )


def bank(db: Session, identity: str) -> Bank:
    _radio(db, identity)
    keys = {_key(identity, number): number for number in range(7, 13)}
    data = {row.key: row.value for row in db.query(RuntimeState).filter(RuntimeState.key.in_(keys))}
    return Bank(device_id=identity, slots=[_slot(db, k, n, data.get(k)) for k, n in keys.items()])


def edit_slot(db: Session, identity: str, edit: SlotEdit) -> Bank:
    _radio(db, identity)
    if edit.station and not _matches(edit.station, db.get(Station, edit.station.station_id)):
        _conflict()
    key = _key(identity, edit.number)
    query = db.query(RuntimeState).filter_by(key=key)
    row = query.one_or_none()
    if _slot(db, key, edit.number, row.value if row else None).revision != edit.revision:
        _conflict()
    value = edit.model_dump_json()
    if row:
        if (
            query.filter_by(value=row.value).update(
                {"value": value, "updated_at": utc_now()}, synchronize_session=False
            )
            != 1
        ):
            _conflict()
    else:
        db.add(RuntimeState(key=key, value=value))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        _conflict()
    return bank(db, identity)


def _approval(db: Session, verify: Callable[[], None]) -> Callable[[], bool]:
    """Check at entry and return a fence for lock acquisition and first dispatch."""
    verify()

    def current() -> bool:
        # A concurrent tab edits local state without taking radio ownership.
        # Never use an existing ORM snapshot as evidence after an await.
        db.expire_all()
        try:
            require_lab(db)
            verify()
        except (HTTPException, OperationRejected):
            return False
        return True

    return current


def check_slot(db: Session, identity: str, station: Station, body: dict[str, Any]) -> Callable[[], bool]:
    require_lab(db)
    try:
        ref = SlotRef.model_validate(body["room_slot"])
    except ValidationError:
        _conflict()
    if (
        set(body) - {"room_slot", "trigger", "trigger_type", "dry_run", "safe_volume"}
        or type(body.get("dry_run")) is not bool
        or body.get("trigger") != "webui"
        or body.get("trigger_type") != "station"
    ):
        _conflict()
    key = _key(identity, ref.number)
    station_id = station.id

    def verify() -> None:
        _radio(db, identity)
        raw = db.query(RuntimeState.value).filter_by(key=key).scalar()
        slot = _slot(db, key, ref.number, raw)
        if (
            slot.revision != ref.revision
            or not slot.available
            or slot.station is None
            or slot.station.station_id != station_id
        ):
            _conflict()

    return _approval(db, verify)


def _projection(row: MultiroomScenario) -> SavedGroup | None:
    # Scenes with a station, volume, hardware binding or description are
    # managed in the advanced scene editor, not silently simplified here.
    if (
        not row.preserve_volumes
        or row.station_id is not None
        or row.volume is not None
        or row.trigger_device_id
        or row.trigger_button is not None
        or row.description
    ):
        return None
    ids = row.member_device_ids.split(",")
    if len(set([row.master_device_id, *ids])) != 1 + len(ids):
        return None
    data = [row.id, row.name, row.master_device_id, ids, row.updated_at.isoformat()]
    try:
        return SavedGroup(
            id=row.id,
            name=row.name,
            master_device_id=row.master_device_id,
            member_device_ids=ids,
            revision=_hash(json.dumps(data)),
        )
    except ValidationError:
        return None


def groups(db: Session) -> list[SavedGroup]:
    rows = db.query(MultiroomScenario).order_by(MultiroomScenario.name).all()
    saved = [group for row in rows if (group := _projection(row)) is not None]
    if not saved:
        return []
    eligible = {r.device_id for r in db.query(Device) if not is_protected_device(r)}
    return [
        group
        for group in saved
        if group.master_device_id in eligible and eligible.issuperset(group.member_device_ids)
    ]


def save_group(db: Session, data: GroupInput) -> SavedGroup:
    name = data.name.strip()
    ids = [data.master_device_id, *data.member_device_ids]
    if not name or not name.isprintable() or len(set(ids)) != len(ids):
        _conflict()
    for identity in ids:
        _radio(db, identity)
    row = MultiroomScenario(
        name=name,
        master_device_id=data.master_device_id,
        member_device_ids=",".join(data.member_device_ids),
        preserve_volumes=True,
    )
    db.add(row)
    try:
        # Never overwrite an existing (possibly automated) scenario by name.
        db.commit()
    except IntegrityError:
        db.rollback()
        raise StateConflict({"code": "GROUP_NAME_USED"}) from None
    saved = _projection(row)
    if not saved:
        _conflict()
    return saved


def _saved(db: Session, ref: GroupRef) -> SavedGroup:
    row = db.get(MultiroomScenario, ref.id, populate_existing=True)
    group = _projection(row) if row is not None else None
    if not group or group.revision != ref.revision:
        _conflict()
    return group


def _participants(db: Session, group: SavedGroup) -> dict[str, Device]:
    identities = [group.master_device_id, *group.member_device_ids]
    devices = {key: _radio(db, key) for key in identities}
    try:
        checked_addresses({key: item.ip_address for key, item in devices.items()})
    except ValueError:
        _conflict()
    return devices


async def group_status(db: Session, ref: GroupRef, ports: ZonePorts) -> GroupStatus:
    require_lab(db)
    group = _saved(db, ref)
    master = group.master_device_id
    devices = _participants(db, group)
    ids = list(devices)
    targets = {key: item.ip_address for key, item in devices.items()}
    frozen = {key: device_fingerprint(item) for key, item in devices.items()}
    readings: dict[str, str] = {}
    failures: dict[str, Failure] = {}

    def guard(key: str) -> Device:
        item = _radio(db, key)
        if device_fingerprint(item) != frozen[key]:
            _conflict()
        ports.guard(db, item)
        return item

    def validate() -> None:
        db.expire_all()
        require_lab(db)
        _saved(db, ref)
        for key in ids:
            guard(key)

    async with device_transaction(ids):
        validate()
        # Bound the entire read as well as each participant. No background
        # scan or retry is started for a missing room.
        deadline = asyncio.get_running_loop().time() + 20
        for key in ids:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            db.expire_all()
            require_lab(db)
            _saved(db, ref)
            item = guard(key)
            try:
                async with asyncio.timeout(min(6, remaining)):
                    _, raw = await read_zone(item, ports)
                readings[key] = raw["/getZone"]
            except IdentityMismatch:
                failures[key] = "IDENTITY_MISMATCH"
            except (ValueError, ET.ParseError):
                failures[key] = "INVALID"
            except (httpx.HTTPError, OSError):
                failures[key] = "UNAVAILABLE"
        validate()
    topology = compare(master, targets, readings, failures)
    return GroupStatus(id=ref.id, revision=ref.revision, topology=topology)


def check_group(db: Session, payload: dict[str, Any]) -> RejoinApproval:
    require_lab(db)
    try:
        ref = ReviewedGroup.model_validate(payload["room_group"])
    except ValidationError:
        _conflict()
    master = payload.get("master_device_id")
    members = payload.get("member_device_ids")
    if (
        not isinstance(members, list)
        or not all(isinstance(item, str) for item in members)
        or type(payload.get("dry_run")) is not bool
        or payload.get("preserve_volumes") is not True
        or payload.get("set_start_volumes") is not False
        or payload.get("start_volumes") != {}
        or payload.get("station_id") is not None
        or payload.get("preset_button") is not None
        or payload.get("latency_mode") != "SYNC_TO_ZONE"
    ):
        _conflict()
    expected_members = sorted(members)

    def verify() -> None:
        group = _saved(db, ref)
        if group.master_device_id != master or sorted(group.member_device_ids) != expected_members:
            _conflict()
        _participants(db, group)

    return RejoinApproval(_approval(db, verify), ref.observed_revision)
