"""Own one setup execution per management listener.

The coordinator's durable SQLite lease is still authoritative across listeners
and processes. This owner only controls admission, correlation and draining of
the task created by this listener. It never schedules a retry or a rollback.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session

from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import SetupRebuildJob
from basswiesn.app.services.task_registry import retire_finished_task, start_owned_task
from .coordinator import SetupCoordinator
from .server_target import ServerTarget


class SetupRunnerUnavailable(RuntimeError):
    """No listener is available to own a newly accepted job."""


@dataclass(frozen=True)
class _Execution:
    job_id: str
    coordinator: SetupCoordinator
    task: asyncio.Task[None]

    def request_stop(self) -> None:
        # A separate session signals the next coordinator checkpoint, without
        # committing any pending changes in the in-flight device transaction.
        with self.coordinator.session_factory() as db:
            db.execute(update(SetupRebuildJob).where(
                SetupRebuildJob.job_id == self.job_id,
                SetupRebuildJob.owner_id == self.coordinator.owner_id,
                SetupRebuildJob.status.in_(("pending", "running")),
            ).values(cancel_requested=True))
            db.commit()


def _interrupted(coordinator: SetupCoordinator, job_id: str) -> None:
    try:
        coordinator.close_interrupted_job(job_id)
    except Exception as exc:
        # A failed DB write leaves the last durable checkpoint intact. The
        # existing startup review will re-check the lease, never the hardware.
        write_masterlog("setup_rebuild_review_pending", setup_job_id=job_id, error_type=type(exc).__name__)


class SetupJobRunner:
    def __init__(self) -> None:
        self._active: _Execution | None = None
        self._closing = False

    def start(
        self, coordinator: SetupCoordinator, db: Session, *, device_ids: list[str], target: ServerTarget,
        dry_run: bool, options: dict[str, Any],
    ) -> dict[str, Any]:
        # Called synchronously on the listener loop: no shutdown/second
        # admission can interleave between durable reservation and ownership.
        if self._closing:
            raise SetupRunnerUnavailable("SETUP_RUNNER_UNAVAILABLE")
        if self._active is not None:
            if not self._active.task.done():
                raise RuntimeError("another setup rebuild is already active")
            self._retire(self._active.task)
        result = coordinator.start(
            db, device_ids=device_ids, target=target, dry_run=dry_run, options=options,
        )
        job_id = str(result["job_id"])
        name = f"setup_rebuild:{job_id}"

        async def execute() -> None:
            try:
                outcome = await coordinator.execute(job_id, dry_run=dry_run)
            except Exception:
                _interrupted(coordinator, job_id)
                raise
            write_masterlog("setup_rebuild_worker_finished", setup_job_id=job_id, status=outcome["status"])

        try:
            task = start_owned_task(name, execute, job_id=UUID(job_id).hex)
        except Exception as exc:
            _interrupted(coordinator, job_id)
            write_masterlog("setup_rebuild_not_scheduled", setup_job_id=job_id, error_type=type(exc).__name__)
            raise SetupRunnerUnavailable("SETUP_RUNNER_UNAVAILABLE") from None
        self._active = _Execution(job_id, coordinator, task)
        task.add_done_callback(self._retire)
        return result

    def _retire(self, task: asyncio.Task[None]) -> None:
        # A completed task's callback may still be queued during shutdown
        # or when the next request arrives. Only its current owner settles it.
        active = self._active
        if active is None or active.task is not task or not task.done():
            return
        if task.cancelled():  # may precede the coroutine's first instruction
            _interrupted(active.coordinator, active.job_id)
        retire_finished_task(f"setup_rebuild:{active.job_id}", task)
        self._active = None

    def request_stop(self) -> None:
        """Close admission and signal the next checkpoint without cancelling a write."""
        if self._closing:
            return
        self._closing = True
        active = self._active
        if active is None or active.task.done():
            return
        try:
            active.request_stop()
        except Exception as exc:
            write_masterlog("setup_rebuild_stop_failed", setup_job_id=active.job_id, error_type=type(exc).__name__)
            # Without a durable stop flag the next checkpoint could dispatch
            # more work. Keep the existing interrupted-job review path.
            active.task.cancel()

    async def shutdown(self, *, grace_seconds: float = 5.0) -> None:
        self.request_stop()
        active = self._active
        if active is None:
            return
        try:
            if not active.task.done():
                await asyncio.wait({active.task}, timeout=grace_seconds)
        finally:
            # Allow the in-flight step to finish normally first. If it hangs,
            # an interrupted write is *unconfirmed*, not a safe cancellation.
            if not active.task.done():
                active.task.cancel()
            await asyncio.gather(active.task, return_exceptions=True)
            self._retire(active.task)
