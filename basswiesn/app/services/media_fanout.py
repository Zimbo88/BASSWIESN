"""One source, one asyncio loop, no I/O or background tasks.

The caller owns source authorization, lifetime and scheduling. Use a separate
hub for each admitted source; this component never locates or reuses one.
Only immutable bytes references are queued. New listeners get no replay.
"""
from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass


class ClientLimit(RuntimeError):
    """Subscription refused: all listener slots are occupied."""


class HubClosed(RuntimeError):
    """Cannot publish or start listening after the source has finished."""


class SlowConsumer(RuntimeError):
    """This listener fell behind. Its stream must not resume across a gap."""


class SourceFailed(RuntimeError):
    """The source aborted. No pending audio will be delivered."""


class NoEntryPoint(RuntimeError):
    """This subscription found no independent boundary within its limit."""


@dataclass(frozen=True, slots=True)
class AudioHubStats:
    """Published counts the input once, delivered counts successful reads.

    Buffered bytes are logical per-listener totals, not process memory usage.
    """

    clients: int
    buffered_chunks: int
    buffered_bytes: int
    published_chunks: int
    published_bytes: int
    delivered_chunks: int
    delivered_bytes: int
    slow_consumers: int


class AudioHub:
    """Bounded live fanout. All calls belong to the same event loop.

    publish() never waits on clients. An async producer must still yield to
    its readers; a tight synchronous burst can exhaust every listener queue.
    """

    def __init__(
        self, *, max_clients: int = 8, buffer_chunks: int = 16, max_chunk_bytes: int = 65536,
    ) -> None:
        for name, value, limit in (
            ("max_clients", max_clients, 128),
            ("buffer_chunks", buffer_chunks, 1024),
            ("max_chunk_bytes", max_chunk_bytes, 1024 * 1024),
        ):
            if type(value) is not int or not 1 <= value <= limit:
                raise ValueError(f"{name} must be an integer in 1..{limit}")
        if buffer_chunks * max_chunk_bytes > 16 * 1024 * 1024:
            raise ValueError("listener buffer exceeds 16 MiB")
        self._max_clients = max_clients
        self._buffer_chunks = buffer_chunks
        self._max_chunk_bytes = max_chunk_bytes
        self._readers: set[_Reader] = set()
        self._closed = self._failed = False
        self._published_chunks = self._published_bytes = 0
        self._delivered_chunks = self._delivered_bytes = self._slow_consumers = 0

    @property
    def client_count(self) -> int:
        return len(self._readers)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def failed(self) -> bool:
        return self._failed

    def stats(self) -> AudioHubStats:
        return AudioHubStats(
            clients=self.client_count,
            buffered_chunks=sum(len(reader.queue) for reader in self._readers),
            buffered_bytes=sum(reader.queued_bytes for reader in self._readers),
            published_chunks=self._published_chunks,
            published_bytes=self._published_bytes,
            delivered_chunks=self._delivered_chunks,
            delivered_bytes=self._delivered_bytes,
            slow_consumers=self._slow_consumers,
        )

    @asynccontextmanager
    async def subscribe(self, *, join_within: int | None = None) -> AsyncIterator[AsyncIterator[bytes]]:
        """Reserve one slot until context exit, EOF, overflow or source failure."""
        if join_within is not None and (type(join_within) is not int or not 1 <= join_within <= 1024):
            raise ValueError("invalid join window")
        if self.failed:
            raise SourceFailed
        if self.closed:
            raise HubClosed
        if self.client_count >= self._max_clients:
            raise ClientLimit
        reader = _Reader(self, self._buffer_chunks, join_within)
        self._readers.add(reader)
        try:
            yield reader
        finally:
            reader.detach()

    def publish(self, chunk: bytes, *, entry: bool = True) -> None:
        """Count valid input even with zero listeners, without retaining it."""
        if self.closed:
            raise HubClosed
        if type(chunk) is not bytes:
            raise TypeError("expected immutable bytes")
        if type(entry) is not bool:
            raise TypeError("expected an explicit boundary flag")
        if not 1 <= len(chunk) <= self._max_chunk_bytes:
            raise ValueError("empty or oversized audio chunk")
        self._published_chunks += 1
        self._published_bytes += len(chunk)
        for reader in tuple(self._readers):
            if reader.waiting is not None:
                # Drop dependent frames before enqueueing, never from a stream
                # that has already begun. Only the joining listener can time out.
                if not entry:
                    reader.waiting -= 1
                    if reader.waiting == 0:
                        reader.detach(NoEntryPoint)
                    continue
                reader.waiting = None
            if len(reader.queue) == self._buffer_chunks:
                self._slow_consumers += 1
                reader.detach(SlowConsumer)
            else:
                reader.queue.append(chunk)
                reader.queued_bytes += len(chunk)
                reader.ready.set()

    def close(self) -> None:
        """Graceful EOF: let all listeners drain, even when queues are full."""
        if not self.closed:
            self._closed = True
            for reader in tuple(self._readers):
                if reader.waiting is not None:
                    reader.detach(NoEntryPoint)
                else:
                    reader.ready.set()

    def fail(self) -> None:
        """Abort immediately. The first terminal signal wins."""
        if not self.closed:
            self._closed = self._failed = True
            for reader in tuple(self._readers):
                reader.detach(SourceFailed)


class _Reader(AsyncIterator[bytes]):
    def __init__(self, hub: AudioHub, capacity: int, join_within: int | None) -> None:
        self._hub: AudioHub | None = hub
        self.waiting = join_within
        self.queue: deque[bytes] = deque(maxlen=capacity)
        self.queued_bytes = 0
        # Signal out of band: EOF or failure must not need a free queue slot.
        self.ready = asyncio.Event()
        self._error: type[SlowConsumer] | type[SourceFailed] | type[NoEntryPoint] | None = None
        self._reading = False

    def detach(self, error: type[SlowConsumer] | type[SourceFailed] | type[NoEntryPoint] | None = None) -> None:
        if self._hub is None:
            return
        self._hub._readers.discard(self)
        self._hub = None
        self.queue.clear()
        self.queued_bytes = 0
        self._error = error
        self.ready.set()

    async def __anext__(self) -> bytes:
        if self._reading:
            raise RuntimeError("only one pending read per subscription")
        self._reading = True
        try:
            while self._hub is not None and not self.queue and not self._hub.closed:
                self.ready.clear()
                await self.ready.wait()
            if self._error is not None:
                error, self._error = self._error, None
                raise error
            if self._hub is None or not self.queue:
                self.detach()
                raise StopAsyncIteration
            chunk = self.queue.popleft()
            self.queued_bytes -= len(chunk)
            self._hub._delivered_chunks += 1
            self._hub._delivered_bytes += len(chunk)
            return chunk
        finally:
            self._reading = False
