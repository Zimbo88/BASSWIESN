"""Operator-only reconciliation after a separate, verified re-enrolment.

No HTTP endpoint, automatic retry or radio writes. A later successful setup
does not make the original reset successful. Keep both receipts.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from basswiesn.app.models import DeviceActionJournal
from ..device_transactions import device_transaction
from ..factory_reset import verify_reset_baseline
from .backup import baseline_root, decode_json_artifact
from .network_reset import Target, _current, _latest, _log, _target
from .network_reset_radio import NetworkResetRadio, Observation, _network, _presets
from .network_reset_source import STOCK_DIGEST, _checked_plan
from .presentation import read_private
from .repository import SetupRepository, targets_match
from .rollback import RollbackReviewRequired


def _require(ok: bool) -> None:
    if not ok:
        raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")


def _evidence(db: Session, target: Target, failed_job: str, setup_job: str) -> Observation:
    key = target.device_id
    last = _latest(db, key)
    if last is None:
        raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")
    _require(last.job_id == failed_job and last.result == "DIVERGED" and not last.verified
             and last.ip_address == target.ip_address and target.latest_job_id == setup_job)
    repo = SetupRepository()
    job = repo.job(db, setup_job)
    states = repo.states(db, setup_job)
    if not job or not job.started_at or not job.ended_at or len(states) != 1:
        raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")
    row = states[0]
    _require(targets_match(job, states) and row.device_id == key and row.ip_address == target.ip_address
             and job.started_at > last.ts and job.ended_at >= job.started_at)
    events = db.query(DeviceActionJournal).filter(
        DeviceActionJournal.device_id == key, DeviceActionJournal.id > last.id,
        DeviceActionJournal.action.in_(("setup_routing_intent", "setup_rebuild", "setup_rebuild_rollback")),
    ).order_by(DeviceActionJournal.id).all()
    _require(all(e.job_id == setup_job for e in events))
    plan = _checked_plan(job, row, events, target.plan.identity)
    _require(plan.target == target.plan.target)
    directory, checksum = last.backup_ref.rsplit("#", 1)
    root = Path(directory).absolute()
    _require(root == baseline_root(root.parents[1].name, key).absolute() and ".." not in root.parts)
    raw = read_private(root / "network-reset.json", 1048576)
    _require(sha256(raw).hexdigest() == checksum)
    receipt = decode_json_artifact(raw.decode("utf-8"))
    _require(receipt["job_id"] == failed_job and receipt["device_id"] == key
             and receipt["operation"] == "ROUTING_ONLY" and receipt["source"] == "reference"
             and receipt["reference_stock_sha256"] == STOCK_DIGEST.decode("ascii")
             and receipt["target"] == target.plan.routes)
    hashes = dict(receipt["sha256"])
    data = read_private(root / "route-before.json", 1048576)
    _require(sha256(data).hexdigest() == hashes.pop("route-before.json"))
    plain = read_private(root / "route-before.txt", 1048576)
    _require(sha256(plain).hexdigest() == hashes.pop("route-before.txt"))
    backup = verify_reset_baseline({"verified": True, "backup_path": directory, "sha256": hashes}, target.device)
    return Observation(decode_json_artifact(data.decode("utf-8")), _network(backup["networkInfo.xml"], key),
                       _presets(backup["presets.xml"], key), receipt["reference_config_sha256"])


async def review_reference(db: Session, device_id: str, failed_job: str, setup_job: str) -> None:
    """Re-enable a *new* preview only after the old state is proven restored."""
    async with device_transaction([device_id]):
        job = "rehearsal-reference-" + uuid4().hex
        db.expire_all()
        target = _target(db, device_id, job, "reference")
        expected = _evidence(db, target, failed_job, setup_job)
        _current(target, expected)
        seen = await NetworkResetRadio().observe(target, target.plan)
        db.expire_all()
        _require(target == _target(db, device_id, job, "reference"))
        _require(expected == seen == _evidence(db, target, failed_job, setup_job))
        _log(db, target, "RECONCILED", readback=f"RESTORED_BY:{setup_job};REVIEWED:{failed_job}")
        db.commit()
