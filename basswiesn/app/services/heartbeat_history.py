"""Persist optional transport samples independently of the playback state transaction."""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import ReadTiming
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.db.database import immediate_sqlite_engine
from basswiesn.app.models import DeviceInteraction
from basswiesn.app.services.device_interactions import InteractionPriority
from basswiesn.app.services.device_policy import DeviceInteractionPolicy


def _due(history: Session, identity: str, address: str, samples: list[ReadTiming]) -> bool:
    """Keep the first sample and at most two transitions in a rolling minute."""
    start = samples[0].started_at
    recent = history.execute(select(DeviceInteraction.correlation_id, DeviceInteraction.result).where(
        DeviceInteraction.device_id == identity, DeviceInteraction.ip_address == address,
        DeviceInteraction.request_purpose == "playback_keepalive",
        DeviceInteraction.started_at > start - timedelta(minutes=1),
        DeviceInteraction.started_at <= start,
    ).order_by(DeviceInteraction.started_at.desc(), DeviceInteraction.id.desc()).limit(6)).all()
    if not recent:
        return True
    # A volume failure can follow a successful player response within one poll.
    # Count polls rather than HTTP rows, even on a rapidly flapping connection.
    if len({key for key, _ in recent}) >= 3:
        return False
    last_failed = any(result == "error" for key, result in recent if key == recent[0][0])
    return last_failed != any(read.error_class for read in samples)


def save_heartbeat_timings(
    db: Session, policy: DeviceInteractionPolicy, address: str, name: str, measured: list[ReadTiming],
) -> None:
    """The coordinator records its own traffic. Only accept the two direct heartbeat GETs."""
    samples = [read for read in measured if read.endpoint in {"/now_playing", "/volume"}]
    if not samples:
        return

    try:
        # A failed history write must neither roll back playback nor start rediscovery.
        engine = db.get_bind()
        if not isinstance(engine, Engine) or engine.dialect.name != "sqlite":
            return
        with Session(immediate_sqlite_engine(engine, readonly=False)) as history:
            if not _due(history, policy.device_id, address, samples):
                return
            correlation = uuid4().hex
            for read in samples:
                history.add(DeviceInteraction(
                    event_id=uuid4().hex, correlation_id=correlation,
                    device_id=policy.device_id, device_name=name, ip_address=address,
                    device_class=policy.device_class.value, polling_profile=policy.polling_profile.value,
                    circuit_breaker_state=policy.circuit_state.value,
                    safe_mode_state=str(policy.safe_mode_active).lower(),
                    request_purpose="playback_keepalive", requester="background",
                    priority=int(InteractionPriority.KEEPALIVE), method="GET", endpoint=read.endpoint,
                    started_at=read.started_at, ended_at=read.started_at + timedelta(milliseconds=read.duration_ms),
                    duration_ms=read.duration_ms, timeout_seconds=int(read.timeout),
                    status_code=read.status_code, result="error" if read.error_class else "ok",
                    error_class=read.error_class,
                ))
            history.commit()
    except Exception as exc:
        write_masterlog("heartbeat_history_unavailable", device_id=policy.device_id,
                        error_type=type(exc).__name__)
