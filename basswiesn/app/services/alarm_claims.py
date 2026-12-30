"""Durable occurrence and room claims for classic timers. No radio I/O."""
from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.room_ids import split_csv
from basswiesn.app.models import RuntimeState, ScheduledAction, utc_now
from basswiesn.app.repositories.runtime_state import RuntimeRepository

# Together with the latest minute, cover a full repeated hour even in
# a room with a different reservation every minute. Never keep payloads.
EARLIER_MINUTES = 63
NO_STOP_AUTHORITY = "NO_VERIFIED_START"




def targets(row: ScheduledAction) -> set[str]:
    devices = set(split_csv(row.device_ids))
    if row.multiroom_master_id:
        devices.add(row.multiroom_master_id)
        devices.update(split_csv(row.multiroom_member_ids))
    return devices


def stop_targets(row: ScheduledAction, sessions: dict[str, str]) -> set[str]:
    # Check the whole original plan, but never claim a room where this
    # occurrence did not confirm a start. Its next alarm is independent.
    if set(sessions) != targets(row):
        raise ValueError("no verified timer playback")
    return {room for room, receipt in sessions.items() if receipt != NO_STOP_AUTHORITY}


def plan_key(row: ScheduledAction, zone: str) -> str:
    # Bind an end to the original schedule, not merely a reusable SQLite ID.
    fields = (row.id, str(row.created_at), zone, row.days, row.start_time, row.end_time,
              row.device_ids, row.multiroom_master_id, row.multiroom_member_ids,
              row.station_id, row.preset_button, row.volume, row.dry_run, row.stop_action)
    return sha256(json.dumps(fields).encode()).hexdigest()


def invalidate_claims(db: Session, schedule_id: int | None = None) -> None:
    # Explicit re-arming does not free this minute's room reservation.
    if schedule_id is None:
        db.query(RuntimeState).filter(
            RuntimeState.key.startswith("alarm:last_run:", autoescape=True)
            | RuntimeState.key.startswith("alarm:last_stop:", autoescape=True)
        ).delete(synchronize_session=False)
        return
    state = RuntimeRepository(db)
    state.delete(f"alarm:last_run:{schedule_id}")
    state.delete(f"alarm:last_stop:{schedule_id}")


def marker_row(db: Session, key: str) -> RuntimeState:
    return RuntimeRepository(db).find(key) or RuntimeState(key=key, value="{}")


def read_marker(row: RuntimeState) -> dict[str, Any] | None:
    try:
        data = json.loads(row.value)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    earlier = data.get("earlier", [])
    if (not isinstance(earlier, list) or len(earlier) > EARLIER_MINUTES
            or any(not isinstance(item, str) or len(item) != 16 for item in earlier)):
        return None
    return data


def remember_minute(last: object, earlier: list[str]) -> list[str]:
    # Remember exact local labels rather than a high-water mark: an
    # accidentally future-dated system must not lock out other dates.
    if not isinstance(last, str) or len(last) != 16:
        return earlier
    return [last, *earlier[:EARLIER_MINUTES - 1]]


def minute_taken(marker: dict[str, Any], minute: str) -> bool:
    return marker.get("minute") == minute or minute in marker.get("earlier", [])


def _next_marker(previous: dict[str, Any], minute: str) -> dict[str, Any]:
    earlier = remember_minute(previous.get("minute"), previous.get("earlier", []))
    return {"minute": minute, "earlier": earlier}


def _reserve(db: Session, row: RuntimeState, value: str) -> bool:
    if row.id is None:
        row.value = value
        db.add(row)
        return True
    result = db.execute(
        update(RuntimeState).where(RuntimeState.id == row.id, RuntimeState.value == row.value)
        .values(value=value, updated_at=utc_now()), execution_options={"synchronize_session": False},
    )
    return isinstance(result, CursorResult) and result.rowcount == 1


def room_claim(db: Session, identity: str) -> RuntimeState:
    return marker_row(db, "alarm:room:" + identity.strip().upper())


def claim_schedule_marker(
    db: Session, marker: RuntimeState, minute: str, *, retire: ScheduledAction | None = None,
    action: ScheduledAction | None = None, details: dict[str, Any] | None = None,
    stop_sessions: dict[str, str] | None = None,
) -> bool:
    """Commit single-use occurrence and all live room reservations before dispatch.

    Sorting rows alone is insufficient: a winning one-shot can already be
    disabled on the next 30-second tick or in another worker. Losers consume
    this occurrence without grabbing any additional rooms or sending a write.
    """
    previous = read_marker(marker)
    if previous is None or minute_taken(previous, minute):
        return False
    rooms = []
    if action is not None and action.dry_run == 0:
        scope = targets(action) if stop_sessions is None else stop_targets(action, stop_sessions)
        rooms = [room_claim(db, identity) for identity in sorted({i.upper() for i in scope})]
    reserved = [read_marker(room) for room in rooms]
    blocked = any(slot is None or minute_taken(slot, minute) for slot in reserved)
    if blocked and action is not None and action.days.strip().lower() == "once":
        retire = action
    entry = _next_marker(previous, minute)
    entry["ts"] = utc_now().isoformat()
    if blocked:
        entry["skipped"] = "ROOM_BUSY"
    elif details:
        entry.update(details)
    try:
        if not _reserve(db, marker, json.dumps(entry)):
            db.rollback()
            return False
        if not blocked:
            for room, slot in zip(rooms, reserved, strict=True):
                if slot is None or not _reserve(db, room, json.dumps(_next_marker(slot, minute))):
                    db.rollback()
                    return False
        if retire is not None:
            retire.enabled = 0
        db.commit()  # Unique keys arbitrate first-use races.
    except IntegrityError:
        db.rollback()
        return False
    db.expire(marker)
    if blocked and action is not None:
        write_masterlog("alarm_timer_room_busy", schedule_id=action.id, minute=minute)
    return not blocked
