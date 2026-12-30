"""Local-only eligibility check for setup's display and preference rollback."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

from .presentation import SetupPresentation, baseline_digest, read_private
from .presentation_model import BOOT_ID, HASH, PresentationError, digest
from .presentation_preferences import read_preferences


@dataclass(frozen=True)
class PresentationRollback:
    preferences_sha256: str | None = None
    transaction_sha256: str | None = None

    @property
    def preferences(self) -> bool:
        return self.preferences_sha256 is not None

    @property
    def undo(self) -> bool:
        return self.transaction_sha256 is not None


def _checksum(evidence: dict[str, Any], key: str) -> str:
    value = evidence.get(key)
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise PresentationError("PRESENTATION_BACKUP_EVIDENCE_MISSING")
    return value


def _transaction(service: SetupPresentation, row: Any, evidence: dict[str, Any]) -> str | None:
    root = service.root(row)
    receipt = digest(read_private(root / "transaction.json", 65536))
    state = service.state(row, expected_sha256=receipt)
    # A tar and transaction copied together can agree with each other. Check
    # both against the independent job record, not just against each other.
    if (evidence.get("presentation_prepared") is not True
            or baseline_digest(state) != _checksum(evidence, "presentation_baseline_sha256")
            or state.get("backup_sha256") != _checksum(evidence, "presentation_backup_sha256")):
        raise PresentationError("PRESENTATION_BACKUP_EVIDENCE_MISMATCH")
    service.validate_backup(row, expected=state)
    phase = state.get("phase")
    # A completed checkpoint has an exact byte digest. A lost activation
    # reply or an interrupted rollback instead leaves a later intent on disk;
    # the immutable baseline still applies and undo checks the radio itself.
    if phase in ("PREPARED", "ADOPTED_REBOOT_REQUIRED", "CONFIGURED_REBOOT_REQUIRED", "VERIFIED"):
        if receipt != _checksum(evidence, "presentation_transaction_sha256"):
            raise PresentationError("PRESENTATION_INTENT_CHANGED")
    changed = evidence.get("presentation_changed")
    if phase == "PREPARED" and evidence.get("presentation_write_started") is False:
        if changed is None and not evidence.get("presentation_verified"):
            return None
    if evidence.get("presentation_write_started") is not True:
        raise PresentationError("PRESENTATION_WRITE_HISTORY_UNCLEAR")
    if state["mode"] == "existing":
        if changed is not True and phase in ("ADOPTED_REBOOT_REQUIRED", "VERIFIED"):
            return None  # A previously installed display was only adopted.
        raise PresentationError("PRESENTATION_ROLLBACK_PHASE_INVALID")
    if phase in ("STAGE_INTENT", "RECEIPT_INTENT"):
        raise PresentationError("PRESENTATION_INTERRUPTED_STAGING_MANUAL_REVIEW_REQUIRED")
    if changed is False or (phase == "ACTIVATION_INTENT" and changed is True) or phase not in (
        "ACTIVATION_INTENT", "CONFIGURED_REBOOT_REQUIRED", "VERIFIED", "ROLLBACK_INTENT", "ROLLBACK_REBOOT_REQUIRED"
    ):
        raise PresentationError("PRESENTATION_ROLLBACK_PHASE_INVALID")
    if phase in ("ROLLBACK_INTENT", "ROLLBACK_REBOOT_REQUIRED"):
        if not BOOT_ID.fullmatch(str(state.get("rollback_boot", ""))):
            raise PresentationError("PRESENTATION_ROLLBACK_REBOOT_UNCONFIRMED")
    elif evidence.get("presentation_verified") is True and phase != "VERIFIED":
        raise PresentationError("PRESENTATION_ROLLBACK_PHASE_INVALID")
    return receipt


def preflight_presentation(service: SetupPresentation, row: Any) -> PresentationRollback:
    """No radio I/O: decide what can safely be restored before starting any step."""
    try:
        evidence = json.loads(row.evidence_json)
        if not isinstance(evidence, dict):
            raise PresentationError("PRESENTATION_WRITE_HISTORY_UNCLEAR")
        for marker in ("preferences_write_started", "presentation_write_started"):
            if type(evidence.get(marker)) is not bool:
                raise PresentationError("PRESENTATION_WRITE_HISTORY_UNCLEAR")
        root = Path(row.backup_path) / "presentation"
        prefs = transaction = None
        if (evidence.get("preferences_write_started") or evidence.get("radio_defaults_verified")
                or evidence.get("presentation_preferences_verified") or "preferences_sha256" in evidence
                or os.path.lexists(root / "preferences.json")):
            if evidence.get("preferences_write_started") is not True:
                raise PresentationError("PRESENTATION_WRITE_HISTORY_UNCLEAR")
            prefs = _checksum(evidence, "preferences_sha256")
            read_preferences(service.root(row) / "preferences.json", row.device_id.upper(), prefs)
        if (evidence.get("presentation_write_started") or evidence.get("presentation_prepared")
                or "presentation_changed" in evidence or evidence.get("presentation_verified")
                or evidence.get("presentation_preferences_verified") or "presentation_backup_sha256" in evidence
                or "presentation_baseline_sha256" in evidence or "presentation_transaction_sha256" in evidence
                or os.path.lexists(root / "transaction.json")):
            transaction = _transaction(service, row, evidence)
        return PresentationRollback(prefs, transaction)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise PresentationError("PRESENTATION_ROLLBACK_BACKUP_UNREADABLE") from exc
