"""Persist explicit LAB schedules, not radio credentials or opaque ContentItems."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, RuntimeState, ScheduledAction, Station
from basswiesn.app.services.alarm_claims import EARLIER_MINUTES
from basswiesn.app.core.room_ids import split_csv
from basswiesn.app.services.alarm_plan import schedule_block, selected_days
from basswiesn.app.services.alarm_engine import _schedule_timezone
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.station_reserve import _address, catalog_revision

PREFIX = "lab:routines:v1:"
Level = Annotated[int, Field(ge=1, le=100)]
Sid = Annotated[int, Field(gt=0, le=2147483647)]


class StaleRule(ValueError):
    """Another owner changed or removed this saved generation."""


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kind: Literal["alarm", "sleep", "fallback"]
    station: Sid | None = None
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(default_factory=list, max_length=7)
    at: str = Field(default="", pattern=r"^(([01][0-9]|2[0-3]):[0-5][0-9])?$")
    start: Level | None = None
    target: Level | None = None
    minutes: int = Field(default=0, ge=0, le=720)
    standby: bool = False
    reserves: list[Sid] = Field(default_factory=list, max_length=4)
    wait: int = Field(default=120, ge=30, le=3600)

    @model_validator(mode="after")
    def check_plan(self) -> Plan:
        if self.kind == "alarm":
            if (not self.at or not self.days or len(set(self.days)) != len(self.days) or not self.station
                    or self.reserves or not self.start or not self.target or self.target < self.start
                    or self.minutes > 120 or (self.start != self.target and not self.minutes) or self.standby):
                raise ValueError("ALARM_INPUT")
        elif self.kind == "sleep":
            if self.station or self.reserves or self.days or self.at or self.target or not self.minutes:
                raise ValueError("SLEEP_INPUT")
        elif (not self.station or not self.reserves or self.station in self.reserves
              or len(set(self.reserves)) != len(self.reserves) or self.start or self.target
              or self.days or self.at or self.minutes or self.standby):
            raise ValueError("RESERVE_INPUT")
        return self


class Rule(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    uid: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    device_id: str
    binding: str
    plan: Plan
    approved_timezone: str = ""
    enabled: bool = True
    generation: int = 0
    phase: Literal["WAIT", "CLAIMED", "FADING", "WATCH", "DONE", "REVIEW"] = "WAIT"
    minute: str = ""
    earlier: list[Annotated[str, Field(min_length=16, max_length=16)]] = Field(
        default_factory=list, max_length=EARLIER_MINUTES,
    )
    next_check: int = 0
    began: int = 0
    initial: int = 0
    level: int = 0
    session: str = ""
    current: int | None = None
    down: int | None = None
    up: int | None = None
    journal: list[tuple[int, str]] = Field(default_factory=list)

    def note(self, now: int, code: str) -> None:
        self.journal.insert(0, (now, code))
        del self.journal[50:]


def minutes_of_week(plan: Plan, local: datetime) -> set[int]:
    """Reserve wall slots plus real elapsed ramp minutes across clock changes.

    Check a rolling year on save/enable. Ordinary weeks share one set of
    slots; expand only ramps that actually cross an offset transition.
    """
    if plan.kind != "alarm":
        return set()
    hour, minute = map(int, plan.at.split(":"))
    duration = plan.minutes if plan.start != plan.target else 0
    slots = {(day * 1440 + hour * 60 + minute + offset) % 10080
             for day in plan.days for offset in range(duration + 1)}
    if not duration:
        return slots
    for offset in range(371):
        day = local.date() + timedelta(days=offset)
        if day.weekday() not in plan.days:
            continue
        start = datetime(day.year, day.month, day.day, hour, minute, tzinfo=local.tzinfo)
        stamp = int(start.timestamp())
        end = datetime.fromtimestamp(stamp + duration * 60, local.tzinfo)
        if end.utcoffset() == start.utcoffset() or datetime.fromtimestamp(stamp, local.tzinfo) != start:
            continue  # Ordinary ramp, or a start minute skipped in spring.
        for elapsed in range(1, duration + 1):
            actual = datetime.fromtimestamp(stamp + elapsed * 60, local.tzinfo)
            slots.add(actual.weekday() * 1440 + actual.hour * 60 + actual.minute)
    return slots


def scheduled_slots(db: Session, device_id: str, times: set[int] | None = None) -> Iterator[int]:
    """Local start and stop minutes reserved by the original scheduler."""
    for row in db.query(ScheduledAction).filter_by(enabled=1, dry_run=0):
        if schedule_block(row):
            continue
        rooms = [*split_csv(row.device_ids), *split_csv(row.multiroom_member_ids), row.multiroom_master_id]
        if device_id.upper() not in {r.strip().upper() for r in rooms}:
            continue
        for end, at in enumerate((row.start_time, row.end_time)):
            if not at:
                continue
            try:
                hour, minute = map(int, at.split(":"))
            except ValueError:
                continue
            overnight = int(bool(end and row.start_time and at < row.start_time))
            for day in sorted(selected_days(row.days)):
                slot = ((day + overnight) * 1440 + hour * 60 + minute) % 10080
                if times is None or slot in times:
                    yield slot


def existing_conflict(db: Session, device_id: str, times: set[int]) -> bool:
    """Keep the original scheduler authoritative, including its overnight stops."""
    return next(scheduled_slots(db, device_id, times), None) is not None


def distinct_streams(plan: Plan, addresses: dict[int, str]) -> bool:
    """Compare the actual probe destinations, not station names or catalogue IDs."""
    if plan.kind != "fallback":
        return True
    assert plan.station
    ids = (plan.station, *plan.reserves)
    return len({addresses[sid] for sid in ids if sid in addresses}) == len(ids)


def binding(db: Session, device: Device, plan: Plan, *, approved_timezone: str = "") -> str:
    zone = approved_timezone or (str(_schedule_timezone(db)) if plan.kind == "alarm" else "")
    rows = {sid: station(db, sid) for sid in (plan.station, *plan.reserves) if sid is not None}
    if plan.kind == "fallback" and not distinct_streams(plan, {sid: _address(row) for sid, row in rows.items()}):
        raise ValueError("DUPLICATE_STREAM")
    revisions = {sid: catalog_revision(row) for sid, row in rows.items()}
    return catalogue_binding(device, plan, zone, revisions)


def catalogue_binding(device: Device, plan: Plan, zone: str, revisions: dict[int, str]) -> str:
    """Same approval inputs for the saved-list preview and the fresh dispatch check."""
    facts = list(device_fingerprint(device))
    # Bind wall-clock approvals to the zone, not its offset: ordinary daylight
    # saving changes are expected, an administrative move of 06:30 is not.
    if plan.kind == "alarm":
        facts.append(zone)
    for sid in [plan.station, *plan.reserves]:
        if sid is None:
            continue
        facts.append(revisions[sid])
    return sha256(json.dumps(facts).encode()).hexdigest()


def station(db: Session, sid: int) -> Station:
    row = db.get(Station, sid, populate_existing=True)
    if row is None or row.purpose or row.internal or row.lab_only or row.provider not in (
        "LOCAL_INTERNET_RADIO", "RADIO_BROWSER"
    ):
        raise ValueError("UNSUPPORTED_STATION")
    return row


def load_rules(db: Session, device_id: str | None = None) -> list[Rule]:
    # On SQLite startswith() compiles to LIKE ? || '%' and scans every
    # runtime row on each tick. All valid rule IDs use lowercase hex.
    rows = db.execute(select(RuntimeState.key, RuntimeState.value)
                      .where(RuntimeState.key.between(PREFIX, PREFIX + "f" * 32))
                      .order_by(RuntimeState.id).limit(501))
    result = []
    for key, raw in rows:
        try:
            rule = Rule.model_validate_json(raw)
        except ValueError:
            continue
        if key == PREFIX + rule.uid and (device_id is None or rule.device_id == device_id):
            result.append(rule)
    return result


def store(db: Session, rule: Rule, *, new: bool = False) -> None:
    key = PREFIX + rule.uid
    row = db.query(RuntimeState).filter_by(key=key).populate_existing().one_or_none()
    if new and row is None:
        db.add(RuntimeState(key=key, value=rule.model_dump_json()))
    elif not new and row and Rule.model_validate_json(row.value).generation == rule.generation:
        rule.generation += 1
        changed = db.query(RuntimeState).filter_by(key=key, value=row.value).update({
            RuntimeState.value: rule.model_dump_json(), RuntimeState.updated_at: datetime.now(UTC)
        }, synchronize_session=False)
        if changed != 1:
            raise StaleRule("STALE")
    else:
        raise StaleRule("STALE")
    db.commit()


def permitted(db: Session, device: Device, rule: Rule) -> None:
    from basswiesn.app.services.write_guard import enforce_ip_write_guard
    from basswiesn.app.services.release_scope import require_lab
    require_lab(db)
    if device.device_id != rule.device_id or binding(db, device, rule.plan) != rule.binding:
        raise ValueError("TARGET_CHANGED")
    enforce_ip_write_guard(db, device)
