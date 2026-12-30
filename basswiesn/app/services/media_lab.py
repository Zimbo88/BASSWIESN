"""One local producer, separate bounded readers. No source registry or radio control."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256
from typing import BinaryIO, Literal

from basswiesn.app.services.media_fanout import AudioHub, NoEntryPoint, SlowConsumer, SourceFailed
from basswiesn.app.services.media_shared import SharedMP3
from basswiesn.app.services.media_windows import WindowError, WindowTracker


@dataclass(frozen=True)
class Delivery:
    readers: int
    complete: int
    dropped: int
    source_bytes: int
    delivered_bytes: int
    digest: bytes


class DeliveryError(Exception):
    """Input, transfer or independent reader comparison failed."""


WindowScenario = Literal["NORMAL", "STALL", "GAP", "CONFLICT"]


def _sample_window(start: int, *, end: bool = False, conflict: bool = False) -> bytes:
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:2",
             f"#EXT-X-MEDIA-SEQUENCE:{start}"]
    for n in range(start, start + 3):
        lines += ["#EXTINF:2,", "other.ts" if conflict and n == start else f"part{n}.ts"]
    if end:
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines).encode("ascii")


def check_windows(scenario: WindowScenario) -> dict[str, int | bool | str]:
    """Run the actual parser and tracker on fixed examples. No media is opened."""
    first = _sample_window(0)
    samples = {
        "NORMAL": (first, first, _sample_window(1), _sample_window(2, end=True)),
        "STALL": (first,) * 5,
        "GAP": (first, _sample_window(4, end=True)),
        "CONFLICT": (first, _sample_window(1, conflict=True, end=True)),
    }[scenario]
    tracker = WindowTracker()
    attempts = 0
    try:
        for sample in samples:
            attempts += 1
            tracker.push(sample)
        plan = tracker.finish()
        status = "COMPLETE"
    except WindowError as exc:
        if exc.code not in ("WINDOW_STALLED", "WINDOW_GAP", "WINDOW_CONFLICT"):
            raise DeliveryError from None
        plan = tracker.snapshot()
        status = exc.code.removeprefix("WINDOW_")
    return {
        "scenario": scenario, "synthetic": True, "radio_contacted": False, "status": status,
        "windows": attempts, "segments": len(plan.names), "repeated_segments": plan.repeated_segments,
        "unchanged_windows": plan.unchanged_windows,
    }


async def _verify(reader: AsyncIterator[bytes]) -> tuple[int, bytes]:
    size = 0
    digest = sha256()
    async for chunk in reader:
        size += len(chunk)
        digest.update(chunk)
    return size, digest.digest()


async def distribute(
    source: AsyncIterable[bytes], readers: int, *, output: BinaryIO | None = None,
    stall_last: bool = False,
) -> Delivery:
    """Check a single, explicitly constructed session. Nothing survives this call.

    The encoder produces one stream. Readers have to join before byte zero;
    arbitrary late joining of encoded frames is not assumed to be decodable.
    """
    if type(readers) is not int or not 1 <= readers <= 8 or (stall_last and readers < 2):
        raise ValueError("invalid listener count")
    hub = AudioHub(max_clients=readers, buffer_chunks=8, max_chunk_bytes=8192)
    size = 0
    digest = sha256()
    async with AsyncExitStack() as stack:
        streams = [await stack.enter_async_context(hub.subscribe()) for _ in range(readers)]
        consumers = [asyncio.create_task(_verify(stream))
                     for stream in (streams[:-1] if stall_last else streams)]
        try:
            async for chunk in source:
                hub.publish(chunk)
                size += len(chunk)
                digest.update(chunk)
                if output is not None and output.write(chunk) != len(chunk):
                    raise DeliveryError
                # The CLI encoder may have several blocks ready at once. Give
                # every reader a turn without waiting on the slowest reader.
                await asyncio.sleep(0)
            hub.close()
            results = await asyncio.gather(*consumers, return_exceptions=True)
            if not size or any(result != (size, digest.digest()) for result in results):
                raise DeliveryError
            if stall_last:
                try:
                    await anext(streams[-1], None)
                except SlowConsumer:
                    pass
                else:
                    raise DeliveryError
            stats = hub.stats()
            if stats.slow_consumers != int(stall_last) or stats.delivered_bytes != len(results) * size:
                raise DeliveryError
            return Delivery(readers, len(results), stats.slow_consumers, size,
                            stats.delivered_bytes, digest.digest())
        finally:
            if not hub.closed:
                hub.fail()
            for task in consumers:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*consumers, return_exceptions=True)


async def synthetic_blocks() -> AsyncIterator[bytes]:
    """One finite, deterministic payload. Not audio, never sent to any device."""
    for sequence in range(32):
        yield bytes([sequence]) * 4096


async def check_late_join(readers: int) -> dict[str, int | bool]:
    """Rehearse a join after frame one. The next two depend on prior data."""
    if type(readers) is not int or not 2 <= readers <= 8:
        raise ValueError("invalid listener count")
    # 128 kb/s MPEG-1 Layer III framing, not a decoder or acoustic test.
    frames = [
        b"\xff\xfb\x90\x00\x00" + bytes([128 if n in (1, 2) else 0]) + bytes(410) + bytes([n])
        for n in range(12)
    ]
    joined = asyncio.Event()
    opened = closed = 0

    async def packets() -> AsyncIterator[bytes]:
        yield frames[0]
        await joined.wait()
        yield b"".join(frames[1:])

    @asynccontextmanager
    async def source() -> AsyncIterator[AsyncIterable[bytes]]:
        nonlocal opened, closed
        opened += 1
        try:
            yield packets()
        finally:
            closed += 1

    session = SharedMP3(source)
    try:
        async with asyncio.timeout(3), AsyncExitStack() as stack:
            initial = [await stack.enter_async_context(session.listen()) for _ in range(readers - 1)]
            for stream in initial:
                if await anext(stream, None) != frames[0]:
                    raise DeliveryError
            late = await stack.enter_async_context(session.listen())
            joined.set()
            # The entire fixture fits inside each 32-frame reader queue.
            for stream in initial:
                if [part async for part in stream] != frames[1:]:
                    raise DeliveryError
            if [part async for part in late] != frames[3:]:
                raise DeliveryError
    except (TimeoutError, NoEntryPoint, SlowConsumer, SourceFailed):
        raise DeliveryError from None
    stats = session.stats()
    if (opened != 1 or closed != 1 or session.state != "FINISHED" or stats.clients
            or stats.buffered_bytes or stats.published_bytes != 5004
            or stats.delivered_bytes != 5004 * (readers - 1) + 3753):
        raise DeliveryError
    return {
        "synthetic": True, "radio_contacted": False, "readers": readers,
        "initial_complete": readers - 1, "late_complete": 1, "source_frames": stats.published_chunks,
        "late_frames": len(frames[3:]), "skipped_dependent_frames": 2,
        "source_bytes": stats.published_bytes, "delivered_bytes": stats.delivered_bytes,
        "source_opens": opened, "source_closed": closed == 1,
    }
