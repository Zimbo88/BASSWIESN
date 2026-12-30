"""Apply recovery limits and record each outcome together with its diagnostic event."""
from __future__ import annotations

from dataclasses import replace
from typing import Callable

from sqlalchemy.orm import Session

from basswiesn.app.models import Device, RecoveryOperation, utc_now
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository, dump_evidence
from basswiesn.app.services.protected_devices import is_protected_device
from basswiesn.app.services.recovery import (
    RecoveredCheck,
    RecoveryAction,
    RecoveryCoordinator,
    RecoveryPlan,
    RecoveryRun,
    RecoveryStage,
    plan_recovery,
)


class RecoveryExecution:
    def __init__(self, session_factory: Callable[[], Session], coordinator: RecoveryCoordinator) -> None:
        self._session_factory = session_factory
        self.recovery = coordinator

    async def execute(
        self,
        device_id: str,
        plan: RecoveryPlan,
        *,
        actions: dict[RecoveryStage, RecoveryAction],
        recovered: RecoveredCheck,
        provider_id: str | None = None,
        source: str | None = None,
        correlation_id: str | None = None,
    ) -> RecoveryRun:
        db = self._session_factory()
        try:
            device = db.query(Device).filter(Device.device_id == device_id).one_or_none()
            if device is not None and is_protected_device(device):
                plan = plan_recovery(
                    reason=plan.reason,
                    requested_max_stage=plan.requested_max_stage,
                    automatic=plan.automatic,
                    lab_mode=plan.lab_mode,
                    protected_device=True,
                )
        finally:
            db.close()
        if plan.automatic and any(stage >= RecoveryStage.SAME_SOURCE_RESELECT for stage in plan.stages):
            plan = replace(
                plan,
                effective_max_stage=RecoveryStage.STREAM_RERESOLVE,
                stages=tuple(RecoveryStage(value) for value in range(4)),
            )
        run = await self.recovery.execute(
            device_id,
            plan,
            actions=actions,
            recovered=recovered,
        )
        self._persist_recovery_run(
            device_id,
            run,
            provider_id=provider_id,
            source=source,
            correlation_id=correlation_id,
        )
        return run

    def _persist_recovery_run(
        self,
        device_id: str,
        run: RecoveryRun,
        *,
        provider_id: str | None,
        source: str | None,
        correlation_id: str | None,
    ) -> None:
        db = self._session_factory()
        try:
            row = RecoveryOperation(
                operation_id=run.operation_id,
                device_id=device_id,
                provider_id=provider_id,
                source=source,
                correlation_id=correlation_id,
                status=run.status.value,
                stage=int(run.current_stage),
                trigger_domain=run.plan.reason.value,
                reason=run.error,
                evidence_json=dump_evidence(
                    {"plan": run.plan.as_dict(), "event_count": len(run.events)}
                ),
                result_json=dump_evidence({"events": run.events}),
                manual_required=(
                    run.plan.requested_max_stage == RecoveryStage.MANUAL_LAB_RADIO_REBOOT
                ),
                started_at=run.started_at,
                completed_at=run.finished_at,
                updated_at=utc_now(),
            )
            db.add(row)
            ResearchStateRepository(db).record_event(
                device_id=device_id,
                domain="RECOVERY",
                code=f"RECOVERY_{run.status.value}",
                message=run.error or f"Recovery ended with {run.status.value}.",
                evidence={
                    "operation_id": run.operation_id,
                    "stage": int(run.current_stage),
                    "automatic": run.plan.automatic,
                },
                correlation_id=correlation_id,
                occurred_at=run.finished_at or run.started_at,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
