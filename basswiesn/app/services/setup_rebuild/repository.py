"""SQLAlchemy persistence for the setup rebuild coordinator."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from basswiesn.app.models import (
    SetupPlan,
    SetupRebuildDeviceState,
    SetupRebuildJob,
    utc_now,
)
from basswiesn.app.services.setup_rebuild.candidates import selected_setup_devices
from .states import MultiDeviceSetupPhase, SetupState, TERMINAL_STATES, multi_device_phase
from . import lease
from .evidence import initial_evidence
from .presentation_selection import validated_selection


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _load(value: str, default: Any) -> Any:
    try:
        return json.loads(value or "")
    except (TypeError, ValueError):
        return default


def targets_match(job: SetupRebuildJob, rows: list[SetupRebuildDeviceState]) -> bool:
    """Keep the original selection, plan and ordered checkpoints in lockstep."""
    plan = _load(job.plan_json, {})
    ids = [row.device_id for row in rows]
    return (bool(ids) and all(ids) and len(ids) == len(set(ids)) and isinstance(plan, dict)
            and ids == plan.get("device_ids") and ids == _load(job.selected_device_ids_json, []))


class SetupRepository:
    """Small transaction-oriented repository; callers commit each checkpoint."""

    def create_job(
        self,
        db: Session,
        *,
        device_ids: list[str],
        target_server: dict[str, Any],
        plan: dict[str, Any],
    ) -> SetupRebuildJob:
        normalized = [str(item or "").strip().upper() for item in device_ids]
        if not normalized or len(normalized) != len(set(normalized)):
            raise ValueError("Bitte mindestens ein Radio genau einmal auswählen.")
        selected = selected_setup_devices(db, normalized, require_eligible=True)
        selection = validated_selection(plan.get("options", {}), normalized)
        by_id = {
            str(row.device_id).strip().upper(): (row, candidate)
            for row, candidate in selected
        }
        job = SetupRebuildJob(
            job_id=str(uuid4()),
            status="pending",
            selected_device_ids_json=_json(normalized),
            plan_json=_json(plan),
            target_server_json=_json(target_server),
            current_state=SetupState.UNKNOWN.value,
        )
        db.add(job)
        for device_id in normalized:
            row, candidate = by_id[device_id]
            evidence: dict[str, Any] = dict(initial_evidence())
            if selection is not None:
                # The per-radio checkpoint prevents a missing map in a new job
                # from widening a single-component request to the legacy pair.
                evidence["requested_patches"] = selection[device_id]
                if selection[device_id] and not candidate.supports_presentation:
                    raise ValueError("PRESENTATION_PROFILE_UNSUPPORTED")
            db.add(
                SetupRebuildDeviceState(
                    job_id=job.job_id,
                    device_id=device_id,
                    ip_address=candidate.ip_address,
                    expected_model=str(row.model or candidate.model),
                    state=SetupState.UNKNOWN.value,
                    evidence_json=_json(evidence),
                )
            )
        db.flush()
        return job

    def latest_job(self, db: Session) -> SetupRebuildJob | None:
        return db.query(SetupRebuildJob).order_by(SetupRebuildJob.created_at.desc()).first()

    def latest_plan(self, db: Session, device_id: str) -> SetupPlan | None:
        return db.query(SetupPlan).filter_by(device_id=device_id).order_by(SetupPlan.updated_at.desc()).first()

    def job(self, db: Session, job_id: str) -> SetupRebuildJob | None:
        return db.query(SetupRebuildJob).filter(SetupRebuildJob.job_id == job_id).one_or_none()

    def states(self, db: Session, job_id: str) -> list[SetupRebuildDeviceState]:
        return (
            db.query(SetupRebuildDeviceState)
            .filter(SetupRebuildDeviceState.job_id == job_id)
            .order_by(SetupRebuildDeviceState.id)
            .all()
        )

    def state(self, db: Session, job_id: str, device_id: str) -> SetupRebuildDeviceState | None:
        return (
            db.query(SetupRebuildDeviceState)
            .filter(
                SetupRebuildDeviceState.job_id == job_id,
                SetupRebuildDeviceState.device_id == device_id,
            )
            .one_or_none()
        )

    def transition_state(
        self,
        db: Session,
        row: SetupRebuildDeviceState,
        target: SetupState,
        *,
        error: str = "",
    ) -> None:
        from .states import transition

        row.state = transition(row.state, target).value
        row.last_error = error
        row.updated_at = utc_now()

    def acquire_lease(
        self, db: Session, *, owner_id: str, job_id: str, ttl_seconds: int = 90,
    ) -> bool:
        return lease.acquire(db, owner_id=owner_id, job_id=job_id, ttl_seconds=ttl_seconds)

    def renew_lease(self, db: Session, *, owner_id: str, job_id: str, ttl_seconds: int = 90) -> bool:
        return lease.renew(db, owner_id=owner_id, job_id=job_id, ttl_seconds=ttl_seconds)

    def release_lease(self, db: Session, *, owner_id: str, job_id: str) -> None:
        lease.release(db, owner_id=owner_id, job_id=job_id)

    def public_job(self, db: Session, job: SetupRebuildJob) -> dict[str, Any]:
        states = self.states(db, job.job_id)
        verified = [row.device_id for row in states if row.state == SetupState.VERIFIED.value]
        failed = [row.device_id for row in states if row.state == SetupState.FAILED.value]
        selected = _load(job.selected_device_ids_json, [])
        status, error = job.status, job.error
        # A previously completed job can be loaded after a partial DB restore.
        # Keep individual observations but do not publish the stale success.
        if status in {"completed", "rolled_back"} and not targets_match(job, states):
            status = "rollback_failed" if status == "rolled_back" else "failed"
            error = "SETUP_TARGETS_MISMATCH"
        elif status == "completed" and len(verified) != len(states):
            status, error = "failed", "SETUP_INCOMPLETE_READBACK"
        if status in {"completed", "partial_failure"}:
            phase = MultiDeviceSetupPhase.COMPLETE.value
        elif status == "failed":
            phase = MultiDeviceSetupPhase.FAILED.value
        elif status.startswith("rollback") or status == "rolled_back":
            phase = MultiDeviceSetupPhase.ROLLBACK.value
        else:
            try:
                phase = multi_device_phase(job.current_state).value
            except ValueError:
                phase = MultiDeviceSetupPhase.QUEUED.value
        return {
            "job_type": "MultiDeviceSetupJob",
            "job_id": job.job_id,
            "status": status,
            "phase": phase,
            "progress": job.progress,
            "current_device_id": job.current_device_id,
            "current_state": job.current_state if status == job.status else SetupState.FAILED.value,
            "selected_device_ids": selected,
            "target_server": _load(job.target_server_json, {}),
            "plan": _load(job.plan_json, {}),
            "result": _load(job.result_json, {}) if status == job.status and error != "SETUP_TARGETS_MISMATCH" else {},
            "error": error,
            "cancel_requested": bool(job.cancel_requested),
            "created_at": job.created_at.isoformat() if job.created_at else "",
            "started_at": job.started_at.isoformat() if job.started_at else "",
            "ended_at": job.ended_at.isoformat() if job.ended_at else "",
            "summary": {
                "total": max(len(states), len(selected) if isinstance(selected, list) else 0),
                "verified": len(verified),
                "failed": len(failed),
                "pending": sum(row.state not in TERMINAL_STATES for row in states),
                "verified_device_ids": verified,
                "failed_device_ids": failed,
            },
            "devices": [
                {
                    "device_id": row.device_id,
                    "ip_address": row.ip_address,
                    "expected_model": row.expected_model,
                    "state": row.state,
                    "phase": multi_device_phase(row.state).value,
                    "ssh_status": row.ssh_status,
                    "ssh_profile_key": row.ssh_profile_key,
                    "routing_status": row.routing_status,
                    "backup_path": row.backup_path,
                    "backup_sha256": _load(row.backup_sha256_json, {}),
                    "evidence": _load(row.evidence_json, {}),
                    "last_error": row.last_error,
                    "recovery_status": row.recovery_status,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else "",
                }
                for row in states
            ],
        }
