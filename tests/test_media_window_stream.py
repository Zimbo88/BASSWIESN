"""Protocol state and failure boundaries without a network or wall-clock sleeps."""
import asyncio
from contextlib import aclosing
from unittest.mock import patch

import pytest

from basswiesn.app.services.media_transcode import TranscodeError
from basswiesn.app.services.media_window_stream import InputFailure, WindowStream
from basswiesn.app.services.media_windows import WindowError, WindowTracker, plan_windows

pytestmark = pytest.mark.unit
PACKET = b"\x47\x00\x40\x10" + bytes(184)


def window(start: int, names: str, *, end: bool = False, seconds: int = 1) -> bytes:
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{seconds}",
             f"#EXT-X-MEDIA-SEQUENCE:{start}"]
    for name in names:
        lines.extend((f"#EXTINF:{seconds},", name + ".ts"))
    if end:
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines).encode()


@pytest.mark.parametrize(("inputs", "code"), [
    ([], "WINDOW_INCOMPLETE"),
    ([window(1, "ab"), window(2, "bc")], "WINDOW_INCOMPLETE"),
    ([window(1, "ab"), window(2, "bc", end=True), window(3, "cd")], "WINDOW_AFTER_END"),
    ([window(1, "ab"), window(2, "bc", seconds=2)], "WINDOW_CONFLICT"),
    ([window(4, "ab"), window(6, "cA")], "WINDOW_CONFLICT"),
    ([window(1, "ab"), window(2, "bc").replace(b":1,", b":0.95,")], "WINDOW_CONFLICT"),
    ([window(1, "ab"), window(1, "a")], "WINDOW_REWIND"),
    ([window(0, "abcd", seconds=150), window(4, "e", seconds=150)], "WINDOW_LIMIT"),
    ([window(0, "abcd"), window(1, "bcd"), window(2, "cd"), window(3, "d"), window(3, "d")],
     "WINDOW_STALLED"),
    ([window(0, "a"), b"#EXT-X-KEY:private-value"], "WINDOW_INVALID"),
])
def test_bad_chain_cannot_be_published(inputs: list[bytes], code: str) -> None:
    with pytest.raises(WindowError) as error:
        plan_windows(inputs)
    assert error.value.code == code and str(error.value) == code


def test_stall_budget_resets_only_after_new_segments() -> None:
    initial = window(90, "ab")
    later = window(91, "bc")
    plan = plan_windows([initial] * 4 + [later] * 4 + [window(91, "bc", end=True)])
    assert plan.names == ("a.ts", "b.ts", "c.ts")
    assert plan.repeated_segments == 15 and plan.unchanged_windows == 6
    assert plan.duration_us == 3_000_000 and plan.windows == 9


class LocalInputs:
    def __init__(self, blocks: list[bytes | Exception]) -> None:
        self.blocks = blocks
        self.calls: list[str] = []
        self.waits: list[float] = []
        self.stream = WindowStream(self.next_window, self.next_segment, sleep=self.wait)

    async def wait(self, seconds: float) -> None:
        self.waits.append(seconds)

    def pop(self) -> bytes:
        item = self.blocks.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def next_window(self) -> bytes:
        self.calls.append("list")
        return self.pop()

    async def next_segment(self, name: str) -> bytes:
        self.calls.append(name)
        return self.pop()

    async def collect(self) -> bytes:
        return b"".join([part async for part in self.stream.packets()])


def test_temporary_read_failure_retries_only_the_unseen_segment() -> None:
    data = LocalInputs([window(7, "ab"), PACKET, TimeoutError(), PACKET,
                        window(8, "bc", end=True), PACKET])
    assert asyncio.run(data.collect()) == PACKET * 3
    assert data.calls == ["list", "a.ts", "b.ts", "b.ts", "list", "c.ts"]
    assert data.waits == [0.5, 1.0]
    assert data.stream.state == "COMPLETE" and data.stream.retries == 1
    with pytest.raises(InputFailure, match="ALREADY_USED"):
        asyncio.run(data.collect())


