"""Synthetic, local-only maintenance over long-running sessions and old data."""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import insert

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.core import masterlog
from basswiesn.app.models import ArtworkCacheEntry, PlayHistory, RequestLog, TelemetryEvent
from basswiesn.app.routers import research_state
from basswiesn.app.services import artwork, maintenance, research_state_retention as retention, storage_pressure
from basswiesn.app.services.network_security import UrlValidation
from basswiesn.app.services.runtime_cleanup import run_runtime_cleanup


pytestmark = pytest.mark.unit
NOW = datetime(2027, 3, 2, tzinfo=UTC)
OLD = NOW - timedelta(days=40)


@pytest.fixture
def clock(monkeypatch, tmp_path):
    class Clock(datetime):
        instant = NOW

        @classmethod
        def now(cls, tz=UTC):
            return cls.instant.astimezone(tz)

    settings = get_settings().model_copy(update={
        "request_log_retention_days": 14, "telemetry_retention_days": 30, "data_dir": tmp_path,
        "database_url": str(app_db.engine.url),
    })
    monkeypatch.setattr(maintenance, "datetime", Clock)
    monkeypatch.setattr(maintenance, "get_settings", lambda: settings)
    return Clock


def test_six_weeks_of_two_rooms_keep_their_open_sessions_and_bounded_history(clock, monkeypatch):
    free = 512 * storage_pressure.MIB
    monkeypatch.setattr(storage_pressure.shutil, "disk_usage",
                        lambda folder: SimpleNamespace(total=1024 * storage_pressure.MIB, free=free))
    with app_db.SessionLocal() as db:
        assert db.connection().exec_driver_sql("PRAGMA journal_mode=WAL").scalar_one() == "wal"
        rooms = ("study", "hall")
        db.add_all(PlayHistory(started_at=NOW, device_id=room) for room in rooms)
        for day in range(1, 43):
            clock.instant = NOW + timedelta(days=day)
            samples = [
                (room, clock.instant - timedelta(minutes=7 + 15 * index))
                for room in rooms for index in range(96)
            ]
            db.execute(insert(RequestLog), [
                dict(ts=stamp, direction="in", service="test", method="GET", path=f"/{room}")
                for room, stamp in samples
            ])
            db.execute(insert(TelemetryEvent), [dict(ts=stamp, device_id=room) for room, stamp in samples])
            db.commit()
            plan = maintenance.cleanup_plan(db)
            result = maintenance.run_cleanup(db)
            assert plan["has_more"] is result["has_more"] is False
            for key, days in (("request_logs", 14), ("telemetry_events", 30)):
                assert result[key] == plan[key] == (len(samples) if day > days else 0)
            summary = maintenance.storage_summary(db)
            assert summary["request_log_count"] == min(day, 14) * len(samples)
            assert summary["telemetry_count"] == min(day, 30) * len(samples)
            assert summary["pressure"]["db_bytes"] > 0
            assert summary["pressure"]["wal_bytes"] > 0
        assert {row.device_id for row in db.query(PlayHistory).filter_by(ended_at=None)} == set(rooms)
        for free, status in (
            (512 * storage_pressure.MIB, "ok"), (128 * storage_pressure.MIB, "warning"),
            (128 * storage_pressure.MIB - 1, "critical"), (512 * storage_pressure.MIB, "ok"),
        ):
            pressure = maintenance.storage_summary(db)["pressure"]
            assert pressure["free_bytes"] == free
            assert pressure["status"] == status


def test_many_log_rotations_and_equal_archive_times_keep_newest_records(clock, tmp_path, monkeypatch):
    settings = maintenance.get_settings().model_copy(update={
        "masterlog_enabled": True, "masterlog_max_mb": 1, "masterlog_backup_count": 2,
    })
    monkeypatch.setattr(masterlog, "get_settings", lambda: settings)
    monkeypatch.setattr(masterlog, "datetime", clock)
    logs = tmp_path / "logs"
    active, newer, older = (logs / name for name in ("master.log", "master.log.1", "master.log.2"))
    for index in range(84):
        clock.instant = NOW + timedelta(hours=12 * index)
        masterlog.write_masterlog("retention", sequence=index, payload="sample " * 9000)
    assert set(logs.iterdir()) == {active, newer, older}
    sequence = []
    for path in (older, newer, active):
        assert path.stat().st_size < storage_pressure.MIB + 65536
        sequence.extend(json.loads(line)["sequence"] for line in path.read_text().splitlines())
    assert 0 < sequence[0] < sequence[-1]
    assert sequence == list(range(sequence[0], 84))
    # Coarse filesystem clocks can give two archives exactly the same timestamp.
    for path in (newer, older):
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    quota = {"logs": max(newer.stat().st_size, older.stat().st_size)}
    original = active.read_bytes()
    plan = run_runtime_cleanup(tmp_path, max_bytes_by_area=quota)
    assert [item["path"] for item in plan["planned"]] == [str(older)]
    result = run_runtime_cleanup(tmp_path, max_bytes_by_area=quota, dry_run=False)
    assert result["deleted"] == 1
    assert newer.exists() and not older.exists()
    assert active.read_bytes() == original


