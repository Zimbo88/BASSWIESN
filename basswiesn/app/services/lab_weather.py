"""One local, expiring observation for the LAB dashboard. No location or provider."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.models import RuntimeState
from basswiesn.app.services.clock_metadata import clock_metadata_timezone

KEY = "lab:weather:current:v1"
TTL_SECONDS = 3600


class Observation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)
    observed_at: int = Field(ge=1, le=9_999_999_999)
    temperature_c: float = Field(ge=-90, le=60)
    condition: Literal["clear", "cloudy", "rain", "snow", "fog", "storm", "wind", "unknown"]


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int = Field(ge=0)
    observation: Observation | None


class Conflict(Exception):
    """A different operator or another tab supplied a more recent observation."""


def _read(db: Session) -> tuple[str | None, Record]:
    raw = db.scalar(select(RuntimeState.value).where(RuntimeState.key == KEY))
    if raw is None:
        return None, Record(revision=0, observation=None)
    return raw, Record.model_validate_json(raw)


def dashboard(db: Session, now: datetime, *, authorized: bool) -> dict[str, Any]:
    zone = clock_metadata_timezone(db)
    result: dict[str, Any] = {
        "server_ms": int(now.timestamp() * 1000), "timezone": zone.key,
        "server_local": now.astimezone(zone).isoformat(timespec="seconds"),
        "weather_enabled": authorized, "revision": None, "weather": None,
        "radio_contacted": False, "external_request": False,
    }
    if not authorized:
        return result
    _, record = _read(db)
    result["revision"] = record.revision
    sample = record.observation
    if sample and 0 <= now.timestamp() - sample.observed_at < TTL_SECONDS:
        result["weather"] = {
            **sample.model_dump(), "expires_at": sample.observed_at + TTL_SECONDS, "source": "LOCAL_OBSERVATION",
        }
    return result


def publish(db: Session, now: datetime, revision: int, sample: Observation | None) -> None:
    raw, record = _read(db)
    if revision != record.revision:
        raise Conflict
    if sample:
        if not 0 <= now.timestamp() - sample.observed_at < TTL_SECONDS:
            raise ValueError("outside observation window")
        previous = record.observation
        if previous and sample.observed_at < previous.observed_at <= now.timestamp():
            raise Conflict
    # Keep a version after clearing. A tab that opened before the first
    # observation must not resurrect stale weather after another user clears it.
    value = Record(revision=revision + 1, observation=sample).model_dump_json()
    try:
        if raw is None:
            db.add(RuntimeState(key=KEY, value=value, updated_at=now))
        else:
            updated = db.query(RuntimeState).filter(RuntimeState.key == KEY, RuntimeState.value == raw).update(
                {"value": value, "updated_at": now}, synchronize_session=False)
            if updated != 1:
                raise Conflict
        db.commit()
    except (IntegrityError, Conflict):
        db.rollback()
        raise Conflict from None


def expire(raw: str, now: int) -> str | None:
    """Forget the reading without reviving an earlier editor's approval."""
    record = Record.model_validate_json(raw)
    if record.observation is None or now - record.observation.observed_at < TTL_SECONDS:
        return None
    return Record(revision=record.revision + 1, observation=None).model_dump_json()
