"""Short-lived, one-way LAB display; never grants permission to start a trial."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
from typing import Any

DISPLAY = Path("/run/basswiesn-airplay")
_FILE = "timed.json"
_WAITING = {"WAITING", "STREAMING"}
_REASONS = frozenset("AIRPLAY_TIMED_PREFLIGHT_" + key for key in (
    "NATIVE_AIRPLAY", "REQUIRES_STANDBY", "REQUIRES_STANDALONE", "REQUIRES_UNMUTED",
))
_CODES = {
    "PREPARING": {""}, "WAITING": {""}, "STREAMING": {""}, "FINISHED": {""},
    "REVIEW": {"TRIAL_FAILED"}, "REJECTED": {*_REASONS, "NO_AUDIO", "PARTIAL", "TRIAL_FAILED"},
}


def _empty(state: str = "OFFLINE") -> dict[str, Any]:
    return dict(ok=True, state=state, names=[], seconds_left=0, total=0, released=0, code="")


def _validate(row: dict[str, Any]) -> None:
    if set(row) != {"state", "names", "total", "released", "code", "issued", "deadline"}:
        raise ValueError("unexpected timed display fields")
    state, names, count = row["state"], row["names"], row["total"]
    if (state not in _CODES or row["code"] not in _CODES[state]
            or type(count) is not int or count not in (1, 2)
            or type(row["released"]) is not int or not 0 <= row["released"] <= count
            or not isinstance(names, list) or len(names) != (count if state in _WAITING else 0)
            or any(not isinstance(s, str) or not re.fullmatch(r"AP2 [^\x00-\x1f\x7f%]+ Test [a-f0-9]{6}", s)
                   or len(s.encode()) > 50 for s in names)
            or len(set(names)) != len(names) or len({s[-6:] for s in names}) > 1
            or ((state == "STREAMING") != (row["released"] > 0))
            or any(type(row[k]) is not int for k in ("deadline", "issued"))
            or not 0 < row["deadline"] - row["issued"] <= (90 if state == "WAITING" else 180)):
        raise ValueError("invalid timed display")


def _directory(root: Path) -> int:
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    info = os.fstat(fd)
    if info.st_uid != 0 or info.st_mode & 0o022:
        os.close(fd)
        raise PermissionError("host display must be administrator-owned")
    return fd


def read_status() -> dict[str, Any]:
    """Fail closed on stale, malformed, redirected or absent host reports."""
    try:
        folder = _directory(DISPLAY)
        try:
            fd = os.open(_FILE, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_nlink != 1
                        or info.st_mode & 0o022 or not 0 < info.st_size <= 1024):
                    return _empty()
                row = json.loads(os.read(fd, 1025))
            finally:
                os.close(fd)
        finally:
            os.close(folder)
        _validate(row)
        issued, deadline = row.pop("issued"), row.pop("deadline")
        now = time.time()
        if now < issued or now >= deadline or (row["state"] in _WAITING and deadline - now < 1):
            return _empty("EXPIRED")
        return {"ok": True, **row, "seconds_left": int(deadline - now) if row["state"] in _WAITING else 0}
    except (OSError, ValueError, TypeError, RecursionError, KeyError, AttributeError):
        return _empty()


def _write(row: dict[str, Any]) -> None:
    _validate(row)
    data = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()
    folder = _directory(DISPLAY)
    try:
        tmp = ".trial-" + secrets.token_hex(12)
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(data)
                out.flush()
                os.fchmod(out.fileno(), 0o640)
                os.fchown(out.fileno(), 0, 10001)
            os.replace(tmp, _FILE, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            os.unlink(tmp, dir_fd=folder)
            raise
    finally:
        os.close(folder)


def rejection(row: dict[str, Any], exit_code: int) -> str:
    """Only explicit, pre-launch, clean rejection proves that no rollback is due."""
    code = row.get("error_code")
    if (type(exit_code) is int and exit_code == 1 and row.get("status") == "TRIAL_FAILED"
            and set(row) == {"status", "stage", "reason", "error_code", "radio_writes",
                             "audible_audio_verified", "cleanup"}
            and row.get("stage") == "STAGE_RUNTIME" and row.get("reason") == "PREFLIGHT_REJECTED"
            and type(row.get("radio_writes")) is int and row["radio_writes"] == 0
            and row.get("cleanup") == "VERIFIED" and row.get("audible_audio_verified") is False
            and isinstance(code, str) and code in _REASONS):
        return code
    return ""


class TrialDisplay:
    """Project a single operator-confirmed trial. Never persist the private receipt."""

    def __init__(self, names: list[str]) -> None:
        self.names = list(names)
        self.selection_end = self.trial_end = 0
        self.ended = False

    def _emit(self, state: str, until: int, code: str = "", released: int = 0) -> None:
        issued = int(time.time())
        if until <= issued:
            return
        _write(dict(state=state, names=self.names if state in _WAITING else [], total=len(self.names),
                    released=released, code=code, issued=issued, deadline=until))

    def observe(self, row: dict[str, Any]) -> None:
        if self.ended:
            return
        now = int(time.time())
        status = row.get("status")
        if status == "PREPARE" and not self.trial_end:
            self._emit("PREPARING", now + 120)
        elif status == "READY_FOR_IPHONE" and not self.trial_end:
            window, length = row.get("select_within_seconds"), row.get("configured_trial_seconds")
            if (type(window) is not int or not 1 <= window <= 90
                    or isinstance(length, bool) or not isinstance(length, (int, float))
                    or not window <= length <= 180):
                raise ValueError("unexpected timed window")
            self.selection_end, self.trial_end = now + window, now + int(length)
            self._emit("WAITING", self.selection_end)
        elif status == "TRIAL_PROGRESS" and self.trial_end > now:
            rooms = row.get("rooms")
            if not isinstance(rooms, list) or len(rooms) != len(self.names) or not all(isinstance(r, dict) for r in rooms):
                raise ValueError("unexpected timed progress")
            released = sum(r.get("timed_output_released") is True
                           and r.get("radio_readback_verified") is True
                           and r.get("stage") == "STREAMING" for r in rooms)
            if released:
                self._emit("STREAMING", self.trial_end, released=released)
            elif any(r.get("producer_seen") is True for r in rooms):
                self._emit("PREPARING", self.trial_end)

    def finish(self, row: dict[str, Any], exit_code: int) -> str:
        self.ended = True
        status = row.get("status")
        code = rejection(row, exit_code)
        state = "REJECTED"
        if not code:
            clean = type(exit_code) is int and row.get("cleanup") == row.get("restore") == "VERIFIED"
            if clean and exit_code == 0 and status == "TRIAL_FINISHED":
                state = "FINISHED"
            elif clean and exit_code == 1 and status in ("TRIAL_NO_AUDIO_RELEASE", "TRIAL_PARTIAL"):
                code = "PARTIAL" if status == "TRIAL_PARTIAL" else "NO_AUDIO"
            else:
                state, code = "REVIEW", "TRIAL_FAILED"
        self._emit(state, int(time.time()) + 180, code)
        return state
