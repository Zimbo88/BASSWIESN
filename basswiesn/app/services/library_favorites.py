"""Favorites on enabled, indexed BASSWIESN entries, never on a radio or provider."""
import hashlib
import json

from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Query, Session

from basswiesn.app.config import get_settings
from basswiesn.app.models import MediaItem, MediaRoot
from basswiesn.app.services.lab_workbench import text


class LibraryError(Exception):
    """The index was disabled or has changed since the user loaded it."""


class Track(BaseModel):
    id: int
    title: str
    artist: str
    album: str
    favorite: bool
    revision: str


class Tracks(BaseModel):
    items: list[Track]
    has_more: bool


def _enabled(db: Session) -> Query[MediaItem]:
    if not get_settings().media_enabled:
        raise LibraryError("MEDIA_DISABLED")
    # Do not resolve a path or scan a mount. Only use the existing index.
    roots = select(MediaRoot.id).where(MediaRoot.enabled.is_(True))
    return db.query(MediaItem).filter(MediaItem.root_id.in_(roots))


def _track(row: MediaItem) -> Track:
    # Bind the user's click to both the old flag and the exact indexed version.
    # A rescan can reuse an ID (or a title) for a different file.
    encoded = json.dumps([
        row.id, row.root_id, row.relative_path, row.sha256, row.size_bytes,
        row.title, row.artist, row.album, row.scanned_at.isoformat(), row.favorite,
    ]).encode()
    return Track(id=row.id, title=text(row.title, 120), artist=text(row.artist, 120),
                 album=text(row.album, 120), favorite=row.favorite, revision=hashlib.sha256(encoded).hexdigest())


def lookup(db: Session, query: str, favorites_only: bool, after: int) -> Tracks:
    rows = _enabled(db).filter(MediaItem.id > after)
    if query := query.strip():
        rows = rows.filter(or_(
            MediaItem.title.contains(query, autoescape=True),
            MediaItem.artist.contains(query, autoescape=True),
            MediaItem.album.contains(query, autoescape=True),
        ))
    if favorites_only:
        rows = rows.filter(MediaItem.favorite.is_(True))
    page = rows.order_by(MediaItem.id).limit(51).all()
    return Tracks(items=[_track(row) for row in page[:50]], has_more=len(page) > 50)


def set_favorite(db: Session, item_id: int, revision: str, favorite: bool) -> Track:
    rows = _enabled(db).filter(MediaItem.id == item_id)
    row = rows.one_or_none()
    if row is None or _track(row).revision != revision:
        raise LibraryError("MEDIA_CHANGED")
    if row.favorite == favorite:
        return _track(row)
    # Compare in the UPDATE as well: another tab or rescan might win the race.
    changed = rows.filter(
        MediaItem.root_id == row.root_id, MediaItem.relative_path == row.relative_path,
        MediaItem.sha256 == row.sha256, MediaItem.size_bytes == row.size_bytes,
        MediaItem.title == row.title, MediaItem.artist == row.artist, MediaItem.album == row.album,
        MediaItem.scanned_at == row.scanned_at, MediaItem.favorite == row.favorite,
    ).update({MediaItem.favorite: favorite}, synchronize_session=False)
    actual = rows.populate_existing().one_or_none()
    if changed != 1 or actual is None or actual.favorite != favorite:
        raise LibraryError("MEDIA_CHANGED")
    return _track(actual)
