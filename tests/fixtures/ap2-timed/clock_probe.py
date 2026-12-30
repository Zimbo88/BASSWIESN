"""Passive fixture-only observation of the pinned NQPTP SMI v11 Linux ABI.

Layout: mikebrady/nqptp @ ab8fb674, nqptp-shm-structures.h.
No clock IDs, addresses, raw offsets or shared memory leave this process.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
import struct
import time
from typing import Protocol


class SharedPath(Protocol):
    @property
    def path(self) -> Path: ...
    @property
    def device(self) -> int: ...
    @property
    def inode(self) -> int: ...


_RECORD = struct.Struct('<5Q')
_VERSION = (11).to_bytes(2, 'little')
_SIZE = 8 + 2 * _RECORD.size


def sample(owned: SharedPath) -> tuple[int, int, int] | None:
    fd = os.open(owned.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size != _SIZE
                or (info.st_dev, info.st_ino) != (owned.device, owned.inode)):
            raise RuntimeError('CLOCK_OWNERSHIP_CHANGED')
        # The writer updates primary then secondary. Ordered reads reject a
        # sample overlapping a publication rather than accepting a torn tuple.
        for _ in range(3):
            if os.pread(fd, 2, 0) != _VERSION:
                raise RuntimeError('CLOCK_VERSION_CHANGED')
            raw = os.pread(fd, _RECORD.size, 8)
            if not (len(raw) == _RECORD.size and raw == os.pread(fd, _RECORD.size, 48)
                    == os.pread(fd, _RECORD.size, 8) and os.pread(fd, 2, 0) == _VERSION):
                continue
            source, instant, offset, _, start = _RECORD.unpack(raw)
            now = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
            if source and 0 < start <= instant <= now and now - instant <= 1_000_000_000:
                return source, instant, offset
            break
        return None
    finally:
        os.close(fd)


@dataclass
class GroupClock:
    last: tuple[int, int] | None = None
    source: int | None = field(default=None, repr=False)
    advances: int = 0
    max_difference_ns: int = 0
    unavailable: int = 0
    _last_progress_ns: int | None = None
    _pause_started_ns: int | None = None
    _resume_required: bool = False
    _stalled: bool = False

    def observe(self, paths: list[SharedPath], *, paused: bool = False) -> None:
        if len(paths) != 2 or paths[0].inode == paths[1].inode:
            raise RuntimeError('TWO_INDEPENDENT_CLOCK_RECORDS_REQUIRED')
        # Only sampled while both rooms are released. Allow a short gap
        # around first publication/teardown, not a frozen SMI after startup.
        now = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
        if self._last_progress_ns is None:
            self._last_progress_ns = now
        if self._pause_started_ns is not None:
            if now - self._pause_started_ns > 12_500_000_000:
                self._stalled = True
            if not paused:
                self._pause_started_ns = None
                self._last_progress_ns = now
        elif now - self._last_progress_ns > 2_500_000_000:
            self._stalled = True
        if self._stalled:
            raise RuntimeError('CLOCK_STALLED')
        if paused and self._pause_started_ns is None:
            self._pause_started_ns = now
            self._resume_required = True
        a, b = sample(paths[0]), sample(paths[1])
        if a is None or b is None:
            self.unavailable += 1
            return
        if a[0] != b[0] or self.source not in (None, a[0]):
            raise RuntimeError('CLOCK_SOURCE_CHANGED')
        self.source = a[0]
        current = (a[1], b[1])
        if self.last is not None:
            if current[0] < self.last[0] or current[1] < self.last[1]:
                raise RuntimeError('CLOCK_WENT_BACKWARDS')
            if current[0] == self.last[0] or current[1] == self.last[1]:
                return
            self.advances += 1
            if not paused:
                self._resume_required = False
        self._last_progress_ns = now
        self.last = current
        delta = (a[2] - b[2] + (1 << 63)) % (1 << 64) - (1 << 63)
        self.max_difference_ns = max(self.max_difference_ns, abs(delta))

    def report(self) -> dict[str, int | bool]:
        advancing = self.advances >= 3 and not self._stalled and not self._resume_required
        return {'same_advancing_source': advancing, 'advances': self.advances,
                'max_offset_delta_ns': self.max_difference_ns, 'unavailable': self.unavailable}
