"""Synthetic, pipe-only conversion checks. No devices, URLs or media files."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import aclosing
import io
import math
import shutil
import struct
import subprocess
from typing import Any
import wave

import pytest

from basswiesn.app.services import media_transcode as media


_LOCAL = pytest.mark.skipif(not media.available(), reason="optional local FFmpeg")
_TONE = b"".join(struct.pack("<h", int(12000 * math.sin(math.tau * i / 48))) for i in range(48))


def _audio(kind: str, seconds: int = 1, *, codec: str | None = None) -> bytes:
    pcm = _TONE * (1000 * seconds)
    if kind == "wav" and codec is None:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as stream:
            stream.setparams((1, 2, 48000, 0, "NONE", ""))
            stream.writeframes(pcm)
        return buf.getvalue()
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", "48000", "-ac", "1",
         "-i", "pipe:0", "-threads", "1", "-c:a", codec or ("flac" if kind == "flac" else "aac"),
         "-metadata", "title=private-test-title", "-f", "adts" if kind == "aac" else kind, "pipe:1"],
        input=pcm, capture_output=True, check=True, timeout=10,
    ).stdout


async def _source(data: bytes, step: int = 1001) -> AsyncIterator[bytes]:
    for pos in range(0, len(data), step):
        yield data[pos:pos + step]


async def _collect(source: AsyncIterator[bytes], kind: str) -> bytes:
    chunks = [chunk async for chunk in media.transcode_mp3(source, kind)]
    assert all(0 < len(chunk) <= 8192 for chunk in chunks)
    return b"".join(chunks)


@_LOCAL
@pytest.mark.parametrize("kind", ["flac", "wav", "aac", "mpegts"])
def test_real_local_audio_becomes_tagless_stereo_cbr(kind: str) -> None:
    data = _audio(kind)
    seconds = 2 if kind == "mpegts" else 1
    encoded = asyncio.run(_collect(_source(data * seconds), kind))
    assert b"private-test-title" not in encoded and b"ID3" not in encoded[:10]
    assert b"Xing" not in encoded[:100] and b"Info" not in encoded[:100]
    # Walk every MPEG-1 Layer III frame. Index 9 = 128 kbps, rate index 0
    # = 44.1 kHz. A final ID3v1 block or truncated frame also fails this check.
    offset = 0
    while offset < len(encoded):
        frame = encoded[offset:offset + 4]
        assert len(frame) == 4 and frame[:2] == b"\xff\xfb"
        assert frame[2] & 0xFC == 0x90 and frame[3] >> 6 != 3
        offset += 144 * 128000 // 44100 + ((frame[2] >> 1) & 1)
    assert offset == len(encoded)
    decoded = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-f", "mp3", "-i", "pipe:0", "-f", "s16le", "pipe:1"],
        input=encoded, capture_output=True, check=True, timeout=10,
    ).stdout
    assert seconds * 44100 <= len(decoded) // 4 <= seconds * 44100 + 5000
    assert max(value for (value,) in struct.iter_unpack("<h", decoded)) > 3000


def test_closed_argument_list() -> None:
    for kind, decoder in {
        "aac": "aac", "mpegts": "aac", "flac": "flac", "wav": "pcm_u8,pcm_s16le,pcm_s24le,pcm_s32le",
    }.items():
        args = media._command(kind)
        assert args[0] == "ffmpeg" and "-nostdin" in args
        assert args[args.index("-i") + 1] == "pipe:0" and args[-1] == "pipe:1"
        assert args[args.index("-format_whitelist") + 1] == kind
        assert args[args.index("-f") + 1] == kind
        assert args[args.index("-protocol_whitelist") + 1] == "pipe"
        assert args[args.index("-codec_whitelist") + 1] == decoder
        assert args[args.index("-c:a") + 1] == "libmp3lame"
        assert args.count("-threads") == 2
        assert not any("/" in arg or "\\" in arg for arg in args)


@_LOCAL
def test_last_chunk_matches_direct_encoding_even_if_reader_is_slow() -> None:
    data = _audio("wav", 3)
    expected = subprocess.run(
        media._command("wav"), input=data, capture_output=True, check=True, timeout=10,
    ).stdout
    assert len(expected) > 2 * 8192 and len(expected) % 8192 != 0

    async def delayed() -> bytes:
        result = bytearray()
        async for part in media.transcode_mp3(_source(data, 65536), "wav"):
            result.extend(part)
            await asyncio.sleep(.005)
        return bytes(result)

    assert asyncio.run(_collect(_source(data), "wav")) == expected
    assert asyncio.run(delayed()) == expected


def test_unknown_kind_and_missing_encoder_never_consume_source(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = False

    async def untouched() -> AsyncIterator[bytes]:
        nonlocal seen
        seen = True
        yield b""

    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert not media.available()
    for kind in ("hls", "mp4", "ogg", "concat", "aac -i private", "wav"):
        with pytest.raises(media.TranscodeError) as error:
            asyncio.run(_collect(untouched(), kind))
        assert error.value.code == ("FFMPEG_UNAVAILABLE" if kind == "wav" else "UNSUPPORTED_KIND")
        assert str(error.value) == error.value.code
    assert not seen


@_LOCAL
def test_malformed_wrong_codec_and_scrambled_audio_are_rejected() -> None:
    ts = _audio("mpegts")
    scrambled = bytearray(ts)
    scrambled[188 * 3 + 3] |= 0x80
    for kind, data in [
        ("wav", b""), ("flac", b"private-test-data"), ("aac", b"#EXTM3U\nprivate"),
        ("mpegts", ts[:-1]), ("mpegts", bytes(scrambled)), ("mpegts", _audio("mpegts", codec="mp2")),
    ]:
        with pytest.raises(media.TranscodeError) as error:
            asyncio.run(_collect(_source(data, 189), kind))
        assert str(error.value) == error.value.code == "TRANSCODE_FAILED"


def test_adts_boundaries_do_not_depend_on_decoder_or_chunk_size() -> None:
    # Each frame is 12 bytes. The second frame includes the optional CRC.
    plain = bytes.fromhex("ff f1 4c 40 01 9f fc") + bytes(5)
    crc = bytes.fromhex("ff f0 4c 40 01 9f fc") + bytes(5)
    valid = plain + crc
    for step in range(1, len(valid) + 1):
        parser = media._AdtsFrames()
        for start in range(0, len(valid), step):
            parser.consume(valid[start:start + step])
        parser.finish()

    for length in range(1, len(crc)):
        parser = media._AdtsFrames()
        parser.consume(plain + crc[:length])
        with pytest.raises(media.TranscodeError, match="TRANSCODE_FAILED"):
            parser.finish()

    for invalid in (bytes(7), bytes.fromhex("ff f1 4c 40 00 ff fc"), bytes.fromhex("ff f0 4c 40 01 3f fc")):
        with pytest.raises(media.TranscodeError, match="TRANSCODE_FAILED"):
            media._AdtsFrames().consume(plain + invalid)


@_LOCAL
def test_decoder_failure_after_partial_output_is_not_success() -> None:
    # The source fits the envelope, but the last ADTS frame is incomplete.
    async def check() -> None:
        received = 0
        with pytest.raises(media.TranscodeError) as error:
            async for chunk in media.transcode_mp3(_source(_audio("aac", 3)[:-30]), "aac"):
                received += len(chunk)
        assert received > 0
        assert error.value.code == "TRANSCODE_FAILED"

    asyncio.run(check())


@_LOCAL
def test_limits_are_errors_not_truncation(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _audio("wav")
    monkeypatch.setattr(media, "_MAX_SOURCE_BYTES", len(data) - 1)
    with pytest.raises(media.TranscodeError) as error:
        asyncio.run(_collect(_source(data), "wav"))
    assert error.value.code == "SOURCE_LIMIT"
    monkeypatch.setattr(media, "_MAX_SOURCE_BYTES", len(data))
    monkeypatch.setattr(media, "_MAX_OUTPUT_BYTES", 8192)
    with pytest.raises(media.TranscodeError) as error:
        asyncio.run(_collect(_source(data, len(data)), "wav"))
    assert error.value.code == "OUTPUT_LIMIT"


@pytest.fixture
def children(monkeypatch: pytest.MonkeyPatch) -> list[asyncio.subprocess.Process]:
    spawned: list[asyncio.subprocess.Process] = []
    start = asyncio.create_subprocess_exec

    async def record(*args: str, **kwargs: Any) -> asyncio.subprocess.Process:
        assert kwargs["stderr"] == asyncio.subprocess.DEVNULL
        assert "FFREPORT" not in kwargs["env"]
        child = await start(*args, **kwargs)
        spawned.append(child)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)
    return spawned


@_LOCAL
@pytest.mark.parametrize("event", ["timeout", "error", "cancel"])
def test_source_failure_reaps_child(
    event: str, children: list[asyncio.subprocess.Process], monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def check() -> None:
        reading = asyncio.Event()

        async def broken() -> AsyncIterator[bytes]:
            yield b"fLaC"
            reading.set()
            if event == "error":
                raise ValueError("private source pathname")
            await asyncio.Event().wait()

        task = asyncio.create_task(_collect(broken(), "flac"))
        await asyncio.wait_for(reading.wait(), timeout=3)
        if event == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(media.TranscodeError) as error:
                await asyncio.wait_for(task, timeout=3)
            code = "TRANSCODE_TIMEOUT" if event == "timeout" else "SOURCE_ERROR"
            assert str(error.value) == error.value.code == code
        assert len(children) == 1 and children[0].returncode is not None

    monkeypatch.setattr(media, "_SOURCE_TIMEOUT", 0.1)
    asyncio.run(check())


@_LOCAL
@pytest.mark.parametrize("abandon", [False, True])
def test_slow_consumer_cannot_strand_full_pipes(
    abandon: bool, children: list[asyncio.subprocess.Process], monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def check() -> None:
        async with aclosing(media.transcode_mp3(_source(_audio("wav", 20), 65536), "wav")) as stream:
            assert await anext(stream)
            assert len(children) == 1 and children[0].returncode is None
            if not abandon:
                # The total deadline must still work while the generator is
                # suspended at yield. It must not cancel the caller's task.
                await asyncio.wait_for(children[0].wait(), timeout=4)
                with pytest.raises(media.TranscodeError) as error:
                    await anext(stream)
                assert error.value.code == "TRANSCODE_TIMEOUT"
        assert children[0].returncode is not None

    monkeypatch.setattr(media, "_TOTAL_TIMEOUT", 1.0)
    asyncio.run(asyncio.wait_for(check(), timeout=6))


def test_deadline_rejects_queued_audio_during_worker_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    async def check() -> None:
        cleaning = asyncio.Event()
        finish = asyncio.Event()
        cleaned = asyncio.Event()

        async def convert(
            source: AsyncIterable[bytes], kind: str, command: list[str], output: asyncio.Queue[bytes],
        ) -> None:
            await output.put(b"first")
            await output.put(b"stale")
            try:
                await asyncio.Event().wait()
            finally:
                # The child has exited, but the worker still has cleanup
                # pending. Force this interleaving without relying on FFmpeg.
                cleaning.set()
                await finish.wait()
                cleaned.set()

        monkeypatch.setattr(media, "_convert", convert)
        async with aclosing(media.transcode_mp3(_source(b""), "wav")) as stream:
            assert await anext(stream) == b"first"
            await cleaning.wait()
            asyncio.get_running_loop().call_soon(finish.set)
            with pytest.raises(media.TranscodeError) as error:
                await anext(stream)
            assert error.value.code == "TRANSCODE_TIMEOUT"
            assert cleaned.is_set()

    monkeypatch.setattr(media, "available", lambda: True)
    monkeypatch.setattr(media, "_TOTAL_TIMEOUT", 0.1)
    asyncio.run(asyncio.wait_for(check(), timeout=3))
