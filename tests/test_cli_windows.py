"""Explicit local HLS snapshots: no URI fetching, chronology before media I/O."""
from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from basswiesn import cli_media as media
from basswiesn.cli_contract import OfflineError

pytestmark = pytest.mark.unit


def _window(sequence: int, *entries: str, final: bool = False) -> bytes:
    lines = [
        "#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:1",
        f"#EXT-X-MEDIA-SEQUENCE:{sequence}", *entries,
    ]
    if final:
        lines.append("#EXT-X-ENDLIST")
    return ("\n".join(lines) + "\n").encode("ascii")


def _entry(i: int) -> str:
    return f"#EXTINF:0.026122,\nPRIVATE{i}.ts"


def _args(source: Path, target: Path, *following: str) -> list[str]:
    args = ["--input", str(source), "--output", str(target), "--json"]
    for name in following:
        args.extend(("--next-window", name))
    return args


def _failure(
    source: Path, target: Path, capsys: pytest.CaptureFixture[str], *following: str,
) -> str:
    assert media.main(_args(source, target, *following)) == 2
    text = capsys.readouterr().out
    assert "private" not in text.lower() and str(source.parent) not in text
    report = json.loads(text)
    assert report["status"] == "FAIL" and report["data"] == {}
    assert not target.exists() and not list(target.parent.glob(".basswiesnctl*"))
    return str(report["checks"][0]["code"])


