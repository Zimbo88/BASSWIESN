"""A single, explicitly chosen public station, shared only by its owner."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
from contextlib import AsyncExitStack, aclosing, asynccontextmanager

from basswiesn.app.services.media_mp3 import NoIndependentEntry, live_entry
from basswiesn.app.services.media_public import Kind, PublicStation, StationError
from basswiesn.app.services.media_shared import SharedMP3
from basswiesn.app.services.media_transcode import TranscodeError, transcode_live
from basswiesn.app.services.media_window_stream import InputFailure, RollingWindowStream
from basswiesn.app.services.media_windows import WindowError


class LiveSession:
    """No global URL cache or implicit station sharing across sessions.

    Connecting is deferred until the first reader. The last reader closes
    the fetcher and optional child process. An exhausted direct stream is
    an interruption, never evidence of a complete programme.
    """

    def __init__(self, station: PublicStation, kind: Kind) -> None:
        if kind not in {"mp3", "mp3-recode", "aac", "hls"}:
            raise StationError("FORMAT_REJECTED")
        self.station = station
        self.kind = kind
        self.audio = SharedMP3(self._source, paced=True)
        self._windows: RollingWindowStream | None = None
        self.failure: str | None = None

    @property
    def retries(self) -> int:
        return self._windows.retries if self._windows is not None else 0

    async def _input(self) -> AsyncGenerator[bytes, None]:
        if self.kind == "hls":
            self._windows = RollingWindowStream(self.station.window, self.station.segment)
            source = self._windows.packets()
        else:
            source = self.station.direct("aac" if self.kind == "aac" else "mp3")
        try:
            async with aclosing(source):
                async for block in source:
                    yield block
            if self.kind != "hls":
                raise StationError("STREAM_ENDED")
        except WindowError as exc:
            self.failure = exc.code
            raise
        except (StationError, InputFailure) as exc:
            self.failure = self.station.failure or str(exc)
            raise
        except TimeoutError:
            self.failure = "READ_TIMEOUT"
            raise

    @asynccontextmanager
    async def _source(self) -> AsyncIterator[AsyncIterable[bytes]]:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(aclosing(self.station))
            raw = await stack.enter_async_context(aclosing(self._input()))
            if self.kind == "mp3":
                encoded = live_entry(raw)
            else:
                codec = {"hls": "mpegts", "aac": "aac", "mp3-recode": "mp3"}[self.kind]
                encoded = transcode_live(raw, codec)
            try:
                yield await stack.enter_async_context(aclosing(encoded))
            except NoIndependentEntry:
                self.failure = "NO_INDEPENDENT_ENTRY"
                raise
            except TranscodeError as exc:
                self.failure = self.failure or exc.code
                raise


async def check_listeners(session: LiveSession, *, readers: int, frames: int) -> dict[str, int | str]:
    """Compare complete frames at each receiver for a requested sample only."""
    if type(readers) is not int or not 1 <= readers <= 8 or type(frames) is not int or not 1 <= frames <= 1500000:
        raise ValueError("invalid test dimensions")
    loop = asyncio.get_running_loop()
    started = loop.time()
    first = 0
    size = 0
    async with AsyncExitStack() as stack:
        streams = [await stack.enter_async_context(session.audio.listen()) for _ in range(readers)]
        for index in range(frames):
            data = await anext(streams[0], None)
            if data is None:
                raise StationError("EARLY_END")
            if index == 0:
                first = round(1000 * (loop.time() - started))
            for stream in streams[1:]:
                if await anext(stream, None) != data:
                    raise StationError("MISMATCH")
            size += len(data)
    stats = session.audio.stats()
    if (session.audio.state not in {"ABANDONED", "FINISHED"} or session.failure
            or stats.clients or stats.buffered_bytes or stats.slow_consumers
            or stats.delivered_bytes != readers * size):
        raise StationError("DELIVERY_FAILED")
    return {
        "status": "SAMPLE_VERIFIED", "format": session.kind, "readers": readers, "frames_each": frames,
        "requests": session.station.requests, "retries": session.retries, "first_frame_ms": first,
        "elapsed_ms": round(1000 * (loop.time() - started)), "input_bytes": session.station.received,
        "mp3_bytes_each": size, "delivered_bytes": stats.delivered_bytes,
    }
