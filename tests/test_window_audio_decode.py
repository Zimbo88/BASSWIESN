"""Live HLS over memory callbacks, from real synthetic AAC/TS to decoded MP3."""
from __future__ import annotations

import asyncio
from contextlib import aclosing
import math
import os
from pathlib import Path
import struct
import subprocess

import pytest

from basswiesn.app.services.media_transcode import available, transcode_mp3
from basswiesn.app.services.media_window_stream import WindowStream

pytestmark = [
    pytest.mark.integration,
    pytest.mark.release,
    pytest.mark.skipif(not available(), reason="FFmpeg needed to mux and decode synthetic audio"),
]

_HZ = (400, 1000, 500, 800, 600, 750)
_RATE = 12000


def _ffmpeg(folder: Path, pcm: bytes, *options: str) -> bytes:
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
         "-protocol_whitelist", "pipe", *options],
        input=pcm, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=folder,
        env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
        timeout=15, check=True,
    ).stdout


def _mux(folder: Path) -> tuple[list[bytes], dict[str, bytes]]:
    # One continuous track; the last tone ends early to leave room for AAC
    # frame rounding without creating a seventh, very short segment.
    raw = bytearray()
    for hz in _HZ:
        for i in range(48000):
            sample = round(14000 * math.sin(math.tau * hz * i / 48000))
            raw.extend(struct.pack("<h", sample))
    del raw[-2 * 7200:]
    _ffmpeg(
        folder, bytes(raw), "-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-threads", "1", "-f", "hls",
        "-start_number", "31", "-hls_time", "1", "-hls_list_size", "0",
        "-hls_segment_filename", "tone%02d.ts", "playlist.m3u8",
    )
    lines = (folder / "playlist.m3u8").read_bytes().splitlines()
    durations = [line for line in lines if line.startswith(b"#EXTINF:")]
    names = [f"tone{31 + n}.ts" for n in range(len(_HZ))]
    assert [line.decode() for line in lines if line.endswith(b".ts")] == names
    segments = {name: (folder / name).read_bytes() for name in names}
    assert len(durations) == len(segments)
    return durations, segments


async def _listen(durations: list[bytes], segments: dict[str, bytes]) -> bytes:
    names = list(segments)
    requested: list[str] = []
    pauses: list[float] = []
    first_output = asyncio.Event()
    updates = iter([0, None, 0, 1, 2, 3])
    final_sent = False

    async def read_window() -> bytes:
        nonlocal final_sent
        start = next(updates)
        if start is None:
            raise TimeoutError("synthetic: retry the playlist")
        if start == 3:
            # Hand the encoder five distinct segments before revealing
            # ENDLIST. A reader buffering everything until EOF would deadlock.
            await first_output.wait()
            assert requested == names[:5]
            final_sent = True
        lines = [
            b"#EXTM3U", b"#EXT-X-VERSION:3", b"#EXT-X-TARGETDURATION:1",
            f"#EXT-X-MEDIA-SEQUENCE:{31 + start}".encode(),
        ]
        for n in range(start, start + 3):
            lines.extend((durations[n], names[n].encode()))
        if final_sent:
            lines.append(b"#EXT-X-ENDLIST")
        return b"\n".join(lines) + b"\n"

    async def read_segment(name: str) -> bytes:
        requested.append(name)
        return segments[name]

    async def fake_sleep(seconds: float) -> None:
        pauses.append(seconds)
        await asyncio.sleep(0)

    source = WindowStream(read_window, read_segment, sleep=fake_sleep)
    stream = bytearray()
    async with (
        asyncio.timeout(20),
        aclosing(source.packets()) as audio,
        aclosing(transcode_mp3(audio, "mpegts", joinable=True)) as encoded,
    ):
        async for part in encoded:
            stream.extend(part)
            if stream and not final_sent:
                first_output.set()
    assert first_output.is_set() and final_sent
    assert requested == names
    assert source.state == "COMPLETE" and source.retries == 1
    # First window, retry delay, unchanged window, then two advances.
    assert pauses == [1, 0.5, 0.5, 1, 1]
    return bytes(stream)


def _frequency(samples: tuple[float, ...]) -> float:
    # Fit x[n-1] + x[n+1] = 2 cos(omega) x[n] to the decoded waveform.
    centers = samples[1:-1]
    power = math.fsum(x * x for x in centers)
    assert power / len(centers) > 0.005
    product = math.fsum((a + c) * b for a, b, c in zip(samples, centers, samples[2:]))
    return math.acos(product / (2 * power)) * _RATE / math.tau


def test_window_timeout_and_sliding_overlap_preserve_continuous_audio(tmp_path: Path) -> None:
    encoded = asyncio.run(_listen(*_mux(tmp_path)))
    pcm = _ffmpeg(
        tmp_path, encoded, "-f", "mp3", "-i", "pipe:0",
        "-ar", str(_RATE), "-ac", "1", "-f", "f32le", "pipe:1",
    )
    samples = struct.unpack(f"<{len(pcm) // 4}f", pcm)
    assert len(samples) / _RATE == pytest.approx(5.85, abs=0.12)
    # Sample both halves of each tone away from transitions and codec padding.
    for index, hz in enumerate(_HZ):
        for offset in (0.2, 0.6):
            start = index * _RATE + round(offset * _RATE)
            assert _frequency(samples[start:start + _RATE // 6]) == pytest.approx(hz, abs=5)
