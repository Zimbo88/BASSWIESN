"""Explicit authorization for independent, single-device LAB schedules."""
from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field
from sqlalchemy.orm import Session

from basswiesn.app.routers.lab_dependencies import PrivateInput, RoomID, lab_db, target
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.models import Device
from basswiesn.app.repositories.runtime_state import RuntimeRepository
from basswiesn.app.services.alarm_engine import _schedule_timezone
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.lab_routines import (
    PREFIX, Plan, Rule, binding, catalogue_binding, distinct_streams, existing_conflict,
    load_rules, minutes_of_week, store,
)
from basswiesn.app.services.lab_routine_runner import alarm_agenda, execute, next_alarm_at
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.station_reserve import _address, catalog_revision

router = APIRouter(prefix="/api/lab/routines", tags=["lab-routines"])
# Keep the public code stable. Never forward arbitrary validation text:
# a lower layer may include a URL or credentials in its exception.
_CONFLICT_REASONS = frozenset({
    "ACTIVE", "BUSY", "DUPLICATE_STREAM", "EDIT_BLOCKED", "LIMIT", "OVERLAP", "PENDING_VERIFICATION",
    "STALE", "STATION",
})


def _screen(db: Session, device: Device, *, include_agenda: bool = True) -> dict[str, Any]:
    plans = load_rules(db, device.device_id)
    rows = CatalogRepository(db).routine_choices()
    digest = sha256(binding(db, device, Plan(kind="sleep", minutes=1)).encode())
    local = datetime.now(UTC).astimezone(_schedule_timezone(db))
    timezone = str(local.tzinfo)
    digest.update(timezone.encode())
    choices = []
    revisions: dict[int, str] = {}
    addresses: dict[int, str] = {}
    groups: dict[str, int] = {}
    for row in rows:
        revisions[row.id] = catalog_revision(row)
        digest.update(revisions[row.id].encode())
        try:
            addresses[row.id] = _address(row)
            # The editor needs equality, not a stream URL or its digest.
            group = groups.setdefault(addresses[row.id], row.id)
        except ValueError:
            group = None
        choices.append({"id": row.id, "name": row.name, "direct": group is not None, "direct_group": group})
    for rule in sorted(plans, key=lambda r: r.uid):
        # Background observations do not invalidate the user's stop button.
        digest.update(f"{rule.uid}:{rule.enabled}:{rule.approved_timezone}:{rule.plan.model_dump_json()}".encode())
    pending = any(r.enabled and r.phase == "CLAIMED" for r in plans)
    entries = []
    approved: list[Rule] = []
    for rule in plans:
        plan = rule.plan
        valid = all(sid is None or sid in revisions for sid in (plan.station, *plan.reserves))
        valid = valid and distinct_streams(plan, addresses)
        valid = valid and catalogue_binding(device, plan, timezone, revisions) == rule.binding
        # A schedule estimate is not a hardware result or a worker heartbeat.
        item = rule.model_dump(exclude={"session", "binding", "earlier"})
        item["approval_current"] = valid
        item["next_alarm"] = None
        if valid and not pending:
            approved.append(rule)
            item["next_alarm"] = next_alarm_at(rule, local)
        entries.append(item)
    return {"timezone": timezone, "stations": choices, "revision": digest.hexdigest(),
            "rules": entries, "agenda": alarm_agenda(db, device.device_id, approved, local) if include_agenda else []}


