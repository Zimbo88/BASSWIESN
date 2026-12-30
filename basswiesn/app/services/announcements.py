"""LAB-only local plan records. No speech engine, queue worker or radio action."""
from __future__ import annotations

from datetime import UTC, datetime
import json
import re
from typing import Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings, is_safe_radio_host
from basswiesn.app.models import AnnouncementJob, Device, Setting
from basswiesn.app.services.device_policy import CircuitState, DeviceClass, policy_for_device, should_poll
from basswiesn.app.services.events import create_event
from basswiesn.app.services.protected_devices import is_protected_device
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety


MAX_TTS_TEXT_LENGTH = 300
MAX_PLAN_VOLUME = 30
CONFIRMATION = "BASSWIESN ANNOUNCEMENT"


class AnnouncementDraft(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    device_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")
    text: str = Field(min_length=1, max_length=MAX_TTS_TEXT_LENGTH, repr=False)
    language: str = Field(default="de", pattern=r"^[a-z]{2}(?:[-_](?:[a-zA-Z]{2}|Hans|Hant|hans|hant))?$")
    volume: int = Field(default=20, ge=0, le=MAX_PLAN_VOLUME)
    max_volume: int = Field(default=MAX_PLAN_VOLUME, ge=0, le=MAX_PLAN_VOLUME)
    confirmation: str = Field(default="", max_length=80, repr=False)

    @model_validator(mode="after")
    def valid_draft(self) -> Self:
        if not self.text.strip() or not self.text.isprintable() or self.volume > self.max_volume:
            raise ValueError("invalid announcement")
        return self


class AnnouncementRejected(ValueError):
    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.status = status


def announcements_status() -> dict[str, object]:
    return {
        "enabled": get_settings().experimental_announcements,
        "experimental": True,
        "lab_required": True,
        "planning_only": True,
        "execution_available": False,
        "cloud_required": False,
        "background_services_started": False,
        "text_limit": MAX_TTS_TEXT_LENGTH,
        "volume_limit": MAX_PLAN_VOLUME,
    }


def _validate_target(db: Session, device_id: str) -> None:
    device = db.scalar(select(Device).filter_by(device_id=device_id).execution_options(populate_existing=True))
    if device is None or device.device_id != device_id:
        raise AnnouncementRejected("ANNOUNCEMENT_TARGET_UNKNOWN", 404)
    if is_protected_device(device):
        raise AnnouncementRejected("ANNOUNCEMENT_TARGET_PROTECTED", 403)
    if not device.identity_verified or not is_safe_radio_host(device.ip_address) or db.scalar(
        select(Device.id).where(Device.ip_address == device.ip_address, Device.id != device.id).limit(1)
    ) is not None:
        raise AnnouncementRejected("ANNOUNCEMENT_IDENTITY_UNCONFIRMED")
    if load_audio_safety(db, device_id).locked:
        raise AnnouncementRejected("ANNOUNCEMENT_AUDIO_LOCKED")
    try:
        policy = policy_for_device(device, db)
    except (ValueError, AttributeError, TypeError, OverflowError, RecursionError):
        raise AnnouncementRejected("ANNOUNCEMENT_POLICY_UNAVAILABLE") from None
    if (not device.reachable or policy.device_class == DeviceClass.UNKNOWN
            or policy.circuit_state != CircuitState.CLOSED or not should_poll(policy).allowed):
        raise AnnouncementRejected("ANNOUNCEMENT_TARGET_NOT_READY")


def _checked_preview(db: Session, payload: dict[str, object]) -> tuple[AnnouncementDraft, dict[str, object]]:
    require_lab(db)
    try:
        draft = AnnouncementDraft.model_validate(payload)
    except ValidationError:
        raise AnnouncementRejected("INVALID_ANNOUNCEMENT", 422) from None
    _validate_target(db, draft.device_id)
    ceiling = draft.max_volume
    saved = db.scalar(select(Setting.value).filter_by(key="safe_startup_volume"))
    if saved is not None:
        if not re.fullmatch(r"[0-9]{1,3}", saved) or int(saved) > 100:
            raise AnnouncementRejected("ANNOUNCEMENT_VOLUME_POLICY_INVALID")
        ceiling = min(ceiling, int(saved))
    if draft.volume > ceiling:
        raise AnnouncementRejected("ANNOUNCEMENT_VOLUME_EXCEEDED")
    # Keep speech contents in the request only, not even a prefix in the
    # response, audit event or stored plan. A plan is never an execution grant.
    return draft, {
        **announcements_status(),
        "status": "preview",
        "text_length": len(draft.text),
        "text_stored": False,
        "language": draft.language,
        "volume": draft.volume,
        "max_volume": ceiling,
        "confirmation_required": CONFIRMATION,
        "radio_contacted": False,
        "playback_started": False,
        "will_power_device": False,
        "cloud_tts_required": False,
    }


def preview_announcement(db: Session, payload: dict[str, object]) -> dict[str, object]:
    return _checked_preview(db, payload)[1]


def create_announcement_job(
    db: Session, payload: dict[str, object], *, confirmation: str = "",
) -> dict[str, object]:
    # Recheck the target and current ceiling. A previous preview can be stale.
    draft, preview = _checked_preview(db, payload)
    if not preview["enabled"]:
        raise AnnouncementRejected("ANNOUNCEMENT_PLANNING_DISABLED")
    if confirmation != CONFIRMATION:
        raise AnnouncementRejected("ANNOUNCEMENT_CONFIRMATION_REQUIRED")
    job_id = str(uuid4())
    result = {"manual_only": True, "playback_started": False, "radio_contacted": False, "text_stored": False}
    job = AnnouncementJob(
        job_id=job_id, device_id=draft.device_id, status="planned", text_preview="",
        language=draft.language, volume=draft.volume, max_volume=preview["max_volume"],
        previous_state_json="{}", result_json=json.dumps(result), created_at=datetime.now(UTC),
    )
    db.add(job)
    create_event(db, "announcement_planned", payload={
        "job_id": job_id, "planned_only": True, "playback_started": False,
    })
    return {
        "ok": True, "status": "planned", "job_id": job_id, "preview": preview, **result,
    }
