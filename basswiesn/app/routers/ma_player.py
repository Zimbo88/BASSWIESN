"""Session-only Music Assistant audition. A catalog login is not radio consent."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse, Response

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core.admin_boundary import auth_error
from basswiesn.app.routers.lab_dependencies import (
    RoomBusy, RoomID, lab_db, reserve_rooms, target,
)
from basswiesn.app.routers.provider_access import (
    authorized as _authorized, error_response as _error, manager_for as _manager,
)
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.providers.contracts import ProviderAdapter, ProviderError
from basswiesn.app.services.providers.ma_transaction import Receipt, audition
from basswiesn.app.services.providers.music_assistant import MusicAssistantAdapter
from basswiesn.app.services.providers.queue_player import NotReady, QueuePlayer, parse_targets
from basswiesn.app.services.providers.runtime import ProviderRuntimeConfig

router = APIRouter(prefix="/api/lab/music-assistant", tags=["ma-player"])


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: RoomID
    item_id: str = Field(pattern=r"^library://track/[1-9][0-9]{0,17}$")
    confirm: bool
    operation: Literal["check", "play"]
    approval: str | None = Field(default=None, pattern=r"^[a-f0-9]{48}$")


class LibraryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str = Field(min_length=1, max_length=200)


class Candidate(BaseModel):
    item_id: str
    name: str
    artists: tuple[str, ...]


class Matches(BaseModel):
    items: list[Candidate]


def _describe(model: type[BaseModel]) -> dict[str, object]:
    # Keep a size-limited streaming body and avoid reflecting a rejected
    # approval in validation errors, but publish the actual request shape.
    return {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": model.model_json_schema()}},
        }
    }


async def _body(request: Request) -> bytes:
    try:
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise ValueError
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > 1024:
                raise ValueError
            data.extend(part)
        return bytes(data)
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_PLAYER_REQUEST"}) from None


@router.post(
    "/tracks", dependencies=[Depends(lab_db)], response_model=Matches, openapi_extra=_describe(LibraryQuery)
)
async def tracks(request: Request) -> Response:
    if not _authorized(request):
        return auth_error("AUTH_REQUIRED", 401)
    try:
        query = LibraryQuery.model_validate_json(await _body(request))
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_PLAYER_REQUEST"}) from None

    async def perform(adapter: ProviderAdapter) -> Response:
        if not isinstance(adapter, MusicAssistantAdapter):
            raise NotReady("PLAYER_NOT_CONFIGURED")
        page = await adapter.library_tracks(query.query)
        return JSONResponse(
            {
                "items": [
                    {"item_id": item.item_id, "name": item.name, "artists": item.artists}
                    for item in page.items
                    if item.media_type == "track" and item.item_id.startswith("library://track/")
                ]
            },
            headers={"Cache-Control": "no-store"},
        )

    try:
        async with asyncio.timeout(12):
            return await _manager(request).player_transaction(perform)
    except ProviderError as error:
        return _error(error)
    except NotReady as exc:
        raise HTTPException(409, detail={"code": str(exc)}) from None
    except asyncio.TimeoutError:
        raise HTTPException(504, detail={"code": "PLAYER_TIMEOUT"}) from None


@router.post("/audition", response_model=Receipt, openapi_extra=_describe(Trial))
async def audition_track(request: Request, db: Session = Depends(lab_db)) -> Response:
    if not _authorized(request):
        return auth_error("AUTH_REQUIRED", 401)
    try:
        body = Trial.model_validate_json(await _body(request))
        if not body.confirm or (body.approval is None) != (body.operation == "check"):
            raise ValueError
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_PLAYER_REQUEST"}) from None

    async def perform(adapter: ProviderAdapter) -> Receipt:
        config = ProviderRuntimeConfig.from_environment()
        bound = parse_targets(config.music_assistant_dlna_targets).get(body.device_id)
        if not bound or not isinstance(adapter, MusicAssistantAdapter):
            raise NotReady("PLAYER_NOT_CONFIGURED")
        device = target(db, body.device_id)
        if device.device_id != body.device_id:
            raise NotReady("TARGET_CHANGED")
        address = device.ip_address
        with reserve_rooms(address):
            player = QueuePlayer(adapter, bound, address)
            owner = sha256(request.state.admin_session.csrf_token.encode()).hexdigest()
            return await audition(
                db,
                device,
                player,
                body.item_id,
                owner,
                body.approval,
                factory=SoundTouchClient,
                guard=enforce_ip_write_guard,
                disconnected=request.is_disconnected,
            )

    try:
        with immediate_policy_reads():
            result = await _manager(request).player_transaction(perform)
        return JSONResponse(result.model_dump(), headers={"Cache-Control": "no-store"})
    except ProviderError as error:
        return _error(error)
    except (NotReady, RoomBusy) as exc:
        raise HTTPException(409, detail={"code": str(exc)}) from None
    except HTTPException as exc:
        raise HTTPException(exc.status_code, detail={"code": "ROOM_ACCESS_DENIED"}) from None
    except asyncio.TimeoutError:
        raise HTTPException(504, detail={"code": "PLAYER_TIMEOUT"}) from None
    except Exception:
        raise HTTPException(409, detail={"code": "PLAYER_UNCONFIRMED"}) from None
