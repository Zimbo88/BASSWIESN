"""Short, passive incident history; do not expose addresses or free-form messages."""

from datetime import datetime, timedelta
import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from basswiesn.app.models import DeviceInteraction, DiagnosticEvent, RuntimeState
from basswiesn.app.repositories.research_state_repository import aware_utc
from basswiesn.app.services.radio_reboots import JOB_PREFIX


def recent_events(db: Session, current: datetime) -> dict[str, dict[str, str]]:
    cutoff = current - timedelta(days=7)
    history: dict[str, dict[str, str]] = {}
    connection = select(DeviceInteraction.device_id, func.max(DeviceInteraction.started_at)).where(
        DeviceInteraction.started_at.between(cutoff, current),
        DeviceInteraction.result == "error",
        DeviceInteraction.error_class.in_(("ConnectError", "ConnectTimeout", "ReadTimeout",
                                           "ReadError", "TimeoutError", "ConnectionError")),
    ).group_by(DeviceInteraction.device_id)
    playback = select(DiagnosticEvent.device_id, func.max(DiagnosticEvent.occurred_at)).where(
        DiagnosticEvent.occurred_at.between(cutoff, current),
        DiagnosticEvent.domain == "PLAYBACK",
        DiagnosticEvent.severity.in_(("ERROR", "WARNING")),
    ).group_by(DiagnosticEvent.device_id)
    for key, query in (("connection", connection), ("playback", playback)):
        for identity, stamp in db.execute(query):
            if identity and stamp:
                history.setdefault(identity, {})[key] = aware_utc(stamp).isoformat()

    # A batch receipt is not a boot timestamp. Show when verification was
    # recorded, including confirmed members of otherwise incomplete batches.
    batches = select(RuntimeState.key, RuntimeState.value, RuntimeState.updated_at).where(
        RuntimeState.key.startswith(JOB_PREFIX, autoescape=True),
        RuntimeState.updated_at.between(cutoff, current),
        func.length(RuntimeState.value) <= 65536,
    ).order_by(RuntimeState.updated_at.desc()).limit(100)
    for key, raw, recorded in db.execute(batches):
        try:
            job = json.loads(raw)
        except (ValueError, RecursionError, TypeError):
            continue
        if (not isinstance(job, dict) or job.get("id") != key[len(JOB_PREFIX):]
                or not isinstance(job.get("results"), list) or not isinstance(job.get("device_ids"), list)):
            continue
        for row in job["results"]:
            if (not isinstance(row, dict) or row.get("status") != "VERIFIED"
                    or row.get("verified") is not True or row.get("endpoint_restart_observed") is not True):
                continue
            identity = row.get("device_id")
            if isinstance(identity, str) and identity and identity in job["device_ids"]:
                history.setdefault(identity, {}).setdefault("restart", aware_utc(recorded).isoformat())
    return history
