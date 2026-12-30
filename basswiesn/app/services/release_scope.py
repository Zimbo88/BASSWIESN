"""Explicit LAB entry for experimental workflows, not an auth boundary."""
from fastapi import HTTPException
from sqlalchemy.orm import Session
from basswiesn.app.models import Setting


def ui_lab_active(db: Session) -> bool:
    # This is the operator's interface mode, not the optional diagnostics flag.
    mode: object = db.query(Setting.value).filter_by(key="ui_mode").scalar()
    return mode == "lab"


def require_lab(db: Session) -> None:
    if not ui_lab_active(db):
        raise HTTPException(409, detail={"code": "LAB_MODE_REQUIRED"})
