"""Real SQLite readers and writers, confined to the fixture database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from threading import Event
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from basswiesn.app import db as database
from basswiesn.app.config import get_settings
from basswiesn.app.models import Device, SystemBackup
from basswiesn.app.routers import fulltest, media
from basswiesn.app.services import backup_contents, backup_restore as restore


pytestmark = pytest.mark.integration


@pytest.fixture
def source(tmp_path, monkeypatch):
    settings = get_settings().model_copy(update={
        "data_dir": tmp_path, "database_url": str(database.engine.url),
    })
    monkeypatch.setattr(restore, "get_settings", lambda: settings)
    with database.SessionLocal() as db:
        return Path(restore.create_system_backup(db)["path"])


def test_staged_bytes_must_still_match_preview_after_safety_copy(source, monkeypatch):
    original = restore.create_system_backup

    def during_safety(db):
        safety = original(db)
        staged, = source.parent.glob(".restore-*.zip")
        # A ZIP may still have the same valid manifest and components.
        with ZipFile(staged, "a") as archive:
            archive.comment = b"changed"
        return safety

    monkeypatch.setattr(restore, "create_system_backup", during_safety)
    with database.SessionLocal() as db:
        result = restore.prepare_system_restore(db, str(source))
    assert not result["prepared"] and result["code"] == "RESTORE_PREPARATION_FAILED"
    assert not (source.parent / "restore-pending.zip").exists()
    assert not list(source.parent.glob(".restore-*"))
    assert restore.preview_system_backup(str(source))["ok"]


def test_safety_copy_cannot_disappear_while_staging_is_synchronized(source, monkeypatch):
    sync = restore._sync_file

    def interrupted(path):
        sync(path)
        if path.name.startswith(".restore-"):
            safety, = [item for item in source.parent.glob("basswiesn-*.zip") if item != source]
            safety.rename(safety.with_suffix(".offline"))

    monkeypatch.setattr(restore, "_sync_file", interrupted)
    with database.SessionLocal() as db:
        result = restore.prepare_system_restore(db, str(source))
    assert not result["prepared"] and result["code"] == "RESTORE_PREPARATION_FAILED"
    assert not (source.parent / "restore-pending.zip").exists()


@pytest.mark.parametrize("stage", ["copy", "link"])
def test_interrupted_preparation_leaves_no_pending_archive(source, monkeypatch, stage):
    def interrupted(*args):
        raise OSError("private filesystem detail")

    if stage == "copy":
        monkeypatch.setattr(restore.shutil, "copyfile", interrupted)
    else:
        monkeypatch.setattr(restore.os, "link", interrupted)
    with database.SessionLocal() as db:
        result = restore.prepare_system_restore(db, str(source))
    assert not result["prepared"] and result["code"] == "RESTORE_PREPARATION_FAILED"
    assert "private filesystem detail" not in str(result)
    assert not (source.parent / "restore-pending.zip").exists()
    assert not list(source.parent.glob(".restore-*"))
    assert restore.preview_system_backup(str(source))["ok"]


@pytest.mark.parametrize("route", [media.system_backup_restore, fulltest.restore_prepare])
def test_busy_wal_writer_cannot_leave_unreported_pending_restore(source, route):
    pending = source.parent / "restore-pending.zip"
    with closing(sqlite3.connect(database.engine.url.database)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO settings (key, value) VALUES ('current_room', 'A')")
        with database.SessionLocal() as db:
            db.connection().exec_driver_sql("PRAGMA busy_timeout=10")
            result = route({"path": str(source), "confirmation": "YES"}, db=db)
        assert not result["prepared"] and result["code"] == "RESTORE_PREPARATION_FAILED"
        assert not pending.exists()
        writer.commit()
        assert writer.execute("SELECT value FROM settings WHERE key='current_room'").fetchone() == ("A",)
    with database.SessionLocal() as db:
        assert route({"path": str(source), "confirmation": "YES"}, db=db)["prepared"]


@pytest.mark.parametrize("route", [media.system_backup_restore, fulltest.restore_prepare])
def test_failed_final_commit_reports_divergence_and_keeps_both_archives(source, route, monkeypatch):
    with database.SessionLocal() as db:
        def interrupted():
            assert (source.parent / "restore-pending.zip").exists()
            raise SQLAlchemyError("private audit detail")

        monkeypatch.setattr(db, "commit", interrupted)
        result = route({"path": str(source), "confirmation": "YES"}, db=db)
    assert not result["ok"] and not result["prepared"]
    assert result["state"] == "DIVERGED"
    assert result["code"] == "RESTORE_PUBLICATION_UNCONFIRMED"
    assert "private audit detail" not in str(result)
    assert Path(result["pending_archive"]).read_bytes() == source.read_bytes()
    safety = result["safety_backup"]
    assert restore.preview_system_backup(safety["path"])["ok"]
    with database.SessionLocal() as db:
        assert db.scalar(select(SystemBackup.sha256)) == safety["sha256"]


def test_safety_receipt_does_not_flush_other_changes_or_lock_out_rooms_during_readback(source, monkeypatch):
    preview = restore.preview_system_backup

    def observe(path, **kw):
        if Path(path).name == "restore-pending.zip":
            with closing(sqlite3.connect(database.engine.url.database, timeout=0)) as writer:
                writer.execute("UPDATE devices SET name='After' WHERE device_id='A'")
                writer.commit()
        return preview(path, **kw)

    monkeypatch.setattr(restore, "preview_system_backup", observe)
    with database.SessionLocal() as db:
        db.add_all([Device(device_id=key, name=name, ip_address=ip) for key, name, ip in (
            ("A", "Before", "192.0.2.1"), ("B", "Kitchen", "192.0.2.2"))])
        db.commit()
        pending = Device(device_id="C", name="Not committed", ip_address="192.0.2.3")
        db.add(pending)
        result = restore.prepare_system_restore(db, str(source))
        assert result["prepared"] and pending in db.new
        db.rollback()
    with database.SessionLocal() as db:
        assert db.scalar(select(SystemBackup.sha256)) == result["safety_backup"]["sha256"]
        assert db.execute(select(Device.device_id, Device.name).order_by(Device.device_id)).all() == [
            ("A", "After"), ("B", "Kitchen")]
    with ZipFile(result["safety_backup"]["path"]) as archive:
        snapshot = archive.extract("database.sqlite", source.parent / "snapshot")
    with closing(sqlite3.connect(snapshot)) as copied:
        assert copied.execute("SELECT device_id, name FROM devices ORDER BY device_id").fetchall() == [
            ("A", "Before"), ("B", "Kitchen")]


def test_link_error_after_creation_preserves_the_candidate_as_unconfirmed(source, monkeypatch):
    link = restore.os.link

    def interrupted(staged, pending):
        link(staged, pending)
        raise OSError("private storage detail")

    monkeypatch.setattr(restore.os, "link", interrupted)
    with database.SessionLocal() as db:
        result = restore.prepare_system_restore(db, str(source))
    assert not result["prepared"] and result["state"] == "DIVERGED"
    assert Path(result["pending_archive"]).read_bytes() == source.read_bytes()
    assert restore.preview_system_backup(result["safety_backup"]["path"])["ok"]


def test_two_live_sessions_keep_the_winning_bytes_and_both_safety_receipts(source, monkeypatch):
    with database.SessionLocal() as db:
        db.add(Device(device_id="B", name="Kitchen", ip_address="192.0.2.2"))
        db.commit()
        newer = restore.create_system_backup(db)
    link = restore.os.link
    ready, resume = Event(), Event()

    def pause_first(staged, pending):
        if not ready.is_set():
            ready.set()
            assert resume.wait(timeout=10)
        link(staged, pending)

    def prepare(filename):
        with database.SessionLocal() as db:
            return restore.prepare_system_restore(db, filename)

    monkeypatch.setattr(restore.os, "link", pause_first)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(prepare, source.name)
        try:
            assert ready.wait(timeout=10)
            winner = prepare(newer["filename"])
        finally:
            resume.set()
        loser = first.result(timeout=10)
    assert winner["prepared"] and winner["pending_sha256"] == newer["sha256"]
    assert not loser["prepared"] and loser["code"] == "RESTORE_ALREADY_PENDING"
    assert Path(winner["pending_archive"]).read_bytes() == Path(newer["path"]).read_bytes()
    assert not list(source.parent.glob(".restore-*"))
    with database.SessionLocal() as db:
        assert set(db.scalars(select(SystemBackup.sha256))) == {
            outcome["safety_backup"]["sha256"] for outcome in (winner, loser)}


def test_an_in_memory_session_cannot_claim_a_durable_restore_receipt(source):
    engine = create_engine("sqlite:///:memory:")
    try:
        with Session(engine) as db:
            result = restore.prepare_system_restore(db, str(source))
        assert not result["prepared"] and result["code"] == "RESTORE_PREPARATION_FAILED"
        assert not (source.parent / "restore-pending.zip").exists()
    finally:
        engine.dispose()


def test_exclusive_lock_after_capacity_check_cannot_stall_sqlite_backup(source, monkeypatch):
    original = restore._copy_sqlite_backup
    ready, locked = Event(), Event()

    def pause_before_copy(path):
        ready.set()
        assert locked.wait(timeout=5)
        original(path)

    def snapshot():
        with database.SessionLocal() as db:
            return restore.prepare_system_restore(db, str(source))

    monkeypatch.setattr(restore, "_copy_sqlite_backup", pause_before_copy)
    with ThreadPoolExecutor(max_workers=1) as pool, closing(sqlite3.connect(database.engine.url.database)) as writer:
        assert writer.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        attempt = pool.submit(snapshot)
        assert ready.wait(timeout=5)
        writer.execute("BEGIN EXCLUSIVE")
        locked.set()
        # Leave the lock in place until the backup stops. The writer is closed
        # before the worker is joined even on timeout, so a regression can't hang CI.
        result = attempt.result(timeout=3)
    assert not result["prepared"] and result["code"] == "RESTORE_PREPARATION_FAILED"
    assert not (source.parent / "restore-pending.zip").exists()
    assert not list(source.parent.glob(".backup-*"))


def test_exclusive_lock_before_backup_gives_existing_storage_error(source):
    with closing(sqlite3.connect(database.engine.url.database)) as writer, database.SessionLocal() as db:
        writer.execute("BEGIN EXCLUSIVE")
        with pytest.raises(HTTPException) as unavailable:
            media.system_backup_create(db=db)
        assert unavailable.value.status_code == 503
        assert unavailable.value.detail == "BACKUP_STORAGE_UNCONFIRMED"
        assert not unavailable.value.headers
    assert list(source.parent.iterdir()) == [source]


@pytest.mark.parametrize("route", [media.system_backup_create, fulltest.create_backup])
def test_busy_wal_writer_prevents_successful_backup_receipt(source, route):
    with closing(sqlite3.connect(database.engine.url.database)) as writer, database.SessionLocal() as db:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("BEGIN IMMEDIATE")
        db.connection().exec_driver_sql("PRAGMA busy_timeout=10")
        with pytest.raises(HTTPException) as unavailable:
            route(db=db)
        assert unavailable.value.status_code == 503
        assert unavailable.value.detail == "BACKUP_STORAGE_UNCONFIRMED"
        assert unavailable.value.headers == {"X-BASSWIESN-Backup-Status": "ARCHIVE_CREATED_RECEIPT_UNCONFIRMED"}
    archive, = [item for item in source.parent.glob("basswiesn-*.zip") if item != source]
    assert restore.preview_system_backup(str(archive))["ok"]
    with database.SessionLocal() as db:
        assert not db.scalar(select(SystemBackup.id))


def test_private_receipt_is_independent_of_unavailable_sqlite_journal(source, monkeypatch):
    monkeypatch.setattr(backup_contents, "UNREGISTERED_LIMIT", 1024)
    with database.SessionLocal() as db:
        known = restore.journaled_system_backup(db)
        db.commit()

    def busy(*args):
        raise SQLAlchemyError("private database detail")

    monkeypatch.setattr(backup_contents, "_known_backup", busy)
    assert restore.preview_system_backup(known["path"])["ok"]
    result = restore.preview_system_backup(str(source))
    assert not result["ok"] and "private database detail" not in str(result)
