"""Best-effort append-only JSONL log for private Raspberry Pi testing."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
import fcntl
import json
import logging
import os
from pathlib import Path
import stat
import time

from basswiesn.app.config import get_settings
from basswiesn.app.core.redaction import REDACTED, is_secret_field, redact_payload
from basswiesn.app.core.request_context import current_context


logger = logging.getLogger(__name__)
_LOCK_TIMEOUT_SECONDS = 0.25
_READ_ONLY = frozenset({"/info", "/now_playing", "/volume", "/getZone", "/presets", "/sources"})
_timed_reads: ContextVar[list[str] | None] = ContextVar("timed_read_log", default=None)


@contextmanager
def timed_read_log_batch() -> Iterator[None]:
    """Batch at most one snapshot of best-effort LAB telemetry, never the write ledger."""
    pending: list[str] = []
    token = _timed_reads.set(pending)
    try:
        yield
    finally:
        _timed_reads.reset(token)
        if pending:
            _append_lines("".join(pending))


def _sanitize(value: object, key: str = "") -> object:
    if is_secret_field(key):
        return REDACTED
    # Private operational logs retain addresses for diagnosis; exports anonymize.
    return redact_payload(value, anonymize_ips=False)


@contextmanager
def masterlog_lock(directory: Path) -> Iterator[None]:
    """Serialize listeners and archive cleanup on the local Linux filesystem."""
    # Each caller opens its own description, so flock excludes both threads and
    # processes. The log inode changes at rotation; the directory stays put.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                # Never stall a listener indefinitely or append without ownership.
                if time.monotonic() >= deadline:
                    raise TimeoutError("masterlog busy") from None
                time.sleep(0.002)
        yield
    finally:
        os.close(fd)


def _rotate_locked(path: Path, *, max_bytes: int, backup_count: int) -> bool:
    if max_bytes <= 0:
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError("unsafe masterlog")
    if info.st_size < max_bytes:
        return False
    count = max(1, int(backup_count))
    for index in range(count, 0, -1):
        source = path.with_name(f"{path.name}.{index}")
        target = path.with_name(f"{path.name}.{index + 1}")
        if index == count:
            target.unlink(missing_ok=True)
        elif source.exists():
            os.replace(source, target)
    os.replace(path, path.with_name(f"{path.name}.1"))
    return True


def rotate_masterlog(path: Path, *, max_bytes: int, backup_count: int) -> bool:
    """Rotate a full log under the same ownership as automatic writers."""
    try:
        if max_bytes <= 0 or not path.exists():
            return False
        with masterlog_lock(path.parent):
            return _rotate_locked(path, max_bytes=max_bytes, backup_count=backup_count)
    except OSError as exc:
        logger.warning("Could not rotate BASSWIESN masterlog (%s)", type(exc).__name__)
        return False


def write_masterlog(event: str, **fields: object) -> None:
    """Append one sanitized JSON event; logging failure never breaks the app."""

    try:
        settings = get_settings()
        if not settings.masterlog_enabled:
            return
        sanitized = _sanitize(fields)
        if not isinstance(sanitized, dict):
            raise TypeError("invalid log fields")
        record = {
            "ts": datetime.now(UTC).isoformat(),
            "event": event,
            **sanitized,
            **current_context(),
        }
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        pending = _timed_reads.get()
        if pending is not None:
            # A synchronous SD-card barrier per XML read competes with the
            # short provider deadline. Keep original event times and order.
            # Even GET /standby is a write; only exact successful reads wait.
            if (event == "device_interaction" and fields.get("request_purpose") == "airplay_pilot"
                    and fields.get("trigger") == "explicit_airplay_test"
                    and fields.get("method") == "GET" and fields.get("endpoint") in _READ_ONLY
                    and fields.get("result") == "ok" and fields.get("status_code") == 200
                    and len(pending) < 5 and len(line) <= 4096):
                pending.append(line)
                return
            line = "".join(pending) + line
            pending.clear()
        _append_lines(line)
    except Exception as exc:
        logger.warning("Could not encode BASSWIESN masterlog (%s)", type(exc).__name__)


def _append_lines(line: str) -> None:
    try:
        settings = get_settings()
        path = Path(settings.data_dir) / "logs" / "master.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with masterlog_lock(path.parent):
            _rotate_locked(
                path,
                max_bytes=max(0, int(getattr(settings, "masterlog_max_mb", 50))) * 1024 * 1024,
                backup_count=max(1, int(getattr(settings, "masterlog_backup_count", 5))),
            )
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(path, flags, 0o600), "a", encoding="utf-8") as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise OSError("unsafe masterlog")
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
    except Exception as exc:
        # Configuration and serialization can fail as well as filesystem I/O.
        # Even the fallback must not interpolate a secret-bearing exception.
        logger.warning("Could not write BASSWIESN masterlog (%s)", type(exc).__name__)
