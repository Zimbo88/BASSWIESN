"""Two independent owners share only a supervised, pre-readback start window."""

import asyncio
from collections.abc import Mapping
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge import timed_lab_owner as lab
from test_airplay_timed_lab_owner_500 import LabFixture, _INSTANCE, _OWNER

pytestmark = pytest.mark.unit


class _Room(LabFixture):
    def __init__(self, pair: lab.TimedPairRendezvous, name: str) -> None:
        super().__init__()
        self.owner = lab.TimedLabOwner(
            owner_digest=_OWNER, instance=name, exchange=self.exchange,
            radio_scope=self.radio_scope, pair_start=pair,
        )
        self.stop_on_release = False
        self.first_pull = asyncio.Event()
        self.released = asyncio.Event()
        self.lose_pull = False
        self.readback_gate: asyncio.Event | None = None

    async def exchange(self, request: Mapping[str, object]) -> dict[str, object]:
        assert request["instance"] == self.owner.instance
        response = await super().exchange({**request, "instance": _INSTANCE})
        if request["operation"] == "status" and self.phase == "HELD":
            self.first_pull.set()
            if self.lose_pull and self.silent_statuses == 2:
                output = response["output"]
                assert isinstance(output, dict)
                output["has_silent_pull"] = False
        if request["operation"] == "release":
            self.released.set()
        return response

    async def observe_output(self) -> None:
        assert self.silent_statuses == 2
        if self.readback_gate is not None:
            await self.readback_gate.wait()
        await super().observe_output()

    def start(self) -> asyncio.Task[bool]:
        return asyncio.create_task(self.owner.run(self.stop))


def test_pair_waits_before_final_radio_reads_and_records_only_both_acks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        pair = lab.TimedPairRendezvous()
        left, right = _Room(pair, "left"), _Room(pair, "right")
        clock = 123_000_000_000
        left.clock_ns = right.clock_ns = lambda: clock
        monkeypatch.setattr(lab, "time", SimpleNamespace(monotonic_ns=left.clock_ns))
        async with asyncio.timeout(2):
            first = left.start()
            await left.first_pull.wait()
            assert "radio-readback" not in left.events
            right.readback_gate = asyncio.Event()
            second = right.start()
            await left.released.wait()
            # No waiting on another room once a fresh radio state was taken.
            assert not right.released.is_set()
            assert pair.release_ack_delta_ms is None
            clock += 37_000_000
            right.readback_gate.set()
            await right.released.wait()
            assert pair.release_ack_delta_ms == 37
            left.stop.set()
            assert await first
            assert not right.stop.is_set()
            right.stop.set()
            assert await second
        assert pair.release_ack_delta_ms == 37
        for room in (left, right):
            assert room.events.count("release") == 1
            assert room.events[room.events.index("radio-readback") + 1] == "release"
            assert room.events[-2:] == ["close", "restore"]

    asyncio.run(run())


def test_single_arrival_times_out_without_grant_or_late_rearm(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        pair = lab.TimedPairRendezvous()
        room = _Room(pair, "left")
        monkeypatch.setattr(lab, "_PAIR_WAIT_SECONDS", .02)
        with pytest.raises(lab.TimedLabOwnerError, match="PAIR_START_TIMEOUT"):
            await room.start()
        assert "radio-readback" not in room.events and "release" not in room.events
        assert room.events[-2:] == ["close", "restore"]
        late = _Room(pair, "late")
        with pytest.raises(lab.TimedLabOwnerError, match="PAIR_SCOPE_MISMATCH"):
            await late.start()
        assert not late.events
        assert pair.release_ack_delta_ms is None

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["stop", "cancel", "lost_pull", "fail_prepare", "duplicate", "other_owner"])
def test_pair_start_fault_closes_before_restore_without_grant(failure: str) -> None:
    async def run() -> None:
        pair = lab.TimedPairRendezvous()
        left, right = _Room(pair, "left"), _Room(pair, "right")
        async with asyncio.timeout(2):
            tasks = [left.start()]
            await left.first_pull.wait()
            if failure == "stop":
                left.stop.set()
            elif failure == "cancel":
                tasks[0].cancel()
            else:
                left.lose_pull = failure == "lost_pull"
                right.fail_prepare = failure == "fail_prepare"
                if failure == "duplicate":
                    right.owner.instance = left.owner.instance
                if failure == "other_owner":
                    right.owner.owner_digest = "b" * 64
                tasks.append(right.start())
            results = await asyncio.gather(*tasks, return_exceptions=True)
        if failure == "stop":
            assert results == [False]
        elif failure == "cancel":
            assert isinstance(results[0], asyncio.CancelledError)
        elif failure == "lost_pull":
            assert isinstance(results[0], lab.TimedLabOwnerError) and "SILENT_PULL_LOST" in str(results[0])
        else:
            assert isinstance(results[1], RuntimeError)
        for room in (left, right):
            assert "release" not in room.events and "radio-readback" not in room.events
            if "hold" in room.events:
                assert room.events[-2:] == ["close", "restore"]
        assert pair.release_ack_delta_ms is None

    asyncio.run(run())


def test_lost_release_ack_stops_partial_pair_and_never_retries() -> None:
    async def run() -> None:
        pair = lab.TimedPairRendezvous()
        left, right = _Room(pair, "left"), _Room(pair, "right")
        right.readback_gate = left.released
        right.fail_release_ack = True
        async with asyncio.timeout(2):
            results = await asyncio.gather(left.start(), right.start(), return_exceptions=True)
        assert isinstance(results[1], OSError)
        assert left.stop.is_set() and pair.release_ack_delta_ms is None
        for room in (left, right):
            assert room.events.count("release") == 1
            assert room.events[-2:] == ["close", "restore"]

    asyncio.run(run())
