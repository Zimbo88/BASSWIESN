"""A short in-memory voice clip: one local owner, one matching radio reader.

The Web UI and cloud emulator run in separate processes on the Pi. A Linux
abstract socket transfers frames, not a file in the public media directory.
Neither an expired request nor another LAN peer can reopen the clip.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import secrets
import socket
import struct
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from basswiesn.app.core.device_ingress import cached_device_peer, canonical_peer
from basswiesn.app.services.media_mp3 import MAX_CHUNK_BYTES, mp3_frames
from basswiesn.app.services.protected_devices import is_device_access_protected

MAX_CLIP_BYTES = 160000
_FRAME_BYTES = 384  # raw 128 kbps, 48 kHz MPEG-1 Layer III
_FRAME_SECONDS = 1152 / 48000
_SILENCE = b"\xff\xfb\x94\x00" + bytes(_FRAME_BYTES - 4)
_PREFILL = _SILENCE * 84
_TICK = _FRAME_SECONDS * 10


async def _parts(data: bytes) -> AsyncIterator[bytes]:
    for offset in range(0, len(data), MAX_CHUNK_BYTES):
        yield data[offset:offset+MAX_CHUNK_BYTES]


@dataclass(frozen=True, repr=False)
class Clip:
    data: bytes

    @property
    def duration(self) -> float:
        return len(self.data) / _FRAME_BYTES * _FRAME_SECONDS

    @classmethod
    async def parse(cls, encoded: str) -> Clip:
        if not sys.platform.startswith("linux") or not hasattr(socket, "SO_PEERCRED"):
            raise ValueError("LINUX_REQUIRED")
        data = base64.b64decode(encoded, validate=True)
        if not 10*_FRAME_BYTES <= len(data) <= MAX_CLIP_BYTES:
            raise ValueError("INVALID_CLIP")
        # A fixed output profile keeps silent pre-roll and voice frames in
        # the same decoder session. Never send an unvalidated tail or ID3.
        async for part in mp3_frames(_parts(data)):
            if (part.bitrate_kbps != 128 or part.sample_rate != 48000
                    or part.channels != 2 or len(part.data) != _FRAME_BYTES):
                raise ValueError("INVALID_CLIP")
        return cls(data)


def _socket(ticket: str) -> str:
    if re.fullmatch(r"[a-f0-9]{48}", ticket) is None:
        raise ValueError("UNKNOWN_CLIP")
    return "\0basswiesn-notice-" + ticket


def _check_worker(writer: asyncio.StreamWriter) -> None:
    credentials = struct.Struct("iII")
    peer = writer.get_extra_info("socket")
    _, uid, _ = credentials.unpack(peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, credentials.size))
    if uid != os.geteuid():
        raise ValueError("WRONG_OWNER")


class ClipOwner:
    """Hold the reader on silence until the new selection and level are verified."""

    def __init__(self, clip: Clip, identity: str, address: str):
        self.clip = clip
        self.identity = identity
        self.address = address
        self.ticket = secrets.token_hex(24)
        self.ready = asyncio.Event()
        self.release = asyncio.Event()
        self.delivered = asyncio.Event()
        self.closed = asyncio.Event()
        self.writer: asyncio.StreamWriter | None = None

    @asynccontextmanager
    async def serving(self) -> AsyncIterator[None]:
        async with await asyncio.start_unix_server(self._reader, path=_socket(self.ticket), limit=128, backlog=1):
            try:
                yield
            finally:
                self.closed.set()
                if self.writer:
                    self.writer.close()

    async def _reader(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send(data: bytes) -> None:
            async with asyncio.timeout(2):
                if self.closed.is_set():
                    raise ConnectionAbortedError
                writer.write(len(data).to_bytes(2, "big") + data)
                await writer.drain()
                if await reader.readexactly(1) != b"+":
                    raise ConnectionAbortedError

        try:
            async with asyncio.timeout(55):
                _check_worker(writer)
                async with asyncio.timeout(2):
                    peer = (await reader.readuntil(b"\n"))[:-1].decode("ascii")
                if (self.closed.is_set() or self.writer is not None or not peer or peer != self.address
                        or cached_device_peer(self.identity) != peer
                        or is_device_access_protected(peer, self.identity)):
                    return
                self.writer = writer
                writer.write(b"OK")
                await send(_PREFILL)
                self.ready.set()
                while not self.release.is_set():
                    await send(_SILENCE * 10)
                    await asyncio.sleep(_TICK)
                step = 10 * _FRAME_BYTES
                for pos in range(0, len(self.clip.data), step):
                    await send(self.clip.data[pos:pos+step])
                    await asyncio.sleep(_TICK)
                # The relay has dispatched the clip. This is not a decoder,
                # hardware, or human confirmation.
                self.delivered.set()
                while True:
                    await send(_SILENCE * 10)
                    await asyncio.sleep(_TICK)
        except (TimeoutError, EOFError, OSError, ValueError, asyncio.LimitOverrunError):
            pass
        finally:
            if writer is self.writer:
                self.closed.set()
            writer.close()


async def connect_clip(ticket: str, peer: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    peer = canonical_peer(peer)
    if not peer:
        raise ValueError("INVALID_PEER")
    async with asyncio.timeout(2):
        reader, writer = await asyncio.open_unix_connection(path=_socket(ticket))
        try:
            _check_worker(writer)
            writer.write(peer.encode("ascii") + b"\n")
            await writer.drain()
            if await reader.readexactly(2) != b"OK":
                raise ValueError("UNKNOWN_CLIP")
            return reader, writer
        except BaseException:
            writer.close()
            raise


async def relay_frames(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> AsyncIterator[bytes]:
    try:
        # A second bound applies to the cloud worker even if the owner dies.
        for _ in range(240):
            async with asyncio.timeout(3):
                size = int.from_bytes(await reader.readexactly(2), "big")
                if not 0 < size <= len(_PREFILL) or size % _FRAME_BYTES:
                    return
                data = await reader.readexactly(size)
            yield data
            writer.write(b"+")
            await writer.drain()
    except (TimeoutError, EOFError, OSError):
        return
    finally:
        writer.close()
