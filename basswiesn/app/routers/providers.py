"""Session-only provider catalogs; outbound reads require explicit POST + CSRF."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse, Response

from basswiesn.app.core.admin_boundary import auth_error
from basswiesn.app.routers.provider_access import (
    authorized as _authorized, error_response as _error, manager_for as _manager,
)
from basswiesn.app.services.providers.contracts import ProviderError, ProviderErrorCode

router = APIRouter(prefix="/api/providers", tags=["provider-catalogs"])
Operation = Literal["search", "browse", "metadata", "resolve", "health"]


@router.get("")
async def providers(request: Request) -> Response:
    if not _authorized(request):
        return auth_error("AUTH_REQUIRED", 401)
    manager = _manager(request)
    return JSONResponse({"providers": [
        {**asdict(descriptor), "health": asdict(manager.cached_health(descriptor.provider_id))}
        for descriptor in manager.descriptors()
    ]}, headers={"Cache-Control": "no-store"})


@router.get("/{provider_id}/health")
async def cached_health(provider_id: str, request: Request) -> Response:
    if not _authorized(request):
        return auth_error("AUTH_REQUIRED", 401)
    try:
        return JSONResponse(asdict(_manager(request).cached_health(provider_id)), headers={"Cache-Control": "no-store"})
    except ProviderError as exc:
        return _error(exc)


async def _operation(provider_id: str, request: Request, operation: Operation) -> Response:
    if not _authorized(request):
        return auth_error("AUTH_REQUIRED", 401)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 4096:
            return _error(ProviderError(ProviderErrorCode.INVALID_REQUEST))
    try:
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise ValueError
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError
        manager = _manager(request)
        if operation in {"search", "browse"}:
            key = "query" if operation == "search" else "parent"
            if set(body) - {key, "limit", "offset"}:
                raise ValueError
            value = body.get(key, "")
            limit, offset = body.get("limit", 25), body.get("offset", 0)
            if not isinstance(value, str) or type(limit) is not int or type(offset) is not int:
                raise ValueError
            page = await (manager.search(provider_id, value, limit=limit, offset=offset)
                          if operation == "search" else manager.browse(provider_id, value, limit=limit, offset=offset))
            result = asdict(page)
        elif operation in {"metadata", "resolve"}:
            if set(body) != {"item_id"} or not isinstance(body["item_id"], str):
                raise ValueError
            result = (asdict(await manager.metadata(provider_id, body["item_id"])) if operation == "metadata"
                      else asdict(await manager.resolve(provider_id, body["item_id"])))
        else:
            if body:
                raise ValueError
            result = asdict(await manager.health(provider_id))
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except ProviderError as exc:
        return _error(exc)
    except (ValueError, UnicodeError, RecursionError):
        return _error(ProviderError(ProviderErrorCode.INVALID_REQUEST))


@router.post("/{provider_id}/search")
async def search(provider_id: str, request: Request) -> Response:
    return await _operation(provider_id, request, "search")


@router.post("/{provider_id}/browse")
async def browse(provider_id: str, request: Request) -> Response:
    return await _operation(provider_id, request, "browse")


@router.post("/{provider_id}/metadata")
async def metadata(provider_id: str, request: Request) -> Response:
    return await _operation(provider_id, request, "metadata")


@router.post("/{provider_id}/resolve")
async def resolve(provider_id: str, request: Request) -> Response:
    return await _operation(provider_id, request, "resolve")


@router.post("/{provider_id}/health")
async def health(provider_id: str, request: Request) -> Response:
    return await _operation(provider_id, request, "health")
