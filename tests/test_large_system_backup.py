"""The local backup exception must not raise the budget for arbitrary imports."""
import json
from hashlib import sha256
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import SystemBackup
from basswiesn.app.services import backup_contents, backup_restore

pytestmark = pytest.mark.integration


@pytest.fixture
def local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = get_settings().model_copy(update={"data_dir": tmp_path, "database_url": str(app_db.engine.url)})
    monkeypatch.setattr(backup_restore, "get_settings", lambda: config)
    monkeypatch.setattr(backup_contents, "UNREGISTERED_LIMIT", 1024)
    return backup_restore.backup_root()


@pytest.mark.parametrize("route", ["backup", "backups"])
def test_known_large_backup_can_be_prepared_but_not_silently_substituted(local, monkeypatch, route):
    original_read = ZipFile.read

    def metadata_only(self, name, *args, **kwargs):
        assert name != "database.sqlite"
        return original_read(self, name, *args, **kwargs)

    monkeypatch.setattr(ZipFile, "read", metadata_only)
    with TestClient(create_web_app(background_tasks=False)) as web:
        receipt = web.post(f"/api/{route}/create", json={}).raise_for_status().json()
        source = local / receipt["filename"]
        assert source.is_file()
        inventory = web.get("/api/backups").raise_for_status().json()
        for key in ("items", "journal"):
            record, = inventory[key]
            assert record["filename"] == source.name and record["sha256"] == receipt["sha256"]
        legacy = web.post("/api/backup/preview", json={"filename": source.name}).raise_for_status().json()
        assert legacy["ok"] and legacy["sha256"] == receipt["sha256"]
        result = web.post("/api/restore/preview", json={"path": source.name}).raise_for_status().json()
        assert result["ok"] and result["sha256"] == receipt["sha256"]
        endpoint = "/api/backup/restore" if route == "backup" else "/api/restore/prepare"
        request = {"path": source.name, "confirmation": "YES"}
        prepared = web.post(endpoint, json=request).raise_for_status().json()
        assert prepared["prepared"] and prepared["pending_sha256"] == receipt["sha256"]
        assert backup_restore.preview_system_backup(prepared["safety_backup"]["path"])["ok"]
        assert backup_restore.preview_system_backup("restore-pending.zip")["ok"]
        with ZipFile(source, "a") as archive:
            archive.comment = b"changed after backup"
        assert not backup_restore.preview_system_backup(source.name)["ok"]
        inventory = web.get("/api/backups").raise_for_status().json()
        hashes = [next(row["sha256"] for row in inventory[key] if row["filename"] == source.name)
                  for key in ("items", "journal")]
        assert hashes[0] != hashes[1] == receipt["sha256"]
    assert not list(local.glob(".backup-*"))


@pytest.mark.parametrize("url", ["/api/backup/preview", "/api/backup/restore",
                                 "/api/restore/preview", "/api/restore/prepare"])
def test_missing_backup_returns_a_consistent_user_error_without_staging(local, url):
    with TestClient(create_web_app(background_tasks=False), raise_server_exceptions=False) as web:
        response = web.post(url, json={"path": "no-longer-present.zip", "confirmation": "YES"})
        assert response.status_code == 400
        assert str(local) not in response.text
        assert not list(local.iterdir())


def test_backup_index_skips_non_archive_directories_and_keeps_real_receipts(local):
    (local / "extracted.zip").mkdir()
    (local / ".restore-staging.zip").touch()
    with TestClient(create_web_app(background_tasks=False), raise_server_exceptions=False) as web:
        receipt = web.post("/api/backups/create", json={}).raise_for_status().json()
        inventory = web.get("/api/backups").raise_for_status().json()
        assert [row["filename"] for row in inventory["items"]] == [receipt["filename"]]
        assert inventory["journal"][0]["sha256"] == receipt["sha256"]


