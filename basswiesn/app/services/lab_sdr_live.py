"""Explicit, time-limited LAB MP3 session from one trusted local PCM feed.

No tuning, network listener, remote input, process switches or automatic renewal.
"""
from __future__ import annotations

import asyncio
import struct
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager
from typing import cast

from .lab_sdr_output import ProgrammeOutput, Source
from .lab_sdr_signal import FRAME, RATE, Signal
from .media_fanout import AudioHub, AudioHubStats
from .media_mp3 import mp3_frames
from .media_transcode import transcode_mp3

# Stay below the existing local converter's 300 s deadline, including probe,
# final padding and pipe drainage. Never chain converters to extend a lease.
MAX_SECONDS = 240
_PROGRESS_SECONDS = 10
_MP3_SAMPLES = 1152
_MP3_RATE = 44100


class LiveProgramme:
    """One loop, one programme, one encoder. Subscribe before awaiting run().

    The caller owns the source and must wait for run() before reusing it.
    Only normal completion lets readers drain. stop() discards queued audio.
    """

    def __init__(
        self, source: Source, *, supplied: Signal, requested: Signal, seconds: int,
    ) -> None:
        if type(seconds) is not int or not 1 <= seconds <= MAX_SECONDS:
            raise ValueError("SDR_SESSION_DURATION")
        self._seconds = seconds
        self._input = ProgrammeOutput(source, supplied=supplied, requested=requested)
        self._hub = AudioHub(max_clients=4, buffer_chunks=16, max_chunk_bytes=512)
        self._stopped = asyncio.Event()
        self._input_error: str | None = None
        self._started = False

    def stats(self) -> AudioHubStats:
        return self._hub.stats()

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[AsyncIterator[bytes]]:
        try:
            async with self._hub.subscribe() as reader:
                yield reader
        finally:
            # Check *after* context exit: lagging readers were already detached.
            if self._started and not self._hub.client_count:
                self.stop()

    def stop(self) -> None:
        """Abort on the owning event loop, even if the PCM pipe is stalled."""
        if not self._hub.closed:
            self._stopped.set()
            self._hub.fail()

    async def _wav(self) -> AsyncGenerator[bytes, None]:
        # Generate the container ourselves; no caller bytes can select a
        # demuxer. Exact length keeps the local converter's EOF check active.
        length = self._seconds * RATE * 2
        yield struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", length + 36, b"WAVE", b"fmt ",
                          16, 1, 1, RATE, RATE * 2, 2, 16, b"data", length)
        try:
            # Reuse the local output's paced reader, including its 3 s input
            # limit and exact programme match. Do not prefetch past this lease.
            frames = cast(AsyncGenerator[bytes, None], self._input._frames())
            async with aclosing(frames) as raw:
                for _ in range(self._seconds * RATE // FRAME):
                    frame = await anext(raw, None)
                    if frame is None:
                        raise ValueError("SDR_SHORT_INPUT")
                    yield frame
        except Exception as error:
            # Interrupt buffered delivery before the converter has drained.
            # Report local PCM loss, not a closed hub or a guessed RF fault.
            self._input_error = "SDR_PCM_INPUT_FAILED"
            if isinstance(error, TimeoutError):
                self._input_error = "SDR_PCM_TIMEOUT"
            elif isinstance(error, ValueError) and str(error) in {"SDR_SHORT_INPUT", "SDR_PARTIAL_FRAME"}:
                self._input_error = str(error)
            self.stop()
            raise

    async def _encode(self) -> None:
        loop = asyncio.get_running_loop()
        tick = _MP3_SAMPLES / _MP3_RATE
        deadline = loop.time()
        samples = self._seconds * _MP3_RATE
        count = 0
        async with (
            asyncio.timeout(self._seconds + 20),
            asyncio.timeout(_PROGRESS_SECONDS) as progress,
            aclosing(self._wav()) as pcm,
            aclosing(transcode_mp3(pcm, "wav", joinable=True)) as stream,
            aclosing(mp3_frames(stream)) as frames,
        ):
            async for frame in frames:
                if (not frame.reservoir_reset or frame.sample_rate != _MP3_RATE
                        or frame.bitrate_kbps != 128 or frame.channels != 2):
                    raise ValueError("SDR_ENCODER_PROFILE")
                count += _MP3_SAMPLES
                if count > samples + 2 * _MP3_SAMPLES:
                    raise ValueError("SDR_ENCODER_OVERRUN")
                # FFmpeg may initially deliver many frames together. Pace them
                # so the first burst cannot fill every reader's bounded queue.
                await asyncio.sleep(max(0, deadline - loop.time()))
                deadline = max(deadline + tick, loop.time())
                progress.reschedule(loop.time() + _PROGRESS_SECONDS)
                if self._stopped.is_set():
                    return
                self._hub.publish(frame.data)
                if not self._hub.client_count:
                    raise RuntimeError("SDR_NO_LISTENERS")
        if count < samples or self._input.pcm.stats().published_chunks != self._seconds * RATE // FRAME:
            raise ValueError("SDR_SESSION_INCOMPLETE")

    async def run(self) -> bool:
        """Return True only for a complete session, False on stop; errors propagate."""
        if self._started or self._stopped.is_set():
            raise RuntimeError("SDR_INPUT_ALREADY_USED")
        if not self._hub.client_count:
            raise RuntimeError("SDR_NO_LISTENERS")
        self._started = True
        encoder = asyncio.create_task(self._encode())
        halt = asyncio.create_task(self._stopped.wait())
        try:
            done, _ = await asyncio.wait((encoder, halt), return_when=asyncio.FIRST_COMPLETED)
            if self._input_error is not None:
                raise ValueError(self._input_error)
            if encoder in done:
                encoder.result()
            if self._stopped.is_set():
                self._input.pcm.fail()
                return False
            self._input.pcm.close()
            self._hub.close()
            return True
        except BaseException:
            # Do not let a reader drain stale audio while FFmpeg winds down.
            self._hub.fail()
            self._input.pcm.fail()
            raise
        finally:
            halt.cancel()
            encoder.cancel()
            await asyncio.gather(encoder, halt, return_exceptions=True)
