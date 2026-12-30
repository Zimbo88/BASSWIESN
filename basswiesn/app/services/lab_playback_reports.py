"""Playback boundary reports, separate from the reconnect journal and measured sound."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from basswiesn.app.models import DiagnosticEvent
from basswiesn.app.repositories.research_state_repository import MAX_EVIDENCE_JSON_BYTES
from basswiesn.app.services.listening_stats import aware

_SCAN = 3200  # one sampled TIMED every 15 min for 31 days, plus boundaries
_RECENT = 25
_KINDS = {
    ("STOP", "FINISH"): "FINISH",
    ("STOP", "USER_STOP"): "USER_STOP",
    # Exact event/reason pairs from TPDA's report adapter. Reason fields
    # are optional strings, not a closed enum or proof of a physical fault.
    ("STOP", "USER_PAUSE"): "USER_PAUSE",
    ("STOP", "SYSTEM_STOP"): "SYSTEM_STOP",
    ("STOP", "ERROR"): "ERROR",
    ("STOP", "SYSTEM_PAUSE"): "SYSTEM_PAUSE",
    ("START", "BUFFER_UNDERFLOW"): "BUFFER_UNDERFLOW",
}


def _boundary(raw: str) -> tuple[str, int | None] | None:
    try:
        evidence = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(evidence, list) or len(evidence) != 1 or not isinstance(evidence[0], dict):
        return None
    receipt = evidence[0]
    if receipt.get("transport") != "HTTP_POST" or receipt.get("http_status") != 200:
        return None
    fields = receipt.get("fields")
    if not isinstance(fields, dict):
        return None
    event, reason = fields.get("eventType"), fields.get("reason")
    if not isinstance(event, str) or not isinstance(reason, str):
        return None
    kind = _KINDS.get((event, reason))
    if kind is None:
        return None
    value = fields.get("timeIntoTrack")
    position = value if type(value) is int and 0 <= value < 2**31 else None
    return kind, position


def playback_reports(db: Session, device_id: str, now: datetime, hours: int) -> dict[str, Any]:
    """Only protocol facts. A receipt can repeat and does not identify a recovery job."""
    event = DiagnosticEvent
    records = select(event.occurred_at, event.evidence_json).where(
        event.device_id == device_id, event.redacted.is_(True),
        event.domain == "REPORTING", event.code == "REPORT_OK",
        event.occurred_at.between(now - timedelta(hours=hours), now),
        func.length(event.evidence_json) <= MAX_EVIDENCE_JSON_BYTES,
    ).order_by(event.occurred_at.desc(), event.id.desc()).limit(_SCAN + 1)
    counts: Counter[str] = Counter()
    recent: list[dict[str, Any]] = []
    limited = False
    near_six = 0
    for index, (at, raw) in enumerate(db.execute(records).yield_per(64)):
        if index == _SCAN:
            limited = True
            break
        item = _boundary(raw)
        if item is None:
            continue
        kind, position = item
        counts[kind] += 1
        # The reported media position is not elapsed wall time. This is a
        # histogram bucket, never a timer, recovery rule or station diagnosis.
        if kind == "FINISH" and position is not None and abs(position - 21600) <= 60:
            near_six += 1
        if len(recent) < _RECENT:
            recent.append({"at": int(aware(at).timestamp()), "kind": kind, "position": position})
    return {"recent": recent, "counts": dict(counts), "finishes_near_six_hours": near_six,
            "limited": limited}
