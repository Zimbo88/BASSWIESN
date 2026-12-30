"""SQLAlchemy engine, sessions, and application database lifecycle."""

from collections.abc import Generator
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

from basswiesn.app.config import get_settings


class Base(DeclarativeBase):
    pass


engine = create_engine(
    get_settings().database_url,
    connect_args={"check_same_thread": False},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@lru_cache(maxsize=4)
def immediate_sqlite_engine(bind: Engine, *, readonly: bool) -> Engine:
    """Same existing file, no pool checkout or lock wait on a real-time path."""
    if not isinstance(bind, Engine) or bind.dialect.name != 'sqlite':
        raise ValueError('file-backed SQLite required')
    url = bind.url
    name = url.database
    if not name or name == ':memory:':
        raise ValueError('private database required')
    if url.query.get('uri') != 'true':
        name = Path(name).resolve(strict=True).as_uri()
    elif not name.startswith('file:') or url.query.get('mode') not in (('ro', 'rw') if readonly else ('rw',)):
        raise ValueError('existing catalog required')
    return create_engine(url.set(database=name, query={'mode': 'ro' if readonly else 'rw', 'uri': 'true'}),
                         poolclass=NullPool, connect_args={'timeout': 0.0})


def init_db() -> None:
    from basswiesn.app.db.migrations import ensure_schema_baseline
    from basswiesn.app.db.migration_safety import guarded_migration

    guarded_migration(engine, ensure_schema_baseline)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
