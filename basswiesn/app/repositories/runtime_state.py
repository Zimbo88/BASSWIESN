"""Look up runtime state in the caller's transaction, including under LAB locks."""

from datetime import datetime

from sqlalchemy import literal, select, text, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, RuntimeState, Setting


def store_archive(db: Session, identity: str, *, key: str, prior: str | None,
                  value: str, now: datetime) -> bool:
    """Keep the caller's consent and room checks valid at the write boundary."""
    # A previous SELECT does not reserve a SQLite writer. A concurrent removal
    # can otherwise finish before the first opt-in or trace has even been
    # inserted. A suspended room can also retain an unchanged trace for expiry.
    present = select(Device.id).where(Device.device_id == identity).exists()
    lab = select(Setting.id).where(Setting.key == "ui_mode", Setting.value == "lab").exists()
    if prior is None:
        create = insert(RuntimeState).from_select(
            ["key", "value", "updated_at"],
            select(literal(key), literal(value), literal(now)).where(present, lab),
        ).on_conflict_do_nothing(index_elements=["key"]).returning(RuntimeState.id)
        return db.execute(create).scalar_one_or_none() is not None
    change = update(RuntimeState).where(
        RuntimeState.key == key, RuntimeState.value == prior, present, lab,
    ).values(value=value, updated_at=now).returning(RuntimeState.id)
    return db.execute(change.execution_options(synchronize_session=False)).scalar_one_or_none() is not None


class RuntimeRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def begin_immediate(self) -> None:
        """Serialize checks and mutations before reading the current profile."""
        self.session.execute(text("BEGIN IMMEDIATE"))

    def lock_snapshot_quota(self) -> None:
        # Snapshot callers have already read the device. Acquire SQLite's write
        # lock inside the current transaction rather than starting a second one.
        self.session.query(RuntimeState).filter(RuntimeState.key == "lab:workbench:lock").update(
            {RuntimeState.value: ""}
        )

    def delete(self, key: str) -> int:
        return self.session.query(RuntimeState).filter_by(key=key).delete()

    def find(self, key: str) -> RuntimeState | None:
        return self.session.query(RuntimeState).filter(RuntimeState.key == key).one_or_none()

    def count(self, prefix: str) -> int:
        return self.session.query(RuntimeState).filter(RuntimeState.key.startswith(prefix)).count()

    def by_key(self, prefix: str, limit: int) -> list[RuntimeState]:
        return (
            self.session.query(RuntimeState)
            .filter(RuntimeState.key.startswith(prefix))
            .order_by(RuntimeState.key)
            .limit(limit)
            .all()
        )

    def latest(self, prefix: str, limit: int) -> list[RuntimeState]:
        return (
            self.session.query(RuntimeState)
            .filter(RuntimeState.key.startswith(prefix))
            .order_by(RuntimeState.updated_at.desc())
            .limit(limit)
            .all()
        )
