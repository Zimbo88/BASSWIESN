"""SQLite read boundary for legacy listening times; leave storage and indexes alone."""
from datetime import UTC, datetime
from enum import Enum
from typing import Protocol

from sqlalchemy import ColumnElement, DateTime, LargeBinary, case, cast, func, type_coerce
from sqlalchemy.types import TypeDecorator


class _Invalid(Enum):
    # Never conflate an unreadable value with a real SQL NULL: that would
    # reopen a closed session or allow a poll to overwrite damaged evidence.
    TIMESTAMP = "unreadable"


class _HistoryBytes(TypeDecorator[datetime | _Invalid]):
    impl = LargeBinary
    cache_ok = True

    def process_result_value(self, value: bytes | None, dialect: object) -> datetime | _Invalid | None:
        if value is None:
            return None
        # fromisoformat alone accepts a bare date (inventing midnight)
        # and even a control byte as date/time separator.
        if len(value) < 16 or value[10] not in b" Tt":
            return _Invalid.TIMESTAMP
        try:
            stamp = datetime.fromisoformat(value.decode("ascii"))
            # Validate offset conversion before downstream UTC arithmetic.
            if stamp.tzinfo:
                stamp.astimezone(UTC)
            return stamp
        except (ValueError, OverflowError):
            return _Invalid.TIMESTAMP


class _SQLiteHistoryTime(TypeDecorator[datetime | _Invalid]):
    impl = DateTime(timezone=True)
    cache_ok = True

    def column_expression(
        self, column: ColumnElement[datetime | _Invalid],
    ) -> ColumnElement[datetime | _Invalid]:
        # sqlite3 can fail decoding TEXT before SQLAlchemy even sees the
        # row. Project bytes, preserving NULL and rejecting non-text storage.
        # Only SELECT output changes, not bind values, predicates or ORDER BY.
        raw = case(
            (func.typeof(column) == "text", cast(column, LargeBinary)),
            (column.is_not(None), b""),
        )
        return type_coerce(raw, _HistoryBytes())


HISTORY_TIME = DateTime(timezone=True).with_variant(_SQLiteHistoryTime(), "sqlite")


class _Timed(Protocol):
    @property
    def started_at(self) -> object: ...

    @property
    def ended_at(self) -> object: ...

    @property
    def last_confirmed_playing_at(self) -> object: ...


def readable_times(row: _Timed) -> bool:
    """Apply before using any ORM or projected row as playback evidence."""
    return (isinstance(row.started_at, datetime)
            and (row.ended_at is None or isinstance(row.ended_at, datetime))
            and (row.last_confirmed_playing_at is None or isinstance(row.last_confirmed_playing_at, datetime)))
