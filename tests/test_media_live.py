"""A real private encoder, fake network and no radio, filesystem or URL output."""
import asyncio
from contextlib import aclosing
import os
import subprocess

import httpx
import pytest

from basswiesn.app.services import media_public, media_transcode as codec
from basswiesn.app.services.media_fanout import SlowConsumer, SourceFailed
from basswiesn.app.services.media_live import LiveSession, check_listeners
from basswiesn.app.services.media_mp3 import MP3Error, live_entry, mp3_frames
from test_media_public import Body, Sender, response
from test_media_shared import frame
from test_media_transcode import _audio
from test_window_audio_decode import _mux

pytestmark = [pytest.mark.integration, pytest.mark.release]


@pytest.fixture
def isolated():
    try:
        command = codec._isolated_command("aac")
    except codec.TranscodeError:
        pytest.skip("Optional non-root Linux live conversion profile not installed")
    run = subprocess.run(
        command[:command.index("--dev") + 3] + ["-version"], capture_output=True,
        env={"PATH": "/usr/bin", "LC_ALL": "C"}, timeout=5,
    )
    if run.returncode:
        pytest.skip("Local isolated decoder cannot start: requires unprivileged user namespaces")


async def chunks(*parts):
    for part in parts:
        yield part


@pytest.mark.parametrize("cut", [0, 1, 2, 4, 1024, 32767])
def test_direct_mp3_admits_independent_entry_once(cut):
    async def verify():
        payload = frame(3) + frame(4, back=10)
        data = b"p" * cut + payload
        source = chunks(data[:cut+1], data[cut+1:cut+9], data[cut+9:-2], data[-2:])
        assert b"".join([part async for part in live_entry(source)]) == payload
        # The file reader still rejects a prefix.
        if cut:
            with pytest.raises(MP3Error):
                _ = [p async for p in mp3_frames(chunks(data))]
    asyncio.run(verify())


@pytest.mark.parametrize("data", [
    b"p" * 32768 + frame(2) * 2, frame(1), b"ID3" + frame(2) * 2, frame(2, back=1) * 4,
    frame(1) * 2 + b"bad" + frame(2) * 3,
])
def test_no_resync_after_admission_or_past_limit(data):
    async def verify():
        with pytest.raises(MP3Error):
            _ = [p async for p in mp3_frames(live_entry(chunks(data)))]
    asyncio.run(verify())


def test_eight_listeners_one_request_no_subprocess_no_tail(monkeypatch):
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: pytest.fail("unnecessary encoder"))
    reply = response("audio/mpeg", b"tail" + frame(1, back=1) + frame(2) * 20, AssertionError())
    sender = Sender(reply)
    session = LiveSession(sender.reader, "mp3")
    assert sender.requests == []
    result = asyncio.run(check_listeners(session, readers=8, frames=12))
    assert result["status"] == "SAMPLE_VERIFIED" and result["requests"] == 1
    assert result["delivered_bytes"] == 8 * result["mp3_bytes_each"] == 8 * 12 * 417
    assert result["elapsed_ms"] >= 200
    assert reply.stream.closed and not session.audio.stats().clients


def test_slow_consumer_never_backpressures_fast_one():
    async def verify():
        session = LiveSession(Sender(response("audio/mpeg", frame(1) * 50)).reader, "mp3")
        async with session.audio.listen() as slow, session.audio.listen() as fast:
            for _ in range(35):
                assert await anext(fast) == frame(1)
            with pytest.raises(SlowConsumer):
                await anext(slow)
        assert session.audio.stats().slow_consumers == 1
        assert session.audio.state == "ABANDONED"
    asyncio.run(verify())


def test_disconnect_is_not_success_or_implicit_retry():
    sender = Sender(response("audio/mpeg", frame(1) * 4))
    session = LiveSession(sender.reader, "mp3")
    with pytest.raises(SourceFailed):
        asyncio.run(check_listeners(session, readers=2, frames=7))
    assert len(sender.requests) == 1 and session.failure == "STREAM_ENDED"


def test_rate_limit_is_shared_across_manifests(monkeypatch):
    monkeypatch.setattr(media_public, "_BURST", 10)
    monkeypatch.setattr(media_public, "_BYTES_PER_SECOND", 0)
    sender = Sender(response("audio/mpegurl", b"1234567"), response("audio/mpegurl", b"1234567"))
    async def verify():
        async with aclosing(sender.reader):
            assert await sender.reader.window() == b"1234567"
            with pytest.raises(media_public.StationError, match="INPUT_RATE"):
                await sender.reader.window()
    asyncio.run(verify())


def test_decoder_never_falls_back_to_unisolated_host(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: pytest.fail("host fallback"))
    sender = Sender()
    session = LiveSession(sender.reader, "aac")
    with pytest.raises(SourceFailed):
        asyncio.run(check_listeners(session, readers=1, frames=5))
    assert not sender.requests and session.failure == "ISOLATION_UNAVAILABLE"


