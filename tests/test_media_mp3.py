"""MPEG-1 Layer III structural fixtures, plus optional real encoder evidence."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
import os
import shutil
import subprocess

import pytest

from basswiesn.app.services.media_mp3 import (
    MAX_CHUNK_BYTES, MAX_FRAME_BYTES, MP3Error, MP3Frame, mp3_frames,
)

pytestmark = pytest.mark.unit


def _frame(
    header: bytes = b"\xff\xfb\x90\x00", size: int = 417, *,
    back: int = 0, last_record: int = 0, marker: bytes = b"",
) -> bytes:
    info_bytes = 17 if header[3] >> 6 == 3 else 32
    info = (back << (8 * info_bytes - 9)) | last_record
    return (header + info.to_bytes(info_bytes, "big") + marker).ljust(size, b"\x00")


async def _source(*chunks: bytes) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


def _collect(*chunks: bytes) -> list[MP3Frame]:
    async def collect() -> list[MP3Frame]:
        return [frame async for frame in mp3_frames(_source(*chunks))]

    return asyncio.run(collect())


def test_no_lookahead_and_early_close_leave_source_with_caller() -> None:
    async def check() -> None:
        async def live() -> AsyncGenerator[bytes, None]:
            yield _frame()
            pytest.fail("unexpected pull for next header")

        async with aclosing(live()) as source, aclosing(mp3_frames(source)) as stream:
            first = await anext(stream)
            assert first == MP3Frame(_frame(), 44100, 2, 128, 0)
            assert first.reservoir_reset

    asyncio.run(check())


@pytest.mark.parametrize("stride", [1, 2, 3, 5, 37, 416, 417, 418, 555, 8192, 65536])
def test_split_stereo_vbr_and_reservoir_across_arbitrary_chunks(stride: int) -> None:
    parts = [
        _frame(),
        _frame(b"\xff\xfb\xa2\x40", 523, back=200),  # 160 kbps, padding, joint stereo
        _frame(b"\xff\xfb\x10\x00", 104, back=511),
        _frame(back=0),
    ]
    data = b"".join(parts)
    frames = _collect(b"", *(data[i:i + stride] for i in range(0, len(data), stride)), b"")
    assert [frame.data for frame in frames] == parts
    assert [frame.bitrate_kbps for frame in frames] == [128, 160, 32, 128]
    assert [frame.main_data_begin for frame in frames] == [0, 200, 511, 0]
    assert [frame.reservoir_reset for frame in frames] == [True, False, False, True]
    assert {(frame.channels, frame.sample_rate) for frame in frames} == {(2, 44100)}


def test_mono_and_maximum_size() -> None:
    smallest = _frame(b"\xff\xfb\x14\xc0", 96)
    assert _collect(smallest) == [MP3Frame(smallest, 48000, 1, 32, 0)]
    largest = _frame(b"\xff\xfb\xea\xc0", 1441)
    assert len(largest) == MAX_FRAME_BYTES
    assert _collect(largest) == [MP3Frame(largest, 32000, 1, 320, 0)]


@pytest.mark.parametrize("data", [
    b"", b"\xff", b"\xff\xfb\x90", _frame()[:-1], _frame() + b"\xff", _frame() * 2 + _frame()[:-1],
    b"ID3PRIVATE" + _frame(), _frame() + b"TAG" + bytes(125), _frame() + b"APETAGEX" + bytes(24),
    _frame() + b"gap" + _frame(), _frame(marker=b"Xing"), _frame(marker=b"Info"),
    _frame(marker=b"VBRI"), _frame(b"\xff\xfb\x90\xc0", marker=bytes(15) + b"VBRI"),
    _frame(b"\xff\xfb\x90\xc0", marker=b"Xing"),
    b"\xff\xfa\x90\x00", b"\xff\xf3\x90\x00", b"\xff\xfd\x90\x00", b"\xff\xfb\x00\x00",
    b"\xff\xfb\xf0\x00", b"\xff\xfb\x9c\x00", b"\xff\xfb\x90\x02", b"\xff\xfb\x90\x80",
    _frame() + _frame(b"\xff\xfb\x94\x00", 384), _frame() + _frame(b"\xff\xfb\x90\xc0"),
    _frame(back=1), _frame() + _frame(back=382),
    _frame(last_record=289 << 38),  # more than 576 spectral lines
    _frame(last_record=1 << 25),  # window switching but no block type
    _frame(last_record=3049 << 47),  # main data longer than 381-byte payload
    _frame(last_record=3048 << 47) + _frame(back=1),  # previous frame exhausted its data
])
def test_bad_structure_or_tags_fail_without_resync(data: bytes) -> None:
    with pytest.raises(MP3Error) as caught:
        _collect(data)
    assert "PRIVATE" not in str(caught.value)


def test_empty_stream_and_oversized_or_nonbytes_chunks_rejected() -> None:
    with pytest.raises(MP3Error):
        _collect()
    # Valid framing does not override the per-pull size bound.
    frame = _frame()
    data = frame * (MAX_CHUNK_BYTES // len(frame) + 1)
    assert len(_collect(data[:MAX_CHUNK_BYTES], data[MAX_CHUNK_BYTES:])) == len(data) // len(frame)
    with pytest.raises(MP3Error):
        _collect(data)
    with pytest.raises(MP3Error):
        _collect(bytearray(frame))  # type: ignore[arg-type]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local FFmpeg needed to generate live VBR examples")
@pytest.mark.parametrize("channels,rate", [(1, 32000), (2, 44100), (2, 48000)])
def test_real_untagged_vbr(channels: int, rate: int) -> None:
    data = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=600:duration=1.1",
            "-ar", str(rate), "-ac", str(channels), "-threads", "1", "-c:a", "libmp3lame", "-q:a", "2",
            "-write_xing", "0", "-id3v2_version", "0", "-write_id3v1", "0", "-f", "mp3", "pipe:1",
        ],
        env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
        capture_output=True, timeout=20, check=True,
    ).stdout
    frames = _collect(*(data[i:i + 53] for i in range(0, len(data), 53)))
    assert b"".join(frame.data for frame in frames) == data
    assert {(frame.channels, frame.sample_rate) for frame in frames} == {(channels, rate)}
    assert len({frame.bitrate_kbps for frame in frames}) > 1
    assert frames[0].reservoir_reset and any(not frame.reservoir_reset for frame in frames)
