"""Distinguish a remembered display installation from an explicit runtime check.

Neither the setup defaults nor the provider's metadata format prove that a
radio has a display hook. Opening the remote must never start an inspection.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import re
from typing import Any, Literal
from xml.etree.ElementTree import ParseError

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from basswiesn.app.core.errors import BasswiesnError
from basswiesn.app.models import Device, SetupRebuildDeviceState, SetupRebuildJob
from . import radio_patch_policy as policy
from .device_transactions import device_transaction
from .setup_rebuild.candidates import SetupCandidate, candidate_from_device
from .setup_rebuild.evidence import is_digest
from .setup_rebuild.presentation import SetupPresentation, read_private
from .setup_rebuild.presentation_model import BOOT_ID, PresentationError, active_components, parse_snapshot
from .setup_rebuild.presentation_selection import BOTH, components
from .setup_rebuild.rollback import RollbackReviewRequired, no_routing_write, routing_started
from .setup_rebuild.states import SetupState


@dataclass(frozen=True)
class DisplayEvidence:
    state: Literal["patched", "bootlogo", "stock", "unavailable", "unknown"]
    source: Literal["receipt", "model", "none", "invalid", "live"]
    zone_labels: bool = False

    @property
    def live_verified(self) -> bool:
        return self.source == "live"

    def as_dict(self) -> dict[str, object]:
        return {"state": self.state, "source": self.source, "live_verified": self.live_verified,
                "zone_labels": self.zone_labels}


_NONE = DisplayEvidence("unknown", "none")
_INVALID = DisplayEvidence("unknown", "invalid")
_NO_PANEL = DisplayEvidence("unavailable", "model")
_STOCK = DisplayEvidence("stock", "receipt")
_ROLE_IMAGES = (policy.APP_DISPLAY, policy.APP_COMBINED)
_ID = re.compile(r"[A-F0-9]{12}")


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("ambiguous receipt")
    return result


def _receipt(identity: str) -> DisplayEvidence:
    path = SetupPresentation(None).registry(identity) / "receipt.json"
    try:
        data = read_private(path, 16000)
    except FileNotFoundError:
        return _NONE
    record = json.loads(data, object_pairs_hook=_unique)
    if not isinstance(record, dict) or record.get("identity") != identity:
        return _INVALID
    if record.get("verified") is False:
        if record.get("state") == "ORIGINAL_PRESENTATION_RESTORED" and len(record) == 3:
            return _STOCK
        if (record.get("state") == "REMOVED_BY_SETUP_RECOVERY" and len(record) == 6
                and is_digest(record.get("baseline_sha256"))
                and BOOT_ID.fullmatch(record.get("rollback_boot", ""))
                and BOOT_ID.fullmatch(record.get("observed_boot", ""))
                and record["rollback_boot"] != record["observed_boot"]):
            return _STOCK
        return _INVALID
    keys = {"identity", "verified", "control", "rc", "app"}
    if "components" in record:
        keys.update(("components", "rc_installed"))
    if record.keys() != keys or record.get("verified") is not True or not is_digest(record.get("control")):
        return _INVALID
    parts = active_components(record)
    app, rc = record.get("app"), record.get("rc")
    if "components" in record and not is_digest(record.get("rc_installed")):
        return _INVALID
    if "display" in parts:
        if (app not in policy.ADOPTABLE_DISPLAY_IMAGES or not is_digest(rc)
                or record.get("rc_installed", rc) != rc):
            return _INVALID
        return DisplayEvidence("patched", "receipt", app in _ROLE_IMAGES)
    if app in (policy.APP_STOCK, policy.APP_LEGACY) and (rc == "absent" or is_digest(rc)):
        return DisplayEvidence("bootlogo", "receipt")
    return _INVALID


def _history(db: Session, candidate: SetupCandidate, saved: DisplayEvidence) -> DisplayEvidence:
    # Normal re-enrolment leaves firmware alone. Look through those jobs to
    # the last relevant operation, not just the latest setup or selected plan.
    row = SetupRebuildDeviceState
    history = db.query(row.evidence_json, row.state, row.recovery_status, row.routing_status,
                       SetupRebuildJob.plan_json).outerjoin(
        SetupRebuildJob, SetupRebuildJob.job_id == row.job_id
    ).filter(row.device_id == candidate.device_id, (
        row.evidence_json.contains('"presentation_prepared"') | row.evidence_json.contains('"restore_prepared"')
        | row.evidence_json.contains('"presentation_verified"') | row.evidence_json.contains('"original_verified"')
    )).order_by(row.updated_at.desc(), row.id.desc())
    for entry in history.yield_per(4):
        event = json.loads(entry.evidence_json, object_pairs_hook=_unique)
        plan = json.loads(entry.plan_json, object_pairs_hook=_unique)
        if not isinstance(plan, dict) or not isinstance(event, dict):
            return _INVALID
        if plan.get("dry_run") is True or event.get("dry_run") is True:
            continue
        options = plan.get("options", {})
        if (plan.get("dry_run") is not False or not isinstance(options, dict) or options.get("simulation")
                or event.get("presentation_evidence") == "SIMULATED_NOT_HARDWARE"
                or event.get("device_id") != candidate.device_id
                or event.get("model") != candidate.model or event.get("variant") != candidate.variant
                or event.get("platform") != candidate.platform or event.get("firmware") != candidate.firmware):
            return _INVALID
        rollback = event.get("rollback")
        # A cancelled preparation may have a baseline but no device writes.
        # Its truthful rolled_back=False must not shadow the older receipt.
        if entry.state == SetupState.ROLLBACK_NOT_REQUIRED:
            if (entry.recovery_status != "NO_ROUTING_WRITE" or rollback != no_routing_write()
                    or event.get("presentation_prepared") is not True
                    or any(key in event for key in ("restore_prepared", "restore_configured", "original_verified",
                                                    "presentation_activation", "presentation_verified"))):
                return _INVALID
            try:
                if routing_started(entry):
                    return _INVALID
            except RollbackReviewRequired:
                return _INVALID
            continue
        if rollback is not None:
            if not isinstance(rollback, dict) or rollback.get("rolled_back") is not True:
                return _INVALID
            if rollback.get("presentation_restored") is True:
                return _STOCK if saved == _STOCK else _INVALID
        if event.get("restore_prepared") or "original_verified" in event:
            return _STOCK if event.get("original_verified") is True and saved == _STOCK else _INVALID
        if event.get("presentation_write_started") is False and "presentation_verified" not in event:
            continue
        if (event.get("presentation_verified") is not True or not BOOT_ID.fullmatch(event.get("presentation_boot", ""))
                or not is_digest(event.get("presentation_transaction_sha256"))):
            return _INVALID
        parts = components(event.get("presentation_required", list(BOTH)))
        # A reviewed legacy base can be adopted in place. Setup verified
        # its running image but only the new base writes a registry file.
        if (saved == _NONE and parts == BOTH and event.get("presentation_preflight") == "existing"
                and event.get("presentation_changed") is False
                and event.get("presentation_activation") == "existing_preserved"
                and event.get("presentation_installed_before") == list(BOTH)):
            labels = event.get("presentation_zone_labels") == "INSTALLED_VISUAL_ACCEPTANCE_REQUIRED"
            return DisplayEvidence("patched", "receipt", labels)
        return saved if saved.state == ("patched" if "display" in parts else "bootlogo") else _INVALID
    return saved


def display_evidence(device: Device, db: Session | None = None) -> DisplayEvidence:
    """Local only. Missing evidence is not proof of unmodified firmware."""
    model = (device.model or "").strip()
    if model == "SoundTouch 10":
        return _NO_PANEL
    identity = (device.device_id or "").strip().upper()
    if not _ID.fullmatch(identity) or not any(model == p[0] for p in policy.PROFILES):
        return _NONE
    try:
        saved = _receipt(identity)
        if saved == _INVALID or (saved == _NONE and (db is None or not device.firmware or not device.info_xml)):
            return saved
        candidate = candidate_from_device(device)
        if candidate is None or not candidate.supports_presentation:
            return _INVALID if saved != _NONE else _NONE
        return saved if db is None else _history(db, candidate, saved)
    except (OSError, ValueError, TypeError, RecursionError, PresentationError, BasswiesnError, SQLAlchemyError):
        return _INVALID


async def inspect_display(device: Device) -> DisplayEvidence:
    """Explicit, authorized action only. No standby, activation or repair."""
    if (device.model or "").strip() == "SoundTouch 10":
        return _NO_PANEL
    try:
        candidate = candidate_from_device(device)
        if (candidate is None or not candidate.supports_presentation or not candidate.ip_address
                or not _ID.fullmatch(candidate.device_id) or candidate.simulated
                or _receipt(candidate.device_id) == _INVALID):
            return _INVALID
        from .setup_rebuild.radio_adapter import RadioSetupAdapter

        row = SetupRebuildDeviceState(device_id=candidate.device_id, ip_address=candidate.ip_address,
                                       expected_model=candidate.model)
        async with asyncio.timeout(20), device_transaction([candidate.device_id]):
            service = RadioSetupAdapter().presentation
            transport = await service.transport(row)
            target = transport.target
            if (target.identity, target.model, target.variant, target.platform, target.firmware) != (
                candidate.device_id, candidate.model, candidate.variant, candidate.platform, candidate.firmware
            ):
                return _INVALID
            snap = parse_snapshot(await transport.exchange("inspect"))
            if not {"mounted", "enabled", "selection", "interrupted"} <= snap.keys():
                return _INVALID
            mode, parts = service._inspection(target, snap, None)
            if mode == "install":
                return DisplayEvidence("stock", "live")
            if "display" in parts:
                return DisplayEvidence("patched", "live", snap["app"] in _ROLE_IMAGES)
            return DisplayEvidence("bootlogo", "live")
    except (OSError, ValueError, TypeError, RecursionError, RuntimeError, ParseError,
            httpx.HTTPError, BasswiesnError, SQLAlchemyError):
        return _INVALID
