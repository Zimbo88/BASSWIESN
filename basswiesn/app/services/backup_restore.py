from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
import errno
from pathlib import Path
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from typing import Any
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
from zlib import error as CompressionError

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.db.database import immediate_sqlite_engine
from basswiesn.app.models import SystemBackup
from basswiesn.app.services import backup_contents
from basswiesn.app.services.events import create_event


class BackupReceiptError(OSError):
    """Archive creation succeeded, but its journal entry is not confirmed."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _data_path() -> Path:
    return get_settings().data_dir.resolve()


def backup_root() -> Path:
    root = (_data_path() / "backups" / "system").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sqlite_path() -> Path:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise ValueError("Only SQLite database URLs are supported for local backup")
    path = Path(url.replace("sqlite:///", "", 1))
    return path if path.is_absolute() else path.resolve()


def _redacted_settings(snapshot: Path) -> dict[str, Any]:
    secret_tokens = ("password", "token", "secret", "credential", "authorization", "cookie", "key")
    # The live settings can change while a large SQLite copy is in progress.
    # The readable summary must describe the point in time we can restore.
    rows: dict[str, Any] = {}
    with closing(sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        size = conn.execute("SELECT SUM(length(CAST(key AS BLOB)) + COALESCE(length(CAST(value AS BLOB)),0) + 8) "
                            "FROM settings").fetchone()[0]
        if (size or 0) > backup_contents.METADATA_LIMIT:
            return {}
        for key, value in conn.execute("SELECT key, value FROM settings ORDER BY key"):
            rows[key] = "<redacted>" if any(token in key.lower() for token in secret_tokens) else value
    return rows


@contextmanager
def _snapshot_source(source: Path) -> Iterator[sqlite3.Connection]:
    # A maintenance read should yield to an exclusive writer. Never adjust
    # the busy timeout on an application connection or create a missing DB.
    try:
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as conn:
            yield conn
    except sqlite3.DatabaseError as exc:
        raise OSError("SQLite snapshot could not be verified") from exc


def _check_copy_progress(status: int, remaining: int, total: int) -> None:
    # Connection.backup retries a busy step even after its SQLite timeout.
    if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        raise OSError("SQLite snapshot is busy")


def _copy_sqlite_backup(target: Path) -> None:
    source = _sqlite_path()
    if not source.is_file():
        raise ValueError("Source database is missing; no backup was created")
    # Read-only source prevents a race from creating an empty database. Check
    # the copy, not the live database, because the copy is what will be restored.
    with _snapshot_source(source) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst, progress=_check_copy_progress)
        rows = dst.execute("PRAGMA quick_check").fetchall()
        if rows != [("ok",)]:
            raise ValueError("Copied database failed its integrity check")


def create_system_backup(db: Session) -> dict[str, Any]:
    root = backup_root()
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    # A pre-restore backup can happen in the same second as its source backup.
    # Never overwrite that source or a concurrent snapshot.
    final_path = root / f"basswiesn-system-backup-{stamp}-{uuid4().hex}.zip"
    # Docker's /tmp is a small tmpfs. Snapshots belong on the data volume,
    # with room for an incompressible ZIP as well as the database.
    source = _sqlite_path()
    if not source.is_file():
        raise ValueError("Source database is missing; no backup was created")
    with _snapshot_source(source) as conn:
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    # Committed pages may still be entirely in the write-ahead log.
    size = max(source.stat().st_size, pages * page_size)
    backup_contents.check_snapshot_size(size)
    backup_contents.reserve_space(root, 2 * size + 16 * backup_contents.MIB)
    with tempfile.TemporaryDirectory(dir=root, prefix=".backup-stage-") as tmp_name:
        stage = Path(tmp_name)
        db_copy = stage / "database.sqlite"
        settings_file = stage / "settings.json"
        _copy_sqlite_backup(db_copy)
        backup_contents.check_snapshot_size(db_copy.stat().st_size)
        backup_contents.reserve_space(root, db_copy.stat().st_size + 16 * backup_contents.MIB)
        settings_file.write_text(json.dumps(_redacted_settings(db_copy), ensure_ascii=False, indent=2), encoding="utf-8")
        if settings_file.stat().st_size > backup_contents.METADATA_LIMIT:
            # The full settings remain inside SQLite, as in the offline CLI.
            settings_file.write_text("{}\n", encoding="utf-8")
        files = {
            "database.sqlite": _sha256(db_copy),
            "settings.json": _sha256(settings_file),
        }
        manifest = {
            "format": "basswiesn-backup-v1",
            "created_at": datetime.now(UTC).isoformat(),
            "version": get_settings().version,
            "schema_baseline": 2,
            "quick_check": "ok",
            "files": [{"path": path, "sha256": digest} for path, digest in files.items()],
            "restore_mode": "prepare_and_restart",
        }
        manifest_file = stage / "manifest.json"
        manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        with tempfile.NamedTemporaryFile(dir=root, prefix=".backup-", suffix=".tmp", delete=False) as handle:
            tmp_path = Path(handle.name)
        try:
            with ZipFile(tmp_path, "w", ZIP_DEFLATED) as archive:
                for filename in ("manifest.json", "database.sqlite", "settings.json"):
                    archive.write(stage / filename, filename)
            os.chmod(tmp_path, 0o600)
            _sync_file(tmp_path)
            archive_hash = _sha256(tmp_path)
            tmp_path.replace(final_path)
            _sync_directory(root)
        finally:
            tmp_path.unlink(missing_ok=True)
    return {"ok": True, "path": str(final_path), "filename": final_path.name, "manifest": manifest,
            "sha256": archive_hash}


def _record_receipt(db: Session, result: dict[str, Any]) -> None:
    path = Path(result["path"])
    manifest = result["manifest"]
    backup_contents.persist_large_receipt(_data_path() / ".backup-receipts", path, result["sha256"])
    db.add(SystemBackup(
        backup_id=path.stem, path=str(path), filename=path.name, version=manifest["version"],
        schema_version=str(manifest["schema_baseline"]), size_bytes=path.stat().st_size,
        sha256=result["sha256"], quick_check=manifest["quick_check"],
        manifest_json=json.dumps(manifest, ensure_ascii=False),
    ))


def journaled_system_backup(db: Session) -> dict[str, Any]:
    """Record the exact bytes produced locally. The API owns the commit."""
    result = create_system_backup(db)
    try:
        _record_receipt(db, result)
    except (OSError, BadZipFile, SQLAlchemyError) as exc:
        raise BackupReceiptError("Backup receipt not confirmed") from exc
    return result


def commit_system_backup(db: Session, *, audit: bool) -> dict[str, Any]:
    """Both web routes confirm creation only after committing their receipt."""
    result = journaled_system_backup(db)
    try:
        if audit:
            create_event(db, "backup_created", payload={"filename": result["filename"], "sha256": result["sha256"]})
        db.commit()
    except SQLAlchemyError as exc:
        with suppress(SQLAlchemyError):
            db.rollback()
        raise BackupReceiptError("Backup commit not confirmed") from exc
    return result


def _validate_backup_path(path_text: str) -> Path:
    path = Path(path_text).expanduser()
    if not path.is_absolute():
        path = backup_root() / path
    resolved = path.resolve()
    root = backup_root()
    if root not in resolved.parents and resolved != root:
        raise ValueError("Backup path must stay below BASSWIESN data/backups/system")
    if not resolved.exists():
        raise FileNotFoundError(str(resolved))
    if not resolved.is_file():
        raise ValueError("Backup must be a regular file")
    return resolved


def _validate_database_copy(path: Path) -> None:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as snapshot:
        if snapshot.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Backup database integrity check failed")
        tables = {row[0] for row in snapshot.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"devices", "settings"}.issubset(tables):
            raise ValueError("Backup database is missing core tables")


def _capacity_failure(error: BaseException) -> bool:
    # A successful free-space check does not reserve the bytes. A concurrent
    # writer or a quota can still exhaust the volume during the actual copy.
    if isinstance(error, backup_contents.BackupCapacityError):
        return True
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
        return True
    # _snapshot_source and SQLAlchemy wrap the underlying SQLite error.
    return any(
        isinstance(cause, sqlite3.DatabaseError) and getattr(cause, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
        for cause in (error, error.__cause__, getattr(error, "orig", None))
    )


def preview_system_backup(path_text: str, *, expected_hash: str | None = None) -> dict[str, Any]:
    path = _validate_backup_path(path_text)
    try:
        with tempfile.TemporaryDirectory(dir=backup_root(), prefix=".backup-preview-") as stage:
            copied = Path(stage) / "database.sqlite"
            manifest, checks, digest = backup_contents.read_components(
                path, copied, expected_hash=expected_hash, receipt_dir=_data_path() / ".backup-receipts",
            )
            if all(item["ok"] for item in checks):
                _validate_database_copy(copied)
    except (ValueError, BadZipFile, CompressionError, KeyError, RuntimeError, sqlite3.DatabaseError,
            SQLAlchemyError, EOFError, OSError) as exc:
        if _capacity_failure(exc):
            return {"ok": False, "path": str(path), "code": "BACKUP_CAPACITY",
                    "error": "Insufficient space or database size exceeds local limits"}
        # Do not echo archive contents or raw extraction errors.
        return {"ok": False, "path": str(path), "error": "Invalid, incomplete or unsupported backup archive"}
    return {"ok": all(item["ok"] for item in checks), "path": str(path), "manifest": manifest,
            "checks": checks, "sha256": digest}


def _preparation_failed(error: BaseException) -> dict[str, Any]:
    if _capacity_failure(error):
        return {"ok": False, "prepared": False, "code": "BACKUP_CAPACITY",
                "error": "Insufficient space or size limit exceeded; no restore was published"}
    return {"ok": False, "prepared": False, "code": "RESTORE_PREPARATION_FAILED",
            "error": "Safety backup or durable staging could not be verified; no restore was published"}


def _unconfirmed(pending: Path, safety: dict[str, Any]) -> dict[str, Any]:
    return {"ok": False, "prepared": False, "state": "DIVERGED",
            "code": "RESTORE_PUBLICATION_UNCONFIRMED", "pending_archive": str(pending),
            "safety_backup": safety,
            "error": "Restore publication or audit is unconfirmed; inspect both archives before retrying"}


def restore_audit_failed(db: Session, result: dict[str, Any]) -> dict[str, Any]:
    """A failed request commit cannot roll back a published file or its safety receipt."""
    with suppress(SQLAlchemyError):
        db.rollback()
    if not result.get("prepared"):
        return result
    return _unconfirmed(Path(result["pending_archive"]), result["safety_backup"])


def _archive_version(path: Path) -> tuple[int, int, int, int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _verified_safety_backup(db: Session, staged: Path, staged_hash: str) -> dict[str, Any]:
    safety = create_system_backup(db)
    # A returned path/success flag is not evidence that the mandatory
    # recovery copy is complete, readable or internally consistent.
    if (safety.get("ok") is not True or not isinstance(safety.get("path"), str)
            or not isinstance(safety.get("sha256"), str)):
        raise ValueError("Unverified safety backup")
    path = Path(safety["path"])
    version = _archive_version(path)
    safety_preview = preview_system_backup(safety["path"], expected_hash=safety["sha256"])
    if safety_preview.get("code") == "BACKUP_CAPACITY":
        raise backup_contents.BackupCapacityError("Insufficient space to verify the safety backup")
    if not safety_preview["ok"] or safety_preview["manifest"] != safety.get("manifest"):
        raise ValueError("Unverified safety backup")
    if db is not None:
        # This backup exists independently of the pending restore.
        # Commit its receipt before publication, without flushing
        # the caller's work or locking out writers during readback.
        engine = immediate_sqlite_engine(db.get_bind().engine, readonly=False)
        with Session(engine) as journal, journal.begin():
            _record_receipt(journal, safety)
    _sync_file(staged)
    if _sha256(staged) != staged_hash:
        raise ValueError("Staged archive changed after verification")
    # The safety ZIP may have used the space freed by the last preview.
    # Check again before publishing a candidate that blocks a retry.
    with ZipFile(staged) as candidate:
        backup_contents.reserve_space(staged.parent, candidate.getinfo("database.sqlite").file_size)
    # A large candidate may have taken time to sync. Reject a recovery
    # archive removed, replaced or modified since its full verification.
    if _archive_version(path) != version:
        raise ValueError("Safety backup changed")
    return safety


def prepare_system_restore(db: Session, path_text: str) -> dict[str, Any]:
    preview = preview_system_backup(path_text)
    if not preview["ok"]:
        return {**preview, "prepared": False}
    staged: Path | None = None
    try:
        target = _validate_backup_path(path_text)
        pending = backup_root() / "restore-pending.zip"
        backup_contents.reserve_space(pending.parent, target.stat().st_size)
        with tempfile.NamedTemporaryFile(dir=pending.parent, prefix=".restore-", suffix=".zip", delete=False) as handle:
            staged = Path(handle.name)
        shutil.copyfile(target, staged)
        # Validate the bytes actually staged, not just the original pathname.
        staged_preview = preview_system_backup(str(staged), expected_hash=preview["sha256"])
        if staged_preview.get("code") == "BACKUP_CAPACITY":
            return {"ok": False, "prepared": False, "code": "BACKUP_CAPACITY",
                    "error": "Insufficient space to verify the staged archive"}
        if not staged_preview["ok"] or staged_preview["manifest"] != preview["manifest"]:
            return {"ok": False, "prepared": False, "error": "Backup changed during restore preparation"}
        try:
            staged_hash = preview["sha256"]
            safety = _verified_safety_backup(db, staged, staged_hash)
        except (SQLAlchemyError, sqlite3.DatabaseError, BadZipFile, KeyError) as exc:
            return _preparation_failed(exc)
        try:
            # Atomic create-if-absent: a double click or another worker cannot
            # replace an already prepared restore. No live database is replaced.
            os.link(staged, pending)
        except FileExistsError:
            return {"ok": False, "prepared": False, "code": "RESTORE_ALREADY_PENDING",
                    "error": "A restore is already pending; inspect it before preparing another",
                    "safety_backup": safety}
        except OSError as exc:
            # Some storage errors do not establish whether the link took effect.
            try:
                pending.lstat()
            except FileNotFoundError:
                return _preparation_failed(exc)
            except OSError:
                pass
            return _unconfirmed(pending, safety)
        try:
            staged.unlink()
            staged = None
            _sync_directory(pending.parent)
            pending_preview = preview_system_backup(str(pending), expected_hash=staged_hash)
            if (not pending_preview["ok"] or pending_preview["manifest"] != staged_preview["manifest"]
                    or _sha256(pending) != staged_hash):
                raise ValueError("Pending restore readback mismatch")
        except (OSError, ValueError, sqlite3.DatabaseError):
            # Publication may already have happened. Keep the candidate and
            # recovery backup: deleting or blindly retrying could destroy the
            # only useful evidence, or overwrite another worker's pending job.
            return _unconfirmed(pending, safety)
    except (OSError, ValueError) as exc:
        return _preparation_failed(exc)
    finally:
        if staged is not None:
            with suppress(OSError):
                staged.unlink(missing_ok=True)
    return {
        **preview,
        "prepared": True,
        "pending_archive": str(pending),
        "safety_backup": safety,
        "pending_sha256": staged_hash,
        "requires_container_stop": True,
        "next_step": "Container stoppen, Datenbank aus restore-pending.zip nach data/basswiesn.db ersetzen, Container starten, Migration/Healthcheck ausfuehren.",
    }
