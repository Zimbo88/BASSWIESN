"""Persist reconnect sessions and identity-bound evidence for single-use writes.

Session ownership may already have moved on by the time a readback arrives.
A result belongs to the old generation's backup, never the next session.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from basswiesn.app.core.errors import UnsafeActionBlocked
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal, RuntimeState
from basswiesn.app.services.action_journal import record_action

PREFIX = "live_radio_reconnect:"
_RECOVERY_ACTION = "live_radio_reconnect"
_DECISION = "NO_WRITE_ATTEMPT"


class ReconnectStopped(Exception):
    """Stop the one-shot operation before dispatch or report uncertain evidence."""


def key(device_id: str) -> str:
    return PREFIX + device_id.upper()


def state(db: Session, device_id: str) -> tuple[RuntimeState | None, dict[str, Any]]:
    row = db.query(RuntimeState).filter_by(key=key(device_id)).one_or_none()
    value = json.loads(row.value) if row else {}
    if not isinstance(value, dict):
        raise ValueError("invalid reconnect state")
    return row, value


def store(db: Session, device_id: str, value: dict[str, Any]) -> None:
    row = db.query(RuntimeState).filter_by(key=key(device_id)).one_or_none()
    if row is None:
        row = RuntimeState(key=key(device_id))
        db.add(row)
    row.value = json.dumps(value, sort_keys=True)
    row.updated_at = datetime.now(UTC)
    db.flush()


def cancel(db: Session, device_id: str) -> None:
    row, value = state(db, device_id)
    if row:
        value.update(phase="CANCELLED", generation=str(uuid4()))
        store(db, device_id, value)


def command_target(db: Session, device_id: str, ip_address: str) -> str | None:
    """Bind explicit intent to a stable inventory ID, never a reused address."""
    device_id = device_id.strip().upper()
    matches = Device.ip_address == ip_address
    if device_id:
        matches = matches | (Device.device_id == device_id)
    # Read both sides from the same inventory snapshot.
    owners = db.query(Device.device_id, Device.ip_address).filter(matches).limit(2).all()
    if device_id:
        if len(owners) != 1 or (owners[0].device_id, owners[0].ip_address) != (device_id, ip_address):
            raise UnsafeActionBlocked("Radio identity or address changed; refresh the target.")
        return device_id
    # Older commands may not carry an ID. Only a unique inventory mapping can
    # own recovery; a never-registered target has no session to cancel.
    if len(owners) > 1:
        raise UnsafeActionBlocked("Radio address has ambiguous ownership; refresh the target.")
    return owners[0].device_id if owners else None


def compare_store(db: Session, row: RuntimeState, value: dict[str, Any]) -> bool:
    """Do not let a delayed report overwrite another worker's claim."""
    result = db.execute(
        update(RuntimeState).where(RuntimeState.id == row.id, RuntimeState.value == row.value)
        .values(value=json.dumps(value, sort_keys=True), updated_at=datetime.now(UTC)),
        execution_options={"synchronize_session": False},
    )
    return isinstance(result, CursorResult) and result.rowcount == 1


def record_result(
    db: Session,
    device_id: str,
    generation: str,
    result: str,
    *,
    phase: str = _DECISION,
    backup_id: int | None = None,
) -> None:
    """Commit a compact outcome together with the corresponding backup/decision.

    A fresh provider request may already own the current session. A result
    belongs to the single-use attempt, not to whichever session is now armed.
    """
    record_action(
        db, device_id=device_id, job_id=generation, ip_address="",
        trigger="confirmed_live_eos", action=_RECOVERY_ACTION, phase=phase,
        backup_ref=f"config-backup:{backup_id}" if backup_id is not None else "",
        result=result, verified=phase == "READBACK_COMPLETE" and result == "PLAYBACK_VERIFIED",
    )


def outcome(
    db: Session, device_id: str, current: dict[str, Any],
) -> dict[str, Any]:
    # Journal order is independent of clock corrections. A later safety
    # decision such as COOLDOWN is not another physical reconnect attempt.
    history = db.query(DeviceActionJournal).filter_by(
        device_id=device_id, action=_RECOVERY_ACTION,
    ).order_by(DeviceActionJournal.id.desc())
    latest = history.first()
    summary: dict[str, Any] = {
        "last_result": current.get("last_result"), "current_decision": None, "last_attempt": None,
    }
    if latest is None:
        return summary  # Pre-upgrade state.
    summary["last_result"] = latest.result
    generation = current.get("generation")
    if generation and current.get("phase") in {"CANCELLED", "FINISHED"}:
        # A late readback for another session must not explain *this* stop.
        decision = latest if latest.job_id == generation else history.filter_by(job_id=generation).first()
        if decision is not None and decision.phase == _DECISION:
            summary["current_decision"] = decision.result
    attempt = (latest if latest.phase != _DECISION
               else history.filter(DeviceActionJournal.phase != _DECISION).first())
    if attempt is None:
        return summary
    finished = attempt.ts
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=UTC)  # SQLite stores our UTC timestamps without an offset.
    summary["last_attempt"] = {
        "result": attempt.result,
        "finished_at": finished.astimezone(UTC).isoformat(),
        "current_session": attempt.job_id == generation,
        "manual_review_required": attempt.result not in {"PLAYBACK_VERIFIED", "USER_STANDBY"},
    }
    return summary


def _hashes(raw: dict[str, str]) -> dict[str, str]:
    return {path: sha256(xml.encode()).hexdigest() for path, xml in raw.items()}


