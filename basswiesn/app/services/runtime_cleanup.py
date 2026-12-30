"""Bounded cleanup for BASSWIESN-owned runtime artifacts."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

from basswiesn.app.core.masterlog import masterlog_lock
from basswiesn.app.services.storage_pressure import ENTRY_LIMIT


@dataclass(frozen=True)
class CleanupCandidate:
    path: Path
    size_bytes: int
    action: str
    identity: tuple[int, int, int]


def _identity(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_dev, info.st_ino, info.st_ctime_ns


_KNOWN_PATTERNS = {
    "logs": re.compile(r"^master\.log\.\d+$"),
    "diagnostics": re.compile(r"^basswiesn-diagnostic-[A-Za-z0-9_.-]+\.zip$"),
    "support": re.compile(r"^basswiesn-support-[A-Za-z0-9_.-]+\.zip$"),
}


def plan_runtime_cleanup(data_dir: Path, *, max_bytes_by_area: dict[str, int] | None = None) -> list[CleanupCandidate]:
    """Plan deletions only for known, regular files below known directories."""

    limits = max_bytes_by_area or {}
    candidates: list[CleanupCandidate] = []
    for area, pattern in _KNOWN_PATTERNS.items():
        directory = Path(data_dir) / area
        try:
            directory_info = directory.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(directory_info.st_mode):
            continue
        files = []
        with os.scandir(directory) as entries:
            for index, entry in enumerate(entries):
                if index >= ENTRY_LIMIT:
                    # A partial inventory cannot establish the oldest files.
                    raise OverflowError("runtime inventory exceeds scan budget")
                if pattern.fullmatch(entry.name):
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                        files.append((directory / entry.name, info))
        limit = max(0, int(limits.get(area, 0)))
        total = sum(info.st_size for _, info in files)
        # Coarse timestamps can tie. Rotation numbers increase with age:
        # master.log.10 is older than .2 and .1, regardless of lexical order.
        ordered = sorted(files, key=lambda item: (
            item[1].st_mtime_ns, -int(item[0].suffix[1:]) if area == "logs" else 0, item[0].name,
        ))
        for path, info in ordered:
            if limit <= 0 or total <= limit:
                break
            candidates.append(CleanupCandidate(path, info.st_size, "quota", _identity(info)))
            total -= info.st_size
    return candidates


def run_runtime_cleanup(
    data_dir: Path, *, max_bytes_by_area: dict[str, int] | None = None, dry_run: bool = True
) -> dict[str, object]:
    try:
        planned = plan_runtime_cleanup(data_dir, max_bytes_by_area=max_bytes_by_area)
    except (OSError, OverflowError) as exc:
        return {"dry_run": dry_run, "planned": [], "deleted": 0,
                "errors": [{"error": type(exc).__name__}]}
    deleted = 0
    errors: list[dict[str, str]] = []

    def remove_unchanged(items: list[CleanupCandidate]) -> None:
        nonlocal deleted
        for item in items:
            try:
                # A fresh archive can occupy the same name after rotation.
                info = item.path.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != item.size_bytes
                        or _identity(info) != item.identity):
                    errors.append({"path": str(item.path), "error": "CandidateChanged"})
                    continue
                item.path.unlink()
                deleted += 1
            except OSError as exc:
                errors.append({"path": str(item.path), "error": type(exc).__name__})

    if not dry_run:
        log_dir = Path(data_dir) / "logs"
        archives = [item for item in planned if item.path.parent == log_dir]
        if archives:
            try:
                with masterlog_lock(log_dir):
                    remove_unchanged(archives)
            except OSError as exc:
                errors.append({"path": str(log_dir), "error": type(exc).__name__})
        remove_unchanged([item for item in planned if item.path.parent != log_dir])
    return {
        "dry_run": dry_run,
        "planned": [{"path": str(item.path), "size_bytes": item.size_bytes, "action": item.action} for item in planned],
        "deleted": deleted,
        "errors": errors,
    }
