"""Opt-in, non-blocking HTTP history retention. Never open a radio transport."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.db.database import engine, immediate_sqlite_engine
from basswiesn.app.models import PlaybackHealthState, PlaybackState, PlayHistory

BATCH_SIZE = 250


def expired_batch(db: Session, cutoff: datetime, *, telemetry: bool = False) -> tuple[tuple[int, ...], bool]:
    """Preview and execution require the same unambiguous SQLite UTC dates."""
    stamp = cutoff.astimezone(UTC).replace(tzinfo=None).isoformat(" ")
    if telemetry:
        query = "SELECT id, ts FROM telemetry_events WHERE ts < ? ORDER BY ts, id LIMIT ?"
        source = "telemetry"
    else:
        query = "SELECT id, ts FROM request_log INDEXED BY ix_request_log_ts WHERE ts < ? ORDER BY ts, id LIMIT ?"
        source = "request log"
    rows = db.connection().exec_driver_sql(query, (stamp, BATCH_SIZE + 1)).all()
    # A noncanonical timestamp sorts unpredictably. Preserve ambiguous evidence.
    for _, value in rows[:BATCH_SIZE]:
        if not isinstance(value, str):
            raise ValueError(f"unrecognized {source} timestamp")
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None or value not in {
            parsed.isoformat(" ", timespec="microseconds"), parsed.isoformat(" ", timespec="seconds")
        }:
            raise ValueError(f"unrecognized {source} timestamp")
    return tuple(row[0] for row in rows[:BATCH_SIZE]), len(rows) > BATCH_SIZE


def prune_batch(db: Session, cutoff: datetime) -> tuple[int, bool]:
    """The caller holds a writer reservation for the selection and deletion."""
    ids, more = expired_batch(db, cutoff)
    if not ids:
        return 0, False
    marks = ",".join("?" for _ in ids)
    result = db.connection().exec_driver_sql(f"DELETE FROM request_log WHERE id IN ({marks})", ids)
    if result.rowcount != len(ids):
        raise RuntimeError("request log retention count mismatch")
    return len(ids), more


def auto_prune(bind: Engine, now: datetime) -> tuple[int, bool]:
    settings = get_settings()
    days = settings.request_log_retention_days
    if not settings.request_log_auto_prune or settings.update_validation_mode or days < 1:
        return 0, False
    cutoff = now - timedelta(days=days)
    with Session(immediate_sqlite_engine(bind, readonly=False)) as db, db.begin():
        # A busy writer wins over maintenance. Do not change the pool timeout.
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        recent = now - timedelta(minutes=10)
        health = select(PlaybackHealthState.id).where(
            PlaybackHealthState.state.in_(("STARTING", "PLAYING", "BUFFERING", "RECOVERING", "STALLED", "PAUSED")),
            PlaybackHealthState.observed_at >= recent,
        ).limit(1)
        listening = select(PlayHistory.id).where(
            PlayHistory.ended_at.is_(None), PlayHistory.last_confirmed_playing_at >= recent,
        ).limit(1)
        active = select(PlaybackState.id).where(
            PlaybackState.status.in_(("PLAY_STATE", "PLAYING", "BUFFERING", "BUFFERING_STATE")),
            PlaybackState.updated_at >= recent,
        ).limit(1)
        if any(db.scalar(query) is not None for query in (health, listening, active)):
            return 0, False
        return prune_batch(db, cutoff)


async def retention_loop(stop: asyncio.Event) -> None:
    delay = 60
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
            return
        except TimeoutError:
            pass
        if stop.is_set():
            return
        try:
            removed, more = await asyncio.to_thread(auto_prune, engine, datetime.now(UTC))
            delay = 10 if more else 900
            if removed:
                await asyncio.to_thread(write_masterlog, "request_log_retention", removed=removed, backlog=more)
        except Exception as exc:
            delay = 300
            await asyncio.to_thread(write_masterlog, "request_log_retention_deferred", error_type=type(exc).__name__)
