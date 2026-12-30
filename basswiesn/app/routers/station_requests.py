"""Bind only the HTTP-specific parts of a verified station start."""
from collections.abc import Callable, Sequence
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from basswiesn.app.models import Device
from basswiesn.app.routers.shared import station_error_response
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.orion import OrionLocationError, StationDescriptor, station_location
from basswiesn.app.services.radio_client_factory import radio_client_for
from basswiesn.app.services.station_activation import StartFailure, StationClient, start_station
from basswiesn.app.services.station_playback import STATION_READBACK_ATTEMPTS, STATION_READBACK_INTERVAL_SECONDS


def location_or_409(descriptor: StationDescriptor, db: Session, request: Request | None = None) -> str:
    try:
        return station_location(descriptor, db=db, request_host=request.headers.get("host", "") if request else "")
    except OrionLocationError as exc:
        raise HTTPException(status_code=409, detail={"error": str(exc), "hint": "BASSWIESN Host IP setzen"}) from exc


async def start(
    device_id: str, station_id: int, payload: dict[str, Any], request: Request | None, db: Session, *,
    participants: Sequence[Device] | None = None,
    return_history_id: int | None = None, recall_revision: str | None = None,
    expected_unmuted: tuple[Selection, int] | None = None,
    client: StationClient | None = None,
    resolve: Callable[[StationDescriptor, Session, Request | None], str] | None = None,
    attempts: int = STATION_READBACK_ATTEMPTS, interval: float = STATION_READBACK_INTERVAL_SECONDS,
) -> dict[str, Any]:
    # Only the server can supply participants and revision evidence. Browser
    # payloads are passed as data, never unpacked into transaction arguments.
    address = resolve if resolve is not None else location_or_409
    try:
        return await start_station(
            db, device_id, station_id, payload,
            resolve=lambda descriptor: address(descriptor, db, request),
            client=client if client is not None else radio_client_for, participants=participants,
            return_history_id=return_history_id, recall_revision=recall_revision,
            expected_unmuted=expected_unmuted, attempts=attempts, interval=interval,
        )
    except StartFailure as exc:
        raise station_error_response(exc) from None
