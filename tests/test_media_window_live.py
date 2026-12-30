"""Sliding HLS sessions driven by an in-memory origin and virtual time."""
from __future__ import annotations

import asyncio
from contextlib import aclosing
from pathlib import Path
import struct

import pytest

from basswiesn.app.services import media_window_stream
from basswiesn.app.services.media_transcode import available, transcode_mp3
from basswiesn.app.services.media_window_stream import InputFailure, RollingWindowStream
from basswiesn.app.services.media_windows import MAX_SEGMENTS, RollingWindowTracker, WindowError


def _snapshot(start: int, count: int = 3, *, end: bool = False, target: int = 1) -> bytes:
    rows = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{target}",
            f"#EXT-X-MEDIA-SEQUENCE:{start}"]
    for seq in range(start, start + count):
        rows.extend((f"#EXTINF:{target},", f"s{seq}.ts"))
    if end:
        rows.append("#EXT-X-ENDLIST")
    return "\n".join(rows).encode("ascii")


def _packet(seq: int) -> bytes:
    return b"\x47\x00\x40\x10" + seq.to_bytes(4, "big") + bytes(180)


async def _no_delay(_: float) -> None:
    await asyncio.sleep(0)


@pytest.mark.unit
def test_six_hours_of_declared_time_crosses_recording_limits_without_replay() -> None:
    # This crosses 32 snapshots, 100 segments, 600 declared s and 128 MiB
    # without having to keep any of the audio or manifest history in RAM.
    cursor = 0
    reads = 0
    finish = 7200

    async def window() -> bytes:
        nonlocal cursor
        data = _snapshot(cursor, 6, end=cursor == finish, target=3)
        cursor += 1
        return data

    async def segment(name: str) -> bytes:
        nonlocal reads
        reads += 1
        return _packet(int(name[1:-3])) * 100

    async def listen() -> None:
        stream = RollingWindowStream(window, segment, sleep=_no_delay)
        expected = 3
        async for part in stream.packets():
            assert part == _packet(expected) * 100
            expected += 1
        assert expected == finish + 6
        assert reads == finish + 3 and stream.retries == 0
        assert stream.state == "COMPLETE"
        with pytest.raises(InputFailure, match="ALREADY_USED"):
            await anext(stream.packets())

    asyncio.run(listen())


@pytest.mark.unit
@pytest.mark.parametrize(("fault", "reason"), [
    (_snapshot(111), "WINDOW_GAP"),
    (_snapshot(9, 100), "WINDOW_REWIND"),
    (_snapshot(11, 99).replace(b"s109.ts", b"other.ts"), "WINDOW_CONFLICT"),
    (_snapshot(110, 1).replace(b"s110.ts", b"S10.ts"), "WINDOW_CONFLICT"),
    (_snapshot(110, 1, target=2), "WINDOW_CONFLICT"),
])
def test_retention_boundary_still_rejects_rewrites_and_locks_failure(fault: bytes, reason: str) -> None:
    tracker = RollingWindowTracker()
    for i in range(11):
        fresh = tracker.push(_snapshot(i, 100))
        assert len(fresh) == (100 if i == 0 else 1)
        assert tracker.retained_segments == MAX_SEGMENTS
    for data in (fault, _snapshot(110, 1, end=True)):
        with pytest.raises(WindowError, match=reason):
            tracker.push(data)
    with pytest.raises(WindowError, match=reason):
        tracker.finish()
    assert not tracker.ended


@pytest.mark.unit
def test_entry_uses_duration_not_count_and_checks_skipped_history() -> None:
    first = _snapshot(1, 8).replace(b"EXTINF:1,", b"EXTINF:0.750000,")
    mutation = first.replace(b"s1.ts", b"private.ts")
    snapshots = iter([first, mutation])
    requested: list[str] = []

    async def window() -> bytes:
        return next(snapshots)

    async def segment(name: str) -> bytes:
        requested.append(name)
        return _packet(1)

    async def listen() -> None:
        stream = RollingWindowStream(window, segment, sleep=_no_delay)
        with pytest.raises(WindowError, match="WINDOW_CONFLICT"):
            async for _ in stream.packets():
                pass
        assert stream.state == "FAILED"

    asyncio.run(listen())
    assert requested == ["s5.ts", "s6.ts", "s7.ts", "s8.ts"]


@pytest.mark.unit
def test_reload_cadence_includes_transfer_time_and_consumer_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 0.0
    monkeypatch.setattr(media_window_stream, "monotonic", lambda: clock)
    waits: list[float] = []
    snapshots = iter([_snapshot(1, 1), _snapshot(1, 1), _snapshot(2, 1), _snapshot(3, 1, end=True)])

    async def window() -> bytes:
        nonlocal clock
        clock += 0.1
        return next(snapshots)

    async def segment(name: str) -> bytes:
        nonlocal clock
        clock += 0.2
        return _packet(int(name[1:-3]))

    async def sleep(delay: float) -> None:
        nonlocal clock
        waits.append(delay)
        clock += delay

    async def listen() -> None:
        nonlocal clock
        stream = RollingWindowStream(window, segment, sleep=sleep)
        async for block in stream.packets():
            clock += 2 if block == _packet(2) else 0.1
        assert stream.state == "COMPLETE"

    asyncio.run(listen())
    assert waits == pytest.approx([0.6, 0.4, 0.0])