@dataclass(frozen=True)
class RecoveryBackup:
    """A receipt for the exact bytes stored for this device and generation."""

    device_id: str
    generation: str
    backup_id: int
    digest: str

    @classmethod
    def save_start(
        cls, db: Session, device_id: str, generation: str, before: dict[str, str],
    ) -> RecoveryBackup:
        content = json.dumps({"kind": _RECOVERY_ACTION, "http": before, "sha256": _hashes(before)})
        row = ConfigBackup(device_id=device_id, path=f"{_RECOVERY_ACTION}/{generation}", content=content)
        db.add(row)
        db.commit()  # A missing durable backup forbids the POST.
        return cls(device_id, generation, row.id, sha256(content.encode()).hexdigest())

    def _matching(self, db: Session) -> ConfigBackup | None:
        row = db.get(ConfigBackup, self.backup_id, populate_existing=True)
        if (
            row is None
            or row.device_id != self.device_id
            or row.path != f"{_RECOVERY_ACTION}/{self.generation}"
            or sha256(row.content.encode()).hexdigest() != self.digest
        ):
            return None
        return row

    def require(self, db: Session) -> ConfigBackup:
        row = self._matching(db)
        if row is None:
            raise ReconnectStopped("BACKUP_CHANGED")
        return row

    def _replace(self, db: Session, previous: ConfigBackup, content: str) -> None:
        # A read followed by an ordinary ORM update can silently replace a
        # different writer's backup. Make the receipt a write precondition,
        # in the same transaction as the generation claim or journal event.
        changed = db.execute(
            update(ConfigBackup).where(
                ConfigBackup.id == self.backup_id,
                ConfigBackup.device_id == self.device_id,
                ConfigBackup.path == f"{_RECOVERY_ACTION}/{self.generation}",
                ConfigBackup.content == previous.content,
            ).values(content=content),
            execution_options={"synchronize_session": False},
        )
        if not isinstance(changed, CursorResult) or changed.rowcount != 1:
            db.rollback()
            raise ReconnectStopped("BACKUP_CHANGED")

    def claim(self, db: Session) -> RecoveryBackup:
        """Atomically spend the generation and record intent before a single POST."""
        backup = self.require(db)
        row, current = state(db, self.device_id)
        if not row or current.get("generation") != self.generation or current.get("phase") != "PENDING":
            raise ReconnectStopped("SESSION_CHANGED")
        claimed = dict(current, phase="ATTEMPTED", attempts=[*current["attempts"], time.time()])
        changed = db.execute(
            update(RuntimeState).where(RuntimeState.id == row.id, RuntimeState.value == row.value)
            .values(value=json.dumps(claimed, sort_keys=True))
        )
        if not isinstance(changed, CursorResult) or changed.rowcount != 1:
            db.rollback()
            raise ReconnectStopped("ALREADY_CLAIMED")
        saved = json.loads(backup.content)
        saved.update(
            operation_phase="WRITE_CLAIMED",
            readback_result="OUTCOME_PENDING",
            write_transport_outcome="OUTCOME_PENDING",
            write_may_have_occurred=True,
            manual_review_required=True,
        )
        content = json.dumps(saved, sort_keys=True)
        self._replace(db, backup, content)
        # Bind the exact intent we wrote. A post-commit reload could already
        # contain someone else's bytes and must never establish the digest.
        receipt = replace(self, digest=sha256(content.encode()).hexdigest())
        db.commit()
        return receipt

    def complete(
        self, db: Session, after: dict[str, str], result: str, transport_outcome: str,
    ) -> None:
        row = self.require(db)
        saved = json.loads(row.content)
        saved.update(
            after_http=after,
            after_sha256=_hashes(after),
            operation_phase="READBACK_COMPLETE",
            readback_result=result,
            write_transport_outcome=transport_outcome,
            write_may_have_occurred=True,
            manual_review_required=result not in {"PLAYBACK_VERIFIED", "USER_STANDBY"},
        )
        saved.pop("failure_type", None)
        self._replace(db, row, json.dumps(saved, sort_keys=True))
        record_result(db, self.device_id, self.generation, result,
                      phase=saved["operation_phase"], backup_id=self.backup_id)
        db.commit()

    def record_unknown(
        self, db: Session, *, failure_type: str, transport_invoked: bool, transport_outcome: str,
    ) -> None:
        result = ("OUTCOME_UNKNOWN_AFTER_CANCELLATION" if failure_type == "CancelledError"
                  else "OUTCOME_UNKNOWN_AFTER_WRITE")
        row = self._matching(db)
        if row is None:
            # Preserve the uncertainty independently of a missing or
            # replaced backup. Never supersede a committed outcome.
            if db.query(DeviceActionJournal.id).filter_by(
                device_id=self.device_id, job_id=self.generation, action=_RECOVERY_ACTION,
            ).first() is None:
                record_result(db, self.device_id, self.generation, result, phase="BACKUP_CHANGED_OR_MISSING")
                db.commit()
            write_masterlog(
                "live_radio_reconnect_outcome_record_skipped",
                device_id=self.device_id,
                reason="BACKUP_CHANGED_OR_MISSING",
            )
            return
        saved = json.loads(row.content)
        saved.update(
            operation_phase="OUTCOME_UNKNOWN_AFTER_WRITE_CLAIM" if transport_invoked
                            else "CLAIM_ABORTED_BEFORE_WRITE",
            readback_result="OUTCOME_UNKNOWN",
            write_transport_outcome=transport_outcome,
            write_may_have_occurred=transport_invoked,
            manual_review_required=True,
            failure_type=failure_type,
        )
        self._replace(db, row, json.dumps(saved, sort_keys=True))
        record_result(db, self.device_id, self.generation, result,
                      phase=saved["operation_phase"], backup_id=self.backup_id)
        db.commit()
