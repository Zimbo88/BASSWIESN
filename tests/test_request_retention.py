"""Use a disposable file so the maintenance worker sees real SQLite locks."""
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.db import Base
from basswiesn.app.models import ConfigBackup, PlaybackHealthState, PlaybackState, PlayHistory, RequestLog, TelemetryEvent
from basswiesn.app.services import maintenance, request_retention as retention

pytestmark = pytest.mark.integration
NOW = datetime.now(UTC).replace(microsecond=0)
OLD = NOW - timedelta(days=15)


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Engine:
    settings = get_settings()
    monkeypatch.setattr(settings, "request_log_auto_prune", True)
    monkeypatch.setattr(settings, "request_log_retention_days", 14)
    monkeypatch.setattr(settings, "update_validation_mode", False)
    bind = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    request.addfinalizer(bind.dispose)
    Base.metadata.create_all(bind)
    with Session(bind) as db, db.begin():
        db.add_all(RequestLog(ts=OLD, direction="in", service="test", method="GET", path="/") for _ in range(251))
        db.add(RequestLog(ts=NOW - timedelta(days=14), direction="in", service="new", method="GET", path="/"))
        db.add(ConfigBackup(device_id="test", path="test", content="{}"))
        db.add(TelemetryEvent(ts=NOW - timedelta(days=31)))
        db.add(PlayHistory(started_at=OLD, device_id="test"))
    return bind


