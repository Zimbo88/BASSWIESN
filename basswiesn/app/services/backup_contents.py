"""Disk-backed, bounded verification of local v1 system archives."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import Any, BinaryIO
from zipfile import ZipFile

from basswiesn.app.services.archive_security import UnsafeArchive, validate_archive_members
from basswiesn.app.services.backup_manifest import SYSTEM_BACKUP_COMPONENTS, validate_system_manifest

MIB = 1024 * 1024
UNREGISTERED_LIMIT = 128 * MIB
LOCAL_DATABASE_LIMIT = 2 * 1024 * MIB
METADATA_LIMIT = MIB
RESERVE_BYTES = 128 * MIB
CHUNK = MIB


class BackupCapacityError(ValueError):
    """The operation cannot complete without risking the server's free space."""


def reserve_space(root: Path, amount: int) -> None:
    if shutil.disk_usage(root).free < amount + RESERVE_BYTES:
        raise BackupCapacityError("Not enough space for a verified local backup")


def check_snapshot_size(size: int) -> None:
    if not 0 < size <= LOCAL_DATABASE_LIMIT:
        raise BackupCapacityError("SQLite snapshot exceeds the local backup size limit")


def digest_stream(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(CHUNK), b""):
        digest.update(block)
    return digest.hexdigest()


def _copy_database(archive: ZipFile, path: Path) -> str:
    size = archive.getinfo("database.sqlite").file_size
    check_snapshot_size(size)
    reserve_space(path.parent, size)
    digest = hashlib.sha256()
    remaining = size
    with archive.open("database.sqlite") as src, path.open("xb") as dst:
        while remaining:
            block = src.read(min(CHUNK, remaining))
            if not block:
                raise UnsafeArchive("incomplete database")
            dst.write(block)
            digest.update(block)
            remaining -= len(block)
        if src.read(1):
            raise UnsafeArchive("database size mismatch")
    return digest.hexdigest()


def _known_backup(archive_hash: str, size: int) -> bool:
    # Only the server's own receipt can identify a large backup. A filename,
    # client-supplied digest or self-consistent manifest is not a receipt.
    from basswiesn.app import db
    from basswiesn.app.repositories.diagnostics import DiagnosticsRepository

    with db.SessionLocal() as session:
        return DiagnosticsRepository(session).has_backup_receipt(archive_hash, size)


def _private_receipt(directory: Path, digest: str, size: int) -> bool:
    """A stopped restore rewinds SQLite, including its SystemBackup journal."""
    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            return False
        fd = os.open(directory / digest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            return (
                stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o600
                and handle.read(128) == f"v1 {digest} {size}\n".encode("ascii")
            )
    except OSError:
        return False


def persist_large_receipt(directory: Path, path: Path, digest: str) -> None:
    """Keep local evidence separate from imported ZIPs and the replaceable DB."""
    with ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) <= UNREGISTERED_LIMIT:
            return
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    else:
        directory.chmod(0o700, follow_symlinks=False)  # Strip inherited setgid on a new directory.
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise OSError("Backup journal is not private")
    size = path.stat().st_size
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(f"v1 {digest} {size}\n".encode("ascii"))
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(directory / digest)
        finally:
            temporary.unlink(missing_ok=True)
    for parent in (directory, directory.parent):
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    if not _private_receipt(directory, digest, size):
        raise OSError("Backup journal readback failed")


def read_components(
    path: Path, destination: Path, *, expected_hash: str | None, receipt_dir: Path,
) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        if before.st_size > LOCAL_DATABASE_LIMIT + 16 * MIB:
            raise UnsafeArchive("archive too large")
        digest = digest_stream(source)
        if expected_hash is not None and digest != expected_hash:
            raise UnsafeArchive("archive changed")
        with ZipFile(source) as archive:
            members = archive.infolist()
            names = validate_archive_members(members, max_entries=3,
                                              max_uncompressed_bytes=LOCAL_DATABASE_LIMIT + 2 * METADATA_LIMIT)
            if set(names) != SYSTEM_BACKUP_COMPONENTS | {"manifest.json"}:
                raise UnsafeArchive("unexpected backup layout")
            if sum(item.file_size for item in members) > UNREGISTERED_LIMIT:
                # The independent receipt must also work during SQLite lock
                # contention or when a stopped restore rewound its journal.
                if (expected_hash is None and not _private_receipt(receipt_dir, digest, before.st_size)
                        and not _known_backup(digest, before.st_size)):
                    raise UnsafeArchive("unregistered large archive")
                if archive.getinfo("settings.json").file_size > METADATA_LIMIT:
                    raise UnsafeArchive("oversized metadata")
            if archive.getinfo("manifest.json").file_size > METADATA_LIMIT:
                raise UnsafeArchive("oversized manifest")
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            expected = validate_system_manifest(manifest)
            settings = archive.read("settings.json")
            actual = {"settings.json": hashlib.sha256(settings).hexdigest(),
                      "database.sqlite": _copy_database(archive, destination)}
            checks = [{"path": name, "ok": actual[name] == value, "sha256": actual[name]}
                      for name, value in expected.items()]
            if all(item["ok"] for item in checks) and not isinstance(json.loads(settings), dict):
                raise UnsafeArchive("invalid settings")
        after = os.fstat(source.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise UnsafeArchive("archive changed during verification")
    return manifest, checks, digest
