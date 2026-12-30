"""Real FFmpeg end-to-end checks with synthetic, entirely local audio."""

from __future__ import annotations

from itertools import groupby
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from basswiesn import cli_media

pytestmark = [
    pytest.mark.integration,
    pytest.mark.release,
    pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local FFmpeg required for audio round trip"),
]

_TONES = (440, 660, 940)
_SECONDS = 0.95
_RATE = 8_000
_WINDOW = _RATE // 20  # 50 ms: all three tones complete whole cycles in this interval.


def _ffmpeg(folder: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-threads", "1", *args],
        cwd=folder,
        input=data,
        capture_output=True,
        env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
        timeout=20,
        check=True,
    ).stdout


def _synthesize(folder: Path, suffix: str) -> Path:
    source = folder / f"three-tones.{suffix}"
    tones = ";".join(
        f"sine=frequency={freq}:sample_rate=48000:duration={_SECONDS}[t{i}]" for i, freq in enumerate(_TONES)
    )
    graph = tones + ";[t0][t1][t2]concat=n=3:v=0:a=1"
    encoders = {
        "wav": ["-c:a", "pcm_s16le", "-f", "wav"],
        "flac": ["-c:a", "flac", "-f", "flac"],
        "aac": ["-c:a", "aac", "-b:a", "96k", "-f", "adts"],
        "m3u8": [
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-f",
            "hls",
            "-hls_time",
            "1",
            "-hls_playlist_type",
            "vod",
            "-hls_segment_type",
            "mpegts",
            "-hls_segment_filename",
            "part%03d.ts",
        ],
    }
    _ffmpeg(
        folder,
        "-f",
        "lavfi",
        "-i",
        graph,
        "-map",
        "0:a:0",
        "-ac",
        "2",
        "-threads",
        "1",
        *encoders[suffix],
        source.name,
    )
    if suffix == "m3u8":
        entries = [
            line for line in source.read_text(encoding="ascii").splitlines() if not line.startswith("#")
        ]
        assert entries == ["part000.ts", "part001.ts", "part002.ts"]
        for entry in entries:
            packets = (folder / entry).read_bytes()
            assert len(packets) >= 188 and len(packets) % 188 == 0
            assert set(packets[::188]) == {0x47}
    return source


def _amplitude(samples: tuple[int, ...], hz: int) -> float:
    # Single-frequency projection, independent of encoder phase and delay.
    step = math.tau * hz / _RATE
    real = sum(x * math.cos(i * step) for i, x in enumerate(samples))
    imag = sum(x * math.sin(i * step) for i, x in enumerate(samples))
    return 2 * math.hypot(real, imag) / len(samples)


def _assert_audio(output: Path) -> None:
    # Force MP3 demuxing, then inspect the decoded samples, not declared timestamps.
    pcm = _ffmpeg(
        output.parent,
        "-protocol_whitelist",
        "pipe",
        "-f",
        "mp3",
        "-i",
        "pipe:0",
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        str(_RATE),
        "-f",
        "s16le",
        "pipe:1",
        data=output.read_bytes(),
    )
    samples = tuple(x for (x,) in struct.iter_unpack("<h", pcm))
    assert len(samples) / _RATE == pytest.approx(len(_TONES) * _SECONDS, abs=0.15)
    detected: list[int] = []
    for offset in range(0, len(samples) - _WINDOW + 1, _WINDOW):
        window = samples[offset : offset + _WINDOW]
        peaks = sorted((_amplitude(window, hz), hz) for hz in _TONES)
        strength, frequency = peaks[-1]
        # Ignore only weak or ambiguous windows (padding, tone boundaries).
        if strength > 700 and strength > 3 * peaks[-2][0]:
            detected.append(frequency)
    intervals = [(hz, len(list(block)) * _WINDOW / _RATE) for hz, block in groupby(detected)]
    assert [hz for hz, _ in intervals] == list(_TONES), intervals
    for _, seconds in intervals:
        assert seconds == pytest.approx(_SECONDS, abs=0.12), intervals


@pytest.mark.parametrize("suffix", ["m3u8", "flac", "aac", "wav"])
def test_local_media_to_three_readers_preserves_audio(
    suffix: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inputs = tmp_path / "input"
    private = tmp_path / "private"
    inputs.mkdir(mode=0o700)
    private.mkdir(mode=0o700)
    source = _synthesize(inputs, suffix)
    output = private / "result.mp3"
    code = cli_media.main(
        [
            "--json",
            "--input",
            str(source),
            "--output",
            str(output),
            "--readers",
            "3",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert code == 0 and report["status"] == "PASS", report
    assert report["command"] == "media-lab" and report["offline"] is True
    data = report["data"]
    assert data["complete"] == data["readers"] == 3
    assert data["radio_contacted"] is False
    assert data["output_bytes"] == output.stat().st_size > 0
    _assert_audio(output)