def test_unregistered_backup_over_budget_is_never_expanded(local, monkeypatch):
    with app_db.SessionLocal() as db:
        source = backup_restore.create_system_backup(db)
    monkeypatch.setattr(backup_contents, "_copy_database", lambda *_: pytest.fail("unregistered database expanded"))
    with TestClient(create_web_app(background_tasks=False)) as web:
        result = web.post("/api/restore/preview", json={"path": source["path"], "sha256": source["sha256"]})
        assert result.status_code == 200 and result.json()["ok"] is False
    assert not list(local.glob(".backup-*"))


def test_safety_copy_survives_replacing_the_database_that_recorded_it(local, monkeypatch):
    with app_db.SessionLocal() as db:
        original = backup_restore.journaled_system_backup(db)
        db.commit()
        staged = backup_restore.prepare_system_restore(db, original["path"])
        db.commit()
    assert staged["prepared"]
    safety = staged["safety_backup"]
    # Open a completely separate stopped copy, never replace a running database.
    restored = local.parent / "restored.db"
    with ZipFile(staged["pending_archive"]) as archive:
        restored.write_bytes(archive.read("database.sqlite"))
    engine = create_engine(f"sqlite:///{restored}")
    try:
        monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(engine))
        with app_db.SessionLocal() as db:
            assert db.query(SystemBackup).count() == 0
        for item in (safety, original):
            preview = backup_restore.preview_system_backup(item["path"])
            assert preview["ok"] and preview["sha256"] == item["sha256"]
        record = local.parent.parent / ".backup-receipts" / original["sha256"]
        private = record.read_bytes()
        record.chmod(0o644)
        assert not backup_restore.preview_system_backup(original["path"])["ok"]
        record.chmod(0o600)
        record.write_bytes(private[:-2])
        assert not backup_restore.preview_system_backup(original["path"])["ok"]
        with ZipFile(safety["path"], "a") as replacement:
            replacement.comment = b"changed"
        assert not backup_restore.preview_system_backup(safety["path"])["ok"]
    finally:
        engine.dispose()


@pytest.mark.parametrize("route", ["backup", "backups"])
def test_unusable_private_journal_never_returns_success(local, route):
    root = local.parent.parent / ".backup-receipts"
    root.mkdir()
    root.chmod(0o755)
    with TestClient(create_web_app(background_tasks=False), raise_server_exceptions=False) as web:
        result = web.post(f"/api/{route}/create", json={})
        assert result.status_code == 503 and "BACKUP_STORAGE_UNCONFIRMED" in result.text
        assert not list(root.iterdir())
        assert len(list(local.glob("*.zip"))) == 1
        assert web.get("/api/backups").json()["journal"] == []


def test_legacy_settings_over_one_mib_and_new_summary_do_not_block_recovery(local, monkeypatch):
    monkeypatch.setattr(backup_contents, "UNREGISTERED_LIMIT", 128 * backup_contents.MIB)
    with app_db.SessionLocal() as db:
        original = backup_restore.journaled_system_backup(db)
        db.commit()
    with ZipFile(original["path"]) as archive:
        snapshot = archive.read("database.sqlite")
        manifest = json.loads(archive.read("manifest.json"))
    value = "a" * (backup_contents.MIB + 1)
    raw = json.dumps({"library_map": value}).encode()
    next(entry for entry in manifest["files"] if entry["path"] == "settings.json")["sha256"] = sha256(raw).hexdigest()
    legacy = local / "legacy.zip"
    with ZipFile(legacy, "w") as archive:
        archive.writestr("database.sqlite", snapshot)
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("settings.json", raw)
    assert backup_restore.preview_system_backup(str(legacy))["ok"]
    with sqlite3.connect(str(app_db.engine.url.database)) as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES ('library_map', ?)", (value,))
    conn.close()
    with app_db.SessionLocal() as db:
        prepared = backup_restore.prepare_system_restore(db, str(legacy))
        assert prepared["prepared"]
    with ZipFile(prepared["safety_backup"]["path"]) as archive:
        assert archive.getinfo("settings.json").file_size <= backup_contents.MIB
        copy = local.parent / "safety.db"
        copy.write_bytes(archive.read("database.sqlite"))
    with sqlite3.connect(copy) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key='library_map'").fetchone()[0] == value
    conn.close()


