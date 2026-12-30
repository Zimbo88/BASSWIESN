"""Read-only, bounded storage observations, independent of cleanup eligibility."""

import os
from pathlib import Path
import shutil
import stat
from typing import Literal, TypedDict

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

MIB = 1024 * 1024
ENTRY_LIMIT = 4096


class Capacity(TypedDict):
    status: Literal["ok", "warning", "critical", "unknown"]
    free_bytes: int | None
    total_bytes: int | None


class Pressure(Capacity):
    db_bytes: int | None
    wal_bytes: int | None
    migration_bytes: int | None
    areas: dict[str, int]
    partial: bool


def capacity(root: Path) -> Capacity:
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        return {"status": "unknown", "free_bytes": None, "total_bytes": None}
    return {
        "status": "critical" if usage.free < 128 * MIB else "warning" if usage.free < 512 * MIB else "ok",
        "free_bytes": usage.free,
        "total_bytes": usage.total,
    }


def regular_size(path: Path, *, optional: bool = False) -> int | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return 0 if optional else None
    except OSError:
        return None
    return info.st_size if stat.S_ISREG(info.st_mode) else None


def _area(directory: Path) -> tuple[int, bool]:
    # Never recursively walk user data or return filenames. Unknown entries
    # mean the measured total is a lower bound, not an empty directory.
    total, partial = 0, False
    try:
        # Keep the directory we checked, even if it is replaced during a scan.
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return 0, False
    except OSError:
        return 0, True
    try:
        with os.scandir(descriptor) as entries:
            for index, entry in enumerate(entries):
                if index >= ENTRY_LIMIT:
                    return total, True
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    total += info.st_size
                else:
                    partial = True
    except OSError:
        partial = True
    finally:
        os.close(descriptor)
    return total, partial


def storage_pressure(root: Path, url: str) -> Pressure:
    disk = capacity(root)
    areas: dict[str, int] = {}
    partial = disk["status"] == "unknown"
    for name in ("logs", "diagnostics", "support", "tmp"):
        areas[name], incomplete = _area(root / name)
        partial |= incomplete
    db = wal = migrations = None
    try:
        source = make_url(url)
        if source.get_backend_name() == "sqlite" and source.database not in (None, "", ":memory:"):
            path = Path(str(source.database))
            db = regular_size(path)
            if db is not None:
                wal = regular_size(path.with_name(path.name + "-wal"), optional=True)
                # guarded_migration keeps snapshots and its journal next to
                # the database, outside the directories eligible for cleanup.
                measured, incomplete = _area(path.with_name(path.name + ".migration-state"))
                if not incomplete:
                    migrations = measured
    except (ArgumentError, ValueError):
        pass
    return {**disk, "db_bytes": db, "wal_bytes": wal, "migration_bytes": migrations,
            "areas": areas, "partial": partial or db is None or wal is None or migrations is None}
