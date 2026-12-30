"""Accelerated media time; no files, network, decoder or audio devices."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager

import pytest

from basswiesn.app.services.media_fanout import SlowConsumer
from basswiesn.app.services.media_shared import SharedMP3

pytestmark = [pytest.mark.integration, pytest.mark.release, pytest.mark.slow]

# MPEG-1 Layer III stereo, 32 kHz, 128 kbit/s, no CRC or padding. Empty
# granules encode silence. The sequence number occupies unused ancillary
# bytes, so missing or replayed frames are distinguishable without a decoder.
FRAME_BYTES = 576
FRAME_SECONDS = 1152 / 32000
PER_HOUR = 100_000
TOTAL = 7 * PER_HOUR
JOIN = 6 * PER_HOUR + 1
RESET_EVERY = 32
ENTRY = JOIN + (-JOIN % RESET_EVERY)
EMPTY = b"\xff\xfb\x98\x00" + bytes(FRAME_BYTES - 8)
DEPENDENT = EMPTY[:5] + b"\x80" + EMPTY[6:]  # main_data_begin = 1


def frame(index: int) -> bytes:
    return (DEPENDENT if index % RESET_EVERY else EMPTY) + index.to_bytes(4, "big")


def test_seven_hours_with_eviction_and_late_join(monkeypatch: pytest.MonkeyPatch) -> None:
    async def simulate() -> None:
        # Retain actual event-loop turns and timeout scheduling; only advance
        # the clock instead of waiting for the pump's inter-frame deadlines.
        loop = asyncio.get_running_loop()
        start = now = loop.time()
        real_sleep = asyncio.sleep

        async def accelerated_sleep(delay: float) -> None:
            nonlocal now
            if delay > 0:
                now += delay
            else:
                await real_sleep(0)

        opened = closed = 0

        async def chunks() -> AsyncIterator[bytes]:
            # More than one listener buffer per input burst; split a header
            # across reads to exercise the incremental parser throughout.
            for offset in range(0, TOTAL, 64):
                block = b"".join(frame(i) for i in range(offset, min(offset + 64, TOTAL)))
                yield block[:2]
                yield block[2:]

        @asynccontextmanager
        async def source() -> AsyncIterator[AsyncIterable[bytes]]:
            nonlocal opened, closed
            opened += 1
            try:
                yield chunks()
            finally:
                closed += 1

        session = SharedMP3(source, paced=True)
        tasks = asyncio.all_tasks()
        with monkeypatch.context() as clock:
            clock.setattr(loop, "time", lambda: now)
            clock.setattr(asyncio, "sleep", accelerated_sleep)
            async with session.listen() as primary, session.listen() as slow:
                for index in range(JOIN):
                    assert await anext(primary) == frame(index)
                    if index < 40 and index % 4 == 0:
                        assert await anext(slow) == frame(index // 4)
                    if index == 41:
                        assert session.stats().buffered_bytes == 32 * FRAME_BYTES
                    if index == 42:
                        with pytest.raises(SlowConsumer):
                            await anext(slow)
                        assert session.stats().clients == 1
                        assert session.stats().buffered_bytes == 0
                    if index % 10_000 == 0:
                        assert session.stats().buffered_chunks == 0
                async with session.listen() as late:
                    for index in range(JOIN, TOTAL):
                        data = await anext(primary)
                        assert data == frame(index)
                        if index >= ENTRY:
                            # The new reader skips dependent frames, then
                            # shares the same immutable data, never a replay.
                            assert await anext(late) is data
                        if index % 10_000 == 0:
                            assert session.stats().buffered_bytes == 0
                    assert await anext(primary, None) is None
                    assert await anext(late, None) is None
        assert now - start == pytest.approx((TOTAL - 1) * FRAME_SECONDS, abs=0.005)
        assert (opened, closed, session.state) == (1, 1, "FINISHED")
        assert asyncio.all_tasks() == tasks
        stats = session.stats()
        assert not (stats.clients or stats.buffered_chunks or stats.buffered_bytes)
        assert stats.slow_consumers == 1
        assert stats.published_chunks == TOTAL
        assert stats.published_bytes == TOTAL * FRAME_BYTES
        assert stats.delivered_chunks == TOTAL + (TOTAL - ENTRY) + 10
        assert stats.delivered_bytes == stats.delivered_chunks * FRAME_BYTES

    asyncio.run(simulate(), debug=False)
