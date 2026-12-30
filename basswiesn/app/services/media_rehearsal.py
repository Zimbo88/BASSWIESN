"""Bounded local recording rehearsal; never merges unrelated sources."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from dataclasses import dataclass
import hashlib
from typing import BinaryIO

from basswiesn.app.services.media_fanout import NoEntryPoint, SlowConsumer, SourceFailed
from basswiesn.app.services.media_lab import Delivery, DeliveryError
from basswiesn.app.services.media_mp3 import mp3_frames
from basswiesn.app.services.media_shared import JOIN_WINDOW, SharedMP3


@dataclass(frozen=True)
class JoinDelivery(Delivery):
    join_after_frames: int
    skipped_frames: int
    late_frames: int
    late_bytes: int


async def rehearse_join(
    encoded: AsyncIterable[bytes], readers: int, *, after_frames: int, output: BinaryIO,
) -> JoinDelivery:
    """Compare every frame in lockstep. Only the complete source is staged."""
    if (type(readers) is not int or not 2 <= readers <= 8 or type(after_frames) is not int
            or not 1 <= after_frames <= 100_000):
        raise ValueError("invalid rehearsal parameters")
    joined = asyncio.Event()
    digest = hashlib.sha256()
    size = index = skipped = late_frames = late_bytes = 0

    async def gated() -> AsyncGenerator[bytes, None]:
        # A decoder read can contain dozens of frames. Stop exactly at the
        # requested boundary so event-loop timing cannot change the result.
        async with aclosing(mp3_frames(encoded)) as frames:
            count = 0
            async for frame in frames:
                count += 1
                yield frame.data
                if count == after_frames:
                    await joined.wait()

    @asynccontextmanager
    async def source() -> AsyncIterator[AsyncIterable[bytes]]:
        async with aclosing(gated()) as stream:
            yield stream

    session = SharedMP3(source)
    try:
        async with AsyncExitStack() as stack:
            initial = [await stack.enter_async_context(session.listen()) for _ in range(readers - 1)]
            late: AsyncIterator[bytes] | None = None
            async for data in initial[0]:
                index += 1
                for other in initial[1:]:
                    if await anext(other, None) != data:
                        raise DeliveryError
                if output.write(data) != len(data):
                    raise DeliveryError
                digest.update(data)
                size += len(data)
                if index == after_frames:
                    late = await stack.enter_async_context(session.listen())
                    joined.set()
                elif late is not None:
                    # Independent check of MPEG-1's nine-bit main_data_begin
                    # against the bytes actually delivered to the first reader.
                    if not late_frames and (data[4] or data[5] & 0x80):
                        skipped += 1
                        if skipped >= JOIN_WINDOW:
                            raise DeliveryError
                        continue
                    if await anext(late, None) != data:
                        raise DeliveryError
                    late_frames += 1
                    late_bytes += len(data)
            if late is None or not late_frames:
                raise DeliveryError
            for other in [*initial[1:], late]:
                if await anext(other, None) is not None:
                    raise DeliveryError
    except (NoEntryPoint, SlowConsumer, SourceFailed):
        raise DeliveryError from None
    stats = session.stats()
    if (session.state != "FINISHED" or stats.clients or stats.buffered_bytes
            or stats.published_bytes != size or stats.published_chunks != index
            or index != after_frames + skipped + late_frames
            or stats.delivered_bytes != size * (readers - 1) + late_bytes):
        raise DeliveryError
    return JoinDelivery(readers, readers, 0, size, stats.delivered_bytes, digest.digest(),
                        after_frames, skipped, late_frames, late_bytes)
