"""Bounded offline compaction. Never edit, rename or install a live database."""

from __future__ import annotations

from contextlib import closing, nullcontext
import hashlib
from itertools import zip_longest
import os
from pathlib import Path
import sqlite3
import time
from typing import BinaryIO

from basswiesn.cli_contract import Check, OfflineError, Report
from basswiesn.cli_schema import schema_compatible
from basswiesn.cli_storage import checked_snapshot, private_artifact, require_core

_MAX_BYTES = 16 * 1024**3
_SQL_SECONDS = 1800


def _check_integrity(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
        raise OfflineError("storage.integrity", "SQLite integrity check failed.", "Keep the original and inspect a separate backup.")


def _schema(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
    ).fetchall()


def _verify_rows(original: sqlite3.Connection, copy: sqlite3.Connection) -> int:
    # VACUUM may reassign implicit rowids. Check actual rowids and every
    # value as a stream, not just row counts or the destination file hash.
    mismatch = OfflineError("storage.mismatch", "The copy differs from its source.", "Review schema and row identities; no copy was published.")
    schema = _schema(original)
    if schema != _schema(copy):
        raise mismatch
    for pragma in ("user_version", "application_id", "encoding"):
        query = f"PRAGMA {pragma}"
        if original.execute(query).fetchone() != copy.execute(query).fetchone():
            raise mismatch
    checked = 0
    for kind, name, _, _ in schema:
        if kind != "table":
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        query = f"SELECT _rowid_, * FROM {quoted} ORDER BY _rowid_"
        for left, right in zip_longest(original.execute(query), copy.execute(query)):
            if left != right:
                raise mismatch
        checked += 1
    return checked


def _compact(db: sqlite3.Connection, staged: BinaryIO, report: Report) -> None:
    fd = staged.fileno()
    destination = f"/proc/self/fd/{fd}"
    if not schema_compatible(db):
        raise OfflineError("storage.schema", "A current application schema is required.", "Use the matching version and a separate verified backup.")
    _check_integrity(db)
    # The source always stays mode=ro&immutable=1 at the SQLite VFS.
    # query_only additionally forbids the *destination* write for VACUUM INTO.
    db.execute("PRAGMA query_only=OFF")
    try:
        db.execute("VACUUM INTO ?", (destination,))
    finally:
        db.execute("PRAGMA query_only=ON")
    os.fsync(fd)
    size = os.fstat(fd).st_size
    if not size or size > _MAX_BYTES:
        raise OfflineError("storage.size", "Unexpected compact database size.", "Check the offline source and destination filesystem.")
    with closing(sqlite3.connect(f"file:{destination}?mode=ro&immutable=1", uri=True)) as copy:
        deadline = time.monotonic() + _SQL_SECONDS
        copy.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        copy.row_factory = sqlite3.Row
        copy.execute("PRAGMA trusted_schema=OFF")
        copy.execute("PRAGMA query_only=ON")
        _check_integrity(copy)
        tables = _verify_rows(db, copy)
    staged.seek(0)
    digest = hashlib.sha256()
    for chunk in iter(lambda: staged.read(1024 * 1024), b""):
        digest.update(chunk)
    report.data.update(
        copy_created=True,
        copy_bytes=size,
        copy_sha256=digest.hexdigest(),
        verified_tables=tables,
        contains_sensitive_database=True,
    )


def storage(source: Path, output: Path | None) -> Report:
    if output is not None and (output.suffix != ".sqlite" or output.absolute() == source.absolute()):
        raise OfflineError("storage.destination", "Use a new .sqlite destination, never a database sidecar.", "Provide a new name in an owned 0700 directory.")
    if output is not None:
        _check_output_sidecars(output)
    report = Report("storage")
    # Only publish the retained private inode AFTER the final source identity
    # and journal checks. Any failure discards just our new staging file.
    with (private_artifact(output) if output else nullcontext()) as staged:
        with checked_snapshot(source, max_bytes=_MAX_BYTES, seconds=_SQL_SECONDS) as db:
            require_core(db)
            pages = int(db.execute("PRAGMA page_count").fetchone()[0])
            page_size = int(db.execute("PRAGMA page_size").fetchone()[0])
            unused = int(db.execute("PRAGMA freelist_count").fetchone()[0])
            required = 2 * (pages - unused) * page_size + 128 * 1024**2
            report.data.update(
                source_bytes=pages * page_size, reusable_bytes=unused * page_size,
                recommended_free_bytes=required, copy_created=False, installed=False,
            )
            if staged is not None:
                fs = os.fstatvfs(staged.fileno())
                if fs.f_bavail * fs.f_frsize < required:
                    raise OfflineError("storage.space", "Insufficient space for safe compaction.", "Check the storage plan and use a larger private volume.")
                _compact(db, staged, report)
        if output is not None:
            _check_output_sidecars(output)
    if output:
        report.checks.append(Check("storage.verified", "PASS", "Private SQLite copy verified. No installation or restore occurred."))
    else:
        report.checks.append(Check("storage.plan", "PASS", "Free pages can be reused by SQLite; this is not guaranteed filesystem savings."))
    return report


def _check_output_sidecars(output: Path) -> None:
    # Even a new filename can pick up an unrelated old WAL when first opened.
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            output.with_name(output.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise OfflineError("storage.sidecar", "The copy would have an existing SQLite sidecar.", "Use an unused filename; no journal was removed.")
