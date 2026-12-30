"""Classify restore evidence, independently of transport and worker lifetime."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from basswiesn.app.models import SetupRebuildDeviceState

from .states import SetupState


@dataclass(frozen=True)
class RollbackDecision:
    state: SetupState
    recovery_status: str
    journal_result: str

    @property
    def fully_verified(self) -> bool:
        return self.state is SetupState.ROLLED_BACK and self.recovery_status == "ROLLED_BACK"


def evaluate_rollback(
    evidence: Mapping[str, object], *, simulated: bool, no_routing_write: bool,
) -> RollbackDecision:
    """Only the local intent ledger can establish that no write was attempted."""
    if no_routing_write:
        return RollbackDecision(SetupState.ROLLBACK_NOT_REQUIRED, "NO_ROUTING_WRITE", "no_routing_write")
    observed = (
        evidence.get("preflight_verified") is True
        and evidence.get("routing_readback") is True
        and evidence.get("rollback_scope") != "NO_ROUTING_WRITE"
    )
    if evidence.get("rolled_back") is not True or not (simulated or observed):
        return RollbackDecision(SetupState.FAILED, "ROLLBACK_FAILED", "rollback_not_verified")
    if (evidence.get("fully_restored") is True
            and evidence.get("persistence_validation") != "OPEN_AFTER_LATER_REBOOT"):
        return RollbackDecision(SetupState.ROLLED_BACK, "ROLLED_BACK", "rollback_fully_verified")
    return RollbackDecision(
        SetupState.ROLLED_BACK, "ROUTING_ROLLBACK_VERIFIED_PERSISTENCE_OPEN",
        "routing_readback_verified_persistence_open",
    )


@dataclass(frozen=True)
class RollbackSummary:
    status: str
    current_state: SetupState
    verified: tuple[str, ...]
    failed: tuple[str, ...]
    error: str


def summarize_rollback(rows: Sequence[SetupRebuildDeviceState]) -> RollbackSummary:
    """Count all durable results, including radios skipped on a second pass.

    An interrupted operation or lost lease needs review even when the new
    worker had no eligible rows. Silence is not proof nothing was written.
    """
    failures = [
        row for row in rows
        if row.state in {SetupState.FAILED.value, SetupState.ROLLBACK_PENDING.value}
        or row.recovery_status == "LEASE_LOST_REVIEW_REQUIRED"
    ]
    restored = [row for row in rows if row.state == SetupState.ROLLED_BACK.value]
    verified = tuple(row.device_id for row in restored if row.recovery_status == "ROLLED_BACK")
    if failures:
        return RollbackSummary(
            "rollback_failed", SetupState.FAILED, verified, tuple(row.device_id for row in failures),
            "; ".join(f"{row.device_id}: {row.last_error or row.recovery_status}" for row in failures),
        )
    if not restored:
        skipped = any(row.state == SetupState.ROLLBACK_NOT_REQUIRED.value for row in rows)
        status = "rollback_limited" if skipped else "rollback_not_required"
        return RollbackSummary(status, SetupState.ROLLBACK_NOT_REQUIRED, (), (), "")
    status = "rolled_back" if len(verified) == len(rows) else "rollback_limited"
    return RollbackSummary(status, SetupState.ROLLED_BACK, verified, (), "")
