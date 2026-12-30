"""Persistent, sequential setup coordinator.

The coordinator is deliberately adapter-based. Hardware transports can be
replaced with fakes in integration tests, while every real step still uses
the same durable state transitions and lease.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import DeviceActionJournal, SetupRebuildDeviceState, SetupRebuildJob
from .device_flow import DeviceFlow, DeviceOperation, SetupDeviceAdapter as SetupDeviceAdapter
from .presentation_selection import BOTH, KEY as SELECTION_KEY, requested, validated_selection
from basswiesn.app.services.setup_rebuild.audio_safety import lock_audio_safety
from basswiesn.app.services.setup_rebuild.repository import SetupRepository, targets_match
from basswiesn.app.services.setup_rebuild.lease import LeaseWatch, SetupLeaseLost
from basswiesn.app.services.setup_rebuild.server_target import ServerTarget
from basswiesn.app.services.setup_rebuild.states import SetupState
from basswiesn.app.services.setup_rebuild.defaults import setup_defaults
from .evidence import (
    require_backup, require_playback, require_presentation_receipt,
    require_presets, require_routing_backup,
)
from .rollback import RollbackReviewRequired, no_routing_write as no_routing_write_result, routing_started
from .rollback_outcome import evaluate_rollback, summarize_rollback
from basswiesn.app.services.action_journal import record_action
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable


def playback_test_requested(options: dict[str, Any]) -> bool:
    """Only explicit consent authorizes sound, including in an older saved job."""
    choice = options.get("playback_test", False)
    if not isinstance(choice, bool):
        raise ValueError("playback_test must be a boolean")
    return choice and options.get("presentation_mode") != "original"


class SetupCancellationRequested(RuntimeError):
    """Stop a setup job at the next durable operation boundary."""


_STATE_PROGRESS = {
    SetupState.ORIGINAL_PREPARED: 39,
    SetupState.ORIGINAL_CONFIGURED: 57,
    SetupState.ORIGINAL_VERIFIED: 95,
    SetupState.UNKNOWN: 0,
    SetupState.DISCOVERED: 5,
    SetupState.IDENTIFIED: 10,
    SetupState.PRESENTATION_PREFLIGHT: 12,
    SetupState.PRESENTATION_PREPARED: 39,
    SetupState.PRESENTATION_CONFIGURED: 57,
    SetupState.PRESENTATION_RUNTIME_VERIFIED: 73,
    SetupState.PRESENTATION_VERIFIED: 74,
    SetupState.BACKUP_PENDING: 15,
    SetupState.BACKUP_COMPLETE: 25,
    SetupState.SSH_STATUS_PENDING: 27,
    SetupState.SSH_ALREADY_ACTIVE: 29,
    SetupState.SSH_ACTIVATION_PENDING: 30,
    SetupState.SSH_TEMPORARY_ACTIVE: 32,
    SetupState.SSH_PERSISTENCE_PENDING: 34,
    SetupState.SSH_REBOOT_PENDING: 36,
    SetupState.SSH_VERIFIED: 38,
    SetupState.ROUTING_BACKUP_COMPLETE: 40,
    SetupState.BASSWIESN_ROUTE_PENDING: 45,
    SetupState.BASSWIESN_ROUTE_ACTIVE: 55,
    SetupState.RADIO_REBOOT_PENDING: 58,
    SetupState.RADIO_REBOOTED: 62,
    SetupState.RADIO_RECONNECT_PENDING: 65,
    SetupState.RADIO_REACHABLE: 72,
    SetupState.MARGE_ACCOUNT_PENDING: 76,
    SetupState.MARGE_ACCOUNT_ACTIVE: 84,
    SetupState.PRESETS_READABLE: 90,
    SetupState.PLAYBACK_READY: 96,
    SetupState.VERIFIED: 100,
}


class DryRunAdapter:
    """No-transport adapter used for previews and software integration tests."""

    def __init__(self, *, delay_seconds: float = 0.0):
        self.delay_seconds = max(0.0, float(delay_seconds))

    async def _pause(self) -> None:
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)

    async def identify(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"device_id": row.device_id, "model": row.expected_model, "firmware": "dry-run", "verified": True}

    async def presentation_preflight(self, row: Any) -> dict[str, Any]:
        return {"presentation_preflight": "SIMULATED", "dry_run": True}

    async def restore_prepare(self, row: Any) -> dict[str, Any]:
        return {"restore_prepared": True, "dry_run": True}

    async def restore_activate(self, row: Any) -> dict[str, Any]:
        return {"restore_configured": True, "dry_run": True}

    async def restore_verify(self, row: Any) -> dict[str, Any]:
        return {"original_verified": True, "evidence": "SIMULATED_NOT_HARDWARE", "dry_run": True}

    async def configure_defaults(self, row: Any) -> dict[str, Any]:
        return {"radio_defaults_verified": True, "evidence": "SIMULATED_NOT_HARDWARE"}

    async def presentation_prepare(self, row: Any) -> dict[str, Any]:
        return {"presentation_prepared": True, "presentation_mode": "SIMULATED", "dry_run": True}

    async def presentation_activate(self, row: Any) -> dict[str, Any]:
        return {"presentation_changed": False, "dry_run": True}

    async def presentation_verify(self, row: Any) -> dict[str, Any]:
        return {"presentation_verified": True,
                "presentation_evidence": "SIMULATED_NOT_HARDWARE", "dry_run": True}

    async def configure_presentation(self, row: Any) -> dict[str, Any]:
        return {"presentation_preferences_verified": True, "dry_run": True}

    async def backup(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"backup_path": f"simulation://{row.device_id}/backup", "sha256": {}, "verified": True}

    async def ssh_status(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"ssh_status": "SSH_UNKNOWN", "already_active": True, "profile_key": "dry-run"}

    async def activate_ssh(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"ssh_status": "SSH_TEMPORARILY_ENABLED"}

    async def persist_ssh(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"ssh_status": "SSH_PERSISTENTLY_ENABLED"}

    async def reboot_verify_ssh(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"ssh_status": "SSH_VERIFIED_AFTER_REBOOT", "verified": True}

    async def backup_routing(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"routing_backup": True, "sha256": {}}

    async def route(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        await self._pause()
        return {"routing_status": "active", "target": target.to_public_dict(), "route_verified": True}

    async def verify_route(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        return {"routing_verified_after_reboot": True, "dry_run": True}

    async def reconnect(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"reachable": True, "listener_identity_verified": True, "control_plane_ready": True}

    async def reboot(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"reboot_requested": True}

    async def pair_account(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        await self._pause()
        return {"account_paired": True, "account_changed": False, "account_id": "dry-run",
                "routing_restored_after_pairing": True}

    async def read_presets(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {"presets_readable": True, "presets_validated": True, "count": 0}

    async def playback_test(self, row: Any, target: ServerTarget) -> dict[str, Any]:
        del target
        await self._pause()
        return {"playback_ready": True, "volume_verified": 1, "station": "SIMULATION",
                "muted_before": False, "muted_during_select": True, "unmuted_at_volume_one": True,
                "audible_at_volume_one": None, "source_volume_changed_while_muted": False,
                "stopped": True, "standby": True, "dry_run": True}

    async def rollback(self, row: Any) -> dict[str, Any]:
        await self._pause()
        return {
            "rolled_back": True,
            "fully_restored": True,
            "rollback_scope": "SIMULATION", "dry_run": True,
        }


def _setup_steps(options: dict[str, Any], *, patched: bool) -> list[str]:
    sequence = ["identity"] + (["presentation_preflight"] if patched else []) + ["backup"]
    if options["ssh_required"]:
        sequence.extend(
            ["ssh_status", "ssh_activation", "ssh_persistence", "ssh_reboot_verification"]
        )
    sequence.extend((["presentation_prepare"] if patched else []) + ["routing_backup", "routing"])
    sequence.extend((["presentation_activate"] if patched else []) + ["radio_reboot", "reconnect"])
    if not options["pair_account"]:
        sequence.append("verify_route")
    sequence.extend(["presentation_verify", "configure_presentation"] if patched else ["configure_defaults"])
    if options["pair_account"]:
        sequence.append("local_account_pairing")
    sequence.append("preset_readback")
    if options["playback_test"]:
        sequence.append("volume_1_playback")
    sequence.append("final_readback")
    return sequence


class SetupCoordinator:
    def __init__(
        self,
        *,
        adapter: SetupDeviceAdapter | None = None,
        repository: SetupRepository | None = None,
        session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self.adapter = adapter
        self.repository = repository or SetupRepository()
        self.owner_id = str(uuid4())
        self.session_factory = session_factory or app_db.SessionLocal
        self._active_jobs: set[str] = set()

    def preview(
        self,
        *,
        device_ids: list[str],
        target: ServerTarget,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized = [str(item or "").strip().upper() for item in device_ids]
        if not normalized or len(normalized) != len(set(normalized)):
            raise ValueError("Bitte mindestens ein Radio genau einmal auswählen.")
        mode = (options or {}).get("presentation_mode", "normal")
        if mode not in ("normal", "patched", "original"):
            raise ValueError("Invalid presentation_mode")
        patched = mode == "patched"
        selection = validated_selection(options or {}, normalized)
        public_options = {
            **({SELECTION_KEY: selection} if selection is not None else {}),
            "presentation_mode": mode,
            "ssh_required": bool((options or {}).get("ssh_required", False)),
            "pair_account": bool((options or {}).get("pair_account", True)),
            "playback_test": playback_test_requested(options or {}),
            "simulation": bool((options or {}).get("simulation", False)),
        }
        sequence = _setup_steps(public_options, patched=patched)
        with self.session_factory() as defaults_db:
            radio_defaults = setup_defaults(defaults_db)
        plan = {
            "engine": "setup-rebuild-v2",
            "sequence": sequence,
            "device_ids": normalized,
            "target_server": target.to_public_dict(),
            "options": public_options,
            "normal_transport_path": ["HTTP 8090", "CLI 17000"] + (["pinned SSH (presentation)"] if patched else []),
            "ssh_required": patched or public_options["ssh_required"],
            "ssh_reason": (
                "expliziter Expertenlauf"
                if public_options["ssh_required"]
                else "Nur Radios mit ausgewählten Patches benötigen SSH mit geprüftem Hostschlüssel." if patched else "Nicht erforderlich für normale Einrichtung."
            ),
            "maximum_audio_volume": 1,
            "usb_required": False,
            "factory_reset": False,
            "firmware_flash": False,
            "presentation_required": [part for part in BOTH if any(
                part in requested(public_options, device_id) for device_id in normalized
            )],
            "existing_patches": "PRESERVE",
            "radio_defaults": radio_defaults,
            "firmware_files_changed": patched,
            "kernel_bootloader_changed": False,
            "battery_action": "keep",
        }
        if selection and not all(selection.values()):
            normal = _setup_steps(public_options, patched=False)
            plan["sequence_by_device"] = {key: sequence if parts else normal for key, parts in selection.items()}
        if mode == "original":
            plan.update(sequence=["identity", "presentation_preflight", "backup", "restore_prepare",
                                  "restore_activate", "radio_reboot", "reconnect", "restore_verify"],
                        existing_patches="REMOVE_DISPLAY_AND_LOGO_ONLY", firmware_files_changed=True,
                        radio_defaults={}, ssh_required=True,
                        ssh_reason="Originaldarstellung: geprüfte Sicherung und gepinntes Root-SSH erforderlich.",
                        normal_transport_path=["HTTP 8090", "CLI 17000", "pinned SSH (presentation)"],
                        target_server_changed=False)
            public_options.update(ssh_required=False, pair_account=False, playback_test=False)
        return plan

    def start(
        self,
        db: Session,
        *,
        device_ids: list[str],
        target: ServerTarget,
        dry_run: bool = False,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        plan = self.preview(device_ids=device_ids, target=target, options=options)
        job = self.repository.create_job(
            db,
            device_ids=device_ids,
            target_server=target.to_public_dict(),
            plan=plan | {"dry_run": bool(dry_run)},
        )
        if not self.repository.acquire_lease(db, owner_id=self.owner_id, job_id=job.job_id):
            raise RuntimeError("another setup rebuild is already active")
        job.owner_id = self.owner_id
        job.started_at = datetime.now(UTC)
        job.status = "running"
        job.updated_at = datetime.now(UTC)
        db.commit()
        return self.repository.public_job(db, job)

    async def execute(self, job_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        # Synchronous reservation before the first await: a duplicate task in
        # this coordinator must not renew or release another task's lease.
        if job_id in self._active_jobs:
            raise RuntimeError("setup job execution already active")
        self._active_jobs.add(job_id)
        try:
            return await self._execute(job_id, dry_run=dry_run)
        finally:
            self._active_jobs.discard(job_id)

    def _target_mismatch(
        self, db: Session, job: SetupRebuildJob, *, rollback: bool = False,
    ) -> dict[str, Any]:
        job.status = "rollback_failed" if rollback else "failed"
        job.current_state = SetupState.FAILED.value
        job.error = "SETUP_TARGETS_MISMATCH"
        job.ended_at = datetime.now(UTC)
        db.commit()
        return self.repository.public_job(db, job)

    async def _execute(self, job_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        db = self.session_factory()
        lease_acquired = False
        heartbeat = None
        try:
            job = self.repository.job(db, job_id)
            if job is None:
                raise ValueError("setup rebuild job not found")
            if job.status not in {"pending", "running"}:
                return self.repository.public_job(db, job)
            try:
                lease_acquired = self.repository.acquire_lease(db, owner_id=self.owner_id, job_id=job_id)
            except Exception as exc:
                job.status = "failed"
                job.error = f"coordinator lease failed: {str(exc)[:500]}"
                job.ended_at = datetime.now(UTC)
                db.commit()
                return self.repository.public_job(db, job)
            if not lease_acquired:
                return self.repository.public_job(db, job)

            db.refresh(job)
            rows = self.repository.states(db, job_id)
            if job.status not in {"pending", "running"}:
                return self.repository.public_job(db, job)
            if not targets_match(job, rows):
                return self._target_mismatch(db, job)
            saved_plan = self._load_json(job.plan_json)
            try:
                saved_options = saved_plan.get("options", {})
                if not isinstance(saved_options, dict):
                    raise ValueError("SETUP_OPTIONS_INVALID")
                selection = validated_selection(saved_options, [row.device_id for row in rows])
                for row in rows:
                    evidence = self._load_json(row.evidence_json)
                    if selection is None:
                        if "requested_patches" in evidence:
                            raise ValueError("PRESENTATION_SELECTION_MISSING")
                    elif evidence.get("requested_patches") != selection[row.device_id]:
                        raise ValueError("PRESENTATION_SELECTION_CHANGED")
            except ValueError as exc:
                job.status = "failed"
                job.error = str(exc)
                job.ended_at = datetime.now(UTC)
                db.commit()
                return self.repository.public_job(db, job)
            if (saved_plan.get("dry_run") is not dry_run
                    or (saved_plan.get("options", {}).get("simulation") and not dry_run)):
                job.status = "failed"
                job.error = "SETUP_EXECUTION_MODE_MISMATCH"
                job.ended_at = datetime.now(UTC)
                db.commit()
                return self.repository.public_job(db, job)
            if any(row.state != SetupState.UNKNOWN.value for row in rows):
                job.status = "failed"
                job.error = "SETUP_REPLAY_DENIED: existing checkpoint requires explicit readback/recovery"
                job.ended_at = datetime.now(UTC)
                db.commit()
                return self.repository.public_job(db, job)

            if self._cancellation_requested(job_id):
                job.status = "cancelled"
                job.ended_at = datetime.now(UTC)
                db.commit()
                return self.repository.public_job(db, job)

            # Identity/protection still happens inside the real adapter. Do
            # not even construct it for a duplicate/terminal/interrupted job.
            adapter: SetupDeviceAdapter
            if dry_run:
                adapter = DryRunAdapter(delay_seconds=0.15)
            else:
                from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter
                adapter = self.adapter or (RadioSetupAdapter(presentation_by_device=selection)
                                           if selection is not None else RadioSetupAdapter())
            lease = LeaseWatch(self.session_factory, self.owner_id, job_id)
            heartbeat = asyncio.create_task(lease.heartbeat())
            job.status = "running"
            job.started_at = job.started_at or datetime.now(UTC)
            db.commit()
            total = len(rows)
            for index, row in enumerate(rows, start=1):
                if self._cancellation_requested(job_id):
                    job.status = "cancelled"
                    job.ended_at = datetime.now(UTC)
                    db.commit()
                    break
                job.current_device_id = row.device_id
                db.commit()
                try:
                    # The setup lease serializes setup jobs only. The same
                    # radio must also be owned against playback/preset/reboot
                    # workers from identity through persisted final readback.
                    async with device_transaction([row.device_id], enabled=not dry_run):
                        await self._run_device(db, job, row, adapter, plan=saved_plan, dry_run=dry_run, lease=lease)
                except (DeviceBusy, DeviceLockUnavailable) as exc:
                    row.state = SetupState.FAILED.value
                    row.last_error = exc.code
                    row.recovery_status = "NO_WRITE_OWNERSHIP_DENIED"
                    job.current_state = row.state
                    record_action(db, job_id=job.job_id, device_id=row.device_id, ip_address=row.ip_address,
                                  action="setup_rebuild", trigger="webui", phase="OWNERSHIP_DENIED",
                                  result="no_adapter_operation_started", error_category=exc.code, verified=False)
                    db.commit()
                if job.status in {"cancelled", "failed"}:
                    job.updated_at = datetime.now(UTC)
                    db.commit()
                    break
                job.progress = int(index / max(total, 1) * 100)
                job.updated_at = datetime.now(UTC)
                db.commit()
            else:
                rows = self.repository.states(db, job_id)
                if not targets_match(job, rows) or self._load_json(job.plan_json) != saved_plan:
                    return self._target_mismatch(db, job)
                verified = [row.device_id for row in rows if row.state == SetupState.VERIFIED.value]
                failed = [row.device_id for row in rows if row.state == SetupState.FAILED.value]
                job.status = (
                    "completed"
                    if len(verified) == len(rows)
                    else "partial_failure"
                    if verified
                    else "failed"
                )
                # The aggregate status does not describe the last radio.
                job.current_state = rows[-1].state
                job.ended_at = datetime.now(UTC)
                job.progress = 100
                job.error = "; ".join(
                    f"{row.device_id}: {row.last_error or 'not verified'}"
                    for row in rows
                    if row.state == SetupState.FAILED.value
                )
                job.result_json = json.dumps({
                    "total_devices": len(rows),
                    "verified_count": len(verified),
                    "failed_count": len(failed),
                    "verified_devices": verified,
                    "failed_devices": failed,
                })
                db.commit()
            return self.repository.public_job(db, job)
        except (Exception, asyncio.CancelledError):
            # Lease release commits. Never commit unverified, half-staged
            # results merely because the worker was interrupted.
            db.rollback()
            raise
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
                try:
                    await heartbeat
                except asyncio.CancelledError:
                    pass
            if lease_acquired:
                self.repository.release_lease(db, owner_id=self.owner_id, job_id=job_id)
            db.close()

    async def resume_pending_jobs(self, *, attempts: int = 1, retry_delay_seconds: float = 5.0) -> None:
        # A recently crashed worker's lease may still be valid. Production
        # startup waits a bounded interval using database checks only; live
        # workers keep renewing and are never declared dead by this timer.
        for attempt in range(max(1, min(attempts, 21))):
            if self._review_interrupted_jobs():
                return
            if attempt + 1 < min(attempts, 21):
                await asyncio.sleep(max(0.0, retry_delay_seconds))

    def _review_interrupted_jobs(self) -> bool:
        """Recover interrupted jobs without replaying a hardware operation.

        A persisted checkpoint proves where the previous process stopped, but
        it cannot prove whether the radio applied the last command immediately
        before that process died.  Blindly restarting ``_run_device`` would
        either violate the state machine or repeat a write.  Keep all backup
        evidence and fail closed so the user can inspect/read back and choose
        an explicit rollback or a new setup run.
        """

        db = self.session_factory()
        recovery_id = "startup-review:" + str(uuid4())
        acquired = False
        try:
            # A startup in worker B does not prove worker A has stopped. Only
            # a free/expired lease permits local checkpoint recovery. Active
            # jobs are left untouched; no transport or hardware replay occurs.
            acquired = self.repository.acquire_lease(db, owner_id=self.owner_id, job_id=recovery_id)
            if not acquired:
                return False
            jobs = db.query(SetupRebuildJob).filter(
                SetupRebuildJob.status.in_(("pending", "running")),
            ).order_by(SetupRebuildJob.created_at).all()
            interrupted_at = datetime.now(UTC)
            for job in jobs:
                self._mark_interrupted(db, job, interrupted_at)
            db.commit()
            return True
        finally:
            if acquired:
                db.rollback()
                self.repository.release_lease(db, owner_id=self.owner_id, job_id=recovery_id)
            db.close()

    def close_interrupted_job(self, job_id: str) -> None:
        """Review only our own stranded job; never pre-empt a replacement worker."""
        if job_id in self._active_jobs:
            return
        with self.session_factory() as db:
            if not self.repository.acquire_lease(db, owner_id=self.owner_id, job_id=job_id):
                # Another operation owns the lease. Leave the persisted
                # checkpoint for the normal guarded startup review.
                return
            try:
                job = self.repository.job(db, job_id)
                if job and job.owner_id == self.owner_id and job.status in {"pending", "running"}:
                    self._mark_interrupted(db, job, datetime.now(UTC))
                    db.commit()
            finally:
                db.rollback()
                self.repository.release_lease(db, owner_id=self.owner_id, job_id=job_id)

    def _mark_interrupted(self, db: Session, job: SetupRebuildJob, interrupted_at: datetime) -> None:
        cancelled = bool(job.cancel_requested)
        error = (
            "Der angeforderte Abbruch konnte nicht bestätigt werden. Es wurde kein Schritt automatisch "
            "wiederholt. Bitte Sicherung und Gerätezustand prüfen."
            if cancelled
            else
            "Die Einrichtung wurde unerwartet unterbrochen. "
            "Aus Sicherheitsgründen wurde kein Schritt automatisch wiederholt. "
            "Bitte Readback und Sicherung prüfen und anschließend explizit "
            "Rollback oder einen neuen Setup-Lauf wählen."
        )
        for row in self.repository.states(db, job.job_id):
            if row.state in {
                SetupState.VERIFIED.value,
                SetupState.FAILED.value,
                SetupState.ROLLED_BACK.value,
                SetupState.ROLLBACK_NOT_REQUIRED.value,
            }:
                continue
            try:
                self.repository.transition_state(
                    db, row, SetupState.FAILED, error=error
                )
            except (TypeError, ValueError):
                # A corrupt/unknown checkpoint is even less safe to
                # replay. Preserve its evidence but force manual review.
                row.state = SetupState.FAILED.value
                row.last_error = error
                row.updated_at = interrupted_at
            row.recovery_status = (
                "INTERRUPTED_CANCELLED"
                if cancelled
                else "INTERRUPTED_REVIEW_REQUIRED"
            )
        job.status = "cancelled" if cancelled else "failed"
        job.current_state = SetupState.FAILED.value
        job.error = error
        job.ended_at = interrupted_at
        job.updated_at = interrupted_at

    async def _run_device(
        self, db: Session, job: SetupRebuildJob, row: SetupRebuildDeviceState,
        adapter: SetupDeviceAdapter, *, plan: dict[str, Any], dry_run: bool, lease: LeaseWatch,
    ) -> None:
        def update_progress(target: SetupState) -> None:
            local = _STATE_PROGRESS.get(target)
            if local is None:
                return
            rows = self.repository.states(db, job.job_id)
            total = max(1, len(rows))
            position = next((index for index, item in enumerate(rows) if item.id == row.id), 0)
            job.progress = min(100, int(((position * 100) + local) / total))
            job.updated_at = datetime.now(UTC)

        def cancellation_checkpoint() -> None:
            lease.checkpoint()
            # Cancellation is written by a different HTTP request/session. A
            # short-lived control session avoids both a stale ORM identity and
            # an open SQLite read transaction while a hardware operation is in
            # flight. The operation already in flight is allowed to finish and
            # have its evidence committed; no following operation is started.
            if self._cancellation_requested(job.job_id):
                raise SetupCancellationRequested(
                    "Setup wurde auf Wunsch an einer sicheren Schrittgrenze abgebrochen. "
                    "Der zuletzt gestartete Einzelschritt wurde dokumentiert; es wurde "
                    "kein weiterer Gerätebefehl gesendet."
                )

        async def transition_only(target: SetupState) -> None:
            cancellation_checkpoint()
            self.repository.transition_state(db, row, target)
            job.current_state = target.value
            update_progress(target)
            if target == SetupState.BASSWIESN_ROUTE_PENDING:
                row.evidence_json = json.dumps({**self._load_json(row.evidence_json),
                    "routing_write_started": True, "routing_target": self._load_json(job.target_server_json)})
            if target == SetupState.BASSWIESN_ROUTE_PENDING and not dry_run:
                # Commit intent and before-image reference in the same DB
                # transaction, before the first potentially ambiguous write.
                record_action(db, job_id=job.job_id, device_id=row.device_id, ip_address=row.ip_address,
                              action="setup_routing_intent", trigger="webui", phase=target.value,
                              backup_ref=row.backup_path, result="routing_write_started", verified=False)
            db.commit()
            cancellation_checkpoint()

        async def step(target: SetupState, callback: DeviceOperation) -> dict[str, Any]:
            cancellation_checkpoint()
            result = await callback(row)
            if target == SetupState.PRESENTATION_PREFLIGHT and not dry_run:
                if options.get("presentation_mode") == "original":
                    result = {**result, "presentation_required": []}
                elif SELECTION_KEY in options and result.get("presentation_required") != list(requested(options, row.device_id)):
                    raise RuntimeError("PRESENTATION_PREFLIGHT_SELECTION_MISMATCH")
            self._validate_step(row, target, result, dry_run=dry_run)
            self.repository.transition_state(db, row, target)
            job.current_state = target.value
            update_progress(target)
            self._store_evidence(row, target, result)
            row.updated_at = datetime.now(UTC)
            db.commit()
            cancellation_checkpoint()
            return result

        flow = DeviceFlow(db, row, adapter, step, transition_only)
        raw_options = plan.get("options")
        options = raw_options if isinstance(raw_options, dict) else {}
        try:
            if self._load_json(job.plan_json) != plan:
                raise ValueError("SETUP_PLAN_CHANGED")
            ssh_required = bool(options.get("ssh_required", False))
            pair_account = bool(options.get("pair_account", True))
            playback_test = playback_test_requested(options)
            # Old persisted jobs predate the selector and explicitly required
            # presentation. Never reinterpret their approved plan on recovery.
            parts = requested(options, row.device_id)
            if "presentation_mode" not in options and plan.get("presentation_required"):
                parts = BOTH
            patched = bool(parts)
            restore_original = options.get("presentation_mode") == "original"
            await flow.identify_and_backup(presentation=patched or restore_original)
            if restore_original:
                await flow.restore_original()
                if not dry_run:
                    record_action(db, job_id=job.job_id, device_id=row.device_id, ip_address=row.ip_address,
                                  action="restore_original_presentation", trigger="webui", phase="VERIFIED",
                                  backup_ref=row.backup_path, result="original_presentation_readback_verified",
                                  readback=self._load_json(row.evidence_json), verified=True)
                    db.commit()
                return
            await flow.configure_access(ssh_required=ssh_required, patched=patched)
            if patched:
                prepared = await step(SetupState.PRESENTATION_PREPARED, adapter.presentation_prepare)
                if prepared.get("presentation_prepared") is not True:
                    raise RuntimeError("PRESENTATION_BACKUP_UNVERIFIED")
            await step(SetupState.ROUTING_BACKUP_COMPLETE, adapter.backup_routing)
            target_data = self._load_json(job.target_server_json)
            target_ports = target_data.get("ports") or {}
            target = ServerTarget(
                host=str(target_data.get("host") or ""),
                web_port=int(target_ports.get("web") or 0),
                cloud_port=int(target_ports.get("cloud") or 0),
                debug_port=int(target_ports.get("debug") or 0),
            )
            await flow.route(target)
            if patched:
                row.evidence_json = json.dumps({**self._load_json(row.evidence_json), "presentation_write_started": True})
                db.commit()
                await step(SetupState.PRESENTATION_CONFIGURED, adapter.presentation_activate)
            await flow.reboot_and_reconnect(target, pair_account=pair_account)
            if patched:
                # The boot guard can fail before preferences were even read.
                # Persist the firmware receipt separately so rollback does not
                # require a nonexistent preferences backup after that failure.
                await step(SetupState.PRESENTATION_RUNTIME_VERIFIED, adapter.presentation_verify)
            row.evidence_json = json.dumps({**self._load_json(row.evidence_json), "preferences_write_started": True})
            db.commit()
            await flow.apply_preferences(patched=patched, dry_run=dry_run)
            await flow.verify_services(target, pair_account=pair_account, playback_test=playback_test)
            await step(
                SetupState.VERIFIED,
                lambda _row: asyncio.sleep(
                    0,
                    result={
                        "verified": True,
                        "playback_test": "passed" if playback_test else "not_requested",
                        "ssh": "expert" if ssh_required else "presentation" if patched else "not_required",
                        "presentation_mode": "patched" if patched else "normal",
                        "presentation_required": list(parts),
                    },
                ),
            )
            if not bool(plan.get("dry_run", False)):
                record_action(
                    db,
                    job_id=job.job_id,
                    device_id=row.device_id,
                    ip_address=row.ip_address,
                    action="setup_rebuild",
                    trigger="webui",
                    phase=SetupState.VERIFIED.value,
                    requested_state={
                        "target": target.to_public_dict(),
                        "pair_account": pair_account,
                        "playback_test": playback_test,
                        "ssh_required": ssh_required,
                    },
                    backup_ref=row.backup_path,
                    result="setup_readback_verified",
                    readback=self._load_json(row.evidence_json),
                    rollback_ref=f"setup-job:{job.job_id}:routing-rollback",
                    verified=True,
                )
                db.commit()
        except SetupCancellationRequested as exc:
            self._cancel_device(db, job, row, exc)
        except Exception as exc:
            self._fail_device(db, job, row, exc, options=options, dry_run=dry_run)

    @staticmethod
    def _validate_step(
        row: SetupRebuildDeviceState, target: SetupState, result: dict[str, Any], *, dry_run: bool,
    ) -> None:
        if target == SetupState.BACKUP_COMPLETE:
            require_backup(result, simulated=dry_run)
            row.backup_path = result["backup_path"]
            row.backup_sha256_json = json.dumps(result["sha256"])
        elif target == SetupState.ROUTING_BACKUP_COMPLETE:
            require_routing_backup(result, simulated=dry_run)
        elif target == SetupState.PRESETS_READABLE:
            require_presets(result, simulated=dry_run)
        elif target == SetupState.PLAYBACK_READY:
            require_playback(result)
        elif target == SetupState.PRESENTATION_RUNTIME_VERIFIED:
            if result.get("presentation_verified") is not True:
                raise RuntimeError("PRESENTATION_READBACK_UNVERIFIED")
            if not dry_run:
                require_presentation_receipt(result)
        elif not dry_run and target in {SetupState.PRESENTATION_PREPARED, SetupState.PRESENTATION_CONFIGURED}:
            require_presentation_receipt(result, prepared=target == SetupState.PRESENTATION_PREPARED)

    def _store_evidence(
        self, row: SetupRebuildDeviceState, target: SetupState, result: dict[str, Any],
    ) -> None:
        if "ssh_status" in result:
            row.ssh_status = str(result["ssh_status"])
        if "profile_key" in result:
            row.ssh_profile_key = str(result["profile_key"])
        if "routing_status" in result:
            row.routing_status = str(result["routing_status"])
        if result:
            # The adapter's generic sha256 key has three different meanings.
            # Keep the original backup, route and final observation separate.
            evidence = self._public_result(result)
            if target == SetupState.ROUTING_BACKUP_COMPLETE:
                hashes = evidence.pop("sha256")
                evidence["routing_backup_sha256"] = hashes
                row.backup_sha256_json = json.dumps({**self._load_json(row.backup_sha256_json), **hashes})
            elif target == SetupState.PRESETS_READABLE and "sha256" in evidence:
                evidence["presets_sha256"] = evidence.pop("sha256")
            row.evidence_json = json.dumps(
                {**self._load_json(row.evidence_json), **evidence}
            )

    def _cancel_device(
        self, db: Session, job: SetupRebuildJob, row: SetupRebuildDeviceState,
        exc: SetupCancellationRequested,
    ) -> None:
        cancelled_at = datetime.now(UTC)
        row.evidence_json = json.dumps({**self._load_json(row.evidence_json), "verified": False})
        row.last_error = str(exc)[:1000]
        row.recovery_status = "CANCELLED_AT_CHECKPOINT"
        if row.state != SetupState.VERIFIED.value:
            try:
                self.repository.transition_state(
                    db,
                    row,
                    SetupState.FAILED,
                    error=row.last_error,
                )
            except (TypeError, ValueError):
                row.state = SetupState.FAILED.value
                row.updated_at = cancelled_at
        job.status = "cancelled"
        job.current_state = row.state
        job.error = row.last_error
        job.ended_at = cancelled_at
        job.updated_at = cancelled_at
        db.commit()

    def _fail_device(
        self, db: Session, job: SetupRebuildJob, row: SetupRebuildDeviceState, exc: Exception,
        *, options: dict[str, Any], dry_run: bool,
    ) -> None:
        # HTTPX timeouts can have an empty message. Preserve the class so
        # the UI never turns a known transport failure into "not verified".
        row.last_error = str(exc)[:1000] or type(exc).__name__
        row.evidence_json = json.dumps({**self._load_json(row.evidence_json), "verified": False})
        if isinstance(exc, SetupLeaseLost):
            job.status = "failed"
            job.ended_at = datetime.now(UTC)
            row.recovery_status = "LEASE_LOST_REVIEW_REQUIRED"
        if row.last_error.startswith("VOLUME_SAFETY_LOCK"):
            # Persist even when an adapter failed before saving its own
            # evidence. An earlier explicit clearance overrides job history.
            if not dry_run:
                lock_audio_safety(db, row.device_id, row.last_error, commit=False)
            evidence = self._load_json(row.evidence_json)
            evidence.update(
                {
                    "audio_test_locked": True,
                    "audio_lock_reason": row.last_error[:500],
                    "audio_lock_volume_limit": 1,
                    "audio_lock_recovery": "manual review after STOP/STANDBY and volume-1 readback",
                }
            )
            row.evidence_json = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        if row.state != SetupState.FAILED.value:
            try:
                self.repository.transition_state(db, row, SetupState.FAILED, error=row.last_error)
            except ValueError:
                row.state = SetupState.FAILED.value
        job.current_state = SetupState.FAILED.value
        job.error = row.last_error
        if not dry_run:
            record_action(
                db,
                job_id=job.job_id,
                device_id=row.device_id,
                ip_address=row.ip_address,
                action="setup_rebuild",
                trigger="webui",
                phase=SetupState.FAILED.value,
                requested_state={"options": options},
                backup_ref=row.backup_path,
                result="setup_not_verified",
                readback=self._load_json(row.evidence_json),
                rollback_ref=(
                    f"setup-job:{job.job_id}:routing-rollback"
                    if row.backup_path
                    else ""
                ),
                error_category=exc.__class__.__name__,
                verified=False,
            )
        db.commit()

    def _cancellation_requested(self, job_id: str) -> bool:
        """Read the cancellation flag without relying on a long-lived job row."""

        control_db = self.session_factory()
        try:
            control_job = self.repository.job(control_db, job_id)
            return bool(control_job and control_job.cancel_requested)
        finally:
            control_db.close()

    @staticmethod
    def _load_json(value: str) -> dict[str, Any]:
        try:
            loaded = json.loads(value or "{}")
            return loaded if isinstance(loaded, dict) else {}
        except ValueError:
            return {}

    @staticmethod
    def _public_result(value: dict[str, Any]) -> dict[str, Any]:
        forbidden = ("password", "secret", "token", "private_key", "command")
        return {
            key: item
            for key, item in value.items()
            if not any(part in key.lower() for part in forbidden)
        }

    async def rollback(self, job_id: str) -> dict[str, Any]:
        if job_id in self._active_jobs:
            raise RuntimeError("setup job execution already active")
        self._active_jobs.add(job_id)
        try:
            return await self._rollback(job_id)
        finally:
            self._active_jobs.discard(job_id)

    def _routing_intent(self, db: Session, job: SetupRebuildJob, row: SetupRebuildDeviceState) -> bool:
        intents = db.query(DeviceActionJournal).filter_by(
            job_id=job.job_id, device_id=row.device_id, action="setup_routing_intent"
        ).all()
        if not routing_started(row):
            if intents or row.state == SetupState.VERIFIED.value or db.query(DeviceActionJournal).filter_by(
                job_id=job.job_id, device_id=row.device_id, action="setup_rebuild", verified=True
            ).first() is not None:
                raise RollbackReviewRequired("ROLLBACK_WRITE_HISTORY_CONFLICT")
            return False
        evidence = self._load_json(row.evidence_json)
        if (len(intents) != 1 or not row.backup_path or intents[0].backup_ref != row.backup_path
                or intents[0].ip_address != row.ip_address or evidence.get("device_id") != row.device_id
                or evidence.get("routing_target") != self._load_json(job.target_server_json)):
            raise RollbackReviewRequired("ROLLBACK_WRITE_HISTORY_MISMATCH")
        return True

    async def _restore_device(
        self, db: Session, job: SetupRebuildJob, row: SetupRebuildDeviceState,
        adapter: SetupDeviceAdapter, lease: LeaseWatch, *, simulated: bool,
    ) -> None:
        async with device_transaction([row.device_id], enabled=not simulated):
            lease.checkpoint()
            no_write = not simulated and not self._routing_intent(db, job, row)
            self.repository.transition_state(db, row, SetupState.ROLLBACK_PENDING)
            result = no_routing_write_result() if no_write else await adapter.rollback(row)
            decision = evaluate_rollback(result, simulated=simulated, no_routing_write=no_write)
            readback = self._public_result(result)
            row.recovery_status = decision.recovery_status
            if result:
                row.evidence_json = json.dumps({**self._load_json(row.evidence_json), "rollback": readback})
            self.repository.transition_state(
                db, row, decision.state, error="rollback failed" if decision.state is SetupState.FAILED else "",
            )
            if not simulated:
                record_action(
                    db, job_id=job.job_id, device_id=row.device_id, ip_address=row.ip_address,
                    action="setup_rebuild_rollback", trigger="webui", phase=row.state,
                    requested_state={"scope": "ROUTING_ONLY"}, backup_ref=row.backup_path,
                    result=decision.journal_result, readback=readback, rollback_ref=row.backup_path,
                    verified=decision.fully_verified,
                )
            db.commit()  # persist readback before releasing ownership
            lease.checkpoint()

    def _record_rollback_failure(
        self, db: Session, row: SetupRebuildDeviceState, exc: Exception | asyncio.CancelledError, *, simulated: bool,
    ) -> None:
        if row.state != SetupState.ROLLBACK_PENDING.value:
            self.repository.transition_state(db, row, SetupState.ROLLBACK_PENDING)
        if isinstance(exc, asyncio.CancelledError):
            # Preserve the uncertainty: there was no confirmed answer. A new
            # worker must not dispatch another restore for this pending row.
            row.recovery_status = "ROLLBACK_INTERRUPTED_REVIEW_REQUIRED"
            row.last_error = row.recovery_status
            failure = {"readback_unknown": True}
        else:
            row.recovery_status = ("ROLLBACK_REVIEW_REQUIRED" if isinstance(exc, RollbackReviewRequired)
                                   else "ROLLBACK_FAILED")
            failure = {"rolled_back": False, "fully_restored": False,
                       "preflight_verified": False, "routing_readback": False}
            self.repository.transition_state(db, row, SetupState.FAILED, error=str(exc)[:1000])
        history = self._load_json(row.evidence_json)
        if history:  # Keep a malformed original available for manual review.
            row.evidence_json = json.dumps({**history, "rollback": failure})
        if not simulated:
            record_action(
                db, job_id=row.job_id, device_id=row.device_id, ip_address=row.ip_address,
                action="setup_rebuild_rollback", trigger="webui", phase=row.state, backup_ref=row.backup_path,
                result=row.recovery_status.lower(), readback=failure, error_category=type(exc).__name__, verified=False,
            )

    def _finish_rollback(
        self, db: Session, job: SetupRebuildJob, plan: dict[str, Any],
    ) -> dict[str, Any]:
        rows = self.repository.states(db, job.job_id)
        if not targets_match(job, rows) or self._load_json(job.plan_json) != plan:
            return self._target_mismatch(db, job, rollback=True)
        summary = summarize_rollback(rows)
        job.status = summary.status
        job.current_state = summary.current_state.value
        # History and restore results have distinct verification scopes.
        prior = self._load_json(job.result_json)
        job.result_json = json.dumps({
            "setup": prior.get("setup", prior), "total_devices": len(rows),
            "verified_count": len(summary.verified), "verified_devices": summary.verified,
            "failed_count": len(summary.failed), "failed_devices": summary.failed,
        })
        job.error = summary.error
        job.ended_at = datetime.now(UTC)
        db.commit()
        return self.repository.public_job(db, job)

    def _rollback_plan(self, job: SetupRebuildJob) -> tuple[dict[str, Any], SetupDeviceAdapter]:
        if job.status not in {"completed", "partial_failure", "failed", "cancelled", "rollback_failed"}:
            raise ValueError("Setup is not ready for rollback")
        plan = self._load_json(job.plan_json)
        if (type(plan.get("dry_run")) is not bool or not isinstance(plan.get("options"), dict)
                or (plan["options"].get("simulation") and not plan["dry_run"])):
            raise ValueError("SETUP_EXECUTION_MODE_MISMATCH")
        if plan.get("options", {}).get("presentation_mode") == "original":
            raise ValueError("Original-Rückbau nicht als Serverziel-Rollback wiederholen. Bei Unterbrechung zuerst Zustand und Sicherung prüfen; Neuinstallation separat bestätigen.")
        if bool(plan.get("dry_run", False)):
            adapter: SetupDeviceAdapter = DryRunAdapter(delay_seconds=0.05)
        else:
            from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter

            adapter = self.adapter or RadioSetupAdapter()
        return plan, adapter

    async def _restore_targets(
        self, db: Session, job: SetupRebuildJob, plan: dict[str, Any], adapter: SetupDeviceAdapter, lease: LeaseWatch,
    ) -> dict[str, Any]:
        simulated = bool(plan.get("dry_run", False))
        rows = self.repository.states(db, job.job_id)
        if not targets_match(job, rows) or self._load_json(job.plan_json) != plan:
            return self._target_mismatch(db, job, rollback=True)
        for row in rows:
            if row.state not in {SetupState.VERIFIED.value, SetupState.FAILED.value}:
                continue
            try:
                await self._restore_device(db, job, row, adapter, lease, simulated=simulated)
            except SetupLeaseLost as exc:
                row.recovery_status = "LEASE_LOST_REVIEW_REQUIRED"
                row.last_error = str(exc)[:1000]
                break
            except asyncio.CancelledError as exc:
                if row.state == SetupState.ROLLBACK_PENDING.value:
                    self._record_rollback_failure(db, row, exc, simulated=simulated)
                    self._finish_rollback(db, job, plan)
                raise
            except Exception as exc:
                self._record_rollback_failure(db, row, exc, simulated=simulated)
                db.commit()
        return self._finish_rollback(db, job, plan)

    async def _rollback(self, job_id: str) -> dict[str, Any]:
        db = self.session_factory()
        lease_acquired = False
        heartbeat = None
        try:
            job = self.repository.job(db, job_id)
            if job is None:
                raise ValueError("setup rebuild job not found")
            if job.status in {"rolled_back", "rollback_limited", "rollback_not_required"}:
                return self.repository.public_job(db, job)
            plan, adapter = self._rollback_plan(job)
            lease_acquired = self.repository.acquire_lease(db, owner_id=self.owner_id, job_id=job_id)
            if not lease_acquired:
                raise RuntimeError("another setup rebuild is already active")
            lease = LeaseWatch(self.session_factory, self.owner_id, job_id)
            heartbeat = asyncio.create_task(lease.heartbeat())
            return await self._restore_targets(db, job, plan, adapter, lease)
        except (Exception, asyncio.CancelledError):
            # Lease release commits in the same session and must never commit
            # unclassified, partially staged restore evidence.
            db.rollback()
            raise
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
                try:
                    await heartbeat
                except asyncio.CancelledError:
                    pass
            if lease_acquired:
                self.repository.release_lease(db, owner_id=self.owner_id, job_id=job_id)
            db.close()


_COORDINATOR: SetupCoordinator | None = None


def get_coordinator() -> SetupCoordinator:
    global _COORDINATOR
    if _COORDINATOR is None:
        _COORDINATOR = SetupCoordinator()
    return _COORDINATOR