def test_log_tie_break_is_numeric_but_never_overrides_distinct_ages(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    for index in (1, 2, 10):
        path = logs / f"master.log.{index}"
        path.write_bytes(b"log")
        stamp = NOW.timestamp() - (1 if index == 1 else 0)
        os.utime(path, (stamp, stamp))
    plan = run_runtime_cleanup(tmp_path, max_bytes_by_area={"logs": 3})
    assert [Path(item["path"]).name for item in plan["planned"]] == ["master.log.1", "master.log.10"]


def _past_logs(db):
    db.add(RequestLog(ts=OLD, direction="in", service="test", method="GET", path="/"))
    db.add_all([TelemetryEvent(ts=OLD), TelemetryEvent(ts=OLD)])
    db.commit()


def test_legacy_telemetry_at_exact_cutoff_survives_preview_and_cleanup(clock):
    with app_db.SessionLocal() as db:
        _past_logs(db)
        db.connection().exec_driver_sql(
            "UPDATE telemetry_events SET ts=? WHERE id=(SELECT max(id) FROM telemetry_events)",
            ("2027-01-31 00:00:00",),
        )
        db.commit()
        assert maintenance.cleanup_plan(db)["telemetry_events"] == 1
        assert maintenance.run_cleanup(db)["telemetry_events"] == 1
        assert db.query(TelemetryEvent).one().ts == datetime(2027, 1, 31)


def test_telemetry_backlog_drains_in_bounded_batches_without_touching_recent_rows(clock):
    with app_db.SessionLocal() as db:
        batch = maintenance.BATCH_SIZE
        db.execute(insert(TelemetryEvent), [{"ts": OLD}] * (2 * batch + 1))
        db.add(TelemetryEvent(ts=NOW))
        db.commit()
        for expected, more in ((batch, True), (batch, True), (1, False), (0, False)):
            plan = maintenance.cleanup_plan(db)
            result = maintenance.run_cleanup(db)
            assert plan["telemetry_events"] == result["telemetry_events"] == expected
            assert plan["has_more"] is result["has_more"] is more
        assert db.query(TelemetryEvent).one().ts == NOW.replace(tzinfo=None)


def test_ambiguous_telemetry_is_not_assumed_expired_or_partly_deleted(clock):
    with app_db.SessionLocal() as db:
        _past_logs(db)
        # Looks older than the cutoff in SQLite, but actually two hours newer.
        db.connection().exec_driver_sql(
            "UPDATE telemetry_events SET ts=? WHERE id=(SELECT max(id) FROM telemetry_events)",
            ("2027-01-30 23:00:00-03:00",),
        )
        db.commit()
        for operation in (maintenance.cleanup_plan, maintenance.run_cleanup):
            with pytest.raises(ValueError):
                operation(db)
            assert db.query(RequestLog).count() == 1
            assert db.query(TelemetryEvent).count() == 2


def test_incomplete_telemetry_purge_rolls_back_whole_batch(clock):
    with app_db.SessionLocal() as db:
        _past_logs(db)
        db.connection().exec_driver_sql(
            "CREATE TRIGGER skip_one BEFORE DELETE ON telemetry_events "
            "WHEN OLD.id=(SELECT max(id) FROM telemetry_events) BEGIN SELECT RAISE(IGNORE); END"
        )
        db.commit()
        assert maintenance.cleanup_plan(db)["telemetry_events"] == 2
        with pytest.raises(RuntimeError, match="telemetry"):
            maintenance.run_cleanup(db)
        assert db.query(RequestLog).count() == 1
        assert db.query(TelemetryEvent).count() == 2


def test_failed_refresh_retains_file_for_cleanup_but_never_returns_it(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(research_state, "datetime", clock)
    monkeypatch.setattr(research_state, "get_settings", maintenance.get_settings)
    requests = []

    def provider(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(200, headers={"content-type": "image/png"}, content=b"cover")
        return httpx.Response(502)

    with app_db.SessionLocal() as db:
        def fetch():
            return asyncio.run(artwork.cache_artwork(
                db, artwork.choose_artwork(image_url="https://example.test/cover.png"),
                media_dir=tmp_path / "media", now=clock.instant, ttl=timedelta(minutes=5),
                transport=httpx.MockTransport(provider),
                validator=lambda url: UrlValidation(True, "ok", hostname="example.test",
                                                    addresses=("203.0.113.5",), scheme="https", port=443),
            ))

        first = fetch()
        assert first.status == "FETCHED"
        served = asyncio.run(research_state.cached_artwork(first.cache_key, db))
        path = Path(served.path)
        assert path.read_bytes() == b"cover"
        for minute in (6, 8, 12):
            clock.instant = NOW + timedelta(minutes=minute)
            failed = fetch()
            assert failed.public_url == artwork.DEFAULT_SOURCE_ICON
            assert failed.failure_status == "HTTP_STATUS"
            with pytest.raises(HTTPException) as exc:
                asyncio.run(research_state.cached_artwork(first.cache_key, db))
            assert exc.value.status_code == 404
        assert len(requests) == 3  # Subsequent lookups within the negative TTL do not retry.
        early = retention.apply_research_retention(db, now=NOW + timedelta(days=7), artwork_cache_root=path.parent)
        assert early["artwork_entries"] == 0
        assert path.read_bytes() == b"cover"
        final = retention.apply_research_retention(db, now=NOW + timedelta(days=8), artwork_cache_root=path.parent)
        assert final["artwork_files_deleted"] == 1
        assert not path.exists()


def test_failed_unlinks_do_not_starve_later_files_or_enlarge_batch(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    root.mkdir()
    files = [root / f"{number}.png" for number in range(4)]
    unlinked = retention._unlink_cached_file
    attempts = []

    def deny_first_two(folder, filename):
        attempts.append(filename)
        if filename in {str(files[0]), str(files[1])}:
            raise PermissionError
        return unlinked(folder, filename)

    monkeypatch.setattr(retention, "_unlink_cached_file", deny_first_two)
    with app_db.SessionLocal() as db:
        for path in files:
            path.write_bytes(b"fixture")
            db.add(ArtworkCacheEntry(cache_key=path.stem, cached_path=str(path), expires_at=OLD))
        db.commit()
        first = retention.apply_research_retention(db, now=NOW, batch_size=2, artwork_cache_root=root)
        assert first["artwork_file_errors"] == len(attempts) == 2
        assert first["deleted_total"] == 0
        later = NOW + timedelta(hours=1)
        second = retention.apply_research_retention(db, now=later, batch_size=2, artwork_cache_root=root)
        assert second["artwork_files_deleted"] == second["deleted_total"] == 2
        assert len(attempts) == 4
        assert [path.exists() for path in files] == [True, True, False, False]
        monkeypatch.setattr(retention, "_unlink_cached_file", unlinked)
        retry = retention.apply_research_retention(db, now=later, batch_size=2, artwork_cache_root=root)
        assert retry["artwork_files_deleted"] == 2
        assert db.query(ArtworkCacheEntry).count() == 0


@pytest.mark.parametrize("fresh,relative", [(True, False), (True, True), (False, False)])
def test_shared_artwork_unlinked_once_only_after_last_reference_expires(tmp_path, monkeypatch, fresh, relative):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "shared.png"
    path.write_bytes(b"fixture")
    with app_db.SessionLocal() as db:
        db.add_all([
            ArtworkCacheEntry(cache_key="failed", cached_path=str(path), expires_at=OLD,
                              failure_status="HTTP_STATUS"),
            ArtworkCacheEntry(cache_key="shared", cached_path=path.name if relative else str(path),
                              expires_at=NOW if fresh else OLD),
        ])
        db.commit()
        result = retention.apply_research_retention(db, now=NOW, artwork_cache_root=tmp_path)
        assert path.exists() is fresh
        assert result["artwork_files_shared"] == 1
        assert result["artwork_files_missing"] == result["artwork_file_errors"] == 0
        if fresh:
            assert db.query(ArtworkCacheEntry).one().failure_status is None
            assert result["artwork_files_deleted"] == 0
            result = retention.apply_research_retention(
                db, now=NOW + timedelta(days=8), artwork_cache_root=tmp_path,
            )
        assert result["artwork_files_deleted"] == 1
        assert not path.exists()
        assert db.query(ArtworkCacheEntry).count() == 0
