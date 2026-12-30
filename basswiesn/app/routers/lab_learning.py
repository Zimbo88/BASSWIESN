"""LAB simulator and reusable app-only display profiles. No hardware routes."""
import hashlib
import json
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from basswiesn.app.repositories.runtime_state import RuntimeRepository
from basswiesn.app.models import RuntimeState
from basswiesn.app.routers.lab_dependencies import lab_db
from basswiesn.app.services.lab_learning import SCENARIOS, preview_profile, simulate
from basswiesn.app.services.media_lab import (
    DeliveryError, WindowScenario, check_late_join, check_windows, distribute, synthetic_blocks,
)
from basswiesn.app.services.station_metadata import DisplayPreference, validate_display_preference

router = APIRouter(prefix="/api/lab/learning", tags=["lab-learning"])
PREFIX = "lab:display-profile:"
LIMIT = 30


class SimulationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Literal["network_loss", "stale_ip", "metadata_missing", "reporting_failure", "provider_unavailable", "invalid_source", "partial_zone"]
    step: int = Field(default=0, ge=0, le=3, strict=True)


class WindowCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scenario: WindowScenario


@router.post("/window-check")
def window_check(body: WindowCheck, db: Session = Depends(lab_db)) -> dict[str, int | bool | str]:
    try:
        return check_windows(body.scenario)
    except DeliveryError:
        raise HTTPException(503, detail={"code": "MEDIA_COMPARISON_FAILED"}) from None


class MediaCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    readers: int = Field(ge=2, le=8)
    stall_last: bool = False
    late_join: bool = False


@router.post("/media-check")
async def media_check(body: MediaCheck, db: Session = Depends(lab_db)) -> dict[str, int | bool]:
    # No addresses, uploads, subprocesses or source selectors on this web route.
    try:
        if body.late_join:
            if body.stall_last:
                raise HTTPException(422, detail={"code": "MEDIA_CONFLICTING_SCENARIOS"})
            return await check_late_join(body.readers)
        result = await distribute(synthetic_blocks(), body.readers, stall_last=body.stall_last)
    except DeliveryError:
        raise HTTPException(503, detail={"code": "MEDIA_COMPARISON_FAILED"}) from None
    return {
        "synthetic": True, "radio_contacted": False, "readers": result.readers,
        "complete": result.complete, "dropped": result.dropped,
        "source_bytes": result.source_bytes, "delivered_bytes": result.delivered_bytes,
    }


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: list[str] = Field(max_length=5)
    field_order: list[str] = Field(max_length=5)

    @model_validator(mode="after")
    def check(self):
        validate_display_preference(DisplayPreference("CUSTOM", "other" in self.fields,
                                                     tuple(self.fields), tuple(self.field_order)))
        return self


class Preview(Layout):
    scenario: Literal["normal", "missing", "long"] = "normal"


class Profile(Layout):
    name: str = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def clean_name(self):
        self.name = self.name.strip()
        if not self.name or any(not c.isprintable() for c in self.name):
            raise ValueError("invalid profile name")
        return self


class DeleteProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


def item(row):
    try:
        data = Profile.model_validate_json(row.value).model_dump()
    except ValueError:
        raise HTTPException(409, detail={"code": "PROFILE_INVALID"})
    return {"id": row.key.removeprefix(PREFIX), **data,
            "revision": hashlib.sha256(row.value.encode()).hexdigest()}


@router.get("/simulator")
def scenarios(db: Session = Depends(lab_db)):
    return {"scenarios": [{"id": key, "steps": len(steps)} for key, steps in SCENARIOS.items()],
            "synthetic": True, "radio_contacted": False}


@router.post("/simulator")
def run_simulator(body: SimulationBody, db: Session = Depends(lab_db)):
    return simulate(body.scenario, body.step)


@router.post("/display-preview")
def preview(body: Preview, db: Session = Depends(lab_db)):
    return preview_profile(body.fields, body.field_order, body.scenario)


@router.get("/display-profiles")
def profiles(db: Session = Depends(lab_db)):
    rows = RuntimeRepository(db).by_key(PREFIX, limit=LIMIT + 1)
    return {"items": [item(row) for row in rows[:LIMIT]], "limit": LIMIT,
            "truncated": len(rows) > LIMIT, "radio_contacted": False}


@router.post("/display-profiles")
def save_profile(body: Profile, db: Session = Depends(lab_db)):
    # Serialize capacity check and insertion in SQLite, including concurrency.
    profiles = RuntimeRepository(db)
    profiles.begin_immediate()
    if profiles.count(PREFIX) >= LIMIT:
        raise HTTPException(409, detail={"code": "PROFILE_LIMIT"})
    row = RuntimeState(key=PREFIX + uuid4().hex, value=json.dumps(body.model_dump(), ensure_ascii=False, sort_keys=True))
    db.add(row)
    db.commit()
    return {"profile": item(row), "radio_contacted": False, "applied_to_radio": False}


@router.delete("/display-profiles/{profile_id}")
def remove_profile(profile_id: str, body: DeleteProfile, db: Session = Depends(lab_db)):
    if len(profile_id) != 32 or any(c not in "0123456789abcdef" for c in profile_id):
        raise HTTPException(404, detail={"code": "PROFILE_NOT_FOUND"})
    profiles = RuntimeRepository(db)
    profiles.begin_immediate()
    row = profiles.find(PREFIX + profile_id)
    if row is None:
        raise HTTPException(404, detail={"code": "PROFILE_NOT_FOUND"})
    if item(row)["revision"] != body.revision:
        raise HTTPException(409, detail={"code": "PROFILE_CHANGED"})
    db.delete(row)
    db.commit()
    return {"deleted": True, "radio_contacted": False}
