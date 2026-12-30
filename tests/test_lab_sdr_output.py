"""Local, silent PCM only. No driver, listener, station URL or radio."""
from __future__ import annotations

import asyncio
import io
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from pathlib import Path

import pytest

from basswiesn.app.services import lab_sdr_output as output
from basswiesn.app.services.lab_sdr_signal import DAB, FM, FRAME, RATE, Custom, LocalOutput
from basswiesn.app.services.media_fanout import ClientLimit, SourceFailed
from basswiesn.app.services.media_transcode import TranscodeError, available

FRAME_BYTES = bytes(FRAME * 2)
FM_SIGNAL = FM(mode="fm", hz=95_600_000)
DAB_SIGNAL = DAB(mode="dab", block="5C", service_id=0xA001)


@pytest.mark.unit
@pytest.mark.parametrize("bad_signal", [
    FM_SIGNAL.model_copy(update={"hz": 100}),
    DAB_SIGNAL.model_copy(update={"service_id": False}),
    DAB_SIGNAL.model_copy(update={"block": "13A"}),
])
def test_invalid_signal_never_reaches_a_receiver(bad_signal):
    class Receiver:
        def frames(self, signal):
            pytest.fail("invalid tuning request reached receiver")

    with pytest.raises(ValueError, match="SDR_INVALID"):
        LocalOutput(Receiver(), bad_signal)


@pytest.mark.unit
def test_no_lock_or_lost_signal_discards_queued_frames():
    class Receiver:
        def frames(self, signal):
            if signal == FM_SIGNAL:
                yield FRAME_BYTES
                raise OSError("receiver detached")

    async def check():
        for signal in [DAB_SIGNAL, FM_SIGNAL]:
            session = LocalOutput(Receiver(), signal)
            async with session.hub.subscribe() as reader:
                if signal == FM_SIGNAL:
                    assert session.tick()
                    assert session.hub.stats().buffered_chunks == 1
                with pytest.raises(OSError if signal == FM_SIGNAL else ValueError):
                    session.tick()
                assert session.hub.failed and not session.hub.stats().buffered_chunks
                with pytest.raises(SourceFailed):
                    await anext(reader)
                assert not session.tick()
    asyncio.run(check())


@pytest.mark.unit
def test_closed_output_does_not_consume_a_new_frame():
    source = io.BytesIO(FRAME_BYTES)
    session = output.ProgrammeOutput(source, supplied=FM_SIGNAL, requested=FM_SIGNAL)
    session.pcm.close()
    with pytest.raises(ValueError, match="SDR_OUTPUT_CLOSED"):
        asyncio.run(session.run())
    assert source.tell() == 0


@pytest.mark.unit
def test_closed_pcm_source_rejected_before_encoder_start():
    source = io.BytesIO(FRAME_BYTES)
    source.close()
    with pytest.raises(ValueError, match="SDR_LOCAL_PCM_REQUIRED"):
        output.ProgrammeOutput(source, supplied=DAB_SIGNAL, requested=DAB_SIGNAL, clip_seconds=1)


