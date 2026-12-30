"""One explicitly supplied local PCM programme. No paths, tuning or device I/O."""
from __future__ import annotations

import asyncio
import io
import os
import stat
import struct
from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing
from typing import TypeAlias

from .lab_sdr_signal import FRAME, RATE, LocalOutput, Signal, parse_signal
from .media_fanout import AudioHub
from .media_mp3 import mp3_frames
from .media_transcode import transcode_mp3

Source: TypeAlias = io.BytesIO | io.BufferedReader | io.FileIO
_BYTES = FRAME * 2
_STALL = 3.0


def _pipe(source: Source) -> bool:
    if type(source) not in (io.FileIO, io.BufferedReader, io.BytesIO) or source.closed:
        raise ValueError("SDR_LOCAL_PCM_REQUIRED")
    if type(source) is io.BytesIO:
        return False
    if type(source) is io.BufferedReader and type(source.raw) is not io.FileIO:
        raise ValueError("SDR_LOCAL_PCM_REQUIRED")
    mode = os.fstat(source.fileno()).st_mode
    if source.readable() and stat.S_ISREG(mode):
        return False
    # Never toggle blocking flags on a file description owned by the caller.
    if (type(source) is io.FileIO and source.readable() and stat.S_ISFIFO(mode)
            and not os.get_blocking(source.fileno())):
        return True
    raise ValueError("SDR_LOCAL_PCM_REQUIRED")


async def _readable(fd: int) -> None:
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    loop.add_reader(fd, ready.set)
    try:
        await ready.wait()
    finally:
        loop.remove_reader(fd)


class _Receiver:
    """Stage just one frame for the synchronous LocalOutput on the owning loop."""

    def __init__(self, source: Source, supplied: Signal) -> None:
        self.source = source
        self.signal = parse_signal(supplied)
        self.pipe = _pipe(source)
        self.pending = b""

    def frames(self, signal: Signal) -> Iterator[bytes]:
        # Compare the complete programme, not just the RF carrier. Two services
        # sharing a DAB multiplex are different user selections.
        if signal != self.signal:
            raise ValueError("SDR_SIGNAL_MISMATCH")
        return iter(self._take, b"")

    def _take(self) -> bytes:
        frame, self.pending = self.pending, b""
        return frame

    async def read(self) -> bytes:
        block = bytearray()
        async with asyncio.timeout(_STALL):
            while len(block) < _BYTES:
                size = _BYTES - len(block)
                if self.pipe or isinstance(self.source, io.BytesIO):
                    part = self.source.read(size)
                else:
                    part = await asyncio.to_thread(self.source.read, size)
                if part is None:  # non-blocking pipe without data yet
                    await _readable(self.source.fileno())
                elif not part:
                    if block:
                        raise ValueError("SDR_PARTIAL_FRAME")
                    return b""
                else:
                    block.extend(part)
        self.pending = bytes(block)
        return self.pending


class ProgrammeOutput:
    """One-shot output. Subscribe, then explicitly await run(). Caller owns input.

    Default: raw 16 kHz PCM until EOF or cancellation. Optional MP3 uses the
    existing offline-file encoder for an exact finite excerpt, not a radio relay.
    """

    def __init__(
        self, source: Source, *, supplied: Signal, requested: Signal, clip_seconds: int | None = None,
    ) -> None:
        if clip_seconds is not None and (type(clip_seconds) is not int or not 1 <= clip_seconds <= 60):
            raise ValueError("SDR_CLIP_DURATION")
        self._receiver = _Receiver(source, supplied)
        self._output = LocalOutput(self._receiver, requested)
        self.pcm = self._output.hub
        self._limit = (clip_seconds or 0) * (RATE // FRAME)
        self.mp3 = AudioHub(max_clients=4, buffer_chunks=16, max_chunk_bytes=512) if self._limit else None
        self._started = False

    async def _frames(self) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        count = 0
        while not self._limit or count < self._limit:
            await asyncio.sleep(max(0, deadline - loop.time()))
            if self.pcm.closed or (self.mp3 is not None and self.mp3.closed):
                raise ValueError("SDR_OUTPUT_CLOSED")
            frame = await self._receiver.read()
            if not frame:
                if self._limit or not count:
                    raise ValueError("SDR_SHORT_INPUT")
                return
            if not self._output.tick():
                raise ValueError("SDR_OUTPUT_CLOSED")
            yield frame
            count += 1
            # Do not replay a missed interval as an unbounded catch-up burst.
            deadline = max(deadline + FRAME / RATE, loop.time())

    async def _wav(self) -> AsyncIterator[bytes]:
        # Never pass file data as a caller-chosen container or codec. The WAV
        # wrapper is made entirely from the fixed PCM format and bounded limit.
        length = self._limit * _BYTES
        yield struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", length + 36, b"WAVE", b"fmt ",
                          16, 1, 1, RATE, RATE * 2, 2, 16, b"data", length)
        async for frame in self._frames():
            yield frame

    async def run(self) -> None:
        if self._started:
            raise RuntimeError("SDR_INPUT_ALREADY_USED")
        self._started = True
        try:
            if self.mp3 is None:
                async for _ in self._frames():
                    pass
            else:
                async with aclosing(transcode_mp3(self._wav(), "wav", joinable=True)) as stream:
                    async for frame in mp3_frames(stream):
                        if (not frame.reservoir_reset or frame.sample_rate != 44100
                                or frame.bitrate_kbps != 128 or frame.channels != 2):
                            raise ValueError("SDR_ENCODER_PROFILE")
                        self.mp3.publish(frame.data)
                        await asyncio.sleep(0)
                # MPEG-1 Layer III frames each represent 1,152 samples. Encoder
                # delay/padding can add samples; a short but well-framed prefix
                # is never proof that the full requested clip was delivered.
                minimum_samples = self._limit * FRAME * 44100 // RATE
                if (self.pcm.stats().published_chunks != self._limit
                        or self.mp3.stats().published_chunks * 1152 < minimum_samples):
                    raise ValueError("SDR_CLIP_INCOMPLETE")
        except BaseException:
            self.pcm.fail()
            if self.mp3 is not None:
                self.mp3.fail()
            raise
        self.pcm.close()
        if self.mp3 is not None:
            self.mp3.close()
