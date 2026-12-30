"""Control exactly when a frame is available; no clocks or radio sockets."""
import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
import unittest
from unittest.mock import patch

import pytest

from basswiesn.app.services.media_fanout import ClientLimit, HubClosed, NoEntryPoint, SlowConsumer, SourceFailed
from basswiesn.app.services import media_shared as shared

pytestmark = pytest.mark.unit


def frame(number: int, *, back: int = 0) -> bytes:
    return b"\xff\xfb\x90\x00" + (back << 7).to_bytes(2, "big") + bytes(410) + bytes([number])


class Fixture:
    def __init__(self) -> None:
        self.opened = self.closed = 0
        self.input: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.session = shared.SharedMP3(self.source)

    @asynccontextmanager
    async def source(self) -> AsyncIterator[AsyncIterable[bytes]]:
        self.opened += 1
        try:
            yield self.chunks()
        finally:
            self.closed += 1

    async def chunks(self) -> AsyncIterator[bytes]:
        while (item := await self.input.get()) is not None:
            yield item


class TestListening(unittest.IsolatedAsyncioTestCase):
    async def test_last_listener_cancels_pending_read_and_closes_once(self) -> None:
        f = Fixture()
        self.assertEqual(f.opened, 0)
        async with f.session.listen() as one:
            f.input.put_nowait(frame(1))
            self.assertEqual(await anext(one), frame(1))
            async with f.session.listen():
                self.assertEqual(f.session.stats().clients, 2)
            self.assertEqual((f.opened, f.closed), (1, 0))
        self.assertEqual((f.opened, f.closed, f.session.state), (1, 1, "ABANDONED"))
        with self.assertRaises(HubClosed):
            async with f.session.listen():
                self.fail()

    async def test_unavailable_join_never_interrupts_the_first_receiver(self) -> None:
        for missing in (shared.JOIN_WINDOW, 1):
            with self.subTest(missing=missing):
                f = Fixture()
                async with f.session.listen() as one:
                    f.input.put_nowait(frame(0))
                    self.assertEqual(await anext(one), frame(0))
                    async with f.session.listen() as late:
                        for n in range(1, missing + 1):
                            f.input.put_nowait(frame(n, back=1))
                            self.assertEqual(await anext(one), frame(n, back=1))
                        if missing == 1:  # EOF while still waiting
                            f.input.put_nowait(None)
                        with self.assertRaises(NoEntryPoint):
                            await anext(late)
                    if missing > 1:
                        f.input.put_nowait(frame(200))
                        self.assertEqual(await anext(one), frame(200))
                        f.input.put_nowait(None)
                    self.assertIsNone(await anext(one, None))
                self.assertEqual((f.opened, f.closed, f.session.state), (1, 1, "FINISHED"))

    async def test_slow_listener_and_capacity_do_not_restart_source(self) -> None:
        f = Fixture()
        async with f.session.listen() as fast, f.session.listen() as stalled:
            async with AsyncExitStack() as stack:
                for _ in range(6):
                    await stack.enter_async_context(f.session.listen())
                with self.assertRaises(ClientLimit):
                    await stack.enter_async_context(f.session.listen())
            for n in range(64):
                f.input.put_nowait(frame(n))
                self.assertEqual(await anext(fast), frame(n))
            with self.assertRaises(SlowConsumer):
                await anext(stalled)
            self.assertEqual(f.session.stats().slow_consumers, 1)
            f.input.put_nowait(None)
            self.assertIsNone(await anext(fast, None))
        self.assertEqual((f.opened, f.closed), (1, 1))

    async def test_failure_after_first_frame_is_not_graceful_eof(self) -> None:
        f = Fixture()
        async with f.session.listen() as one, f.session.listen() as two:
            f.input.put_nowait(frame(1))
            self.assertEqual(await anext(one), frame(1))
            f.input.put_nowait(frame(2)[:-1])
            f.input.put_nowait(None)
            for listener in one, two:
                with self.assertRaises(SourceFailed):
                    await anext(listener)
            self.assertEqual(f.session.stats().buffered_bytes, 0)
        self.assertEqual((f.session.state, f.closed), ("BAD_AUDIO", 1))

    async def test_idle_deadline_interrupts_an_incomplete_frame(self) -> None:
        f = Fixture()
        with patch.object(shared, "_MAX_GAP", 0.05):
            async with f.session.listen() as one:
                f.input.put_nowait(frame(0)[:20])
                with self.assertRaises(SourceFailed):
                    await asyncio.wait_for(anext(one), timeout=2)
        self.assertEqual((f.session.state, f.closed), ("TIMED_OUT", 1))

    async def test_context_manager_cannot_turn_partial_audio_into_success(self) -> None:
        @asynccontextmanager
        async def fixture() -> AsyncIterator[AsyncIterable[bytes]]:
            async def incomplete() -> AsyncIterator[bytes]:
                yield frame(0)[:10]

            try:
                yield incomplete()
            except ValueError:
                return

        session = shared.SharedMP3(fixture)
        async with session.listen() as reader:
            with self.assertRaises(SourceFailed):
                await anext(reader)
        self.assertEqual(session.state, "SOURCE_FAILED")