@pytest.mark.unit
def test_structurally_valid_but_truncated_mp3_is_not_a_complete_clip(monkeypatch):
    async def short_stream(source, *args, **kwargs):
        async for _ in source:
            pass
        # One structurally valid but silent frame, not the requested second.
        yield b"\xff\xfb\x90\x00" + bytes(413)

    monkeypatch.setattr(output, "transcode_mp3", short_stream)
    session = output.ProgrammeOutput(io.BytesIO(FRAME_BYTES * (RATE // FRAME)),
                                     supplied=FM_SIGNAL, requested=FM_SIGNAL, clip_seconds=1)
    with pytest.raises(ValueError, match="SDR_CLIP_INCOMPLETE"):
        asyncio.run(session.run())
    assert session.mp3 and session.mp3.failed and session.pcm.failed


async def collect(reader: AsyncIterator[bytes]) -> list[bytes]:
    return [chunk async for chunk in reader]


@pytest.mark.unit
@pytest.mark.parametrize(("supplied", "requested"), [
    (DAB_SIGNAL, DAB(mode="dab", block="5C", service_id=0xA002)),
    (DAB_SIGNAL, DAB(mode="dab", block="5D", service_id=0xA001)),
    (FM_SIGNAL, Custom(mode="custom", modulation="wbfm", hz=FM_SIGNAL.hz)),
    (FM_SIGNAL, FM(mode="fm", hz=95_700_000)),
    (FM_SIGNAL, FM_SIGNAL.model_copy(update={"hz": 100})),
])
def test_refuse_different_or_malformed_programme_before_consumption(supplied, requested) -> None:
    source = io.BytesIO(FRAME_BYTES)
    with pytest.raises(ValueError, match="SDR_(SIGNAL_MISMATCH|INVALID_SIGNAL)"):
        output.ProgrammeOutput(source, supplied=supplied, requested=requested)
    assert source.tell() == 0


@pytest.mark.unit
@pytest.mark.parametrize("invalid", [0, -1, 61, True, 1.0, "2"])
def test_bounded_mp3_sample(invalid) -> None:
    with pytest.raises(ValueError, match="SDR_CLIP_DURATION"):
        output.ProgrammeOutput(io.BytesIO(), supplied=FM_SIGNAL, requested=FM_SIGNAL, clip_seconds=invalid)


@pytest.mark.unit
def test_regular_file_four_listeners_no_process_or_replay(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: pytest.fail("unwanted encoder"))
    sample = tmp_path / "empty.pcm"
    sample.write_bytes(FRAME_BYTES * 3)

    async def check() -> None:
        with sample.open("rb") as source:
            session = output.ProgrammeOutput(source, supplied=DAB_SIGNAL, requested=DAB_SIGNAL)
            assert source.tell() == 0 and session.mp3 is None
            async with AsyncExitStack() as stack:
                subscribers = [await stack.enter_async_context(session.pcm.subscribe()) for _ in range(4)]
                with pytest.raises(ClientLimit):
                    await stack.enter_async_context(session.pcm.subscribe())
                await session.run()
                assert session.pcm.closed and not session.pcm.failed
                for reader in subscribers:
                    assert await collect(reader) == [FRAME_BYTES] * 3
                assert session.pcm.stats().published_chunks == 3
                assert session.pcm.stats().delivered_chunks == 12
            assert not source.closed
            with pytest.raises(RuntimeError, match="ALREADY_USED"):
                await session.run()
    asyncio.run(check())


@pytest.mark.unit
def test_pipe_partial_reads_and_hangup() -> None:
    async def check() -> None:
        read, write = os.pipe()
        with io.FileIO(read) as source, io.FileIO(write, "wb") as writer:
            with pytest.raises(ValueError, match="SDR_LOCAL_PCM_REQUIRED"):
                output.ProgrammeOutput(source, supplied=FM_SIGNAL, requested=FM_SIGNAL)
            assert os.get_blocking(read)
            os.set_blocking(read, False)
            session = output.ProgrammeOutput(source, supplied=FM_SIGNAL, requested=FM_SIGNAL)
            async with session.pcm.subscribe() as reader:
                writer.write(FRAME_BYTES[:3])
                producer = asyncio.create_task(session.run())
                await asyncio.sleep(0.01)
                assert not producer.done() and not session.pcm.stats().published_bytes
                writer.write(FRAME_BYTES[3:] + FRAME_BYTES)
                writer.close()
                await asyncio.wait_for(producer, 2)
                assert await collect(reader) == [FRAME_BYTES] * 2
                assert not source.closed
    asyncio.run(check())


@pytest.mark.unit
@pytest.mark.parametrize("cancel", [True, False])
def test_pipe_cancellation_or_stall_discards_buffers(cancel: bool, monkeypatch) -> None:
    if not cancel:
        monkeypatch.setattr(output, "_STALL", 0.05)

    async def check() -> None:
        read, write = os.pipe()
        with io.FileIO(read) as source, io.FileIO(write, "wb") as writer:
            os.set_blocking(read, False)
            session = output.ProgrammeOutput(source, supplied=FM_SIGNAL, requested=FM_SIGNAL)
            async with session.pcm.subscribe() as reader:
                writer.write(FRAME_BYTES)
                producer = asyncio.create_task(session.run())
                await asyncio.sleep(0.03)
                if cancel:
                    producer.cancel()
                done, _ = await asyncio.wait({producer}, timeout=1)
                assert producer in done
                with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
                    await producer
                assert session.pcm.failed and not session.pcm.stats().buffered_bytes
                with pytest.raises(SourceFailed):
                    await anext(reader)
                writer.write(b"\0")
                assert source.read(1) == b"\0"
    asyncio.run(check())


@pytest.mark.unit
@pytest.mark.parametrize("raw", [b"", b"\0", FRAME_BYTES + bytes(10)])
def test_incomplete_block_never_padded(raw: bytes) -> None:
    session = output.ProgrammeOutput(io.BytesIO(raw), supplied=FM_SIGNAL, requested=FM_SIGNAL)
    with pytest.raises(ValueError, match="SDR_(SHORT_INPUT|PARTIAL_FRAME)"):
        asyncio.run(session.run())
    assert session.pcm.failed
    assert session.pcm.stats().published_chunks == len(raw) // len(FRAME_BYTES)


@pytest.mark.unit
def test_unavailable_encoder_cannot_fall_back_to_raw(monkeypatch) -> None:
    monkeypatch.setattr("basswiesn.app.services.media_transcode.available", lambda: False)
    source = io.BytesIO(FRAME_BYTES)
    session = output.ProgrammeOutput(source, supplied=FM_SIGNAL, requested=FM_SIGNAL, clip_seconds=1)
    with pytest.raises(TranscodeError, match="FFMPEG_UNAVAILABLE"):
        asyncio.run(session.run())
    assert session.mp3 and session.mp3.failed and session.pcm.failed and not source.tell()


@pytest.mark.integration
@pytest.mark.skipif(not available(), reason="FFmpeg is optional")
def test_single_local_mp3_encoder_fans_out_one_second_only(monkeypatch) -> None:
    spawn = asyncio.create_subprocess_exec
    calls = []

    async def count(*args, **kwargs):
        calls.append(args)
        return await spawn(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", count)

    async def check() -> None:
        frames = RATE // FRAME
        source = io.BytesIO(FRAME_BYTES * (frames + 1))
        session = output.ProgrammeOutput(source, supplied=DAB_SIGNAL, requested=DAB_SIGNAL, clip_seconds=1)
        assert session.mp3 and not calls
        async with session.mp3.subscribe() as first, session.mp3.subscribe() as second:
            async with session.pcm.subscribe() as pcm:
                _, encoded, duplicate, raw = await asyncio.gather(
                    session.run(), collect(first), collect(second), collect(pcm),
                )
                assert encoded == duplicate and 38 <= len(encoded) <= 42
                assert all(block.startswith(b"\xff\xfb") and len(block) in (417, 418) for block in encoded)
                assert raw == [FRAME_BYTES] * frames
        assert session.mp3.closed and not session.mp3.failed
        assert source.read() == FRAME_BYTES
        command, = calls
        assert command[command.index("-protocol_whitelist") + 1] == "pipe"
        assert command[command.index("-i") + 1] == "pipe:0" and command[-1] == "pipe:1"
    asyncio.run(check())
