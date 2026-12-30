"""Small opt-in sampling trace. Never archive raw XML, station names or addresses."""
from datetime import UTC, datetime
from hashlib import sha256
from itertools import pairwise
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.models import RuntimeState
from basswiesn.app.repositories.runtime_state import store_archive

LIMIT = 500
WINDOW = 31 * 86400
PREFIX = "lab:links:v1:"


class Point(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    at: int = Field(ge=0)
    ms: int = Field(ge=0, le=20000)
    signal: Literal["Poor", "Marginal", "Good", "Excellent"] | None
    channel: int | None = Field(ge=1, le=233)
    replies: int | None = Field(ge=0, le=3)
    ping_ms: float | None = Field(ge=0, le=5000)
    buffering: bool


class Trace(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    points: list[Point] = Field(default_factory=list, max_length=LIMIT)


def key(device_id: str) -> str:
    return PREFIX + sha256(device_id.encode()).hexdigest()


def _raw(db: Session, device_id: str) -> str | None:
    return db.scalar(select(RuntimeState.value).where(RuntimeState.key == key(device_id)))


def _revision(device_id: str, raw: str | None) -> str | None:
    # Room A and B can have byte-identical samples taken at the same second.
    return sha256((key(device_id) + raw).encode()).hexdigest() if raw is not None else None


def revision(db: Session, device_id: str) -> str | None:
    return _revision(device_id, _raw(db, device_id))


def _parse(raw: str | None) -> Trace:
    if raw is None:
        return Trace()
    if len(raw) > 128_000:
        raise ValueError("TRACE_SIZE")
    trace = Trace.model_validate_json(raw)
    if any(a.at > b.at for a, b in pairwise(trace.points)):
        raise ValueError("TRACE_ORDER")
    return trace


def expire(raw: str, now: int) -> str | None:
    trace = _parse(raw)
    remaining = [p for p in trace.points if p.at >= now - WINDOW]
    if len(remaining) == len(trace.points):
        return None
    trace.points = remaining
    return trace.model_dump_json()


def report(db: Session, device_id: str, now: int, hours: int) -> dict[str, Any]:
    raw = _raw(db, device_id)
    revision = _revision(device_id, raw)
    try:
        trace = _parse(raw)
    except ValueError:
        return {"points": [], "revision": revision, "unreadable": True}
    cutoff = now - min(WINDOW, hours * 3600)
    points = [p.model_dump() for p in trace.points if cutoff <= p.at <= now]
    return {"points": points, "revision": revision, "unreadable": False}


def clear(db: Session, device_id: str, revision: str) -> bool:
    raw = _raw(db, device_id)
    if raw is None or revision != _revision(device_id, raw):
        return False
    return db.query(RuntimeState).filter_by(key=key(device_id), value=raw).delete(synchronize_session=False) == 1


def append(db: Session, device_id: str, reading: dict[str, Any], *, expected_revision: str | None = None) -> bool:
    raw = _raw(db, device_id)
    if expected_revision is not None and _revision(device_id, raw) != expected_revision:
        return False
    wifi = reading.get("wifi") or {}
    echo = reading.get("echo") or {}
    if wifi.get("wireless_interface_running") is not True:
        wifi = {}
    label = wifi.get("wireless_signal_label")
    try:
        trace = _parse(raw)
        point = Point(at=reading["observed_at"], ms=reading["observed_ms"],
                      signal=None if label == "Invalid" else label,
                      channel=wifi.get("wireless_channel_hint"),
                      replies=echo.get("received"), ping_ms=echo.get("mean_ms"),
                      buffering=reading["status"] in {"BUFFERING", "BUFFERING_STATE"})
    except ValueError:
        return False
    if trace.points and trace.points[-1].at > point.at:
        return False
    trace.points = [p for p in trace.points if p.at >= point.at - WINDOW][1-LIMIT:] + [point]
    return store_archive(db, device_id, key=key(device_id), prior=raw,
                         value=trace.model_dump_json(), now=datetime.now(UTC))