@pytest.mark.unit
def test_last_consumer_cancels_pending_retry_without_another_read() -> None:
    calls: list[str] = []

    async def window() -> bytes:
        calls.append("list")
        return _snapshot(10)

    async def segment(name: str) -> bytes:
        calls.append(name)
        raise TimeoutError

    async def listen() -> None:
        retry = asyncio.Event()

        async def pause(delay: float) -> None:
            assert delay == 0.5
            retry.set()
            await asyncio.Event().wait()

        stream = RollingWindowStream(window, segment, sleep=pause)
        async with asyncio.timeout(2), aclosing(stream.packets()) as output:
            task = asyncio.create_task(anext(output))
            await retry.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert stream.state == "INTERRUPTED" and stream.retries == 1

    asyncio.run(listen())
    assert calls == ["list", "s10.ts"]


@pytest.mark.unit
@pytest.mark.parametrize(("failure", "reason"), [
    ("timeout", "READ_TIMEOUT"), ("stall", "WINDOW_STALLED"), ("budget", "INPUT_LIMIT"),
])
def test_faults_stop_before_request_storm_or_delivery(
    failure: str, reason: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(media_window_stream, "_MAX_INPUT_BYTES", 188)

    async def window() -> bytes:
        calls.append("list")
        return _snapshot(0, 3 if failure == "budget" else 1)

    async def segment(name: str) -> bytes:
        calls.append(name)
        if failure == "timeout":
            raise TimeoutError
        return _packet(0)

    async def listen() -> None:
        stream = RollingWindowStream(window, segment, sleep=_no_delay)
        seen = []
        async with asyncio.timeout(2):
            with pytest.raises((WindowError, InputFailure), match=reason):
                async for block in stream.packets():
                    seen.append(block)
        assert seen == ([] if failure == "timeout" else [_packet(0)])
        assert stream.state == "FAILED"

    asyncio.run(listen())
    assert calls == {
        "timeout": ["list", "s0.ts", "s0.ts"],
        "stall": ["list", "s0.ts"] + ["list"] * 4,
        "budget": ["list", "s0.ts", "s1.ts"],
    }[failure]


@pytest.mark.integration
@pytest.mark.release
@pytest.mark.skipif(not available(), reason="FFmpeg needed to mux and decode synthetic audio")
def test_live_join_decodes_at_the_expected_tones_even_after_a_timeout(tmp_path: Path) -> None:
    from tests.test_window_audio_decode import _HZ, _RATE, _ffmpeg, _frequency, _mux

    durations, segments = _mux(tmp_path)
    names = list(segments)
    snapshots = iter([(0, 5), (1, 6)])
    requests: list[str] = []

    async def window() -> bytes:
        first, stop = next(snapshots)
        rows = [b"#EXTM3U", b"#EXT-X-VERSION:3", b"#EXT-X-TARGETDURATION:1",
                f"#EXT-X-MEDIA-SEQUENCE:{31 + first}".encode()]
        for i in range(first, stop):
            rows.extend([durations[i], names[i].encode()])
        if stop == 6:
            rows.append(b"#EXT-X-ENDLIST")
        return b"\n".join(rows)

    async def segment(name: str) -> bytes:
        requests.append(name)
        if name == names[-1] and requests.count(name) == 1:
            raise TimeoutError
        return segments[name]

    async def listen() -> bytes:
        stream = RollingWindowStream(window, segment, sleep=_no_delay)
        async with (
            asyncio.timeout(20),
            aclosing(stream.packets()) as source,
            aclosing(transcode_mp3(source, "mpegts", joinable=True)) as output,
        ):
            result = b"".join([part async for part in output])
        assert stream.state == "COMPLETE" and stream.retries == 1
        return result

    encoded = asyncio.run(listen())
    pcm = _ffmpeg(
        tmp_path, encoded, "-f", "mp3", "-i", "pipe:0",
        "-ar", str(_RATE), "-ac", "1", "-f", "f32le", "pipe:1",
    )
    samples = struct.unpack(f"<{len(pcm) // 4}f", pcm)
    # Each AAC frame may change the exact position of the 3 s boundary.
    assert requests[0] in names[1:3]
    join = names.index(requests[0])
    assert requests == [*names[join:], names[-1]]
    assert len(samples) / _RATE == pytest.approx(5.85 - join, abs=0.15)
    for index, hz in enumerate(_HZ[join:]):
        start = index * _RATE + _RATE // 3
        assert _frequency(samples[start:start + _RATE // 6]) == pytest.approx(hz, abs=5)
