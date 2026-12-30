"""One-loop, in-memory fanout checks. No sockets, clocks or audio files."""
import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import cast
import unittest

import pytest

from basswiesn.app.services.media_fanout import (
    AudioHub, AudioHubStats, ClientLimit, HubClosed, SlowConsumer, SourceFailed,
)

pytestmark = pytest.mark.unit


async def read_one(audio: AsyncIterator[bytes]) -> bytes:
    return await anext(audio)


class AudioHubTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_bounded_configuration(self) -> None:
        for value in (False, True, 0, -1, 0.5, "1", None):
            for option in ("max_clients", "buffer_chunks", "max_chunk_bytes"):
                with self.subTest(option=option, value=value), self.assertRaises(ValueError):
                    AudioHub(**{option: cast(int, value)})
        for limits in ({"max_clients": 129}, {"buffer_chunks": 1025},
                       {"max_chunk_bytes": 1048577}, {"buffer_chunks": 17, "max_chunk_bytes": 1048576}):
            with self.assertRaises(ValueError):
                AudioHub(**limits)
        AudioHub(max_clients=128, buffer_chunks=16, max_chunk_bytes=1048576)
        AudioHub(buffer_chunks=1024, max_chunk_bytes=16384)

    async def test_invalid_input_never_touches_a_queue(self) -> None:
        hub = AudioHub(max_chunk_bytes=3, buffer_chunks=1)
        async with hub.subscribe() as audio:
            hub.publish(b"abc")
            before = hub.stats()
            for value in (None, "abc", bytearray(b"abc"), memoryview(b"abc")):
                with self.assertRaises(TypeError):
                    hub.publish(cast(bytes, value))
            for invalid in (b"", b"long"):
                with self.assertRaises(ValueError):
                    hub.publish(invalid)
            self.assertEqual(hub.stats(), before)
            self.assertEqual(await anext(audio), b"abc")

    async def test_live_only_immutable_shared_chunks_and_logical_counters(self) -> None:
        hub = AudioHub(max_clients=2)
        first, second = bytes(range(30)), bytes(range(40))
        hub.publish(b"lost")
        self.assertEqual(hub.stats(), AudioHubStats(0, 0, 0, 1, 4, 0, 0, 0))
        async with hub.subscribe() as a:
            hub.publish(first)
            async with hub.subscribe() as b:
                with self.assertRaises(ClientLimit):
                    async with hub.subscribe():
                        self.fail("admitted a third listener")
                hub.publish(second)
                before = hub.stats()
                self.assertEqual(before, AudioHubStats(2, 3, 110, 3, 74, 0, 0, 0))
                self.assertIs(await anext(b), second)
                self.assertIs(await anext(a), first)
                self.assertIs(await anext(a), second)
                self.assertEqual(before.buffered_bytes, 110)
            self.assertEqual(hub.client_count, 1)
        self.assertEqual(hub.stats(), AudioHubStats(0, 0, 0, 3, 74, 3, 110, 0))
        self.assertFalse(hub.closed)
        self.assertFalse(hub.failed)

    async def test_close_drains_even_full_queues_and_wakes_idle_readers(self) -> None:
        hub = AudioHub(buffer_chunks=1)
        async with asyncio.timeout(2), hub.subscribe() as full, hub.subscribe() as empty:
            hub.publish(b"queued")
            self.assertEqual(await anext(empty), b"queued")
            pending = asyncio.create_task(read_one(empty))
            await asyncio.sleep(0)
            self.assertFalse(pending.done())
            hub.close()
            hub.close()
            hub.fail()
            with self.assertRaises(StopAsyncIteration):
                await pending
            self.assertEqual([x async for x in full], [b"queued"])
            self.assertEqual(hub.client_count, 0)
            self.assertTrue(hub.closed)
            self.assertFalse(hub.failed)
            with self.assertRaises(HubClosed):
                hub.publish(b"after")
            with self.assertRaises(HubClosed):
                async with hub.subscribe():
                    self.fail("closed hub accepted a listener")

    async def test_failure_aborts_queued_and_waiting_clients(self) -> None:
        hub = AudioHub(buffer_chunks=1)
        async with asyncio.timeout(2), hub.subscribe() as full, hub.subscribe() as empty:
            hub.publish(b"queued")
            await anext(empty)
            pending = asyncio.create_task(read_one(empty))
            await asyncio.sleep(0)
            hub.fail()
            hub.close()
            hub.fail()
            self.assertTrue(hub.closed and hub.failed)
            self.assertEqual(hub.stats(), AudioHubStats(0, 0, 0, 1, 6, 1, 6, 0))
            with self.assertRaises(SourceFailed):
                await pending
            with self.assertRaises(SourceFailed):
                await anext(full)
            with self.assertRaises(StopAsyncIteration):
                await anext(full)
            with self.assertRaises(SourceFailed):
                async with hub.subscribe():
                    self.fail("failed source accepted a listener")
            with self.assertRaises(HubClosed):
                hub.publish(b"after")

    async def test_slow_consumer_loses_only_its_slot_and_never_resumes(self) -> None:
        hub = AudioHub(max_clients=2, buffer_chunks=2)
        async with hub.subscribe() as slow, hub.subscribe() as fast:
            for n in range(10):
                chunk = bytes([n])
                hub.publish(chunk)
                self.assertIs(await anext(fast), chunk)
            self.assertEqual(hub.stats(), AudioHubStats(1, 0, 0, 10, 10, 10, 10, 1))
            async with hub.subscribe() as new:
                hub.publish(b"new")
                self.assertEqual(await anext(new), b"new")
                self.assertEqual(await anext(fast), b"new")
            hub.close()
            with self.assertRaises(SlowConsumer):
                await anext(slow)
            with self.assertRaises(StopAsyncIteration):
                await anext(slow)
        self.assertEqual(hub.client_count, 0)

    async def test_cancelled_subscription_clears_queued_data_and_releases_slot(self) -> None:
        hub = AudioHub(max_clients=1)
        ready = asyncio.Event()

        async def listener() -> None:
            async with hub.subscribe() as audio:
                ready.set()
                await anext(audio)

        async with asyncio.timeout(2):
            prior = asyncio.all_tasks()
            task = asyncio.create_task(listener())
            await ready.wait()
            hub.publish(b"queued")
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(hub.stats(), AudioHubStats(0, 0, 0, 1, 6, 0, 0, 0))
            async with hub.subscribe() as replacement:
                hub.publish(b"later")
                self.assertEqual(await anext(replacement), b"later")
            self.assertEqual(asyncio.all_tasks(), prior)

    async def test_cancelled_read_within_context_keeps_its_chunk(self) -> None:
        hub = AudioHub()
        async with asyncio.timeout(2), hub.subscribe() as audio:
            pending = asyncio.create_task(read_one(audio))
            await asyncio.sleep(0)
            with self.assertRaises(RuntimeError):
                await anext(audio)
            hub.publish(b"first")
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertEqual(await anext(audio), b"first")
            self.assertEqual(hub.stats().delivered_chunks, 1)

    async def test_exiting_context_wakes_pending_read_and_discards_audio(self) -> None:
        hub = AudioHub()
        async with asyncio.timeout(2):
            async with hub.subscribe() as audio:
                pending = asyncio.create_task(read_one(audio))
                await asyncio.sleep(0)
            hub.publish(b"not for this listener")
            with self.assertRaises(StopAsyncIteration):
                await pending
            with self.assertRaises(StopAsyncIteration):
                await anext(audio)
            self.assertEqual(hub.client_count, 0)

    async def test_full_capacity_no_tasks_or_buffered_chunks_left(self) -> None:
        hub = AudioHub(max_clients=128, buffer_chunks=1)
        before = asyncio.all_tasks()
        async with AsyncExitStack() as stack:
            clients = [await stack.enter_async_context(hub.subscribe()) for _ in range(128)]
            block = bytes(range(256))
            hub.publish(block)
            for audio in clients[::2]:
                self.assertIs(await anext(audio), block)
            hub.publish(block)
            self.assertEqual(hub.stats().slow_consumers, 64)
            self.assertEqual(hub.stats().buffered_chunks, 64)
        self.assertEqual(hub.stats().buffered_bytes, 0)
        self.assertEqual(hub.client_count, 0)
        self.assertEqual(asyncio.all_tasks(), before)
