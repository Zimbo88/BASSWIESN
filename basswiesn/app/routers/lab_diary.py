"""Private LAB listening history. Neither endpoint contacts a device."""
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.routers.lab_dependencies import PrivateInput, lab_db
from basswiesn.app.services import lab_diary

router = APIRouter(prefix="/api/lab/diary", tags=["lab-diary"])


class DiaryRequest(PrivateInput):
    device_id: str = Field(default="", max_length=128)
    period: lab_diary.Period = "day"
    # The 62 x 24-hour window may reach an extra local date across spring DST.
    # _window still rejects any period ending on or before that exact cutoff.
    offset: int = Field(default=0, ge=0, le=63)
    search: str = Field(default="", max_length=120)
    station: str = Field(default="", max_length=128)
    page: int = Field(default=0, ge=0, le=100000)


class DiaryConsent(PrivateInput):
    device_id: str = Field(min_length=1, max_length=128)
    action: lab_diary.RecordingAction
    consent_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.post("")
def diary(body: DiaryRequest, response: Response, db: Session = Depends(lab_db)) -> dict[str, Any]:
    # POST avoids writing listening history searches into URL access logs.
    response.headers["Cache-Control"] = "no-store"
    try:
        with db.no_autoflush:
            return lab_diary.report(db, now=datetime.now(UTC), **body.model_dump())
    except ValueError as exc:
        code = str(exc)
        if code not in {"DIARY_ROOM_UNAVAILABLE", "DIARY_PERIOD", "DIARY_SELECT_ROOM", "DIARY_NARROW"}:
            code = "DIARY_INVALID"
        raise HTTPException(422, detail={"code": code}) from None


@router.post("/recording")
def recording(body: DiaryConsent, response: Response, db: Session = Depends(lab_db)) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    try:
        lab_diary.recording(db, body.device_id, body.action, datetime.now(UTC), body.consent_revision)
        db.commit()
    except (ValueError, IntegrityError):
        db.rollback()
        raise HTTPException(409, detail={"code": "DIARY_NOT_CHANGED"}) from None
    return {"recording": body.action in {"enable", "enable_passive"}, "cleared": body.action == "clear"}
