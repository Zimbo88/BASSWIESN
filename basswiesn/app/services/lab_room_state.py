"""Tie opt-in permissions and short-lived observations to a single room identity."""
from datetime import UTC, datetime
import re
from uuid import uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, MetadataState, RuntimeState
from basswiesn.app.services import lab_buttons, lab_diary, lab_link_trace, lab_routines, lab_weather


def suspend_room(db: Session, device: Device) -> None:
    """Revoke grants in the caller's transaction; do not move them to the new ID.

    An IP address can be reassigned. Keep user data under the previous
    identity until normal expiry, but even its reappearance needs a new opt-in.
    """
    identity = device.device_id
    db.execute(update(MetadataState).where(MetadataState.device_id == identity).values(stale=True))
    diary_key, pad_key = lab_diary._key(identity), lab_buttons._key(device)
    entries = db.scalars(select(RuntimeState).where(RuntimeState.key.in_((diary_key, pad_key)))
                         .execution_options(populate_existing=True))
    for row in entries:
        try:
            if row.key == diary_key:
                archive = lab_diary._decode(row.value)
                archive.since = archive.passive_since = None
                archive.consent_id = uuid4().hex
                row.value = archive.model_dump_json(exclude_none=True)
            elif len(row.value) <= 8192:
                pad = lab_buttons.Pad.model_validate_json(row.value)
                for assignment in pad.assignments.values():
                    assignment.enabled = False
                pad.stamp = uuid4().hex
                row.value = pad.model_dump_json()
        except ValueError:
            # Invalid archives/pads already fail closed. Do not repair by
            # discarding the user's records during a discovery operation.
            continue
    now = datetime.now(UTC)
    for rule in lab_routines.load_rules(db, identity):
        if rule.enabled:
            rule.enabled = False
            rule.phase = "REVIEW"
            rule.note(int(now.timestamp()), "TARGET_CHANGED")
            rule.generation += 1
            db.execute(update(RuntimeState).where(RuntimeState.key == lab_routines.PREFIX + rule.uid)
                       .values(value=rule.model_dump_json(), updated_at=now))


def forget_room(db: Session, device: Device) -> None:
    # None of these permissions, including unattended playback, should survive
    # a new enrolment of the same stable identity. Leave other rooms alone.
    identity = device.device_id
    db.execute(delete(MetadataState).where(MetadataState.device_id == identity))
    keys = [lab_buttons._key(device), lab_diary._key(identity), lab_link_trace.key(identity)]
    keys.extend(lab_routines.PREFIX + rule.uid for rule in lab_routines.load_rules(db, identity))
    db.execute(delete(RuntimeState).where(RuntimeState.key.in_(keys)).execution_options(synchronize_session=False))


def expire_samples(now: datetime) -> int:
    """Bounded, independent local transactions; never touch jobs or other runtime state."""
    from basswiesn.app.db import SessionLocal

    changed = 0
    for prefix, prune in ((lab_diary.PREFIX, lab_diary.expire), (lab_link_trace.PREFIX, lab_link_trace.expire)):
        after = prefix
        upper = prefix + "f" * 64
        with SessionLocal() as db:
            while True:
                # Project only the two exact versioned key spaces. Unknown or
                # damaged entries need explicit review, never a partial rewrite.
                rows = db.execute(select(RuntimeState.key, RuntimeState.value).where(
                    RuntimeState.key > after, RuntimeState.key <= upper,
                    func.length(RuntimeState.value) <= lab_diary.MAX_BYTES,
                ).order_by(RuntimeState.key).limit(16)).all()
                if not rows:
                    break
                db.rollback()
                for key, raw in rows:
                    if not re.fullmatch(r"[a-f0-9]{64}", key[len(prefix):]):
                        continue
                    try:
                        value = prune(raw, int(now.timestamp()))
                    except ValueError:
                        continue
                    if value is not None:
                        changed += db.query(RuntimeState).filter_by(key=key, value=raw).update({
                            RuntimeState.value: value, RuntimeState.updated_at: now,
                        }, synchronize_session=False)
                db.commit()
                after = rows[-1][0]
    # This single shared value has a different key shape from room archives.
    with SessionLocal() as db:
        raw = db.scalar(select(RuntimeState.value).where(RuntimeState.key == lab_weather.KEY))
        db.rollback()
        if raw is not None:
            try:
                replacement = lab_weather.expire(raw, int(now.timestamp()))
            except ValueError:
                replacement = None  # Do not silently overwrite an unrecognized format.
            if replacement is not None:
                changed += db.query(RuntimeState).filter_by(key=lab_weather.KEY, value=raw).update({
                    RuntimeState.value: replacement, RuntimeState.updated_at: now,
                }, synchronize_session=False)
                db.commit()
    return changed
