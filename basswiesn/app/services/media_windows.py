"""Validate ordered HLS snapshots for a finite recording or a sliding live edge.

No URL acquisition or I/O. Only a finite recording can supply a WindowPlan.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from basswiesn.app.services.media_playlist import (
    Segment,
    WindowError as InvalidManifest,
    parse_window,
)

MAX_WINDOWS = 32
MAX_SEGMENTS = 100
MAX_DURATION_US = 600_000_000
_MAX_IDLE = 3

ErrorCode = Literal[
    "WINDOW_INVALID", "WINDOW_LIMIT", "WINDOW_AFTER_END", "WINDOW_INCOMPLETE",
    "WINDOW_STALLED", "WINDOW_GAP", "WINDOW_CONFLICT", "WINDOW_REWIND",
]


class WindowError(ValueError):
    def __init__(self, code: ErrorCode) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class WindowPlan:
    names: tuple[str, ...]
    duration_us: int
    windows: int
    repeated_segments: int
    unchanged_windows: int


class _Sequence:
    def __init__(self, *, rolling: bool) -> None:
        self._rolling = rolling
        self._first = self._last = self._target = 0
        self._segments: tuple[Segment, ...] = ()
        self._idle = self._unchanged = self._repeated = 0
        self._windows = self._duration = 0
        self._error: ErrorCode | None = None
        self._ended = False

    @property
    def ended(self) -> bool:
        return self._ended

    @property
    def target_seconds(self) -> int:
        return self._target

    def push(self, manifest: bytes) -> tuple[Segment, ...]:
        """Emit only unseen segments, after validating the entire window."""
        if self._error:
            raise WindowError(self._error)
        try:
            return self._accept(manifest)
        except WindowError as exc:
            self._error = exc.code
            raise

    def _accept(self, manifest: bytes) -> tuple[Segment, ...]:
        if self._ended:
            raise WindowError("WINDOW_AFTER_END")
        if not self._rolling and self._windows >= MAX_WINDOWS:
            raise WindowError("WINDOW_LIMIT")
        try:
            window = parse_window(manifest)
        except InvalidManifest:
            raise WindowError("WINDOW_INVALID") from None
        first = self._first if self._windows else window.sequence
        start = window.sequence - first
        if self._windows and window.target_seconds != self._target:
            raise WindowError("WINDOW_CONFLICT")
        if window.sequence < self._last or start + len(window.segments) < len(self._segments):
            raise WindowError("WINDOW_REWIND")
        if start > len(self._segments):
            raise WindowError("WINDOW_GAP")
        overlap = len(self._segments) - start
        if self._segments[start:] != window.segments[:overlap]:
            raise WindowError("WINDOW_CONFLICT")
        fresh = window.segments[overlap:]
        names = {s.name.lower() for s in fresh}
        if any(s.name.lower() in names for s in self._segments):
            raise WindowError("WINDOW_CONFLICT")
        idle = self._idle + 1 if not fresh and not window.ended else 0
        if idle > _MAX_IDLE:
            raise WindowError("WINDOW_STALLED")
        if not self._rolling:
            duration = self._duration + sum(s.duration_us for s in fresh)
            if len(self._segments) + len(fresh) > MAX_SEGMENTS or duration > MAX_DURATION_US:
                raise WindowError("WINDOW_LIMIT")
            # Only an accepted recording needs lifetime counters.
            if idle and window.sequence == self._last:
                self._unchanged += 1
            self._duration = duration
            self._repeated += overlap
        self._idle = idle
        # A non-rewinding successor can overlap at most the last parsed
        # window. Keep that entire suffix; eviction never resets the cursor.
        self._segments = (self._segments + fresh)[-MAX_SEGMENTS:]
        self._first = window.sequence + len(window.segments) - len(self._segments)
        self._last, self._target = window.sequence, window.target_seconds
        self._windows += 1
        self._ended = window.ended
        return fresh

    def _verify_end(self) -> None:
        if self._error:
            raise WindowError(self._error)
        if not self._ended or self._windows < 2:
            raise WindowError("WINDOW_INCOMPLETE")


class WindowTracker(_Sequence):
    """Track one recording only. A rejected snapshot is terminal, never skipped."""

    def __init__(self) -> None:
        super().__init__(rolling=False)

    def snapshot(self) -> WindowPlan:
        """Counters include accepted snapshots only; this is not proof of EOF."""
        return WindowPlan(tuple(s.name for s in self._segments), self._duration,
                          self._windows, self._repeated, self._unchanged)

    def finish(self) -> WindowPlan:
        self._verify_end()
        return self.snapshot()


class RollingWindowTracker(_Sequence):
    """Track one live source until ENDLIST or failure, without recording it.

    A sequence number can never be replayed. A name from outside the last
    100 accepted sequences may be recycled at a new number, so callers must
    never use the basename alone as a media cache key.
    """

    def __init__(self) -> None:
        super().__init__(rolling=True)

    @property
    def retained_segments(self) -> int:
        return len(self._segments)

    def finish(self) -> None:
        self._verify_end()


def plan_windows(manifests: Iterable[bytes]) -> WindowPlan:
    """Validate a finite recording before any segment or output is opened."""
    tracker = WindowTracker()
    for data in manifests:
        tracker.push(data)
    return tracker.finish()
