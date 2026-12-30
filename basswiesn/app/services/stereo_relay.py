"""One foreground stereo trial. RAM only, no listener beyond the transaction.

The normal cloud and WebUI listeners run in separate Linux processes. Each
side has its own abstract local socket. A ticket is only a rendezvous id; an
HTTP caller also needs the correct peer and device policy at offer time.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
import os
import re
import secrets
import socket
import struct
import sys

from basswiesn.app.services.stereo_encoder import BATCH, TICK, Programme


def _address(ticket: str) -> str:
    if not sys.platform.startswith("linux") or not re.fullmatch("[0-9a-f]{48}", ticket):
        raise ValueError("INVALID_RENDEZVOUS")
    return "\0basswiesn-stereo-" + ticket


def _local_process(writer: asyncio.StreamWriter) -> bool:
    info = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    return bool(struct.unpack("3i", info)[1] == os.getuid())


async def connect(ticket: str, peer: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    async with asyncio.timeout(3):
        reader, writer = await asyncio.open_unix_connection(_address(ticket))
        try:
            if not _local_process(writer):
                raise ValueError("LOCAL_OWNER_MISMATCH")
            writer.write(peer.encode("ascii") + b"\n")
            await writer.drain()
            if await reader.readexactly(1) != b"+":
                raise ValueError("UNAVAILABLE")
            return reader, writer
        except BaseException:
            writer.close()
            raise


class StereoRelay:
    def __init__(self, programme: Programme, peers: tuple[str, str], guard: Callable[[int], None]) -> None:
        if not all(peers) or peers[0] == peers[1]:
            raise ValueError("INVALID_PEERS")
        self.peers = peers
        self.tickets = (secrets.token_hex(24), secrets.token_hex(24))
        self.programme = programme
        self.guard = guard
        self._writers: dict[int, asyncio.StreamWriter] = {}
        self._connections: set[asyncio.Task[None]] = set()
        self.connected = asyncio.Event()
        self.failure = asyncio.Event()
        self.finished = asyncio.Event()
        self._cursor = -1
        self._closed = False
        self._returning = False

    def _accept(self, index: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._closed or len(self._connections) >= 6:
            writer.close()
            return
        task = asyncio.create_task(self._admit(index, reader, writer))
        self._connections.add(task)
        task.add_done_callback(self._connections.discard)

    async def _admit(self, index: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        owned = False
        try:
            async with asyncio.timeout(2):
                if (
                    not _local_process(writer)
                    or await reader.readline() != self.peers[index].encode() + b"\n"
                ):
                    return
                if index in self._writers or self._closed or self.failure.is_set() or self._returning:
                    return
                self.guard(index)
                owned = True
                self._writers[index] = writer
                # Both consumers must be able to enter PLAY_STATE before
                # releasing the first non-silent block. Pre-fill silently.
                writer.write(b"+" + self.programme.quiet * 16)
                await writer.drain()
                if len(self._writers) == 2:
                    self.connected.set()
            await reader.read(1)
        except Exception:
            pass
        finally:
            writer.close()
            if owned:
                self._depart(index, writer)

    def _depart(self, index: int, writer: asyncio.StreamWriter) -> None:
        if self._writers.get(index) is not writer:
            return
        del self._writers[index]
        if not self._closed and not self._returning:
            self.failure.set()
            self.quiet()

    def quiet(self) -> None:
        # A returning player will disconnect. The other player still needs
        # silence to maintain PLAY_STATE until its own guarded return.
        self._returning = True
        self._cursor = -1

    async def _clock(self) -> None:
        loop = asyncio.get_running_loop()
        step = TICK * BATCH
        due = loop.time()
        try:
            while not self._closed:
                block = self._cursor
                # Only a running programme has a sample deadline. The two
                # radios may take different amounts of time to open a stream.
                if block < 0:
                    due = loop.time()
                elif loop.time() - due > step * 3:
                    self.failure.set()
                    self.quiet()
                    continue
                for index, writer in tuple(self._writers.items()):
                    payload = self.programme.quiet
                    if not self._returning and 0 <= block < self.programme.ticks:
                        body = self.programme.left if index == 0 else self.programme.right
                        start = block * len(payload)
                        payload = body[start : start + len(payload)]
                    try:
                        writer.write(payload)
                    except OSError:
                        self._depart(index, writer)
                        writer.close()
                for index, writer in tuple(self._writers.items()):
                    try:
                        async with asyncio.timeout(step * 2):
                            await writer.drain()
                    except (TimeoutError, OSError):
                        # Do not let one blocked decoder take the other
                        # radio's silent return stream down with it.
                        self._depart(index, writer)
                        writer.close()
                if block >= 0 and not self._returning:
                    self._cursor = block + 1
                    if self._cursor >= self.programme.ticks:
                        self.finished.set()
                due += step
                await asyncio.sleep(max(0, due - loop.time()))
        except Exception:
            self.failure.set()

    def start(self) -> None:
        if (
            self.failure.is_set()
            or not self.connected.is_set()
            or self._closed
            or self._returning
            or self._cursor != -1
        ):
            raise ValueError("MISSING_PARTNER")
        self._cursor = 0

    @asynccontextmanager
    async def serve(self) -> AsyncIterator[None]:
        if self._closed:
            raise ValueError("SESSION_ALREADY_FINISHED")
        servers: list[asyncio.AbstractServer] = []
        clock = asyncio.create_task(self._clock())
        try:
            for index, ticket in enumerate(self.tickets):
                servers.append(
                    await asyncio.start_unix_server(
                        partial(self._accept, index),
                        _address(ticket),
                        limit=96,
                    )
                )
            yield
        finally:
            self._closed = True
            for server in servers:
                server.close()
            clock.cancel()
            tasks = [clock, *self._connections]
            for task in tasks:
                task.cancel()
            for writer in self._writers.values():
                writer.close()
            await asyncio.gather(*tasks, return_exceptions=True)
            for server in servers:
                await server.wait_closed()