def test_isolated_aac_ignores_file_totals_and_reaps_on_last_exit(isolated, monkeypatch):
    monkeypatch.setattr(codec, "_TOTAL_TIMEOUT", 0.001)
    monkeypatch.setattr(codec, "_MAX_SOURCE_BYTES", 1024)
    monkeypatch.setattr(codec, "_MAX_OUTPUT_BYTES", 1024)
    original = asyncio.create_subprocess_exec
    children = []

    async def start(*args, **kwargs):
        assert "/usr/bin/bwrap" in args and "--unshare-all" in args
        assert args[args.index("-i") + 1] == "pipe:0"
        assert not any("https" in arg for arg in args)
        child = await original(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    # A finite response can reach EOF while the decoder is still prefetching.
    # Hold the broadcaster open until the last receiver leaves.
    class StationBody(Body):
        async def __aiter__(self):
            yield self.chunks[0]
            await asyncio.Event().wait()

    reply = response("audio/aac")
    reply.stream = StationBody(_audio("aac", 5))
    sender = Sender(reply)
    session = LiveSession(sender.reader, "aac")
    result = asyncio.run(check_listeners(session, readers=3, frames=15))
    assert result["mp3_bytes_each"] > 1024
    assert reply.stream.closed and len(children) == 1 and children[0].returncode is not None


def test_hls_real_segments_timeout_retry_and_shared_output(isolated, tmp_path):
    durations, segments = _mux(tmp_path)
    names = list(segments)
    def window(index, end=False):
        lines = [b"#EXTM3U", b"#EXT-X-VERSION:3", b"#EXT-X-TARGETDURATION:1",
                 f"#EXT-X-MEDIA-SEQUENCE:{index}".encode()]
        for n in range(index, index + 3):
            lines.extend((durations[n], names[n].encode()))
        if end:
            lines.append(b"#EXT-X-ENDLIST")
        return response("application/vnd.apple.mpegurl", b"\n".join(lines))
    def part(i):
        return response("video/mp2t", segments[names[i]])
    sender = Sender(
        window(0), part(0), response("video/mp2t", b"partial", httpx.ReadTimeout("private")),
        part(1), part(2), window(1), part(3), window(2), part(4), window(3, True), part(5),
    )
    session = LiveSession(sender.reader, "hls")
    report = asyncio.run(check_listeners(session, readers=4, frames=172))
    assert report["retries"] == 1 and report["requests"] == 11
    assert report["delivered_bytes"] == 4 * report["mp3_bytes_each"]
    assert [r.url.path for r in sender.requests if r.url.path.endswith(".ts")] == [
        "/" + name for name in (names[0], names[1], *names[1:])
    ]


@pytest.mark.parametrize("exit_early", [True, False])
def test_failure_cleanup_never_releases_old_audio_or_loses_child(monkeypatch, exit_early):
    async def verify():
        cleaning, done, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def convert(source, kind, command, output, *, live):
            assert live
            await output.put(b"first")
            await output.put(b"stale")
            try:
                raise TimeoutError
            finally:
                output.cleaning = True
                cleaning.set()
                await release.wait()
                done.set()
        monkeypatch.setattr(codec, "_isolated_command", lambda kind: ["simulated"])
        monkeypatch.setattr(codec, "_convert", convert)
        async with aclosing(codec.transcode_live(chunks(), "aac")) as stream:
            assert await anext(stream) == b"first"
            await cleaning.wait()
            asyncio.get_running_loop().call_soon(release.set)
            if not exit_early:
                with pytest.raises(codec.TranscodeError, match="TRANSCODE_TIMEOUT"):
                    await anext(stream)
        assert done.is_set()
    asyncio.run(asyncio.wait_for(verify(), timeout=3))


def test_live_output_deadline_reaps_without_consumer(isolated, monkeypatch):
    monkeypatch.setattr(codec, "_LIVE_PROGRESS_TIMEOUT", 0.2)
    async def hung():
        yield b"\xff\xf1"
        await asyncio.Event().wait()
    async def verify():
        async with aclosing(codec.transcode_live(hung(), "aac")) as stream:
            with pytest.raises(codec.TranscodeError, match="TRANSCODE_TIMEOUT"):
                await anext(stream)
    asyncio.run(asyncio.wait_for(verify(), timeout=4))


def test_missing_reservoir_has_specific_diagnostic_no_automatic_recode(monkeypatch):
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: pytest.fail("unwanted conversion"))
    session = LiveSession(Sender(response("audio/mpeg", frame(1, back=30) * 100)).reader, "mp3")
    with pytest.raises(SourceFailed):
        asyncio.run(check_listeners(session, readers=1, frames=5))
    assert session.failure == "NO_INDEPENDENT_ENTRY"


def test_real_mid_frame_mp3_has_explicit_joinable_recode(isolated):
    import math
    import struct

    original = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=600:duration=6",
         "-threads", "1", "-ar", "44100", "-ac", "2", "-c:a", "libmp3lame", "-b:a", "128k",
         "-id3v2_version", "0", "-write_xing", "0", "-f", "mp3", "pipe:1"],
        capture_output=True, check=True, timeout=8,
    ).stdout
    class Station(Body):
        async def __aiter__(self):
            yield original[600:]
            await asyncio.Event().wait()
    reply = response("audio/mpeg")
    reply.stream = Station()
    session = LiveSession(Sender(reply).reader, "mp3-recode")
    async def verify():
        async with session.audio.listen() as primary:
            for _ in range(6):
                await anext(primary)
            async with session.audio.listen() as late:
                audio = bytearray()
                for _ in range(18):
                    part = await anext(primary)
                    assert part == await anext(late)
                    assert part[4] == 0 and not part[5] & 128
                    audio.extend(part)
                return bytes(audio)
    sample = asyncio.run(asyncio.wait_for(verify(), timeout=8))
    assert session.station.requests == 1 and reply.stream.closed
    decoded = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "mp3", "-i", "pipe:0",
         "-ac", "1", "-ar", "12000", "-f", "s16le", "pipe:1"],
        input=sample, capture_output=True, check=True, timeout=8,
    ).stdout
    pcm = [x for x, in struct.iter_unpack("<h", decoded)][1000:3400]
    def power(hz):
        return abs(sum(x * complex(math.cos(i * math.tau * hz / 12000),
                                   math.sin(i * math.tau * hz / 12000)) for i, x in enumerate(pcm)))
    assert len(pcm) == 2400 and power(600) > 20 * max(1, power(400), power(900))
