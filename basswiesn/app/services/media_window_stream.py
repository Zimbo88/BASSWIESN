"""Pull-based HLS packet sources with injected readers, never a URL client."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from functools import partial
from time import monotonic
from typing import Literal

from basswiesn.app.services.media_playlist import Segment
from basswiesn.app.services.media_transcode import TranscodeError, validate_ts_segment
from basswiesn.app.services.media_windows import RollingWindowTracker, WindowError, WindowTracker

_MAX_SEGMENT_BYTES = 8 * 1024 * 1024
_MAX_INPUT_BYTES = 128 * 1024 * 1024
_READ_TIMEOUT = 3.0
State = Literal["IDLE", "RUNNING", "COMPLETE", "INTERRUPTED", "FAILED"]


class InputFailure(RuntimeError):
    """Report only a fixed failure code, never local source details."""


def _entry_tail(segments: tuple[Segment, ...], target: int) -> tuple[Segment, ...]:
    """Start roughly three target durations behind live, at a segment boundary."""
    remaining = 3 * target * 1_000_000
    for index in reversed(range(len(segments))):
        remaining -= segments[index].duration_us
        if remaining <= 0:
            return segments[index:]
    return segments


class _PacketSource:
    """One consumer drives the stream. No background task survives unsubscribe.

    Both readers must be trusted, bounded and side effect free. A retry is
    possible only for an entire read that has not yielded any bytes yet.
    """

    _tracker_type: type[WindowTracker] | type[RollingWindowTracker]

    def __init__(
        self, read_window: Callable[[], Awaitable[bytes]], read_segment: Callable[[str], Awaitable[bytes]],
        *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._window = read_window
        self._segment = read_segment
        self._sleep = sleep
        self._state: State = "IDLE"
        self._retries = 0

    @property
    def state(self) -> State:
        return self._state

    @property
    def retries(self) -> int:
        return self._retries

    async def _read(self, reader: Callable[[], Awaitable[bytes]]) -> bytes:
        try:
            async with asyncio.timeout(_READ_TIMEOUT):
                return await reader()
        except TimeoutError:
            pass
        except Exception:
            raise InputFailure("READ_FAILED") from None
        self._retries += 1
        await self._sleep(0.5)
        try:
            async with asyncio.timeout(_READ_TIMEOUT):
                return await reader()
        except TimeoutError:
            raise InputFailure("READ_TIMEOUT") from None
        except Exception:
            raise InputFailure("READ_FAILED") from None

    async def packets(self) -> AsyncGenerator[bytes, None]:
        if self._state != "IDLE":
            raise InputFailure("ALREADY_USED")
        self._state = "RUNNING"
        tracker = self._tracker_type()
        live = isinstance(tracker, RollingWindowTracker)
        joining = live
        total = 0
        try:
            while True:
                started = monotonic()
                fresh = tracker.push(await self._read(self._window))
                if tracker.ended:
                    tracker.finish()
                if tracker.target_seconds > 3:
                    raise InputFailure("TARGET_TOO_LONG")
                if joining:
                    # The complete window is tracked even though its old
                    # prefix is not fetched. Only the initial join may skip.
                    fresh = _entry_tail(fresh, tracker.target_seconds)
                    joining = False
                if live:
                    total = 0
                for segment in fresh:
                    block = await self._read(partial(self._segment, segment.name))
                    if type(block) is not bytes or len(block) > _MAX_SEGMENT_BYTES:
                        raise InputFailure("SEGMENT_INVALID")
                    total += len(block)
                    if total > _MAX_INPUT_BYTES:
                        raise InputFailure("INPUT_LIMIT")
                    validate_ts_segment(block)
                    for offset in range(0, len(block), 65536):
                        yield block[offset:offset + 65536]
                    del block
                if tracker.ended:
                    self._state = "COMPLETE"
                    break
                # No speculative reads beyond the consumer. Repeated windows
                # have a separate stall limit even when every read succeeds.
                delay = tracker.target_seconds * (1.0 if fresh else 0.5)
                if live:
                    # Count download time and downstream backpressure towards
                    # this interval, otherwise every refresh adds latency.
                    delay = max(0.0, started + delay - monotonic())
                await self._sleep(delay)
        except (InputFailure, WindowError, TranscodeError):
            self._state = "FAILED"
            raise
        finally:
            if self._state == "RUNNING":
                self._state = "INTERRUPTED"


class WindowStream(_PacketSource):
    """Finite rehearsal: play all segments with session-wide recording limits."""

    _tracker_type = WindowTracker


class RollingWindowStream(_PacketSource):
    """Continuous input for one explicitly approved source.

    Each refresh still has the parser's bounds, an 8 MiB per-segment cap
    and a 128 MiB input budget. A reader must enforce its own byte limits
    before buffering, origin policy and timeouts. Close packets() on exit.
    No worker polls after the consumer leaves.
    """

    _tracker_type = RollingWindowTracker