@pytest.mark.parametrize("names", [
    ["PRIVATE.m3u8"], ["private.M3U8"], ["A.m3u8", "a.m3u8"], ["A.m3u8", "A.m3u8"],
    ["../PRIVATE.m3u8"], ["./PRIVATE.m3u8"], ["/PRIVATE.m3u8"], [r"..\PRIVATE.m3u8"],
    ["https://example.invalid/PRIVATE.m3u8"], ["url.m3u8?PRIVATE"], ["a.m3u8#PRIVATE"],
    ["A.ts"], ["A.m3u"], ["aux.m3u8"], ["lPt1.m3u8"], ["A.b.m3u8"], ["é.m3u8"],
    ["X" * 97 + ".m3u8"], [""], [f"next{i}.m3u8" for i in range(32)],
])
def test_bad_names_rejected_before_open(
    names: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(media, "_open", lambda *_: pytest.fail("opened a file for invalid snapshot names"))
    assert _failure(tmp_path / "PRIVATE.m3u8", tmp_path / "out.mp3", capsys, *names) == "media.input"


@pytest.mark.parametrize("name", ["PRIVATE.wav", "PRIVATE.mp3", "bad.PRIVATE.m3u8"])
def test_first_name_is_also_validated(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(media, "_open", lambda *_: pytest.fail("opened a file before validating first name"))
    assert _failure(tmp_path / name, tmp_path / "out.mp3", capsys, "b.m3u8") == "media.input"


@pytest.mark.parametrize("case", ["missing", "symlink", "hardlink", "fifo", "oversize", "first_oversize"])
def test_each_snapshot_must_be_a_bounded_private_regular_input(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, last = tmp_path / "PRIVATE.m3u8", tmp_path / "end.m3u8"
    first.write_bytes(_window(7, _entry(0)))
    if case == "symlink":
        last.symlink_to(first)
    elif case == "hardlink":
        last.hardlink_to(first)
    elif case == "fifo":
        os.mkfifo(last)
    elif case == "oversize":
        last.write_bytes(bytes(65537))
    elif case == "first_oversize":
        first.write_bytes(bytes(65537))
        last.write_bytes(_window(8, _entry(1), final=True))
    monkeypatch.setattr(media, "transcode_mp3", lambda *_: pytest.fail("unexpected conversion"))
    assert _failure(first, tmp_path / "out.mp3", capsys, last.name) == "media.input"


@pytest.mark.parametrize(("final", "code"), [
    (_window(7, _entry(1), final=True), "media.window_gap"),
    (_window(4, _entry(1), final=True), "media.window_conflict"),
    (_window(5, _entry(1)), "media.window_incomplete"),
    (_window(5, "#EXTINF:1,\nhttps://example.invalid/PRIVATE.ts", final=True), "media.window_invalid"),
])
def test_plan_failure_before_any_segment_access_has_only_a_neutral_code(
    final: bytes, code: str, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    first, last = tmp_path / "PRIVATE.m3u8", tmp_path / "end.m3u8"
    first.write_bytes(_window(4, _entry(0)))
    last.write_bytes(final)
    # No segment exists. A premature attempt to open it would fail with media.input.
    assert _failure(first, tmp_path / "out.mp3", capsys, last.name) == code


def test_window_grammar_requires_explicit_opt_in_and_applies_to_the_first_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    first, last = tmp_path / "PRIVATE.m3u8", tmp_path / "end.m3u8"
    first.write_bytes(_window(4, _entry(0)))
    last.write_bytes(_window(5, _entry(1), final=True))
    target = tmp_path / "out.mp3"
    assert _failure(first, target, capsys) == "media.input"
    first.write_bytes(b"PRIVATE")
    assert _failure(first, target, capsys, last.name) == "media.window_invalid"


@pytest.mark.parametrize("reason", ["missing", "symlink", "incomplete_packet"])
def test_window_segments_pass_the_normal_file_checks(
    reason: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, last = tmp_path / "PRIVATE.m3u8", tmp_path / "end.m3u8"
    first.write_bytes(_window(4, _entry(0)))
    last.write_bytes(_window(5, _entry(1), final=True))
    packet = tmp_path / "PRIVATE0.ts"
    packet.write_bytes(b"G" + bytes(187))
    if reason == "symlink":
        (tmp_path / "PRIVATE1.ts").symlink_to(packet)
    if reason == "incomplete_packet":
        (tmp_path / "PRIVATE1.ts").write_bytes(b"G" + bytes(186))
    monkeypatch.setattr(media, "transcode_mp3", lambda *_: pytest.fail("unexpected conversion"))
    assert _failure(first, tmp_path / "out.mp3", capsys, last.name) == "media.input"


@pytest.mark.parametrize("change", ["none", "first", "middle", "last", "segment"])
def test_all_32_snapshots_and_unique_segments_stay_pinned_until_publication(
    change: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifests = [tmp_path / f"capture{i}.m3u8" for i in range(32)]
    segments = [tmp_path / f"PRIVATE{i}.ts" for i in range(32)]
    packets = [b"G" + bytes([i]) * 187 for i in range(32)]
    for i, manifest in enumerate(manifests):
        manifest.write_bytes(_window(100 + i, _entry(i), final=i == 31))
        segments[i].write_bytes(packets[i])

    async def encoder(blocks: AsyncIterator[bytes], kind: str) -> AsyncIterator[bytes]:
        assert kind == "mpegts"
        assert [block async for block in blocks] == packets
        if change != "none":
            changed = {"first": manifests[0], "middle": manifests[10], "last": manifests[-1],
                       "segment": segments[11]}[change]
            replacement = tmp_path / "replacement"
            replacement.write_bytes(changed.read_bytes())
            replacement.replace(changed)
        yield (b"\xff\xfb\x90\x00" + bytes(413)) * 16
        yield (b"\xff\xfb\x90\x00" + bytes(413)) * 16

    monkeypatch.setattr(media, "transcode_mp3", encoder)
    target = tmp_path / "out.mp3"
    following = [path.name for path in manifests[1:]]
    if change == "none":
        result = media.convert_local(manifests[0], target, 3, next_windows=following)
        assert result.status == "PASS"
        assert result.data["windows"] == result.data["input_files"] == 32
        assert result.data["duration_us"] == 32 * 26122
        assert result.data["repeated_segments"] == result.data["unchanged_windows"] == 0
    else:
        with pytest.raises(OfflineError) as caught:
            media.convert_local(manifests[0], target, 3, next_windows=following)
        assert caught.value.code == "media.input"
        assert not target.exists() and not list(tmp_path.glob(".basswiesnctl*"))


def _ffmpeg(folder: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1", *args],
        cwd=folder, input=data, capture_output=True,
        env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
        timeout=20, check=True,
    ).stdout


@pytest.mark.integration
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local FFmpeg needed for a real HLS audio recording")
@pytest.mark.parametrize("late", [False, True])
def test_real_hls_replay_has_exactly_one_copy_of_each_tone(
    late: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "PRIVATE"
    folder.mkdir(mode=0o700)
    tones = (440, 660, 880)
    sources = ";".join(
        f"sine=frequency={freq}:sample_rate=48000:duration=0.95[s{i}]" for i, freq in enumerate(tones)
    )
    _ffmpeg(
        folder, "-f", "lavfi", "-i", sources + ";[s0][s1][s2]concat=n=3:v=0:a=1",
        "-map", "0:a:0", "-ac", "2", "-threads", "1", "-c:a", "aac", "-b:a", "96k",
        "-f", "hls", "-hls_time", "1", "-hls_playlist_type", "vod", "-hls_segment_type", "mpegts",
        "-hls_segment_filename", "PRIVATE%d.ts", "original.m3u8",
    )
    vod = folder / "original.m3u8"
    lines = vod.read_text(encoding="ascii").splitlines()
    entries = [f"{line}\n{lines[i + 1]}" for i, line in enumerate(lines) if line.startswith("#EXTINF:")]
    assert len(entries) == 3
    declared = sum(int(Decimal(s[8:].split(",")[0]) * 1_000_000) for s in entries)
    first = folder / "first.m3u8"
    first.write_bytes(_window(51, *entries[:2]))
    (folder / "unchanged.m3u8").write_bytes(first.read_bytes())
    (folder / "end.m3u8").write_bytes(_window(52, *entries[1:], final=True))

    target = tmp_path / "result.mp3"
    args = _args(first, target, "unchanged.m3u8", "end.m3u8")
    if late:
        args += ["--join-after-frames", "10"]
    assert media.main(args) == 0
    text = capsys.readouterr().out
    assert "PRIVATE" not in text and ".m3u8" not in text
    report = json.loads(text)
    assert report["status"] == "PASS"
    data = report["data"]
    assert data["windows"] == 3 and data["unchanged_windows"] == 1
    assert data["repeated_segments"] == 3 and data["input_files"] == 3
    assert data["duration_us"] == declared
    assert data["input_bytes"] == sum(segment.stat().st_size for segment in folder.glob("*.ts"))
    assert data["readers"] == data["complete"] == 3 and data["radio_contacted"] is False
    assert data["output_bytes"] == target.stat().st_size
    if late:
        assert data["late_frames"] > 0 and data["skipped_frames"] == 0
        assert data["delivered_bytes"] == 2 * target.stat().st_size + data["late_bytes"]
    else:
        assert "late_frames" not in data and data["delivered_bytes"] == 3 * target.stat().st_size

    # Independently decode to PCM. Count positive zero crossings in the
    # central half-second of each tone, away from AAC/MP3 boundary padding.
    pcm = _ffmpeg(
        folder, "-protocol_whitelist", "pipe", "-f", "mp3", "-i", "pipe:0",
        "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1", data=target.read_bytes(),
    )
    samples = [v for (v,) in struct.iter_unpack("<h", pcm)]
    assert len(samples) / 8000 == pytest.approx(2.85, abs=0.15)
    for index, frequency in enumerate(tones):
        start = 2000 + index * 7600
        block = samples[start:start + 4000]
        assert max(block) > 500 and min(block) < -500
        cycles = sum(a <= 0 < b for a, b in zip(block, block[1:]))
        assert cycles * 2 == pytest.approx(frequency, abs=4)

    # Omitting the option still selects only the original VOD grammar.
    original = tmp_path / "original.mp3"
    baseline = media.convert_local(vod, original, 3, join_after_frames=10 if late else None)
    assert original.read_bytes() == target.read_bytes()
    assert {"windows", "duration_us", "unchanged_windows", "repeated_segments"}.isdisjoint(baseline.data)
