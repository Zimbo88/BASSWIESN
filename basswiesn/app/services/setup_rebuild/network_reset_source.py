"""Find a radio's verified pre-setup server routes without opening a transport."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import hashlib
import json
from pathlib import Path

from sqlalchemy.orm import Session

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.models import Device, DeviceActionJournal, SetupRebuildDeviceState, SetupRebuildJob

from .candidates import SetupCandidate, candidate_from_device
from .cli17000 import extract_route_values, route_diff
from .presentation import read_private
from .presentation_model import PresentationError
from .presentation_rollback import PresentationRollback
from .repository import SetupRepository, targets_match
from .rollback import RestorePlan, RollbackReviewRequired, preflight_routes, routing_started
from .server_target import resolve_server_target
from .states import SetupState

# One immutable stock XML (551 bytes) in the two inspected 27.0.6 families.
# The explicit firmware path requires the actual radio's matching digest.
# Never fill a missing field or present this as a historical user backup.
STOCK_DIGEST = b"c65b5b71dfe7629aa984ed900eec29bb372dba9fc823f897ad59ce5f0368de07"
_ORIGINAL = {
    "margeServerUrl": "https://streaming.bose.com",
    "statsServerUrl": "https://events.api.bosecm.com",
    "swUpdateUrl": "https://worldwide.bose.com/updates/soundtouch",
    "bmxRegistryUrl": "https://content.api.bose.io/bmx/registry/v1/services",
}
_UNCLEAR = "NETWORK_RESET_HISTORY_UNCLEAR"
_MISMATCH = "NETWORK_RESET_PROFILE_MISMATCH"


def _identity(candidate: SetupCandidate) -> dict[str, str]:
    return {
        "device_id": candidate.device_id,
        "model": candidate.model,
        "firmware": candidate.firmware,
        "product_id": candidate.product_id,
        "variant": candidate.variant,
        "platform": candidate.platform,
        "write_profile": candidate.profile_key,
    }


def _checked_plan(
    job: SetupRebuildJob, row: SetupRebuildDeviceState, events: list[DeviceActionJournal],
    identity: dict[str, str],
) -> RestorePlan:
    if (job.status != "completed" or not job.ended_at or job.cancel_requested
            or row.state != SetupState.VERIFIED.value or row.routing_status != "active"
            or row.recovery_status or row.last_error or len(events) != 2):
        raise RollbackReviewRequired(_UNCLEAR)
    intent, receipt = events
    if (intent.action != "setup_routing_intent" or intent.result != "routing_write_started"
            or intent.phase != SetupState.BASSWIESN_ROUTE_PENDING.value or intent.verified
            or receipt.action != "setup_rebuild" or receipt.result != "setup_readback_verified"
            or receipt.phase != SetupState.VERIFIED.value or not receipt.verified
            or any(event.ip_address != row.ip_address or event.backup_ref != row.backup_path
                   for event in events)):
        raise RollbackReviewRequired(_UNCLEAR)
    evidence = json.loads(row.evidence_json)
    destination = json.loads(job.target_server_json)
    requested = json.loads(receipt.requested_state)
    paired = json.loads(job.plan_json)["options"]["pair_account"]
    # The paired path checks the routes *after* account reactivation. Only
    # setups without pairing have a separate after-reboot routing checkpoint.
    if (type(paired) is not bool or requested["pair_account"] is not paired
            or (paired and (evidence["account_paired"] is not True
                            or evidence["routing_restored_after_pairing"] is not True))
            or (not paired and evidence["routing_verified_after_reboot"] is not True)):
        raise RollbackReviewRequired(_UNCLEAR)
    if (evidence["verified"] is not True or evidence["route_verified"] is not True
            or evidence.get("dry_run") or evidence["routing_target"] != destination
            or requested["target"] != destination):
        raise RollbackReviewRequired(_UNCLEAR)
    try:
        plan = preflight_routes(row)
        # A regular rollback may follow an interrupted write. Here, in
        # contrast, we need proof that this destination was actually observed.
        raw = read_private(Path(row.backup_path) / "route-after.txt", 1048576)
        if hashlib.sha256(raw).hexdigest() != evidence.get("route_sha256"):
            raise ValueError("routing receipt changed")
        observed = extract_route_values(raw.decode("utf-8"))
    except (OSError, ValueError, PresentationError, RollbackReviewRequired) as exc:
        raise RollbackReviewRequired("NETWORK_RESET_BACKUP_INVALID") from exc
    if plan.identity != identity or row.expected_model != identity["model"]:
        raise RollbackReviewRequired(_MISMATCH)
    target = plan.target
    if (not isinstance(target.host, str) or not is_safe_radio_host(target.host)
            or target.host == row.ip_address or target.to_public_dict() != destination
            or any(item["changed"] for item in route_diff(observed, target))
            or any(type(port) is not int or not 1 <= port <= 65535
                   for port in (target.web_port, target.cloud_port, target.debug_port))):
        raise RollbackReviewRequired(_UNCLEAR)
    return plan


def _source(db: Session, identity: dict[str, str]) -> tuple[str, RestorePlan]:
    device_id = identity["device_id"]
    events: dict[str, list[DeviceActionJournal]] = defaultdict(list)
    for event in db.query(DeviceActionJournal).filter(
        DeviceActionJournal.device_id == device_id,
        DeviceActionJournal.action.in_(("setup_routing_intent", "setup_rebuild", "setup_rebuild_rollback")),
    ).order_by(DeviceActionJournal.id):
        events[event.job_id].append(event)

    repository = SetupRepository()
    original_job = ""
    original: RestorePlan | None = None
    for row in db.query(SetupRebuildDeviceState).filter_by(device_id=device_id).order_by(
        SetupRebuildDeviceState.id
    ):
        job = repository.job(db, row.job_id)
        if not job or not targets_match(job, repository.states(db, row.job_id)):
            raise RollbackReviewRequired(_UNCLEAR)
        plan = json.loads(job.plan_json)
        ledger = events.pop(row.job_id, [])
        if plan["dry_run"] is True:
            if ledger:
                raise RollbackReviewRequired(_UNCLEAR)
            continue
        if (plan["dry_run"] is not False or plan["options"]["simulation"] is not False
                or plan["target_server"] != json.loads(job.target_server_json)):
            raise RollbackReviewRequired(_UNCLEAR)
        if not routing_started(row):
            # A cancelled preview or a presentation-only operation is not
            # a new origin. Never ignore a contradictory routing intent.
            if (job.status in ("pending", "running")
                    or any(event.action != "setup_rebuild" or event.verified for event in ledger)):
                raise RollbackReviewRequired(_UNCLEAR)
            continue
        if plan["options"]["presentation_mode"] not in ("normal", "patched"):
            raise RollbackReviewRequired(_UNCLEAR)
        checked = _checked_plan(job, row, ledger, identity)
        if original is None:
            if checked.routes != _ORIGINAL:
                raise RollbackReviewRequired("NETWORK_RESET_ORIGINAL_UNCONFIRMED")
            original_job, original = row.job_id, checked
        else:
            # A reinstall often backs up BASSWIESN itself. Keep the first
            # verified bytes, but expect the last destination on the live radio.
            if checked.routes != original.routes and any(
                item["changed"] for item in route_diff(checked.routes, original.target)
            ):
                raise RollbackReviewRequired(_UNCLEAR)
            original = replace(original, target=checked.target)
    if events:  # an intent or a verified write whose setup record is gone
        raise RollbackReviewRequired(_UNCLEAR)
    if original is None:
        raise RollbackReviewRequired("NETWORK_RESET_NO_BASELINE")
    return original_job, original


def firmware_plan(candidate: SetupCandidate) -> RestorePlan:
    """Local reference only. The live comparison is compulsory, never a fallback."""
    identity = _identity(candidate)
    if not candidate.identity_verified or not all(identity.values()):
        raise RollbackReviewRequired(_MISMATCH)
    return RestorePlan(_ORIGINAL.copy(), resolve_server_target(), identity, PresentationRollback())


def source_plan(db: Session, device: Device, candidate: SetupCandidate) -> tuple[str, RestorePlan]:
    """Return the origin job ID and routing-only evidence, never live authorization."""
    stored = candidate_from_device(device, db)
    identity = _identity(candidate)
    if (not stored or not stored.eligible or not candidate.eligible or candidate.simulated
            or stored.simulated or not candidate.identity_verified or not all(identity.values())
            or stored.ip_address != candidate.ip_address or _identity(stored) != identity):
        raise RollbackReviewRequired(_MISMATCH)
    try:
        return _source(db, identity)
    except RollbackReviewRequired as exc:
        if str(exc).startswith("NETWORK_RESET_"):
            raise
        raise RollbackReviewRequired(_UNCLEAR) from exc
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise RollbackReviewRequired(_UNCLEAR) from exc