def test_large_committed_wal_is_counted_before_the_first_copy(local, monkeypatch):
    source = local.parent / "busy.db"
    config = backup_restore.get_settings().model_copy(update={"database_url": f"sqlite:///{source}"})
    monkeypatch.setattr(backup_restore, "get_settings", lambda: config)
    conn = sqlite3.connect(source)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("CREATE TABLE payload (data BLOB)")
        conn.execute("INSERT INTO payload VALUES (zeroblob(4194304))")
        conn.commit()
        assert source.stat().st_size < backup_contents.MIB
        free = backup_contents.RESERVE_BYTES + 18 * backup_contents.MIB
        monkeypatch.setattr(backup_contents, "shutil", SimpleNamespace(disk_usage=lambda _: SimpleNamespace(free=free)))
        monkeypatch.setattr(backup_restore, "_copy_sqlite_backup", lambda *_: pytest.fail("copy before space check"))
        with app_db.SessionLocal() as db, pytest.raises(backup_contents.BackupCapacityError):
            backup_restore.create_system_backup(db)
    finally:
        conn.close()


@pytest.mark.parametrize("reason", ["disk", "size"])
def test_insufficient_capacity_refuses_without_partial_backup(local, monkeypatch, reason):
    if reason == "disk":
        monkeypatch.setattr(backup_contents, "shutil", SimpleNamespace(disk_usage=lambda _: SimpleNamespace(free=0)))
    else:
        monkeypatch.setattr(backup_contents, "LOCAL_DATABASE_LIMIT", 4096)
    with TestClient(create_web_app(background_tasks=False)) as web:
        response = web.post("/api/backups/create", json={})
        assert response.status_code == 507
    with app_db.SessionLocal() as db:
        assert db.query(SystemBackup).count() == 0
    assert not list(local.iterdir())


def test_settings_are_from_the_same_snapshot_as_the_database(local, monkeypatch):
    database = str(app_db.engine.url.database)
    with sqlite3.connect(database) as source:
        source.execute("INSERT INTO settings (key, value) VALUES ('web_language', 'de')")
    source.close()
    copy = backup_restore._copy_sqlite_backup

    def rotate_after_copy(target):
        copy(target)
        with sqlite3.connect(database) as conn:
            conn.execute("UPDATE settings SET value='fr' WHERE key='web_language'")
        conn.close()

    monkeypatch.setattr(backup_restore, "_copy_sqlite_backup", rotate_after_copy)
    with app_db.SessionLocal() as db:
        result = backup_restore.create_system_backup(db)
    with ZipFile(result["path"]) as archive:
        assert json.loads(archive.read("settings.json"))["web_language"] == "de"


@pytest.mark.parametrize("when", ["staged", "safety_verified"])
def test_capacity_loss_before_publication_never_blocks_the_next_restore(local, monkeypatch, when):
    with app_db.SessionLocal() as db:
        source = backup_restore.journaled_system_backup(db)
        db.commit()
        original = backup_restore.preview_system_backup
        previews = []

        def verify(path, **kw):
            result = original(path, **kw)
            previews.append(path)
            return result

        def available(_):
            exhausted = bool(list(local.glob(".restore-*"))) if when == "staged" else len(previews) >= 3
            return SimpleNamespace(free=0 if exhausted else 4 * 1024**3)

        monkeypatch.setattr(backup_restore, "preview_system_backup", verify)
        monkeypatch.setattr(backup_contents, "shutil", SimpleNamespace(disk_usage=available))
        result = backup_restore.prepare_system_restore(db, source["path"])
        assert not result["prepared"]
        assert result.get("code") == "BACKUP_CAPACITY", result.get("code")
        assert not (local / "restore-pending.zip").exists()
        assert not list(local.glob(".restore-*"))
        assert Path(source["path"]).is_file()
