"""Late joining a single, real encoder stream must not require earlier MP3 data."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
from contextlib import aclosing, asynccontextmanager
import io
import math
import struct
import subprocess
import wave

import pytest

from basswiesn.app.services.media_shared import SharedMP3
from basswiesn.app.services.media_transcode import available, transcode_mp3

pytestmark = [
    pytest.mark.integration,
    pytest.mark.release,
    pytest.mark.skipif(not available(), reason="local FFmpeg required to verify MP3 playback"),
]
_TONES = (500, 1000, 1500)
_JOIN = 39  # 39 x 1152 samples / 44100 Hz ≈ 1.02 seconds


async def _wav() -> AsyncIterator[bytes]:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", ""))
        for hz in _TONES:
            period = 48000 // hz
            cycle = b"".join(struct.pack("<h", round(12000 * math.sin(math.tau * i / period)))
                             for i in range(period))
            stream.writeframes(cycle * hz)
    yield buffer.getvalue()


def _frame_lengths(encoded: bytes) -> list[int]:
    """Independent check of this fixture's header, padding and bit reservoir."""
    lengths: list[int] = []
    offset = 0
    while offset < len(encoded):
        header = encoded[offset:offset + 6]
        assert len(header) == 6 and header[:2] == b"\xff\xfb"  # MPEG-1 Layer III, no CRC
        assert header[2] & 0xFC == 0x90 and header[3] >> 6 != 3  # 128 kbps, 44.1 kHz stereo
        assert int.from_bytes(header[4:6], "big") >> 7 == 0  # main_data_begin
        size = (144 * 128000 // 44100) + ((header[2] >> 1) & 1)
        lengths.append(size)
        offset += size
    assert offset == len(encoded)
    return lengths


async def _collect(reader: AsyncIterable[bytes]) -> list[bytes]:
    return [frame async for frame in reader]


async def _exercise() -> tuple[bytes, bytes]:
    paused, resume = asyncio.Event(), asyncio.Event()
    opened = closed = 0
    encoded = bytearray()

    async def gated_source() -> AsyncGenerator[bytes, None]:
        async with aclosing(transcode_mp3(_wav(), "wav", joinable=True)) as output:
            async for block in output:
                encoded.extend(block)
        lengths = _frame_lengths(bytes(encoded))
        assert len(lengths) > _JOIN
        boundary = sum(lengths[:_JOIN])
        # Pack several frames per source read, also splitting individual
        # frames. Only the explicit admission boundary is frame-aligned.
        for start, end in ((0, boundary), (boundary, len(encoded))):
            if start:
                paused.set()
                await resume.wait()
            for pos in range(start, end, 1001):
                yield bytes(encoded[pos:min(pos + 1001, end)])
                await asyncio.sleep(0)

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncIterable[bytes]]:
        nonlocal opened, closed
        opened += 1
        try:
            async with aclosing(gated_source()) as source:
                yield source
        finally:
            closed += 1

    session = SharedMP3(factory)
    async with asyncio.timeout(20), session.listen() as first:
        async with asyncio.TaskGroup() as group:
            initial = group.create_task(_collect(first))
            await paused.wait()
            assert session.stats().published_chunks == _JOIN
            async with session.listen() as second:
                resume.set()
                late = await _collect(second)
    assert opened == closed == 1
    assert session.state == "FINISHED"
    frames = initial.result()
    assert b"".join(frames) == bytes(encoded)
    assert [len(frame) for frame in frames] == _frame_lengths(bytes(encoded))
    assert late == frames[_JOIN:]
    stats = session.stats()
    assert stats.clients == stats.buffered_bytes == stats.slow_consumers == 0
    assert stats.published_bytes == len(encoded)
    assert stats.delivered_bytes == len(encoded) + sum(map(len, late))
    return bytes(encoded), b"".join(late)


def _decode_and_check(data: bytes, tones: tuple[int, ...]) -> None:
    # Each listener is decoded by its own process with no shared history.
    decoded = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe",
         "-threads", "1", "-f", "mp3", "-i", "pipe:0", "-ac", "1", "-ar", "44100",
         "-f", "s16le", "pipe:1"],
        input=data, capture_output=True, check=True, timeout=10,
    ).stdout
    samples = [v for (v,) in struct.iter_unpack("<h", decoded)]
    assert len(samples) / 44100 == pytest.approx(len(tones), abs=0.1)
    # Count rising zero crossings over each tone, clear of encoder delay
    # and boundaries. A silent or repeated tail must not count as playback.
    for second, hz in enumerate(tones):
        window = samples[44100 * second + 11025:44100 * second + 33075]
        assert max(window) > 4000
        crossings = sum(a <= 0 < b for a, b in zip(window, window[1:]))
        assert 2 * crossings == pytest.approx(hz, abs=5)


def test_one_encoder_two_independent_decoders_with_late_join() -> None:
    first, late = asyncio.run(_exercise())
    _decode_and_check(first, _TONES)
    _decode_and_check(late, _TONES[1:])
