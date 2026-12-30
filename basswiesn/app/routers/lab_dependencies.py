"""Shared LAB access, target and input contracts. No feature router imports."""
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock
from typing import Annotated, Self

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, StrictBool, ValidationError, model_validator
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.db import get_db
from basswiesn.app.models import Device
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.write_guard import device_or_404


def lab_db(db: Session = Depends(get_db)) -> Session:
    require_lab(db)
    return db


def target(db: Session, identity: str) -> Device:
    device = device_or_404(db, identity)
    require_unprotected_device(device, action="lab_workbench", requester="lab_workbench")
    return device


RoomID = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")]


class Consent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: StrictBool


class ZoneConsent(Consent):
    device_ids: list[RoomID] = Field(min_length=2, max_length=8)

    @model_validator(mode="wrap")
    @classmethod
    def private_selection(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        try:
            rooms = handler(value)
        except ValidationError:
            raise HTTPException(422, detail={"code": "INVALID_ROOM_SELECTION"}) from None
        if len(set(map(str.upper, rooms.device_ids))) != len(rooms.device_ids):
            raise HTTPException(422, detail={"code": "INVALID_ROOM_SELECTION"})
        return rooms


def inspection_client(address: str, device_id: str) -> SoundTouchClient:
    return SoundTouchClient(address, device_id=device_id, get_timeout=2,
                            request_purpose="firmware_lab", trigger="manual")


class RoomBusy(ValueError):
    def __init__(self) -> None:
        super().__init__("ROOM_BUSY")


_reserved: set[str] = set()
_guard = Lock()


@contextmanager
def reserve_rooms(*addresses: str) -> Iterator[None]:
    """Non-blocking, process-local admission for overlapping LAB observations.

    Claim the whole selection or none. Never hold the mutex during I/O.
    This does not replace stable-ID ownership or write preconditions.
    """
    peers = {canonical_peer(address) for address in addresses if address}
    if not peers or "" in peers or len(peers) != len(addresses):
        raise RoomBusy()
    with _guard:
        if not _reserved.isdisjoint(peers):
            raise RoomBusy()
        _reserved.update(peers)
    try:
        yield
    finally:
        with _guard:
            _reserved.difference_update(peers)


class PrivateInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    @model_validator(mode="wrap")
    @classmethod
    def private_errors(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        try:
            return handler(value)
        except ValidationError:
            raise HTTPException(422, detail={"code": "INVALID_INPUT"}) from None
