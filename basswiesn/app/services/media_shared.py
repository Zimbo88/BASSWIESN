"""One local, explicitly admitted source, shared for one listening session.

No URL registry or implicit sharing by name. Holding the session object is
necessary to subscribe. The caller must authorize each participant separately.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, aclosing, asynccontextmanager
from typing import Literal

from basswiesn.app.services.media_fanout import AudioHub, AudioHubStats, HubClosed
from basswiesn.app.services.media_mp3 import MAX_FRAME_BYTES, MP3Error, mp3_frames

Source = Callable[[], AbstractAsyncContextManager[AsyncIterable[bytes]]]
State = Literal["IDLE", "RUNNING", "FINISHED", "ABANDONED", "TIMED_OUT", "BAD_AUDIO", "SOURCE_FAILED"]
_MAX_GAP = 10.0
JOIN_WINDOW = 96


class SharedMP3:
    """Single-loop, single-use, replay-free distribution of whole frames."""

    def __init__(self, source: Source, *, paced: bool = False) -> None:
        self._source = source
        self._paced = paced
        self._hub = AudioHub(max_clients=8, buffer_chunks=32, max_chunk_bytes=MAX_FRAME_BYTES)
        self._pump: asyncio.Task[None] | None = None
        self._state: State = "IDLE"

    @property
    def state(self) -> State:
        return self._state

    def stats(self) -> AudioHubStats:
        return self._hub.stats()

    @asynccontextmanager
    async def listen(self) -> AsyncIterator[AsyncIterator[bytes]]:
        if self._state not in ("IDLE", "RUNNING"):
            raise HubClosed
        try:
            async with self._hub.subscribe(join_within=JOIN_WINDOW) as stream:
                if self._pump is None:
                    self._state = "RUNNING"
                    self._pump = asyncio.create_task(self._run())
                yield stream
        finally:
            if not self._hub.client_count and self._pump is not None:
                if not self._hub.closed:
                    self._state = "ABANDONED"
                    self._hub.close()
                    self._pump.cancel()
                await asyncio.gather(self._pump, return_exceptions=True)

    async def _run(self) -> None:
        exhausted = False
        try:
            async with AsyncExitStack() as stack:
                async with asyncio.timeout(_MAX_GAP):
                    source = await stack.enter_async_context(self._source())
                async with aclosing(mp3_frames(source)) as frames:
                    loop = asyncio.get_running_loop()
                    due: float | None = None
                    while True:
                        async with asyncio.timeout(_MAX_GAP):
                            frame = await anext(frames, None)
                        if frame is None:
                            exhausted = True
                            break
                        if self._paced:
                            # A single HLS fetch can contain seconds of audio.
                            # Send 1152 samples per MPEG-1 frame in real time.
                            # Never repay a long stall with a burst of old data.
                            if due is None:
                                due = loop.time()
                            if due > loop.time():
                                await asyncio.sleep(due - loop.time())
                            due = max(due, loop.time() - 0.10) + 1152 / frame.sample_rate
                        self._hub.publish(frame.data, entry=frame.reservoir_reset)
                        if not self._hub.client_count:
                            self._state = "ABANDONED"
                            self._hub.close()
                            return
                        # The parser may already have many frames in its buffer.
                        await asyncio.sleep(0)
            if self._state == "RUNNING":
                # A context manager can suppress an exception. Only actual
                # exhaustion of the parser establishes a clean end.
                if not exhausted:
                    self._state = "SOURCE_FAILED"
                    self._hub.fail()
                    return
                self._state = "FINISHED"
                self._hub.close()
        except asyncio.CancelledError:
            if not self._hub.closed:
                self._state = "SOURCE_FAILED"
                self._hub.fail()
            raise
        except Exception as error:
            # Do not expose paths or transport exceptions to other listeners.
            if isinstance(error, TimeoutError):
                self._state = "TIMED_OUT"
            elif isinstance(error, MP3Error):
                self._state = "BAD_AUDIO"
            else:
                self._state = "SOURCE_FAILED"
            self._hub.fail()
