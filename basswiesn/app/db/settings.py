"""Shared settings persistence. The caller owns the transaction."""
from collections.abc import Mapping

from sqlalchemy.orm import Session

from basswiesn.app.models import Setting


def read_settings(db: Session, keys: tuple[str, ...] | None = None) -> dict[str, str]:
    query = db.query(Setting)
    if keys is not None:
        query = query.filter(Setting.key.in_(keys))
    return {row.key: row.value for row in query.all()}


def find_setting(db: Session, key: str) -> Setting | None:
    return db.query(Setting).filter(Setting.key == key).one_or_none()


def settings_with_prefix(db: Session, prefix: str, *, ordered: bool = False) -> list[Setting]:
    query = db.query(Setting).filter(Setting.key.like(prefix + "%"))
    if ordered:
        query = query.order_by(Setting.key)
    return query.all()


def count_settings_with_prefix(db: Session, prefix: str) -> int:
    return db.query(Setting).filter(Setting.key.like(prefix + "%")).count()


def compare_and_set(db: Session, key: str, expected: str, value: str) -> bool:
    """Replace an existing value only if it still matches the reviewed revision."""
    changed = db.query(Setting).filter(Setting.key == key, Setting.value == expected).update(
        {Setting.value: value}, synchronize_session=False
    )
    return changed == 1


def save_settings(db: Session, values: Mapping[str, str]) -> None:
    if not values:
        return
    rows = {row.key: row for row in db.query(Setting).filter(Setting.key.in_(tuple(values)))}
    for key, value in values.items():
        row = rows.get(key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value
