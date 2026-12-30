"""Compatibility jobs only preview the retired wizard; no radio write adapters.

Existing clients poll these jobs by ID. Persist the original shape while
keeping only live jobs in memory. All real changes belong to setup_rebuild.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import UTC, datetime
import json
from typing import Any
from uuid import uuid4

from basswiesn.app import db as app_db
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import Device, RuntimeState
from basswiesn.app.services import setup_inspection
from basswiesn.app.services.protected_devices import require_unprotected_device

Job = dict[str, Any]
_active: dict[str, Job] = {}
_STEPS = (
    ("volume_safety", "volume safety"), ("ssh_preflight", "ssh preflight"),
    ("factory_fix", "factory fix"), ("cloud_route", "cloud route"),
    ("source_bootstrap", "source bootstrap"), ("host_redirect", "host redirect"),
    ("reboot", "reboot"), ("verify", "verify"),
    ("volume_safety_verify", "volume safety verify"), ("preset_checker", "preset checker refresh"),
    ("activation_playback", "activation playback"),
)
SETUP_JOB_STEPS = [key for key, _ in _STEPS] + ["done"]


class PreviewUnavailable(RuntimeError):
    """The preview was recorded but could not be scheduled."""


class _ProbeFailure(Exception):
    """Only locally defined, public probe explanations may cross the job boundary."""


def _iso_now() -> str:
    return datetime.now(UTC).isoformat()


def stale_success(job: Job, *, now: datetime | None = None) -> bool:
    summary = job.get("summary") or {}
    if job.get("running") or summary.get("failed") or summary.get("cancelled") or job.get("error"):
        return False
    try:
        finished = datetime.fromisoformat(str(job.get("finished_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return False
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=UTC)
    return ((now or datetime.now(UTC)) - finished).total_seconds() >= 20 * 60


def persist(job: Job, *, starting: bool = False) -> None:
    with app_db.SessionLocal() as db:
        updates = {f"setup_job:{job['job_id']}": json.dumps(job, ensure_ascii=False)}
        # A long-running preview must not steal "latest" from a newer one.
        if starting:
            updates["setup_job:latest"] = job["job_id"]
        for key, value in updates.items():
            row = db.query(RuntimeState).filter(RuntimeState.key == key).one_or_none()
            if row is None:
                db.add(RuntimeState(key=key, value=value))
            else:
                row.value = value
        db.commit()


def load(job_id: str | None = None) -> Job | None:
    with app_db.SessionLocal() as db:
        if job_id is None:
            job_id = db.query(RuntimeState.value).filter(RuntimeState.key == "setup_job:latest").scalar()
        if not job_id or job_id == "latest":
            return None
        if job_id in _active:
            return deepcopy(_active[job_id])
        raw = db.query(RuntimeState.value).filter(RuntimeState.key == f"setup_job:{job_id}").scalar()
        value = json.loads(raw) if raw else None
        return value if isinstance(value, dict) else None


def new_device(device: Device) -> Job:
    return {
        "device_id": device.device_id, "ip": device.ip_address, "name": device.name,
        "status": "queued", "step": "", "step_label": "", "started_at": None,
        "finished_at": None, "estimated_seconds": 390, "error": None, "ssh_ready": None,
        "port_17000_available": None, "remote_services_needed": None,
    }


def _cancel(item: Job) -> None:
    item.update(status="cancelled", finished_at=_iso_now(), error="cancelled")


def cancel(job_id: str) -> Job | None:
    job = _active.get(job_id)
    if job is None:
        return None
    job["cancel_requested"] = True
    for item in job["devices"]:
        if item["status"] == "queued":
            _cancel(item)
    persist(job)
    return deepcopy(job)


def _check_port(item: Job, port: int) -> bool:
    # A slow first probe can overlap a DHCP or protection change.
    # Re-open the identity binding for each individual operation.
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter(Device.device_id == item["device_id"]).one()
        require_unprotected_device(device, action="setup_preview", requester="legacy_setup")
        if not device.ip_address or device.ip_address != item["ip"]:
            raise _ProbeFailure("Radio address changed. Refresh the device list.")
        address = device.ip_address
    return setup_inspection._tcp_port_open(address, port, timeout=1.0)[0]


async def _check_ports(job: Job, item: Job) -> None:
    ssh = await asyncio.to_thread(_check_port, item, 22)
    if job["cancel_requested"]:
        return
    cli = await asyncio.to_thread(_check_port, item, 17000)
    item.update(ssh_ready=ssh, port_17000_available=cli, remote_services_needed=not (ssh or cli))
    if not (ssh or cli):
        raise _ProbeFailure("ssh unavailable; port 17000 unavailable; USB remote_services needed")


async def preview_device(job: Job, item: Job) -> None:
    identity = item["device_id"]
    job["current_device_id"] = identity
    item.update(status="running", started_at=_iso_now())
    write_masterlog("setup_device_start", job_id=job["job_id"], device_id=identity, radio_ip=item["ip"])
    for key, label in _STEPS:
        if job.get("cancel_requested"):
            _cancel(item)
            return
        item.update(step=key, step_label=label)
        persist(job)
        write_masterlog("setup_device_step", job_id=job["job_id"], device_id=identity, step=key)
        if key == "ssh_preflight":
            await _check_ports(job, item)
        else:
            await asyncio.sleep(0)
    if job.get("cancel_requested"):
        _cancel(item)
        return
    item.update(status="ready", step="done", step_label="READY FOR BASSWIESN", finished_at=_iso_now(), error=None)
    write_masterlog("setup_device_complete", job_id=job["job_id"], device_id=identity)


def _finish(job: Job) -> None:
    if _active.get(job["job_id"]) is job:
        del _active[job["job_id"]]
    devices = job["devices"]
    for item in devices:
        if item["status"] in {"queued", "running"}:
            _cancel(item)
    summary = {
        "successful": sum(item["status"] == "ready" for item in devices),
        "failed": sum(item["status"] == "failed" for item in devices),
        "cancelled": sum(item["status"] == "cancelled" for item in devices),
    }
    job.update(running=False, finished_at=_iso_now(), current_device_id=None, summary=summary)
    persist(job)
    if job["cancel_requested"]:
        write_masterlog("setup_batch_cancelled", job_id=job["job_id"])
    else:
        write_masterlog("setup_batch_complete", job_id=job["job_id"], **summary, failed_count=summary["failed"])


async def run(job: Job) -> None:
    if job.get("dry_run") is not True:
        raise ValueError("Only setup previews are supported")
    try:
        for item in job["devices"]:
            if job["cancel_requested"]:
                break
            try:
                await preview_device(job, item)
            except Exception as exc:
                # Exceptions from a transport or the DB may include URLs or credentials.
                error = str(exc) if isinstance(exc, _ProbeFailure) else type(exc).__name__
                item.update(status="failed", finished_at=_iso_now(), error=error)
                write_masterlog("setup_device_failed", job_id=job["job_id"], device_id=item["device_id"], error=error)
            persist(job)
    except asyncio.CancelledError:
        job["cancel_requested"] = True
        raise
    finally:
        _finish(job)


def _settle_unstarted(job: Job, *, cancelled: bool) -> None:
    # run() normally owns finalization. A cancellation before the coroutine's
    # first instruction skips its finally, leaving this exact reservation live.
    if _active.get(job["job_id"]) is not job:
        return
    if cancelled:
        job["cancel_requested"] = True
    else:
        job["error"] = "SETUP_PREVIEW_UNAVAILABLE"
        for item in job["devices"]:
            if item["status"] == "queued":
                item.update(status="failed", finished_at=_iso_now(), error=job["error"])
    _finish(job)


class PreviewOwner:
    """Listener-scoped tasks; the existing shared index remains available to both APIs."""

    def __init__(self) -> None:
        self.closed = False
        self.pending: dict[asyncio.Task[None], Job] = {}

    def completed(self, task: asyncio.Task[None]) -> None:
        if not task.done():
            return
        job = self.pending.pop(task, None)
        if job is None:
            return
        if task.cancelled():
            _settle_unstarted(job, cancelled=True)
        elif (error := task.exception()) is not None:
            _settle_unstarted(job, cancelled=False)
            write_masterlog("setup_preview_failed", job_id=job["job_id"], error_type=type(error).__name__)

    async def shutdown(self) -> None:
        self.closed = True
        # Drain the current bounded probe. A done task's callback may still
        # be queued, so also retire those tasks before the listener closes.
        owned = list(self.pending)
        for task in owned:
            if not task.done():
                self.pending[task]["cancel_requested"] = True
        if owned:
            await asyncio.gather(*owned, return_exceptions=True)
            for task in owned:
                self.completed(task)


def start(devices: list[Device], *, owner: PreviewOwner) -> Job:
    if owner.closed:
        raise RuntimeError("PREVIEW_CLOSED")
    job_id = uuid4().hex
    job: Job = {
        "job_id": job_id, "running": True, "dry_run": True, "started_at": _iso_now(),
        "finished_at": None, "current_device_id": None, "cancel_requested": False,
        "devices": [new_device(d) for d in devices],
        "summary": {"successful": 0, "failed": 0, "cancelled": 0},
    }
    persist(job, starting=True)
    _active[job_id] = job
    work = run(job)
    try:
        write_masterlog("setup_batch_start", job_id=job_id, devices=[d.device_id for d in devices], dry_run=True)
        task = asyncio.create_task(work, name=f"setup-preview:{job_id}")
    except BaseException as exc:
        work.close()
        _settle_unstarted(job, cancelled=not isinstance(exc, Exception))
        if not isinstance(exc, Exception):
            raise
        write_masterlog("setup_preview_failed", job_id=job_id, error_type=type(exc).__name__)
        raise PreviewUnavailable("SETUP_PREVIEW_UNAVAILABLE") from None
    owner.pending[task] = job
    task.add_done_callback(owner.completed)
    return deepcopy(job)
