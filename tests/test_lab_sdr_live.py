"""Synthetic silence only. No listener, hardware, tuning or network I/O."""
from __future__ import annotations

import asyncio
import io
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

import pytest

from basswiesn.app.services import lab_sdr_live as live
from basswiesn.app.services.lab_sdr_output import Source
from basswiesn.app.services.lab_sdr_signal import DAB, FRAME, RATE
from basswiesn.app.services.media_fanout import ClientLimit, HubClosed, SlowConsumer, SourceFailed
from basswiesn.app.services.media_transcode import TranscodeError, available

PROGRAMME = DAB(mode="dab", block="7A", service_id=0x1000)
SECOND = bytes(RATE * 2)
SILENT_FRAME = b"\xff\xfb\x90\x00" + bytes(413)


def session(source: Source, seconds: int = 61) -> live.LiveProgramme:
    return live.LiveProgramme(source, supplied=PROGRAMME, requested=PROGRAMME, seconds=seconds)


@pytest.mark.unit
def test_live_admission_rejects_bad_source_programme_and_duration() -> None:
    raw = io.BytesIO(SECOND)
    for seconds in (False, True, 0, -1, 241):
        with pytest.raises(ValueError, match="SDR_SESSION_DURATION"):
            session(raw, seconds)
    other = DAB(mode="dab", block="7A", service_id=1)
    with pytest.raises(ValueError, match="SDR_SIGNAL_MISMATCH"):
        live.LiveProgramme(raw, supplied=PROGRAMME, requested=other, seconds=1)
    invalid = PROGRAMME.model_copy(update={"service_id": 0})
    with pytest.raises(ValueError, match="SDR_INVALID_SIGNAL"):
        live.LiveProgramme(raw, supplied=PROGRAMME, requested=invalid, seconds=1)
    with pytest.raises(ValueError, match="SDR_LOCAL_PCM_REQUIRED"):
        session("not-an-input")  # type: ignore[arg-type]
    assert not raw.tell()


@pytest.mark.unit
def test_no_listener_and_stop_before_run_cannot_consume_input() -> None:
    async def check() -> None:
        raw = io.BytesIO(SECOND)
        output = session(raw, 240)
        with pytest.raises(RuntimeError, match="SDR_NO_LISTENERS"):
            await output.run()
        async with AsyncExitStack() as stack:
            for _ in range(4):
                await stack.enter_async_context(output.subscribe())
            with pytest.raises(ClientLimit):
                await stack.enter_async_context(output.subscribe())
            output.stop()
            output.stop()
            with pytest.raises(RuntimeError, match="SDR_INPUT_ALREADY_USED"):
                await output.run()
        assert not raw.tell() and not output.stats().clients

    asyncio.run(check())


