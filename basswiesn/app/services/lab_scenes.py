"""Revision-bound edits of room-only favourites. Never contact a radio here."""
from __future__ import annotations

from typing import NoReturn

from basswiesn.app.core import rejections as reject
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session

from basswiesn.app.models import MultiroomScenario, utc_now
from basswiesn.app.services import room_favorites as favorites


class SceneEdit(favorites.GroupRef, favorites.GroupInput):
    pass


def _changed() -> NoReturn:
    raise reject.StateConflict({"code": "FAVORITE_CHANGED"})


def _current(db: Session, ref: favorites.GroupRef) -> Query[MultiroomScenario]:
    # Use the same projection as the saved-group preview. A station, trigger,
    # description or explicit volume belongs to the advanced editor.
    row = db.get(MultiroomScenario, ref.id, populate_existing=True)
    if row is None:
        _changed()
    current = favorites._projection(row)
    if current is None or current.revision != ref.revision:
        _changed()
    for key in [current.master_device_id, *current.member_device_ids]:
        favorites._radio(db, key)
    # Compare again in SQL so an intervening edit cannot be lost. Include all
    # projection fields, even if an older editor did not bump updated_at.
    return db.query(MultiroomScenario).filter_by(
        id=row.id, updated_at=row.updated_at, name=row.name, master_device_id=row.master_device_id,
        member_device_ids=row.member_device_ids, station_id=None, volume=None, preserve_volumes=True,
        trigger_device_id=row.trigger_device_id, trigger_button=None, description=row.description,
    )


def edit(db: Session, data: SceneEdit) -> favorites.SavedGroup:
    name = data.name.strip()
    ids = [data.master_device_id, *data.member_device_ids]
    if not name or not name.isprintable() or len(set(map(str.upper, ids))) != len(ids):
        raise reject.InvalidSelection({"code": "INVALID_ROOM_SELECTION"})
    matching = _current(db, data)
    for key in ids:
        favorites._radio(db, key)
    try:
        count = matching.update({
            "name": name, "master_device_id": data.master_device_id,
            "member_device_ids": ",".join(data.member_device_ids), "updated_at": utc_now(),
        }, synchronize_session=False)
        if count != 1:
            db.rollback()
            _changed()
        row = db.get(MultiroomScenario, data.id, populate_existing=True)
        saved = favorites._projection(row) if row is not None else None
        if not saved or saved.revision == data.revision:
            db.rollback()
            _changed()
        db.commit()
        return saved
    except IntegrityError:
        db.rollback()
        raise reject.StateConflict({"code": "GROUP_NAME_USED"}) from None


def remove(db: Session, ref: favorites.GroupRef) -> favorites.GroupRef:
    if _current(db, ref).delete(synchronize_session=False) != 1:
        db.rollback()
        _changed()
    db.commit()
    return ref