@router.get("/{device_id}")
def list_routines(device_id: RoomID, response: Response, db: Session = Depends(lab_db)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return _screen(db, target(db, device_id))


class Change(PrivateInput):
    action: Literal["save", "enable", "disable", "delete"]
    uid: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    plan: Plan | None = None
    confirm: bool


def _check(db: Session, rule: Rule) -> None:
    rules = [item for item in load_rules(db) if item.uid != rule.uid]
    if len(rules) >= 500 or sum(r.device_id == rule.device_id for r in rules) >= 32:
        raise ValueError("LIMIT")
    local = datetime.now(UTC).astimezone(_schedule_timezone(db))
    slots = minutes_of_week(rule.plan, local)
    if slots and existing_conflict(db, rule.device_id, slots):
        raise ValueError("OVERLAP")
    for item in rules:
        if item.device_id != rule.device_id or not item.enabled:
            continue
        if item.phase == "CLAIMED":
            raise ValueError("PENDING_VERIFICATION")
        if rule.plan.kind == item.plan.kind == "alarm":
            if slots & minutes_of_week(item.plan, local):
                raise ValueError("OVERLAP")
        elif item.phase != "WAIT" and rule.plan.kind != "alarm":
            raise ValueError("ACTIVE")


@router.post("/{device_id}")
async def change_routine(device_id: RoomID, body: Change, response: Response,
                         db: Session = Depends(lab_db)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    if not body.confirm or (body.action == "save") != (body.plan is not None):
        raise HTTPException(422, detail={"code": "CONFIRM_REQUIRED"})
    try:
        with immediate_policy_reads():
            async with device_transaction([device_id]):
                db.rollback()
                require_lab(db)
                device = target(db, device_id)
                state = _screen(db, device, include_agenda=False)
                if state["revision"] != body.revision:
                    raise ValueError("STALE")
                rule = next((r for r in load_rules(db, device_id) if r.uid == body.uid), None)
                if rule is None and (body.uid or not body.plan):
                    raise ValueError("STALE")
                if body.plan:
                    plan = body.plan
                    allowed = {item["id"] for item in state["stations"]
                               if plan.kind != "fallback" or item["direct"]}
                    if plan.station and not {plan.station, *plan.reserves} <= allowed:
                        raise ValueError("STATION")
                    zone = state["timezone"] if plan.kind == "alarm" else ""
                    approved = binding(db, device, plan, approved_timezone=zone)
                    if rule is None:
                        rule = Rule(device_id=device_id, binding=approved, plan=plan, approved_timezone=zone)
                    elif plan.kind == rule.plan.kind == "alarm" and rule.phase not in {"FADING", "CLAIMED"}:
                        rule.plan, rule.enabled, rule.phase = plan, True, "WAIT"
                        rule.binding, rule.approved_timezone = approved, zone
                    else:
                        raise ValueError("EDIT_BLOCKED")
                    _check(db, rule)
                    if plan.kind == "alarm":
                        store(db, rule, new=not body.uid)
                    else:
                        local = datetime.now(UTC).astimezone(_schedule_timezone(db))
                        await execute(db, device, rule, local, new=True)
                elif rule:
                    if body.action == "delete":
                        RuntimeRepository(db).delete(PREFIX + rule.uid)
                        db.commit()
                    elif body.action == "disable":
                        if rule.phase == "CLAIMED":
                            rule.note(int(datetime.now(UTC).timestamp()), "VERIFY_BEFORE_RETRY")
                            rule.phase = "REVIEW"
                        elif rule.phase != "REVIEW":
                            rule.phase = "DONE"
                        rule.enabled = False
                        store(db, rule)
                    elif (body.action == "enable" and not rule.enabled and rule.plan.kind == "alarm"
                          and rule.phase in {"DONE", "REVIEW"}):
                        _check(db, rule)
                        rule.enabled, rule.phase = True, "WAIT"
                        rule.approved_timezone = state["timezone"]
                        rule.binding = binding(db, device, rule.plan, approved_timezone=rule.approved_timezone)
                        store(db, rule)
                    else:
                        raise ValueError("NOT_SUPPORTED")
                return _screen(db, device)
    except (ValueError, DeviceBusy, DeviceLockUnavailable) as exc:
        db.rollback()
        reason = "BUSY" if isinstance(exc, (DeviceBusy, DeviceLockUnavailable)) else str(exc)
        if reason not in _CONFLICT_REASONS:
            reason = "UNCONFIRMED"
        raise HTTPException(409, detail={"code": "ROUTINE_CONFLICT", "reason": reason}) from None