@pytest.mark.unit
@pytest.mark.parametrize("event", ["stop", "last-reader", "cancel", "timeout", "pcm-timeout"])
def test_idle_pipe_is_interruptible(event: str, monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    cleaned = asyncio.Event()

    async def stalled(pcm: AsyncIterator[bytes], kind: str, *, joinable: bool) -> AsyncIterator[bytes]:
        assert kind == "wav" and joinable
        assert int.from_bytes((await anext(pcm))[40:44], "little") == 61 * RATE * 2
        try:
            started.set()
            yield await anext(pcm)
        finally:
            cleaned.set()

    monkeypatch.setattr(live, "transcode_mp3", stalled)
    if event == "timeout":
        monkeypatch.setattr(live, "_PROGRESS_SECONDS", 0.1)
    if event == "pcm-timeout":
        monkeypatch.setattr("basswiesn.app.services.lab_sdr_output._STALL", 0.1)

    async def check() -> None:
        r, w = os.pipe()
        with io.FileIO(r) as raw, io.FileIO(w, "wb") as writer:
            os.set_blocking(r, False)
            output = session(raw)
            async with output.subscribe() as reader:
                sender = asyncio.create_task(output.run())
                await asyncio.wait_for(started.wait(), 1)
                with pytest.raises(RuntimeError, match="SDR_INPUT_ALREADY_USED"):
                    await output.run()
                if event == "stop":
                    output.stop()
                if event == "cancel":
                    sender.cancel()
                if event != "last-reader":
                    if event in {"cancel", "timeout"}:
                        with pytest.raises(asyncio.CancelledError if event == "cancel" else TimeoutError):
                            await sender
                    elif event == "pcm-timeout":
                        with pytest.raises(ValueError, match="SDR_PCM_TIMEOUT"):
                            await sender
                    else:
                        assert await sender is False
                    with pytest.raises(SourceFailed):
                        await anext(reader)
            if event == "last-reader":
                assert await sender is False
            assert cleaned.is_set() and not output.stats().clients
            writer.write(b"\0")
            assert raw.read(1) == b"\0" and not os.get_blocking(r)

    asyncio.run(asyncio.wait_for(check(), 2))


@pytest.mark.unit
@pytest.mark.parametrize("event", ["incomplete", "profile", "reservoir", "source"])
def test_invalid_end_discards_pending_output(event: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(pcm: AsyncIterator[bytes], kind: str, *, joinable: bool) -> AsyncIterator[bytes]:
        await anext(pcm)
        assert await anext(pcm) == bytes(FRAME * 2)
        yield SILENT_FRAME
        if event == "profile":
            yield b"\xff\xfb\xa0\x00" + bytes(518)
        elif event == "reservoir":
            yield SILENT_FRAME[:5] + b"\x80" + SILENT_FRAME[6:]
        elif event == "source":
            # A converter can have pending, structurally valid frames even
            # after its feeder detects a truncated stream. Never drain them.
            with pytest.raises(ValueError, match="SDR_SHORT_INPUT"):
                await anext(pcm)
            yield SILENT_FRAME

    monkeypatch.setattr(live, "transcode_mp3", broken)

    async def check() -> None:
        output = session(io.BytesIO(bytes(FRAME * 2)))
        errors = {"source": "SDR_SHORT_INPUT", "incomplete": "SDR_SESSION_INCOMPLETE"}
        code = errors.get(event, "SDR_ENCODER_PROFILE")
        async with output.subscribe() as reader:
            with pytest.raises(ValueError, match=code):
                await output.run()
            assert output.stats().published_chunks == 1 and not output.stats().buffered_chunks
            with pytest.raises(SourceFailed):
                await anext(reader)

    asyncio.run(check())


@pytest.mark.unit
@pytest.mark.parametrize("drain", [False, True])
def test_abort_on_total_backpressure_or_encoder_overrun(
    drain: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def oversized(pcm: AsyncIterator[bytes], kind: str, *, joinable: bool) -> AsyncIterator[bytes]:
        await anext(pcm)
        yield SILENT_FRAME * 45

    monkeypatch.setattr(live, "transcode_mp3", oversized)

    async def check() -> None:
        output = session(io.BytesIO(SECOND), 1)
        async with output.subscribe() as reader:
            sender = asyncio.create_task(output.run())
            if drain:
                with pytest.raises(SourceFailed):
                    async for _ in reader:
                        pass
                with pytest.raises(ValueError, match="SDR_ENCODER_OVERRUN"):
                    await sender
            else:
                with pytest.raises(RuntimeError, match="SDR_NO_LISTENERS"):
                    await sender
                with pytest.raises(SlowConsumer):
                    await anext(reader)
            assert output.stats().buffered_chunks == 0

    asyncio.run(asyncio.wait_for(check(), 4))


@pytest.mark.unit
def test_missing_encoder_is_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("basswiesn.app.services.media_transcode.available", lambda: False)

    async def check() -> None:
        raw = io.BytesIO(SECOND)
        output = session(raw)
        async with output.subscribe() as reader:
            with pytest.raises(TranscodeError, match="FFMPEG_UNAVAILABLE"):
                await output.run()
            assert not raw.tell()
            with pytest.raises(SourceFailed):
                await anext(reader)

    asyncio.run(check())


@pytest.mark.integration
@pytest.mark.skipif(not available(), reason="FFmpeg is optional")
def test_stopping_the_lease_reaps_the_only_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    children: list[asyncio.subprocess.Process] = []
    started = asyncio.Event()
    spawn = asyncio.create_subprocess_exec

    async def record(*args: str, **kwargs: Any) -> asyncio.subprocess.Process:
        child = await spawn(*args, **kwargs)
        children.append(child)
        started.set()
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)

    async def check() -> None:
        r, w = os.pipe()
        with io.FileIO(r) as source, io.FileIO(w, "wb"):
            os.set_blocking(r, False)
            output = session(source, 240)
            async with output.subscribe() as reader, output.subscribe() as second:
                sender = asyncio.create_task(output.run())
                await started.wait()
                output.stop()
                assert await sender is False
                assert len(children) == 1 and children[0].returncode is not None
                for listener in (reader, second):
                    with pytest.raises(SourceFailed):
                        await anext(listener)

    asyncio.run(asyncio.wait_for(check(), 4))


@pytest.mark.integration
@pytest.mark.skipif(not available(), reason="FFmpeg is optional")
def test_local_encoder_early_late_and_slow_readers_share_one_programme() -> None:
    async def check() -> None:
        raw = io.BytesIO(SECOND * 2)
        output = session(raw, 1)
        async with output.subscribe() as early, output.subscribe() as slow:
            sender = asyncio.create_task(output.run())
            first = await anext(early)
            assert first.startswith(b"\xff\xfb")
            async with output.subscribe() as late:
                suffix = []
                async for item in early:
                    assert await anext(late) == item
                    suffix.append(item)
                assert await sender is True
                with pytest.raises(StopAsyncIteration):
                    await anext(late)
                with pytest.raises(SlowConsumer):
                    await anext(slow)
                assert output.stats().slow_consumers == 1
                assert output.stats().published_chunks == 1 + len(suffix)
                assert 37 <= len(suffix) <= 41 and all(len(item) in {417, 418} for item in suffix)
        assert raw.read() == SECOND
        with pytest.raises(HubClosed):
            async with output.subscribe():
                pytest.fail("completed session must not admit new listeners")

    asyncio.run(asyncio.wait_for(check(), 8))
