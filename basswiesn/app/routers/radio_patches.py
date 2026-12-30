"""Explicit LAB patch selection. Saving a plan does NOT modify a radio."""
from __future__ import annotations

from hashlib import sha256
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.db import get_db
from basswiesn.app.db.settings import compare_and_set, find_setting
from basswiesn.app.repositories.device_repository import DeviceRepository
from basswiesn.app.models import Device, Setting
from basswiesn.app.routers.shared import device_or_404
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.radio_patch_policy import catalogue, default_selection, setup_presentation_contract
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.setup_rebuild.candidates import candidate_from_device

router = APIRouter(prefix="/api/lab/radio-patches", tags=["radio-patches"])
PREFIX = "radio_patch_selection:"
Choice = Literal["keep", "enable", "disable"]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    display: Choice = "keep"
    bootlogo: Choice = "keep"
    battery: Choice = "keep"
    battery_kind: Literal["unknown", "original", "compatible_replacement"] = "unknown"
    revision: str


def lab_db(db: Session = Depends(get_db)) -> Session:
    require_lab(db)
    return db


def current(db: Session, device_id: str) -> tuple[str, dict[str, str]]:
    row = find_setting(db, PREFIX + device_id)
    raw = row.value if row else ""
    try:
        saved = json.loads(raw) if raw else default_selection()
        choice = Selection(**saved, revision="").model_dump(exclude={"revision"})
    except (ValueError, TypeError):
        raise HTTPException(409, detail={"code": "PATCH_SELECTION_INVALID"}) from None
    return raw, choice


def revision(device: Device, raw: str) -> str:
    # Two pristine radios previously shared SHA256(""): a stale form could be
    # saved to a different device before either had a stored plan.
    context = [device.device_id, device.model, device.firmware, raw]
    return sha256(json.dumps(context, separators=(",", ":")).encode()).hexdigest()


@router.get("")
def index(response: Response, db: Session = Depends(lab_db)) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    devices = []
    for device in DeviceRepository(db).list_by_name_and_device_id():
        candidate = candidate_from_device(device)
        if candidate is None or candidate.simulated:
            continue
        devices.append({
            "device_id": device.device_id, "name": device.name, "model": device.model,
            "presentation_supported": candidate.supports_presentation,
            "battery_supported": candidate.supports_presentation and candidate.model == "SoundTouch Portable",
        })
    return {"patches": catalogue(), "devices": devices, "radio_contacted": False,
            "installation_available": False, "scope": "PRIVATE_LAB_SELECTION_AND_DOCUMENTATION",
            "setup_presentation": setup_presentation_contract()}


@router.get("/{device_id}/selection")
def selection(device_id: str, response: Response, db: Session = Depends(lab_db)) -> dict[str, object]:
    device = device_or_404(db, device_id)
    require_unprotected_device(device, action="patch_selection_read", requester="radio_patches")
    response.headers["Cache-Control"] = "no-store"
    raw, choice = current(db, device.device_id)
    return {**choice, "device_id": device.device_id, "revision": revision(device, raw), "status": "PLANNED",
            "installed": False, "radio_contacted": False}


@router.put("/{device_id}/selection")
def save_selection(device_id: str, body: Selection, db: Session = Depends(lab_db)) -> dict[str, object]:
    device = device_or_404(db, device_id)
    require_unprotected_device(device, action="patch_selection_save", requester="radio_patches")
    raw, previous = current(db, device.device_id)
    if body.revision != revision(device, raw):
        raise HTTPException(409, detail={"code": "PATCH_SELECTION_CHANGED"})
    # Omitted fields must not enable anything or erase a saved rollback plan.
    plan = {**previous, **body.model_dump(exclude={"revision"}, exclude_unset=True)}
    candidate = candidate_from_device(device)
    if candidate is None or candidate.simulated or (
        not candidate.supports_presentation and plan != default_selection()
    ):
        raise HTTPException(409, detail={"code": "EXACT_PROFILE_REQUIRED"})
    if (plan["battery"] != "keep" or plan["battery_kind"] != "unknown") and device.model != "SoundTouch Portable":
        raise HTTPException(409, detail={"code": "PORTABLE_REQUIRED"})
    if plan["battery"] == "enable" and plan["battery_kind"] != "compatible_replacement":
        raise HTTPException(409, detail={"code": "ORIGINAL_OR_UNKNOWN_BATTERY_DOES_NOT_NEED_PATCH"})
    value = json.dumps(plan, sort_keys=True)
    key = PREFIX + device.device_id
    try:
        if raw:
            if not compare_and_set(db, key, raw, value):
                raise HTTPException(409, detail={"code": "PATCH_SELECTION_CHANGED"})
        else:
            db.add(Setting(key=key, value=value))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, detail={"code": "PATCH_SELECTION_CHANGED"}) from None
    return {"device_id": device.device_id, "status": "PLANNED", "installed": False, "radio_contacted": False,
            "revision": revision(device, value),
            "next": "Exact-image inspection, private package, backup and manual hardware acceptance required."}
