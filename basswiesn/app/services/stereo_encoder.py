"""Create equal-duration independent stereo feeds, without probing media URLs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
import shutil

from basswiesn.app.services.airplay_bridge.audio import PCMFormat, mp3_encoder_command
from basswiesn.app.services.media_mp3 import mp3_frames

MAX_PCM = 48_000 * 4 * 31
# MPEG1, 48 kHz, 192 kb/s without padding: 1152 samples per frame.
FRAME = 576
TICK = 0.024
BATCH = 5


@dataclass(frozen=True)
class Programme:
    left: bytes
    right: bytes
    quiet: bytes

    @property
    def ticks(self) -> int:
        return len(self.left) // len(self.quiet)


async def _blocks(raw: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(raw), 32768):
        yield raw[start : start + 32768]


def encoder_available() -> bool:
    return bool(shutil.which("ffmpeg"))


async def _channel(pcm: bytes, rate: int, index: int) -> bytes:
    # Feed headerless PCM only. No user-controlled demuxer, pathname or
    # arguments. No reservoir: inserting an independent quiet frame must
    # never cause either decoder to refer into a different bitstream.
    args = mp3_encoder_command(PCMFormat(sample_rate=rate, sample_bytes=2))
    args[args.index("-i") : args.index("-i")] = ["-protocol_whitelist", "pipe"]
    offset = args.index("-codec:a")
    args[offset:offset] = [
        "-af",
        f"pan=stereo|c0=c{index}|c1=c{index},volume=0.25",
        "-ar",
        "48000",
        "-reservoir",
        "0",
        "-threads",
        "1",
    ]
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(10):
            data, _ = await process.communicate(pcm)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
    if process.returncode or not 0 < len(data) <= 800_000:
        raise ValueError("ENCODING_FAILED")
    async for frame in mp3_frames(_blocks(data)):
        if (
            len(frame.data) != FRAME
            or frame.sample_rate != 48000
            or frame.channels != 2
            or frame.bitrate_kbps != 192
            or not frame.reservoir_reset
        ):
            raise ValueError("ENCODER_PROFILE")
    return data


async def encode(pcm: bytes, rate: int) -> Programme:
    if rate not in (44100, 48000) or not 4 * rate // 2 <= len(pcm) <= 4 * rate * 31 or len(pcm) % 4:
        raise ValueError("INVALID_PCM")
    # Keep one quiet frame well inside the leading silence for both pre-roll
    # and end padding. The programme starts at the same sample on both sides.
    padded = bytes(rate * 2) + pcm + bytes(rate * 2)
    async with asyncio.TaskGroup() as jobs:
        left, right = (jobs.create_task(_channel(padded, rate, i)) for i in (0, 1))
    a, b = left.result(), right.result()
    if len(a) != len(b) or len(a) < FRAME * 20:
        raise ValueError("UNEQUAL_LENGTHS")
    silence = a[6 * FRAME : 7 * FRAME]
    padding = silence * ((-len(a) // FRAME) % BATCH)
    return Programme(a + padding, b + padding, silence * BATCH)
