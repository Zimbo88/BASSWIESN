"""One-use timed LAB owner regression tests with stub radio and control plane."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
import time
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge import timed_lab_owner
from basswiesn.app.services.airplay_bridge.timed_lab_owner import TimedLabOwner, TimedLabOwnerError
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TIMED_OUTPUT_PRODUCER_END


_OWNER = "a" * 64
_INSTANCE = "lab-fixture"
_GEN = {"process_epoch": 41, "session_generation": 5}
_NS = 1_000_000_000


class FixtureRadioError(RuntimeError):
    pass


@pytest.mark.parametrize("detail", ["PRODUCER_BUFFER_FULL", "APSERVER_BUFFER_FULL",
                                    "PRODUCER_END_RECEIVED", "do not log this", None])
def test_provider_failure_never_decodes_as_a_clean_end(detail):
    observed = timed_lab_owner.State.decode({
        "status": "OK",
        "output": {"phase": "CLOSED", "generation": _GEN, "has_silent_pull": True,
                   "expires_monotonic_ns": None, "close_reason": "PROVIDER_FAILED",
                   "provider_failure": detail},
        "producer": {**_GEN, "active": False},
    })
    expected = detail if detail in ("PRODUCER_BUFFER_FULL", "APSERVER_BUFFER_FULL") else "PROVIDER_FAILED"
    assert TimedLabOwner._safe_close_cause(observed.close_reason) == expected


class LabFixture:
    def __init__(self) -> None:
        self.stop = asyncio.Event()
        self.events: list[str] = []
        self.phase = "WAITING"
        self.silent_statuses = 0
        self.pulls_required = 1
        self.stop_on_hold = False
        self.stop_on_observe = False
        self.stop_on_release = True
        self.fail_prepare = False
        self.wait_in_prepare = False
        self.fail_observe = False
        self.fail_renew = False
        self.fail_terminal_status = False
        self.end_on_renew: str | None = None
        self.wrong_terminal_generation = False
        self.fail_release_ack = False
        self.fail_close_ack = False
        self.tamper_status = False
        self.expires_ns: int | None = None
        self.close_reason: str | None = None
        self.clock_ns = time.monotonic_ns
        self.restore_at: int | None = None
        self.unacknowledged_expiry: int | None = None
        self.owner = TimedLabOwner(
            owner_digest=_OWNER, instance=_INSTANCE, exchange=self.exchange,
            radio_scope=self.radio_scope,
        )

    async def exchange(self, request: Mapping[str, object]) -> dict[str, object]:
        kind = request["operation"]
        assert isinstance(kind, str)
        assert request["owner"] == _OWNER
        assert request["instance"] == _INSTANCE
        self.events.append(kind)
        if kind in {"hold", "renew", "release"}:
            assert request["epoch"] == 41
            assert request["generation"] == 5
            deadline = request["not_after_monotonic_ns"]
            assert isinstance(deadline, int)
            assert self.clock_ns() < deadline <= self.clock_ns() + _NS
        if kind == "hold":
            assert self.phase == "WAITING"
            self.phase = "HELD"
            self.expires_ns = self.clock_ns() + _NS
            if self.stop_on_hold:
                self.stop.set()
        elif kind == "renew":
            assert self.phase in {"HELD", "RELEASED"}
            if self.end_on_renew is not None:
                self.phase = "CLOSED"
                self.expires_ns = None
                self.close_reason = self.end_on_renew
                raise OSError("receiver rejected renew after its session ended")
            if self.fail_renew:
                raise OSError("heartbeat exchange failed")
            self.expires_ns = self.clock_ns() + _NS
        elif kind == "release":
            assert self.phase == "HELD"
            assert self.silent_statuses >= self.pulls_required
            assert "radio-readback" in self.events
            self.phase = "RELEASED"
            if self.fail_release_ack:
                self.unacknowledged_expiry = self.clock_ns() + 5 * _NS
                self.expires_ns = self.unacknowledged_expiry
                raise OSError("release executed but acknowledgement lost")
            self.expires_ns = self.clock_ns() + _NS
            if self.stop_on_release:
                self.stop.set()
        elif kind == "close":
            if self.fail_close_ack:
                raise OSError("close could not reach sidecar")
            self.phase = "CLOSED"
            self.expires_ns = None
            self.close_reason = self.close_reason or "OWNER_CLOSED"
        elif kind == "status" and self.phase == "HELD":
            self.silent_statuses += 1
            self.events.append(
                "silent-pull" if self.silent_statuses >= self.pulls_required else "no-pull-yet"
            )
        elif kind == "status" and self.phase == "CLOSED" and self.fail_terminal_status:
            raise OSError("receiver status could not be verified")
        producer = {"active": True, **_GEN}
        if self.tamper_status and kind == "status" and self.phase == "HELD":
            producer["session_generation"] = 6
        if self.phase == "CLOSED":
            producer["active"] = False
            if self.wrong_terminal_generation and kind == "status":
                producer["session_generation"] = 6
        return {
            "status": "OK",
            "output": {
                "phase": self.phase,
                "generation": _GEN if self.phase != "WAITING" else None,
                "has_silent_pull": self.silent_statuses >= self.pulls_required,
                "expires_monotonic_ns": self.expires_ns,
                "close_reason": self.close_reason,
            },
            "producer": producer,
        }

    @asynccontextmanager
    async def radio_scope(
        self, guard: Callable[[], None], close: Callable[[], Awaitable[None]],
    ) -> AsyncIterator[LabFixture]:
        guard()
        self.events.append("prepare-source")
        try:
            if self.fail_prepare:
                raise FixtureRadioError("source could not be selected")
            if self.wait_in_prepare:
                await asyncio.Event().wait()
            yield self
        finally:
            await close()
            self.restore_at = self.clock_ns()
            self.events.append("restore")

    async def observe_output(self) -> None:
        self.events.append("radio-readback")
        if self.fail_observe:
            raise FixtureRadioError("radio returned unexpected source or volume")
        if self.stop_on_observe:
            self.stop.set()


@pytest.mark.parametrize("failure", ["fail_prepare", "fail_observe"])
def test_source_failure_never_releases_and_closes_before_restore(failure: str) -> None:
    async def run() -> None:
        fixture = LabFixture()
        setattr(fixture, failure, True)
        with pytest.raises(FixtureRadioError):
            await fixture.owner.run(fixture.stop)
        assert fixture.events[:3] == ["status", "hold", "prepare-source"]
        assert "release" not in fixture.events
        assert fixture.events.index("close") < fixture.events.index("restore")
        assert fixture.phase == "CLOSED"
        assert not fixture.owner.readback_verified
        assert not fixture.owner.audio_released

    asyncio.run(run())


def test_release_orders_readback_and_actual_held_pull_before_audio() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.pulls_required = 2
        assert await fixture.owner.run(fixture.stop)
        assert fixture.owner.readback_verified
        assert fixture.owner.audio_released
        assert fixture.events[:10] == [
            "status", "hold", "prepare-source", "status",
            "no-pull-yet", "status", "silent-pull", "radio-readback", "release", "close",
        ]
        assert fixture.events[10] == "restore"
        with pytest.raises(TimedLabOwnerError, match="ONE_USE"):
            await fixture.owner.run(asyncio.Event())

    asyncio.run(run())


def test_control_timing_separates_sender_wait_and_stops_at_release_ack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        fixture = LabFixture()
        now = 6_000_000 * _NS
        fixture.clock_ns = lambda: now
        monkeypatch.setattr(timed_lab_owner, "time", SimpleNamespace(monotonic_ns=fixture.clock_ns))

        def advance(milliseconds: int) -> None:
            nonlocal now
            now += milliseconds * 1_000_000

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            if request["operation"] == "status":
                advance(2_000 if fixture.phase == "WAITING" else 23)
            elif request["operation"] == "hold":
                advance(7)
            elif request["operation"] == "release":
                advance(19)
            elif request["operation"] == "close":
                advance(3_000)
            return await fixture.exchange(request)

        @asynccontextmanager
        async def prepare(
            guard: Callable[[], None], close: Callable[[], Awaitable[None]],
        ) -> AsyncIterator[LabFixture]:
            async with fixture.radio_scope(guard, close) as radio:
                advance(101)
                yield radio

        async def observe() -> None:
            fixture.events.append("radio-readback")
            advance(37)

        fixture.owner.exchange = exchange
        fixture.owner.radio_scope = prepare
        monkeypatch.setattr(fixture, "observe_output", observe)
        assert await fixture.owner.run(fixture.stop)
        assert fixture.owner.producer_wait_ms == 2_000
        assert fixture.owner.since_producer_ms == {
            "held": 7, "radio_prepared": 108, "silent_pull_verified": 131,
            "radio_readback_verified": 168, "output_released": 187,
        }
        assert fixture.events.count("status") == 2
        assert fixture.events.count("radio-readback") == 1

    asyncio.run(run())


@pytest.mark.parametrize("wrong_generation", [False, True])
def test_silent_pull_timeout_is_attributed_only_to_our_held_generation(wrong_generation: bool) -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.wrong_terminal_generation = wrong_generation

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            if request["operation"] == "status" and fixture.phase == "HELD":
                fixture.phase = "CLOSED"
                fixture.close_reason = "APSERVER_PULL_TIMEOUT"
                fixture.expires_ns = None
            return await fixture.exchange(request)

        fixture.owner.exchange = exchange
        with pytest.raises(TimedLabOwnerError, match="GENERATION_NOT_OWNED"):
            await fixture.owner.run(fixture.stop)
        assert fixture.owner.terminal_cause == (None if wrong_generation else "APSERVER_PULL_TIMEOUT")
        assert not fixture.owner.readback_verified
        assert "release" not in fixture.events
        assert fixture.events[-2:] == ["close", "restore"]

    asyncio.run(run())


def test_mismatched_generation_in_readback_fails_closed_before_restore() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.tamper_status = True
        with pytest.raises(TimedLabOwnerError, match="GENERATION_NOT_OWNED"):
            await fixture.owner.run(fixture.stop)
        assert not fixture.owner.readback_verified
        assert not fixture.owner.audio_released
        assert "release" not in fixture.events
        assert fixture.events.index("close") < fixture.events.index("restore")
        assert fixture.phase == "CLOSED"

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["HELD", "RELEASED"])
def test_heartbeat_cannot_change_the_phase_of_a_live_lease(phase: str) -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.wait_in_prepare = phase == "HELD"
        fixture.stop_on_release = False

        async def flip(request: Mapping[str, object]) -> dict[str, object]:
            reply = await fixture.exchange(request)
            if request["operation"] == "renew":
                output = reply["output"]
                assert isinstance(output, dict)
                assert output["phase"] == phase
                output["phase"] = "RELEASED" if phase == "HELD" else "HELD"
                output["has_silent_pull"] = True
            return reply

        fixture.owner.exchange = flip
        with pytest.raises(TimedLabOwnerError, match="HEARTBEAT_FAILED"):
            await asyncio.wait_for(fixture.owner.run(fixture.stop), timeout=1.5)
        assert fixture.events.count("renew") == 1
        assert fixture.events.count("release") == int(phase == "RELEASED")
        assert fixture.events[-2:] == ["close", "restore"]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("operation", "field", "value"),
    [
        ("status", "expires_monotonic_ns", 1 << 60),
        ("status", "phase", "RELEASED"),
        ("release", "has_silent_pull", False),
        ("release", "close_reason", "OWNER_LEASE_EXPIRED"),
        ("release", "generation", {**_GEN, "session_generation": 6}),
    ],
)
def test_inconsistent_output_never_authorizes_audio(
    operation: str, field: str, value: object,
) -> None:
    async def run() -> None:
        fixture = LabFixture()

        async def tamper(request: Mapping[str, object]) -> dict[str, object]:
            reply = await fixture.exchange(request)
            if request["operation"] == operation and fixture.phase != "WAITING":
                output = reply["output"]
                assert isinstance(output, dict)
                output[field] = value
            return reply

        fixture.owner.exchange = tamper
        with pytest.raises(TimedLabOwnerError):
            await asyncio.wait_for(fixture.owner.run(fixture.stop), timeout=1)
        assert not fixture.owner.audio_released
        if operation == "status":
            assert "radio-readback" not in fixture.events and "release" not in fixture.events
        assert fixture.events[-2:] == ["close", "restore"]

    asyncio.run(run())


def test_lease_expiring_during_radio_readback_prevents_release_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        fixture = LabFixture()
        now = 1_000_000 * _NS
        fixture.clock_ns = lambda: now
        monkeypatch.setattr(timed_lab_owner, "time", SimpleNamespace(monotonic_ns=fixture.clock_ns))

        async def observe() -> None:
            nonlocal now
            fixture.events.append("radio-readback")
            now += 2 * _NS

        monkeypatch.setattr(fixture, "observe_output", observe)
        with pytest.raises(TimedLabOwnerError):
            await fixture.owner.run(fixture.stop)
        assert "release" not in fixture.events
        assert fixture.events[-2:] == ["close", "restore"]

    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["fresh", "idle_then_fresh", "twice", "stale", "stop"])
def test_only_unclaimed_status_can_recover_from_one_timeout(outcome: str) -> None:
    async def run() -> None:
        fixture = LabFixture()
        reads = 0

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            nonlocal reads
            if request["operation"] == "status" and fixture.phase == "WAITING":
                reads += 1
                assert reads <= 3
                if outcome == "stop":
                    fixture.stop.set()
                if reads == 1 or outcome == "twice":
                    raise TimeoutError("local receiver busy")
                if reads == 2 and outcome in {"idle_then_fresh", "stale"}:
                    reply = await fixture.exchange(request)
                    reply["producer"] = {"active": False}
                    if outcome == "stale":
                        reply["output"]["phase"] = "HELD"
                    return reply
            return await fixture.exchange(request)

        fixture.owner.exchange = exchange
        if outcome in {"fresh", "idle_then_fresh"}:
            assert await fixture.owner.run(fixture.stop, wait_seconds=2)
            assert reads == (3 if outcome == "idle_then_fresh" else 2)
            assert fixture.events.count("hold") == fixture.events.count("prepare-source") == 1
            assert fixture.events.count("release") == fixture.events.count("restore") == 1
            assert fixture.events.index("radio-readback") < fixture.events.index("release")
        else:
            code = "OUTPUT_NOT_FRESH" if outcome == "stale" else "CONTROL_READBACK_TIMEOUT"
            with pytest.raises(TimedLabOwnerError, match=code):
                await fixture.owner.run(fixture.stop, wait_seconds=2)
            assert reads == (1 if outcome == "stop" else 2)
            assert not fixture.owner.producer_seen and "hold" not in fixture.events
            assert "prepare-source" not in fixture.events

    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["reject", "disconnect", "invalid", "cancel", "late", "stop"])
def test_unclaimed_read_never_retries_rejections_or_outlives_the_window(outcome: str) -> None:
    async def run() -> None:
        fixture = LabFixture()
        calls = []

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            calls.append(request["operation"])
            if outcome == "reject":
                raise timed_lab_owner.TimedLabControlError("rejected")
            if outcome == "disconnect":
                raise ConnectionResetError
            if outcome == "invalid":
                return {"status": "OK"}
            if outcome == "cancel":
                raise asyncio.CancelledError
            if outcome == "late":
                await asyncio.sleep(.35)
            if outcome == "stop":
                asyncio.get_running_loop().call_soon(fixture.stop.set)
            raise TimeoutError

        fixture.owner.exchange = exchange
        expected = {"reject": timed_lab_owner.TimedLabControlError, "disconnect": ConnectionResetError,
                    "cancel": asyncio.CancelledError}.get(outcome, TimedLabOwnerError)
        with pytest.raises(expected):
            await fixture.owner.run(fixture.stop, wait_seconds=1)
        assert calls == ["status"] and not fixture.owner.producer_seen
        assert not fixture.events

    asyncio.run(run())


@pytest.mark.parametrize("operation", ["hold", "status", "release"])
def test_timeout_after_claim_is_not_a_cold_start(operation: str) -> None:
    async def run() -> None:
        fixture = LabFixture()
        calls = []

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            reply = await fixture.exchange(request)
            if request["operation"] == operation and fixture.owner.producer_seen:
                calls.append(operation)
                raise TimeoutError
            return reply

        fixture.owner.exchange = exchange
        with pytest.raises(TimedLabOwnerError if operation == "status" else TimeoutError):
            await fixture.owner.run(fixture.stop)
        assert calls == [operation]
        assert fixture.owner.startup_status_timeouts == 0
        assert not fixture.owner.audio_released
        assert fixture.events.count("close") == 1

    asyncio.run(run())


def test_selection_window_ending_during_final_idle_poll_is_not_a_socket_timeout() -> None:
    async def run() -> None:
        fixture = LabFixture()
        deadline = asyncio.get_running_loop().time() + 1
        reads = 0

        async def idle(request: Mapping[str, object]) -> dict[str, object]:
            nonlocal reads
            assert request["operation"] == "status"
            reads += 1
            if asyncio.get_running_loop().time() >= deadline - .45:
                # The selection window ends before the per-command timeout.
                await asyncio.Event().wait()
            reply = await fixture.exchange(request)
            reply["producer"] = {"active": False}
            return reply

        fixture.owner.exchange = idle
        assert not await fixture.owner.run(fixture.stop, wait_seconds=1)
        assert reads >= 2 and fixture.owner.startup_status_timeouts == 0
        assert not fixture.owner.producer_seen
        assert set(fixture.events) == {"status"}

    asyncio.run(run())


def test_control_status_timeout_is_not_reported_as_idle_producer() -> None:
    async def run() -> None:
        fixture = LabFixture()

        async def stall(request: Mapping[str, object]) -> dict[str, object]:
            assert request["operation"] == "status"
            raise TimeoutError("control receive timed out")

        fixture.owner.exchange = stall
        with pytest.raises(TimedLabOwnerError, match="CONTROL_READBACK_TIMEOUT"):
            await fixture.owner.run(fixture.stop, wait_seconds=1)
        assert not fixture.owner.producer_seen
        assert fixture.owner.producer_wait_ms is None and not fixture.owner.since_producer_ms
        assert not fixture.events

    asyncio.run(run())


def test_stop_arriving_during_hold_never_prepares_radio() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.stop_on_hold = True
        assert not await fixture.owner.run(fixture.stop)
        assert fixture.events == ["status", "hold", "close"]
        assert fixture.phase == "CLOSED"

    asyncio.run(run())


def test_stop_arriving_during_radio_verification_never_releases_pcm() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.stop_on_observe = True
        assert not await fixture.owner.run(fixture.stop)
        assert fixture.owner.readback_verified
        assert not fixture.owner.audio_released
        assert fixture.events == [
            "status", "hold", "prepare-source", "status", "silent-pull", "radio-readback", "close", "restore",
        ]

    asyncio.run(run())


def test_stop_while_release_is_queued_behind_renew_never_grants_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        fixture = LabFixture()
        renewing = asyncio.Event()
        finish = asyncio.Event()

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            if request["operation"] == "renew":
                renewing.set()
                await finish.wait()
            return await fixture.exchange(request)

        async def observe() -> None:
            await renewing.wait()
            fixture.events.append("radio-readback")
            # The stop lands just after observe_output returns but before
            # release obtains the control socket.
            loop = asyncio.get_running_loop()
            loop.call_soon(fixture.stop.set)
            loop.call_soon(finish.set)

        fixture.owner.exchange = exchange
        monkeypatch.setattr(fixture, "observe_output", observe)
        assert not await asyncio.wait_for(fixture.owner.run(fixture.stop), timeout=2)
        assert fixture.events[-3:] == ["renew", "close", "restore"]
        assert "release" not in fixture.events

    asyncio.run(run())


def test_heartbeat_loss_stops_audio_and_closes_before_restore() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.stop_on_release = False
        fixture.fail_renew = True
        with pytest.raises(TimedLabOwnerError, match="HEARTBEAT_FAILED"):
            await fixture.owner.run(fixture.stop)
        assert fixture.owner.readback_verified
        assert fixture.owner.audio_released
        assert fixture.owner.terminal_cause == "CONTROL_RENEW_REJECTED"
        assert (
            fixture.events.index("release") < fixture.events.index("renew")
            < fixture.events.index("close") < fixture.events.index("restore")
        )
        assert fixture.phase == "CLOSED"

    asyncio.run(run())


def test_stop_arriving_during_failed_renew_still_closes_before_restore() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.stop_on_release = False
        reached_renew = asyncio.Event()
        finish_renew = asyncio.Event()

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            if request["operation"] == "renew":
                fixture.events.append("renew")
                reached_renew.set()
                await finish_renew.wait()
                raise OSError("sidecar closed the connection during requested stop")
            return await fixture.exchange(request)

        fixture.owner.exchange = exchange
        work = asyncio.create_task(fixture.owner.run(fixture.stop))
        await asyncio.wait_for(reached_renew.wait(), timeout=2)
        fixture.stop.set()
        finish_renew.set()
        assert await asyncio.wait_for(work, timeout=2)
        assert not fixture.owner.producer_ended
        assert fixture.owner.terminal_cause is None
        assert fixture.events[-4:] == ["release", "renew", "close", "restore"]
        assert fixture.phase == "CLOSED"

    asyncio.run(run())


def test_native_end_during_prepare_is_recorded_and_never_releases() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.wait_in_prepare = True
        fixture.end_on_renew = TIMED_OUTPUT_PRODUCER_END
        with pytest.raises(TimedLabOwnerError, match="HEARTBEAT_FAILED"):
            await asyncio.wait_for(fixture.owner.run(fixture.stop), timeout=2)
        assert fixture.owner.producer_seen
        assert fixture.owner.trial_stage == "PREPARING_RADIO"
        assert fixture.owner.terminal_cause == TIMED_OUTPUT_PRODUCER_END
        assert not fixture.owner.readback_verified and not fixture.owner.audio_released
        assert "release" not in fixture.events
        assert fixture.events[-4:] == ["renew", "status", "close", "restore"]

    asyncio.run(run())


def test_native_end_after_release_completes_and_restores_without_second_grant() -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.stop_on_release = False
        fixture.end_on_renew = TIMED_OUTPUT_PRODUCER_END
        assert await asyncio.wait_for(fixture.owner.run(fixture.stop), timeout=2)
        assert fixture.owner.producer_ended
        assert fixture.owner.audio_released
        assert fixture.events[-4:] == ["release", "renew", "status", "restore"]
        assert fixture.phase == "CLOSED"
        with pytest.raises(TimedLabOwnerError, match="ONE_USE"):
            await fixture.owner.run(asyncio.Event())

    asyncio.run(run())


@pytest.mark.parametrize(
    ("reason", "wrong_generation", "status_failure"),
    [
        ("PRODUCER_GENERATION_ENDED", False, False),
        ("APSERVER_DISCONNECTED", False, False),
        ("APSERVER_PULL_TIMEOUT", False, False),
        ("OWNER_LEASE_EXPIRED", False, False),
        (TIMED_OUTPUT_PRODUCER_END, True, False),
        (TIMED_OUTPUT_PRODUCER_END, False, True),
    ],
)
def test_terminal_output_without_exact_native_end_proof_stays_failure(
    reason: str, wrong_generation: bool, status_failure: bool,
) -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.stop_on_release = False
        fixture.end_on_renew = reason
        fixture.wrong_terminal_generation = wrong_generation
        fixture.fail_terminal_status = status_failure
        with pytest.raises(TimedLabOwnerError, match="HEARTBEAT_FAILED"):
            await asyncio.wait_for(fixture.owner.run(fixture.stop), timeout=2)
        assert not fixture.owner.producer_ended
        if not wrong_generation and not status_failure:
            assert fixture.owner.terminal_cause == reason
        # Never try another hold, release or renew to resolve a lost readback.
        assert fixture.events[-5:] == ["release", "renew", "status", "close", "restore"]

    asyncio.run(run())


@pytest.mark.parametrize("close_failure", ["lost", "wrong_generation", "still_leased", "no_reason"])
def test_restore_waits_for_possible_unacknowledged_release_lease(
    monkeypatch: pytest.MonkeyPatch, close_failure: str,
) -> None:
    async def run() -> None:
        fixture = LabFixture()
        fixture.fail_release_ack = True
        fixture.fail_close_ack = close_failure == "lost"
        now = 1_000_000 * _NS
        real_sleep = asyncio.sleep

        async def untrusted_close(request: Mapping[str, object]) -> dict[str, object]:
            reply = await fixture.exchange(request)
            if request["operation"] == "close":
                output = reply["output"]
                assert isinstance(output, dict)
                if close_failure == "wrong_generation":
                    output["generation"] = {**_GEN, "process_epoch": 42}
                elif close_failure == "still_leased":
                    output["expires_monotonic_ns"] = fixture.unacknowledged_expiry
                elif close_failure == "no_reason":
                    output["close_reason"] = None
            return reply

        fixture.owner.exchange = untrusted_close

        def clock() -> int:
            return now

        async def advance(seconds: float) -> None:
            nonlocal now
            now += round(seconds * _NS)
            await real_sleep(0)

        class AcceleratedAsyncio:
            sleep = staticmethod(advance)

            def __getattr__(self, name: str) -> object:
                return getattr(asyncio, name)

        monkeypatch.setattr(timed_lab_owner, "time", SimpleNamespace(monotonic_ns=clock))
        monkeypatch.setattr(timed_lab_owner, "asyncio", AcceleratedAsyncio())
        fixture.clock_ns = clock
        with pytest.raises(OSError, match="release executed"):
            await fixture.owner.run(fixture.stop)
        assert "radio_readback_verified" in fixture.owner.since_producer_ms
        assert "output_released" not in fixture.owner.since_producer_ms
        assert fixture.events.index("close") < fixture.events.index("restore")
        assert fixture.unacknowledged_expiry is not None
        assert fixture.restore_at is not None and fixture.restore_at >= fixture.unacknowledged_expiry

    asyncio.run(run())
