"""Local wall clock and a shared, session-only weather reading for LAB."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse

from basswiesn.app.core.admin_requests import read_admin_object
from basswiesn.app.core.admin_store import AdminSession
from basswiesn.app.routers.lab_dependencies import lab_db
from basswiesn.app.services import lab_weather as weather

router = APIRouter(prefix="/api/lab/weather", tags=["lab-weather"])


def _authorized(request: Request) -> bool:
    config = getattr(request.app.state, "admin_settings", None)
    return (getattr(config, "admin_auth_mode", None) == "required"
            and isinstance(getattr(request.state, "admin_session", None), AdminSession))


def _response(db: Session, authorized: bool) -> JSONResponse:
    return JSONResponse(weather.dashboard(db, datetime.now(UTC), authorized=authorized),
                        headers={"Cache-Control": "no-store"})


@router.get("")
def clock(request: Request, db: Session = Depends(lab_db)) -> JSONResponse:
    return _response(db, _authorized(request))


async def _payload(request: Request) -> dict[str, Any]:
    # AdminBoundary verifies the origin and CSRF header before binding a
    # session. Legacy LAN mode has neither and can only see the clock.
    if not _authorized(request):
        raise HTTPException(401, detail={"code": "AUTH_REQUIRED"})
    try:
        body = await read_admin_object(request, limit=512)
        if type(body.get("revision")) is not int or body["revision"] < 0:
            raise ValueError
        return body
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_OBSERVATION"}) from None


def _save(db: Session, body: dict[str, Any], *, clear: bool) -> JSONResponse:
    try:
        revision = body.pop("revision")
        if clear and body:
            raise ValueError
        sample = None if clear else weather.Observation.model_validate(body)
        weather.publish(db, datetime.now(UTC), revision, sample)
    except weather.Conflict:
        raise HTTPException(409, detail={"code": "WEATHER_CHANGED"}) from None
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_OBSERVATION"}) from None
    return _response(db, True)


@router.post("")
def record(body: dict[str, Any] = Depends(_payload), db: Session = Depends(lab_db)) -> JSONResponse:
    return _save(db, body, clear=False)


@router.post("/clear")
def clear_observation(body: dict[str, Any] = Depends(_payload), db: Session = Depends(lab_db)) -> JSONResponse:
    return _save(db, body, clear=True)