def test_unknown_dialect_retains_counts_without_claiming_reclaimable_sqlite_pages(
    store: Engine, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The counts are ordinary queries; SQLite's page accounting is not portable.
    # Simulate the dialect boundary, not a second supported database engine.
    monkeypatch.setattr(store.dialect, "name", "other")
    with Session(store) as db:
        summary = maintenance.storage_summary(db)
    assert summary["db_reusable_bytes"] is None
    assert summary["request_log_count"] == 252
    assert summary["telemetry_count"] == summary["config_backup_count"] == 1


def test_automatic_prune_exact_boundary_and_scope(store: Engine) -> None:
    assert retention.auto_prune(store, NOW) == (250, True)
    assert retention.auto_prune(store, NOW) == (1, False)
    assert retention.auto_prune(store, NOW) == (0, False)
    with Session(store) as db:
        assert db.scalars(select(RequestLog.service)).all() == ["new"]
        for model in (TelemetryEvent, PlayHistory, ConfigBackup):
            assert db.scalar(select(func.count()).select_from(model)) == 1


def test_disabled_and_validation_runs_never_write(store: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "request_log_auto_prune", False)
    assert retention.auto_prune(store, NOW) == (0, False)
    monkeypatch.setattr(settings, "request_log_auto_prune", True)
    monkeypatch.setattr(settings, "update_validation_mode", True)
    assert retention.auto_prune(store, NOW) == (0, False)
    monkeypatch.setattr(settings, "update_validation_mode", False)
    with Session(store) as db, db.begin():
        db.add(PlaybackState(device_id="test", updated_at=NOW, status="PLAY_STATE"))
    assert retention.auto_prune(store, NOW) == (0, False)
    assert retention.auto_prune(store, NOW + timedelta(hours=1)) == (250, True)


def test_busy_writer_is_not_interrupted(store: Engine) -> None:
    with store.connect() as busy:
        busy.exec_driver_sql("BEGIN IMMEDIATE")
        with pytest.raises(OperationalError, match="locked"):
            retention.auto_prune(store, NOW)
        busy.rollback()
    assert retention.auto_prune(store, NOW) == (250, True)


def test_manual_preview_is_bounded_and_failure_rolls_back(store: Engine) -> None:
    with Session(store) as db:
        preview = maintenance.cleanup_plan(db)
        assert preview["request_logs"] == 250 and preview["has_more"]
        assert preview["estimated_mb"] is None
        db.connection().exec_driver_sql(
            "CREATE TRIGGER stop_delete BEFORE DELETE ON telemetry_events BEGIN SELECT RAISE(FAIL,'stop'); END"
        )
        db.commit()
        with pytest.raises(IntegrityError, match="stop"):
            maintenance.run_cleanup(db)
        assert db.scalar(select(func.count()).select_from(RequestLog)) == 252
        db.connection().exec_driver_sql("DROP TRIGGER stop_delete")
        db.commit()
        result = maintenance.run_cleanup(db)
        assert result["request_logs"] == 250 and result["has_more"]
        assert maintenance.storage_summary(db)["db_reusable_bytes"] >= 0


def test_stop_prevents_scheduled_work(monkeypatch: pytest.MonkeyPatch) -> None:
    stop = asyncio.Event()
    stop.set()
    monkeypatch.setattr(retention, "auto_prune", lambda *_: pytest.fail("unexpected cleanup"))
    asyncio.run(retention.retention_loop(stop))


def test_background_worker_pauses_after_contention_and_stops_cleanly(
    store: Engine, monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits, events = [], []
    lock = store.connect()

    async def clock(wait, *, timeout):
        wait.close()
        waits.append(timeout)
        if len(waits) == 2:
            lock.exec_driver_sql("BEGIN IMMEDIATE")
        elif len(waits) == 3:
            lock.rollback()
        elif len(waits) == 4:
            return True
        raise TimeoutError

    monkeypatch.setattr(retention, "engine", store)
    monkeypatch.setattr(retention.asyncio, "wait_for", clock)
    monkeypatch.setattr(retention, "write_masterlog", lambda name, **details: events.append((name, details)))
    try:
        asyncio.run(retention.retention_loop(asyncio.Event()))
    finally:
        lock.close()
    assert waits == [60, 10, 300, 900]
    assert events[0] == ("request_log_retention", {"removed": 250, "backlog": True})
    assert events[1] == ("request_log_retention_deferred", {"error_type": "OperationalError"})
    assert events[2][0] == "request_log_retention" and not events[2][1]["backlog"]


@pytest.mark.parametrize("observed", ["PLAYING", "BUFFERING", "RECOVERING", "HISTORY"])
def test_current_health_or_confirmed_listening_defers_work(store: Engine, observed: str) -> None:
    with Session(store) as db, db.begin():
        if observed == "HISTORY":
            db.add(PlayHistory(device_id="x", started_at=NOW, last_confirmed_playing_at=NOW))
        else:
            db.add(PlaybackHealthState(device_id="x", state=observed, observed_at=NOW))
    assert retention.auto_prune(store, NOW) == (0, False)
    assert retention.auto_prune(store, NOW + timedelta(minutes=11)) == (250, True)


@pytest.mark.parametrize(("raw", "days"), [
    ("bad", 0), ("0", 0), ("", 0), ("-1", 0), ("+365", 365), ("1_000", 1000), ("99999", 99999),
])
def test_config_does_not_shorten_retention(store: Engine, raw: str, days: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASSWIESN_REQUEST_LOG_AUTO_PRUNE", "1")
    monkeypatch.setenv("BASSWIESN_REQUEST_LOG_RETENTION_DAYS", raw)
    get_settings.cache_clear()
    try:
        assert get_settings().request_log_retention_days == days
        assert get_settings().request_log_auto_prune is (days > 0)
        assert retention.auto_prune(store, NOW) == (0, False)
        with Session(store) as db:
            assert maintenance.cleanup_plan(db)["request_logs"] == 0
            assert maintenance.run_cleanup(db)["request_logs"] == 0
            assert db.scalar(select(func.count()).select_from(RequestLog)) == 252
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("broken_index", [False, True])
def test_invalid_history_blocks_preview_and_delete(store: Engine, broken_index: bool) -> None:
    with store.begin() as conn:
        if broken_index:
            conn.exec_driver_sql("DROP INDEX ix_request_log_ts")
        else:
            conn.exec_driver_sql("UPDATE request_log SET ts='0000-bad' WHERE id=1")
    with Session(store) as db:
        for operation in (maintenance.cleanup_plan, maintenance.run_cleanup):
            with pytest.raises(OperationalError if broken_index else ValueError):
                operation(db)
            assert db.scalar(select(func.count()).select_from(RequestLog)) == 252
            assert db.scalar(select(func.count()).select_from(TelemetryEvent)) == 1


def test_legacy_second_resolution_keeps_exact_deadline(store: Engine) -> None:
    with store.begin() as conn:
        conn.exec_driver_sql("UPDATE request_log SET ts=substr(ts,1,19)")
    assert retention.auto_prune(store, NOW) == (250, True)
    assert retention.auto_prune(store, NOW) == (1, False)
    with Session(store) as db:
        assert db.scalars(select(RequestLog.service)).all() == ["new"]