@pytest.mark.parametrize(("failures", "code"), [
    ([TimeoutError(), TimeoutError()], "READ_TIMEOUT"),
    ([OSError("secret")], "READ_FAILED"),
    ([TimeoutError(), ValueError("secret")], "READ_FAILED"),
])
def test_aborts_without_leaking_reader_errors(failures: list[Exception], code: str) -> None:
    data = LocalInputs([window(9, "a"), *failures])
    with pytest.raises(InputFailure) as error:
        asyncio.run(data.collect())
    assert str(error.value) == code and data.stream.state == "FAILED"
    assert data.calls == ["list"] + ["a.ts"] * len(failures)


def test_consumer_exit_never_prefetches_or_keeps_polling() -> None:
    data = LocalInputs([window(42, "abc"), PACKET * 360])

    async def take_one() -> None:
        async with aclosing(data.stream.packets()) as output:
            assert len(await anext(output)) == 65536
            assert data.calls == ["list", "a.ts"]

    asyncio.run(take_one())
    assert data.stream.state == "INTERRUPTED"
    assert not data.waits and data.calls == ["list", "a.ts"]


def test_rejected_window_never_opens_its_segment() -> None:
    data = LocalInputs([window(0, "a"), PACKET, window(2, "c", end=True)])
    with pytest.raises(WindowError, match="WINDOW_GAP"):
        asyncio.run(data.collect())
    assert data.calls == ["list", "a.ts", "list"] and data.stream.state == "FAILED"


@pytest.mark.parametrize("tail", [b"\x47", bytes(188), b"\x47\x00\x40\xd0" + bytes(184)])
def test_bad_tail_rejected_before_delivering_first_chunk(tail: bytes) -> None:
    data = LocalInputs([window(3, "a"), PACKET * 360 + tail])

    async def read_first() -> None:
        async with aclosing(data.stream.packets()) as packets:
            await anext(packets)

    with pytest.raises(TranscodeError):
        asyncio.run(read_first())
    assert data.stream.state == "FAILED" and data.calls == ["list", "a.ts"]


def test_total_byte_limit_cannot_be_reset_by_window_refresh() -> None:
    data = LocalInputs([window(1, "a"), PACKET, window(2, "b", end=True), PACKET])
    with patch("basswiesn.app.services.media_window_stream._MAX_INPUT_BYTES", len(PACKET)):
        with pytest.raises(InputFailure, match="INPUT_LIMIT"):
            asyncio.run(data.collect())
    assert data.stream.state == "FAILED"


def test_offline_stream_never_silently_switches_to_continuous_mode() -> None:
    inputs = []
    for sequence in range(33):
        manifest = window(sequence, "x", end=sequence == 32).replace(b"x.ts", f"x{sequence}.ts".encode())
        inputs.extend((manifest, PACKET))
    data = LocalInputs(inputs)
    with pytest.raises(WindowError, match="WINDOW_LIMIT"):
        asyncio.run(data.collect())
    assert data.stream.state == "FAILED"
    assert data.calls[-2:] == ["x31.ts", "list"] and data.blocks == [PACKET]


def test_offline_stream_includes_whole_first_window_and_requires_a_second() -> None:
    data = LocalInputs([window(7, "abcde"), *[PACKET] * 5, window(10, "de", end=True)])
    assert asyncio.run(data.collect()) == PACKET * 5
    assert data.calls == ["list", "a.ts", "b.ts", "c.ts", "d.ts", "e.ts", "list"]
    assert data.waits == [1]
    data = LocalInputs([window(7, "a", end=True)])
    with pytest.raises(WindowError, match="WINDOW_INCOMPLETE"):
        asyncio.run(data.collect())
    assert data.calls == ["list"]


def test_rejected_push_leaves_no_partial_plan_or_recovery_by_retry() -> None:
    tracker = WindowTracker()
    tracker.push(window(42, "ab"))
    old = tracker.snapshot()
    with pytest.raises(WindowError, match="WINDOW_CONFLICT"):
        tracker.push(window(43, "xc"))
    assert tracker.snapshot() == old
    with pytest.raises(WindowError, match="WINDOW_CONFLICT"):
        tracker.push(window(43, "bc", end=True))
    with pytest.raises(WindowError, match="WINDOW_CONFLICT"):
        tracker.finish()
