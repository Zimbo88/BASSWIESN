"""Rehearse onboarding by undoing only a confirmed setup's server routing.

The browser supplies neither addresses nor presets. A preview is an observation,
not authority to write to a different device, a later job or a changed state.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import UTC, timedelta
import json
import re
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal, SetupRebuildDeviceState, SetupRebuildJob, utc_now
from basswiesn.app.services.write_guard import enforce_ip_write_guard
from ..action_journal import record_action
from ..device_ownership import DeviceBusy, DeviceLockUnavailable
from ..device_transactions import device_transaction
from ..preset_transactions import _digest
from ..protected_devices import is_device_access_protected
from ..release_scope import require_lab
from . import lease
from .candidates import candidate_from_device
from .cli17000 import route_diff
from .network_reset_radio import NetworkResetRadio, Observation
from .network_reset_source import firmware_plan, source_plan
from .rollback import RestorePlan, RollbackReviewRequired

_ACTION = "setup_network_reset"
_STALE = "NETWORK_RESET_STALE_PREVIEW"


@dataclass(frozen=True)
class Target:
    job_id: str
    device_id: str
    ip_address: str
    name: str
    expected_model: str
    evidence_json: str
    device: Device
    source: str
    source_job_id: str
    latest_job_id: str
    plan: RestorePlan

    def revision(self, before: Observation) -> str:
        return _digest([self.job_id, self.ip_address, self.device_id, self.source, self.source_job_id,
                        self.latest_job_id, self.plan.identity, self.plan.routes,
                        before.routes, before.network_hash, before.presets_hash, before.reference_binding])


def _guard(db: Session, key: str) -> Device:
    require_lab(db)
    device = db.query(Device).filter_by(device_id=key).populate_existing().one_or_none()
    if device is None or is_device_access_protected(device.ip_address, key):
        raise RollbackReviewRequired("NETWORK_RESET_PROFILE_MISMATCH")
    enforce_ip_write_guard(db, device)
    if db.query(Device.id).filter(Device.ip_address == device.ip_address, Device.device_id != key).first():
        raise RollbackReviewRequired("NETWORK_RESET_PROFILE_MISMATCH")
    return device


def _target(db: Session, key: str, job: str, source: str) -> Target:
    device = _guard(db, key)
    candidate = candidate_from_device(device, db)
    if not candidate or not candidate.eligible or candidate.simulated or candidate.device_id != key:
        raise RollbackReviewRequired("NETWORK_RESET_PROFILE_MISMATCH")
    if source not in ("backup", "firmware", "reference") or not job.startswith(f"rehearsal-{source}-"):
        raise RollbackReviewRequired(_STALE)
    if db.query(SetupRebuildDeviceState).join(
        SetupRebuildJob, SetupRebuildDeviceState.job_id == SetupRebuildJob.job_id
    ).filter(SetupRebuildDeviceState.device_id == key, SetupRebuildJob.status.in_(
        ("pending", "running", "rolling_back"))).first():
        raise RollbackReviewRequired("NETWORK_RESET_BUSY")
    origin, plan = source_plan(db, device, candidate) if source == "backup" else ("", firmware_plan(candidate))
    latest = db.query(SetupRebuildDeviceState).filter_by(device_id=key).order_by(
        SetupRebuildDeviceState.id.desc()).first()
    return Target(job, key, device.ip_address, device.name, device.model, json.dumps(plan.identity),
                  device, source, origin, latest.job_id if latest else "", plan)


def _latest(db: Session, key: str) -> DeviceActionJournal | None:
    return db.query(DeviceActionJournal).filter_by(device_id=key, action=_ACTION).order_by(
        DeviceActionJournal.id.desc()).first()


def _log(db: Session, row: Target, status: str, *, backup: str = "", reason: str = "",
         readback: str = "", revision: str = "") -> None:
    record_action(db, job_id=row.job_id, device_id=row.device_id, ip_address=row.ip_address,
                  action=_ACTION, trigger="explicit_lab_setup", phase="network_reset_" + status.lower(),
                  result=status, verified=status == "VERIFIED", error_category=reason, backup_ref=backup,
                  before_state={"preview_sha256": _digest(revision)} if revision else {},
                  requested_state={"scope": "ROUTING_ONLY", "source": row.source, "source_job_id": row.source_job_id},
                  readback={"observation": readback} if readback else {})


def _reason(exc: BaseException) -> str:
    if isinstance(exc, (DeviceBusy, DeviceLockUnavailable)):
        return "NETWORK_RESET_BUSY"
    if isinstance(exc, RollbackReviewRequired) and re.fullmatch("NETWORK_RESET_[A-Z_]{1,48}", str(exc)):
        return str(exc)
    return "NETWORK_RESET_BLOCKED"


def _current(row: Target, before: Observation) -> None:
    if any(item["changed"] for item in route_diff(before.routes, row.plan.target)):
        raise RollbackReviewRequired("NETWORK_RESET_ROUTE_CHANGED")


async def preview(db: Session, device_ids: list[str], *, source: str = "backup") -> dict[str, Any]:
    if not 1 <= len(device_ids) <= 4 or len(set(device_ids)) != len(device_ids):
        raise ValueError("Select one to four distinct devices")
    job = f"rehearsal-{source}-" + uuid4().hex
    results: list[dict[str, Any]] = []
    ready: list[Target] = []
    async with device_transaction(device_ids):
        for key in device_ids:
            item: dict[str, Any] = {"device_id": key, "status": "BLOCKED", "name": "",
                                    "reason": "", "source": source, "source_job_id": "", "revision": ""}
            results.append(item)
            try:
                row = _target(db, key, job, source)
                item.update(name=row.name, source_job_id=row.source_job_id)
                last = _latest(db, key)
                if last and last.result in {"PREPARED", "DIVERGED"}:
                    raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")
                radio = NetworkResetRadio()
                before = await radio.observe(row, row.plan)
                _current(row, before)
                if row.source == "firmware":
                    await radio.verify_firmware(row)
                item.update(status="READY", revision=row.revision(before))
                ready.append(row)
            except Exception as exc:
                item["reason"] = _reason(exc)
        complete = len(ready) == len(results)
        if complete:
            for row, item in zip(ready, results, strict=True):
                _log(db, row, "PREVIEW", revision=item["revision"])
            db.commit()
        else:
            for item in results:
                item["revision"] = ""
    return {"ready": complete, "source": source, "devices": results}


def _preview_job(db: Session, key: str, revision: str) -> str:
    record = _latest(db, key)
    if not record or record.result != "PREVIEW":
        raise RollbackReviewRequired(_STALE)
    if json.loads(record.before_state) != {"preview_sha256": _digest(revision)}:
        raise RollbackReviewRequired(_STALE)
    age = utc_now() - record.ts.replace(tzinfo=UTC)
    if not timedelta() <= age <= timedelta(minutes=30):
        raise RollbackReviewRequired(_STALE)
    group = db.query(DeviceActionJournal).filter_by(job_id=record.job_id, action=_ACTION)
    latest = {entry.device_id: entry.result for entry in group.order_by(DeviceActionJournal.id)}
    if any(value not in {"VERIFIED", "PREVIEW"} for value in latest.values()):
        raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")
    return record.job_id


def _unchanged(db: Session, row: Target) -> None:
    db.expire_all()
    if _target(db, row.device_id, row.job_id, row.source) != row:
        raise RollbackReviewRequired(_STALE)


def _outcome(key: str, status: str, reason: str) -> dict[str, Any]:
    return {"device_id": key, "status": status, "reason": reason, "verified": status == "VERIFIED",
            "scope": "ROUTING_ONLY", "automatic_retry": False}


async def apply(db: Session, device_id: str, revision: str, *, source: str = "backup") -> dict[str, Any]:
    owner = uuid4().hex
    heartbeat: asyncio.Task[None] | None = None
    try:
        job = _preview_job(db, device_id, revision)
        if not lease.acquire(db, owner_id=owner, job_id=job):
            raise RollbackReviewRequired("NETWORK_RESET_BUSY")
        watch = lease.LeaseWatch(app_db.SessionLocal, owner, job)
        heartbeat = asyncio.create_task(watch.heartbeat())
        # Serialize just this preview's targets, including across web workers.
        group = [item.device_id for item in db.query(DeviceActionJournal).filter_by(
            job_id=job, action=_ACTION, result="PREVIEW")]
        async with device_transaction(group):
            db.expire_all()
            if _preview_job(db, device_id, revision) != job:
                raise RollbackReviewRequired(_STALE)
            row = _target(db, device_id, job, source)
            return await _execute(db, row, revision, watch)
    except Exception as exc:
        db.rollback()
        return _outcome(device_id, "BLOCKED", _reason(exc))
    finally:
        if heartbeat is not None:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            lease.release(db, owner_id=owner, job_id=job)


async def _execute(db: Session, row: Target, revision: str, watch: lease.LeaseWatch) -> dict[str, Any]:
    radio = NetworkResetRadio()
    attempted = False
    backup = ""
    readback = ""
    try:
        watch.checkpoint()
        before = await radio.observe(row, row.plan)
        _current(row, before)
        if row.revision(before) != revision:
            raise RollbackReviewRequired(_STALE)
        _unchanged(db, row)
        try:
            backup = await radio.snapshot(row, row.plan, before)
            if not backup:
                raise ValueError("Missing recovery reference")
        except Exception as exc:
            raise RollbackReviewRequired("NETWORK_RESET_BACKUP_INVALID") from exc
        _unchanged(db, row)
        if row.source == "firmware":
            await radio.verify_firmware(row)
        if (_preview_job(db, row.device_id, revision) != row.job_id
                or await radio.observe(row, row.plan) != before):
            raise RollbackReviewRequired(_STALE)
        _unchanged(db, row)
        _log(db, row, "PREPARED", backup=backup)
        db.commit()  # A crash from here on must force review, not replay.
        _unchanged(db, row)
        watch.checkpoint()
        attempted = True
        await radio.restore(row, row.plan)
        expected = replace(before, routes=row.plan.routes)
        _unchanged(db, row)
        if await radio.observe(row, row.plan) != expected:
            raise RollbackReviewRequired("NETWORK_RESET_READBACK_FAILED")
        _unchanged(db, row)
        watch.checkpoint()
        await radio.reboot(row, row.plan)
        _unchanged(db, row)
        if await radio.observe(row, row.plan) != expected:
            raise RollbackReviewRequired("NETWORK_RESET_READBACK_FAILED")
        _unchanged(db, row)
        watch.checkpoint()
        _log(db, row, "VERIFIED", backup=backup, readback="TARGET_AFTER_REBOOT")
        db.commit()
        return _outcome(row.device_id, "VERIFIED", "")
    except (Exception, asyncio.CancelledError) as exc:
        db.rollback()
        status = "DIVERGED" if attempted else "BLOCKED"
        reason = "NETWORK_RESET_READBACK_FAILED" if attempted else _reason(exc)
        if attempted and not isinstance(exc, asyncio.CancelledError):
            # A lost response can mean a partial or completed write. No retry
            # or speculative reboot. Read only if the binding still holds.
            readback = "UNAVAILABLE"
            try:
                _unchanged(db, row)
                seen = await radio.observe(row, row.plan)
                readback = ("BEFORE" if seen == before else "TARGET_UNVERIFIED"
                            if seen == replace(before, routes=row.plan.routes) else "DIFFERENT")
            except Exception:
                db.rollback()
        try:
            _log(db, row, status, backup=backup, reason=reason, readback=readback)
            db.commit()
        except Exception:
            # The durable PREPARED entry still interlocks future attempts.
            db.rollback()
        if isinstance(exc, asyncio.CancelledError):
            raise
        return _outcome(row.device_id, status, reason)
