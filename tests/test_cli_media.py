"""LAB failures must not publish incomplete output or expose local input paths."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import BinaryIO
from unittest.mock import patch
import wave

import pytest

from basswiesn import cli_media as media
from basswiesn.app.services.media_lab import Delivery
from basswiesn.app.services.media_transcode import TranscodeError
from basswiesn.cli_contract import OfflineError

pytestmark = pytest.mark.unit


def _failure(source: Path, target: Path, capsys: pytest.CaptureFixture[str]) -> str:
    status = media.main(["--input", str(source), "--output", str(target), "--json"])
    text = capsys.readouterr().out
    assert str(source.parent) not in text and "PRIVATE" not in text
    report = json.loads(text)
    assert status == 2 and report["status"] == "FAIL" and report["data"] == {}
    assert not list(target.parent.glob(".basswiesnctl*"))
    return str(report["checks"][0]["code"])


def test_direct_vbr_mp3_is_byte_identical_for_all_readers_without_ffmpeg(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(media, "transcode_mp3", lambda *_: pytest.fail("unexpected conversion"))
    source, target = tmp_path / "PRIVATE.MP3", tmp_path / "copy.mp3"
    # MPEG-1 Layer III silent frames, stereo, variable bitrate, > 1 input chunk.
    audio = (b"\xff\xfb\x90\x00" + bytes(413) + b"\xff\xfb\xa2\x40" + bytes(519)) * 100
    source.write_bytes(audio)
    assert media.main(["--input", str(source), "--output", str(target), "--readers", "8", "--json"]) == 0
    text = capsys.readouterr().out
    assert "PRIVATE" not in text and str(tmp_path) not in text
    report = json.loads(text)
    assert report["status"] == "PASS"
    assert [item["code"] for item in report["checks"]] == ["media.passthrough", "media.distribution"]
    data = report["data"]
    assert (data["kind"], data["mode"]) == ("mp3", "PASSTHROUGH")
    assert data["radio_contacted"] is False
    assert data["complete"] == data["readers"] == 8
    assert data["delivered_bytes"] == 8 * len(audio)
    assert data["output_bytes"] == data["input_bytes"] == len(audio)
    assert source.read_bytes() == target.read_bytes() == audio
    assert "late_bytes" not in data and "join_after_frames" not in data


def test_join_keeps_full_raw_stream_and_counts_only_the_actual_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(media, "transcode_mp3", lambda *_: pytest.fail("unexpected conversion"))
    source, target = tmp_path / "PRIVATE.mp3", tmp_path / "copy.mp3"
    initial = b"\xff\xfb\x90\x00" + bytes(413)
    dependent = initial[:4] + b"\x00\x80" + initial[6:]  # main_data_begin = 1
    suffix = (b"\xff\xfb\xa2\x40" + bytes(519)) * 4
    audio = initial * 3 + dependent * 2 + suffix
    source.write_bytes(audio)
    assert media.main([
        "--input", str(source), "--output", str(target), "--readers", "8", "--join-after-frames", "3", "--json",
    ]) == 0
    text = capsys.readouterr().out
    assert "identical bytes" not in text and "PRIVATE" not in text
    report = json.loads(text)
    assert report["status"] == "PASS"
    data = report["data"]
    assert (data["mode"], data["radio_contacted"]) == ("PASSTHROUGH", False)
    assert data["complete"] == data["readers"] == 8
    assert (data["join_after_frames"], data["skipped_frames"]) == (3, 2)
    assert data["late_frames"] == 4 and data["late_bytes"] == len(suffix)
    assert data["delivered_bytes"] == 7 * len(audio) + len(suffix)
    assert data["output_bytes"] == len(audio)
    assert target.read_bytes() == source.read_bytes() == audio


@pytest.mark.parametrize("reason", ["at_end", "beyond_end", "no_reset", "damaged_tail", "tagged"])
def test_failed_join_discards_every_byte(
    reason: str, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    source, target = tmp_path / "PRIVATE.mp3", tmp_path / "copy.mp3"
    frame = b"\xff\xfb\x90\x00" + bytes(413)
    dependent = frame[:4] + b"\x00\x80" + frame[6:]
    source.write_bytes({
        "at_end": frame,
        "beyond_end": frame * 3,
        "no_reset": frame + dependent * 3,
        "damaged_tail": frame * 8 + frame[:-1],
        "tagged": b"ID3PRIVATE" + frame * 3,
    }[reason])
    n = "100000" if reason == "beyond_end" else "1"
    assert media.main(["--input", str(source), "--output", str(target), "--join-after-frames", n, "--json"]) == 2
    text = capsys.readouterr().out
    assert str(tmp_path) not in text and "PRIVATE" not in text
    report = json.loads(text)
    assert report["status"] == "FAIL" and report["data"] == {}
    assert report["checks"][0]["code"] == "media.mismatch"
    assert not target.exists() and not list(tmp_path.glob(".basswiesnctl*"))


@pytest.mark.parametrize("readers,count", [(1, 1), (2, 0), (3, -1), (2, 100001), (3, True)])
def test_join_bounds_precede_file_access(tmp_path: Path, readers: int, count: int) -> None:
    with pytest.raises(OfflineError) as caught:
        media.convert_local(tmp_path / "missing.mp3", tmp_path / "output.mp3", readers, join_after_frames=count)
    assert caught.value.code == "media.join"


def test_missing_encoder_is_not_reported_as_an_unsuitable_join(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, target = tmp_path / "tone.wav", tmp_path / "copy.mp3"
    source.write_bytes(b"fixture")
    monkeypatch.setenv("PATH", "")
    with pytest.raises(OfflineError) as caught:
        media.convert_local(source, target, 2, join_after_frames=1)
    assert caught.value.code == "media.ffmpeg_unavailable" and not target.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local FFmpeg required for WAV conversion")
def test_join_transcodes_once_and_reports_a_real_suffix(tmp_path: Path) -> None:
    source, target = tmp_path / "tone.wav", tmp_path / "tone.mp3"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
        stream.writeframes((b"\x00\x10" * 50 + b"\x00\xf0" * 50) * 882)
    with patch.object(asyncio, "create_subprocess_exec", wraps=asyncio.create_subprocess_exec) as spawned:
        result = media.convert_local(source, target, 2, join_after_frames=7)
    assert spawned.await_count == 1
    command = spawned.call_args.args
    assert command[command.index("-reservoir") + 1] == "0"
    assert result.status == "PASS" and result.data["mode"] == "TRANSCODE"
    assert result.data["complete"] == 2 and result.data["skipped_frames"] == 0
    # Verify the actual frame count and byte boundary independently of
    # the rehearsal's parser. The encoder emits 128 kbps, 44.1 kHz.
    audio = target.read_bytes()
    offsets: list[int] = []
    offset = 0
    while offset < len(audio):
        offsets.append(offset)
        assert audio[offset:offset + 2] == b"\xff\xfb"
        assert audio[offset + 4] == 0 and not audio[offset + 5] & 0x80
        offset += 417 + ((audio[offset + 2] >> 1) & 1)
    assert offset == len(audio) and len(offsets) > 7
    assert result.data["late_frames"] == len(offsets) - 7
    assert result.data["late_bytes"] == len(audio) - offsets[7]
    assert result.data["delivered_bytes"] == 2 * len(audio) - offsets[7]


@pytest.mark.parametrize("error", ["id3", "xing", "trailing_tag", "truncated", "changed_rate", "too_large"])
def test_direct_mp3_never_publishes_invalid_or_tagged_input(
    error: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media, "transcode_mp3", lambda *_: pytest.fail("unexpected conversion"))
    source, target = tmp_path / "PRIVATE.mp3", tmp_path / "copy.mp3"
    frame = b"\xff\xfb\x90\x00" + bytes(413)
    if error == "too_large":
        with source.open("wb") as stream:
            stream.truncate(32 * 1024 * 1024 + 1)
        assert _failure(source, target, capsys) == "media.input"
    else:
        source.write_bytes({
            "id3": b"ID3PRIVATE" + frame,
            "xing": frame[:36] + b"Xing" + frame[40:],
            "trailing_tag": frame * 200 + b"TAG" + bytes(125),
            "truncated": frame * 200 + frame[:-1],
            "changed_rate": frame + b"\xff\xfb\x94\x00" + bytes(380),
        }[error])
        assert _failure(source, target, capsys) == "media.mp3_framing"
    assert not target.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local FFmpeg required to create real VBR fixture")
@pytest.mark.parametrize("join", [False, True])
def test_real_vbr_copy_needs_no_encoder_or_decoder(
    join: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-ar", "48000", "-ac", "1", "-threads", "1", "-c:a", "libmp3lame", "-q:a", "3",
            *(["-reservoir", "0"] if join else []),
            "-write_xing", "0", "-id3v2_version", "0", "-write_id3v1", "0", "-f", "mp3", "pipe:1",
        ],
        env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
        capture_output=True, timeout=20, check=True,
    ).stdout
    source, target = tmp_path / "tone.mp3", tmp_path / "copy.mp3"
    source.write_bytes(audio)
    monkeypatch.setenv("PATH", "")
    extra = ["--join-after-frames", "7"] if join else []
    assert media.main(["--input", str(source), "--output", str(target), "--json", *extra]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["mode"] == "PASSTHROUGH"
    if join:
        assert data["join_after_frames"] == 7 and data["skipped_frames"] == 0
        assert 0 < data["late_bytes"] < len(audio)
        assert data["delivered_bytes"] == 2 * len(audio) + data["late_bytes"]
    assert target.read_bytes() == audio


def test_direct_copy_verifies_staged_bytes_before_publication(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, target = tmp_path / "PRIVATE.mp3", tmp_path / "copy.mp3"
    source.write_bytes((b"\xff\xfb\x90\x00" + bytes(413)) * 10)
    original = media._convert

    async def altered(
        inputs: list[tuple[BinaryIO, os.stat_result]], kind: str, readers: int, output: BinaryIO,
        *, join_after_frames: int | None = None,
    ) -> Delivery:
        assert join_after_frames is None
        result = await original(inputs, kind, readers, output)
        output.seek(-1, os.SEEK_END)
        output.write(b"\x01")
        return result

    monkeypatch.setattr(media, "_convert", altered)
    assert _failure(source, target, capsys) == "media.mismatch"
    assert not target.exists()


def test_flac_streaminfo_duration_uses_full_sample_count_and_rewinds() -> None:
    def header(rate: int, samples: int) -> BytesIO:
        # Last metadata block, stereo, 24 bits per sample.
        fields = (rate << 44) | (1 << 41) | (23 << 36) | samples
        return BytesIO(b"fLaC\x80\x00\x00\x22" + bytes(10) + fields.to_bytes(8, "big") + bytes(16))

    stream = header(48000, 4_800_000_000)
    assert media._flac_duration_us(stream) == 100_000_000_000
    assert stream.tell() == 0
    assert media._flac_duration_us(header(48000, 0)) is None
    for bad in (header(0, 100), BytesIO(b"fLaC")):
        with pytest.raises(OfflineError):
            media._flac_duration_us(bad)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local FFmpeg required for real FLAC frames")
def test_complete_flac_and_copy_cut_at_a_valid_frame_boundary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    def ffmpeg(*args: str) -> bytes:
        return subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1", *args],
            cwd=tmp_path, env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
            capture_output=True, timeout=20, check=True,
        ).stdout

    source = tmp_path / "PRIVATE.flac"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=600:sample_rate=44100:duration=12", "-c:a", "flac", source.name)
    target = tmp_path / "full.mp3"
    assert media.main(["--input", str(source), "--output", str(target), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "PASS"
    pcm = ffmpeg("-i", target.name, "-f", "s16le", "-ac", "1", "-ar", "44100", "pipe:1")
    assert len(pcm) / 2 / 44100 == pytest.approx(12, abs=0.15)

    # Copy complete FLAC frames only. Preserve the original STREAMINFO so
    # the partial copy still declares 12 s despite ending on a valid frame.
    frames = ffmpeg("-i", source.name, "-map", "0:a:0", "-c:a", "copy", "-frames:a", "17", "-f", "data", "pipe:1")
    full = source.read_bytes()
    assert frames and len(frames) < len(full) // 2
    source.write_bytes(full[:full.index(frames) + len(frames)])
    partial = tmp_path / "partial.mp3"
    assert _failure(source, partial, capsys) == "media.mismatch"
    assert not partial.exists()


@pytest.mark.parametrize("kind", ["exists", "symlink", "hardlink", "fifo", "directory",
                                   "large", "destination", "permissions", "broken_list", "missing_segment"])
def test_invalid_paths_never_start_encoder(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "PRIVATE.wav"
    source.write_bytes(b"fixture")
    target = tmp_path / "new.mp3"
    if kind == "exists":
        target.write_bytes(b"preserve")
    elif kind == "symlink":
        link = tmp_path / "link.wav"
        link.symlink_to(source)
        source = link
    elif kind == "hardlink":
        (tmp_path / "copy.wav").hardlink_to(source)
    elif kind == "fifo":
        source = tmp_path / "pipe.wav"
        os.mkfifo(source)
    elif kind == "directory":
        source = tmp_path / "directory.wav"
        source.mkdir()
    elif kind == "large":
        with source.open("wb") as stream:
            stream.truncate(128 * 1024 * 1024 + 1)
    elif kind == "destination":
        target = tmp_path / "bad.txt"
    elif kind == "permissions":
        folder = tmp_path / "public"
        folder.mkdir()
        folder.chmod(0o755)
        target = folder / "test.mp3"
    else:
        source = tmp_path / "PRIVATE.m3u8"
        segment = "https://example.invalid/PRIVATE.ts" if kind == "broken_list" else "missing.ts"
        source.write_text("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n"
                          "#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-PLAYLIST-TYPE:VOD\n"
                          f"#EXTINF:1,\n{segment}\n#EXT-X-ENDLIST\n", encoding="ascii")
    monkeypatch.setattr(media, "transcode_mp3", lambda *_: pytest.fail("unexpected conversion"))
    _failure(source, target, capsys)
    if kind == "exists":
        assert target.read_bytes() == b"preserve"
    else:
        assert not target.exists()


@pytest.mark.parametrize("kind", ["changed", "bad_tail", "bad_header", "late_exit", "missing_ffmpeg",
                                   "late_target", "duration", "missing_folder"])
def test_unverified_bytes_are_discarded(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "PRIVATE.wav"
    source.write_bytes(b"fixture")
    target = tmp_path / "new.mp3"
    if kind == "duration":
        source = tmp_path / "PRIVATE.m3u8"
        source.write_text("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n"
                          "#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-PLAYLIST-TYPE:VOD\n"
                          "#EXTINF:1,\npart.ts\n#EXT-X-ENDLIST\n", encoding="ascii")
        (tmp_path / "part.ts").write_bytes(b"G" * 188)
    if kind == "missing_folder":
        target = tmp_path / "missing" / "new.mp3"

    async def encoder(blocks: AsyncIterator[bytes], codec: str) -> AsyncIterator[bytes]:
        if kind == "missing_ffmpeg":
            raise TranscodeError("FFMPEG_UNAVAILABLE")
        async for _ in blocks:
            pass
        yield b"\xff\xfb\x90\x00" + bytes(413)
        if kind == "late_exit":
            raise TranscodeError("TRANSCODE_FAILED")
        if kind == "bad_header":
            yield b"not a frame"
        if kind == "bad_tail":
            yield b"\xff\xfb\x90\x00"
        if kind == "changed":
            source.write_bytes(b"new")
        if kind == "late_target":
            target.write_bytes(b"preserve")

    monkeypatch.setattr(media, "transcode_mp3", encoder)
    result = _failure(source, target, capsys)
    if kind in {"late_target", "missing_folder"}:
        assert result == "media.output"
    if kind == "late_target":
        assert target.read_bytes() == b"preserve"
    else:
        assert not target.exists()
