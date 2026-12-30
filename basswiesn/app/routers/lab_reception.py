"""Edit a local LAB receive plan. No tuning, publication or playback route."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse

from basswiesn.app.core.admin_requests import read_admin_object
from basswiesn.app.routers.lab_dependencies import lab_db
from basswiesn.app.services import lab_reception as reception

router = APIRouter(prefix="/api/lab/reception", tags=["lab-reception"])


@router.get("")
def catalogue(db: Session = Depends(lab_db)) -> JSONResponse:
    try:
        return JSONResponse(reception.describe(db), headers={"Cache-Control": "no-store"})
    except reception.Rejected as exc:
        raise HTTPException(409, detail={"code": str(exc)}) from None


async def _payload(request: Request) -> dict[str, Any]:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, detail={"code": "JSON_REQUIRED"})
    try:
        body = await read_admin_object(request, limit=2048)
        if type(body.get("revision")) is not int or body["revision"] < 0:
            raise ValueError
        return body
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_PLAN"}) from None


@router.post("/{kind}")
def adjust(kind: Literal["tuner", "programme", "remove"], body: dict[str, Any] = Depends(_payload),
           db: Session = Depends(lab_db)) -> JSONResponse:
    revision = body.pop("revision")
    try:
        action: reception.Tuner | reception.Programme | reception.Remove
        if kind == "tuner":
            action = reception.Tuner.model_validate(body)
        elif kind == "programme":
            action = reception.Programme.model_validate(body)
        else:
            action = reception.Remove.model_validate(body)
        reception.change(db, revision, action)
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_PLAN"}) from None
    except reception.Rejected as exc:
        raise HTTPException(409, detail={"code": str(exc)}) from None
    return catalogue(db)
