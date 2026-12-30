"""Inject write failures into tiny temporary backups, never the live disk."""
from contextlib import closing
import errno
import hashlib
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile

import pytest

from basswiesn.app import db as database
from basswiesn.app.models import Device, Setting
from basswiesn.app.services import backup_contents, backup_restore as restore
from basswiesn.cli_storage import verify_backup


pytestmark = pytest.mark.integration


def _read_state(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()
        # A safety receipt may commit independently, nothing else may change.
        contents = [line for line in connection.iterdump() if not line.startswith('INSERT INTO "system_backups"')]
        connection.row_factory = sqlite3.Row
        receipts = connection.execute("SELECT * FROM system_backups ORDER BY id").fetchall()
        return contents, receipts


@pytest.fixture
def source(tmp_path, monkeypatch):
    live = Path(database.engine.url.database)
    assert live.is_relative_to(tmp_path)
    settings = restore.get_settings().model_copy(update={
        "data_dir": tmp_path, "database_url": str(database.engine.url),
    })
    monkeypatch.setattr(restore, "get_settings", lambda: settings)
    # Exercise the independent receipt without creating a large archive.
    monkeypatch.setattr(backup_contents, "UNREGISTERED_LIMIT", 4096)
    with database.SessionLocal() as db:
        assert db.connection().exec_driver_sql("PRAGMA journal_mode=WAL").scalar() == "wal"
        room = Device(device_id="ROOM", name="archived")
        db.add(room)
        db.commit()
        backup = restore.commit_system_backup(db, audit=False)
        room.name = "current"
        db.add(Setting(key="synthetic", value="must-survive"))
        db.commit()
    assert restore.preview_system_backup(backup["path"])["ok"]
    return Path(backup["path"])


def _check_archive(receipt, receipts_dir):
    path = Path(receipt["path"])
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest == receipt["sha256"]
    assert backup_contents._private_receipt(receipts_dir, digest, path.stat().st_size)
    assert restore.preview_system_backup(str(path))["ok"]
    assert verify_backup(path)["restore_performed"] is False
    with ZipFile(path) as archive:
        return json.loads(archive.read("settings.json"))


def _inject(patch, stage, source):
    failure = OSError(errno.ENOSPC, "private disk detail")
    if stage in ("copy", "interrupt", "io"):
        def partial_copy(src, dst):
            dst.write_bytes(src.read_bytes()[:512])
            code = {"interrupt": errno.EINTR, "io": errno.EIO}.get(stage, errno.EDQUOT)
            raise OSError(code, "private disk detail")

        patch.setattr(restore.shutil, "copyfile", partial_copy)
    elif stage == "snapshot":
        connect = sqlite3.connect

        def bounded_snapshot(path, *args, **kwargs):
            connection = connect(path, *args, **kwargs)
            if isinstance(path, Path) and path.parent.name.startswith(".backup-stage-"):
                assert path.parent.parent == source.parent
                assert connection.execute("PRAGMA max_page_count=1").fetchone() == (1,)
            return connection

        patch.setattr(sqlite3, "connect", bounded_snapshot)
    elif stage == "link":
        def no_space(*args):
            raise failure

        patch.setattr(restore.os, "link", no_space)
    else:
        unpack = backup_contents._copy_database

        def partial_unpack(archive, target):
            name = Path(archive.filename).name
            if ((stage == "source" and name == source.name)
                    or (stage == "staged" and name.startswith(".restore-"))
                    or (stage == "published" and name == "restore-pending.zip")):
                with archive.open("database.sqlite") as db:
                    target.write_bytes(db.read(4096))
                raise failure
            return unpack(archive, target)

        patch.setattr(backup_contents, "_copy_database", partial_unpack)


@pytest.mark.parametrize("stage", [
    "source", "staged", "copy", "snapshot", "link", "published", "interrupt", "io",
])
def test_reopen_after_write_failure_preserves_live_state_and_archives(tmp_path, source, monkeypatch, stage):
    live = Path(database.engine.url.database)
    receipts_dir = tmp_path / ".backup-receipts"
    before, original = _read_state(live)
    pending = source.parent / "restore-pending.zip"
    with monkeypatch.context() as patch:
        _inject(patch, stage, source)
        with database.SessionLocal() as db:
            result = restore.prepare_system_restore(db, str(source))
    database.engine.dispose()
    after, receipts = _read_state(live)
    assert before == after
    assert receipts[:1] == original
    assert len(receipts) == (2 if stage in ("link", "published") else 1)
    assert not list(source.parent.glob(".*"))
    assert "synthetic" not in _check_archive(receipts[0], receipts_dir)
    if len(receipts) == 2:
        assert _check_archive(receipts[1], receipts_dir)["synthetic"] == "must-survive"
    assert not result["ok"] and not result["prepared"]
    assert "private disk detail" not in str(result)
    if stage == "published":
        assert result["state"] == "DIVERGED"
        assert result["code"] == "RESTORE_PUBLICATION_UNCONFIRMED"
        assert pending.read_bytes() == source.read_bytes()
        return
    assert not pending.exists()
    with database.SessionLocal() as db:
        assert restore.prepare_system_restore(db, str(source))["prepared"]
    assert pending.read_bytes() == source.read_bytes()
    assert _read_state(live)[0] == before
    expected = "RESTORE_PREPARATION_FAILED" if stage in ("interrupt", "io") else "BACKUP_CAPACITY"
    assert result.get("code") == expected


def test_truncated_archive_is_not_a_capacity_error(source):
    invalid = source.with_name("truncated.zip")
    invalid.write_bytes(source.read_bytes()[:512])
    with database.SessionLocal() as db:
        result = restore.prepare_system_restore(db, str(invalid))
    assert not result["ok"] and not result["prepared"]
    assert result.get("code") != "BACKUP_CAPACITY"
    assert "Invalid" in result["error"]
    assert not (source.parent / "restore-pending.zip").exists()


def test_cli_verification_exhaustion_cleans_up_only_the_unpacked_copy(source, monkeypatch):
    live = Path(database.engine.url.database)
    before = _read_state(live)
    original = Path.write_bytes
    unpacked = []

    def partial_write(path, data):
        assert path.parent.name.startswith("basswiesnctl-verify-")
        unpacked.append(path)
        original(path, data[:4096])
        raise OSError(errno.ENOSPC, "private disk detail")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", partial_write)
        with pytest.raises(OSError) as exc:
            verify_backup(source)
        assert exc.value.errno == errno.ENOSPC
    assert not unpacked[0].parent.exists()
    assert verify_backup(source)["verified"]
    assert _read_state(live) == before
