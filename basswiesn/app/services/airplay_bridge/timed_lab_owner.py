"""One explicitly armed timed LAB transaction, from selection through restore.

Each target has its own producer, lease and radio transaction. This module
does not start any listener or create any radio transport on import or startup.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
import time
from typing import Literal, Protocol

from .timed_lab_control import TimedLabControlError

from .timed_provider_runtime import (
    STARTUP_PCM_BANDS,
    STARTUP_PCM_FRAMES,
    TIMED_OUTPUT_COMMAND_MAX_NS,
    TIMED_OUTPUT_LEASE_MAX_NS,
    TIMED_OUTPUT_PRODUCER_END,
    TimedOutputGeneration,
    TimedOutputPhase,
)


_PRODUCER_POLL_SECONDS = 0.1
_PAIR_WAIT_SECONDS = 5.0


class TimedLabOwnerError(RuntimeError):
    pass


class _StopBeforeDispatch(TimedLabOwnerError):
    """The owner stopped while a grant was waiting on another exchange."""


class TimedPairRendezvous:
    """One explicit, two-room LAB start on a single application event loop.

    Only the *start* is coordinated. Neither owner can grant the other
    permission to play. Once both releases are confirmed, each room keeps
    its independent lifetime.
    """

    def __init__(self) -> None:
        self._owner: str | None = None
        self._members: dict[str, asyncio.Event] = {}
        self._barrier = asyncio.Barrier(2)
        self._deadline: float | None = None
        self._aborted = False
        self._acks: dict[str, int] = {}

    @property
    def release_ack_delta_ms(self) -> int | None:
        """Local control acknowledgements only, never acoustic synchronization."""
        if len(self._acks) != 2:
            return None
        first, second = self._acks.values()
        return abs(second - first) // 1_000_000

    def _abort_pending(self) -> None:
        if len(self._acks) != 2:
            self._aborted = True
            for stop in self._members.values():
                stop.set()

    def _register(self, owner: str, instance: str, stop: asyncio.Event) -> None:
        if (self._aborted or self._owner not in (None, owner)
                or instance in self._members or len(self._members) >= 2):
            self._abort_pending()
            raise TimedLabOwnerError("AIRPLAY_TIMED_PAIR_SCOPE_MISMATCH")
        self._owner = owner
        self._members[instance] = stop

    def _acknowledge(self, instance: str) -> None:
        if not self._aborted:
            self._acks[instance] = time.monotonic_ns()

    async def _meet(self, stop: asyncio.Event) -> None:
        # Both arrivals and the subsequent held-status refresh share a
        # single budget. Only barrier waiters run outside the owning tasks.
        loop = asyncio.get_running_loop()
        if self._deadline is None:
            self._deadline = loop.time() + _PAIR_WAIT_SECONDS
        ready = asyncio.create_task(self._barrier.wait())
        stopped = asyncio.create_task(stop.wait())
        try:
            done, _ = await asyncio.wait((ready, stopped), timeout=max(0, self._deadline - loop.time()),
                                         return_when=asyncio.FIRST_COMPLETED)
        finally:
            ready.cancel()
            stopped.cancel()
            await asyncio.gather(ready, stopped, return_exceptions=True)
        if any(event.is_set() for event in self._members.values()):
            self._abort_pending()
            return
        if ready not in done or loop.time() >= self._deadline:
            self._abort_pending()
            raise TimedLabOwnerError("AIRPLAY_TIMED_PAIR_START_TIMEOUT")
        ready.result()


class _OutputSnapshot(Protocol):
    @property
    def volume(self) -> tuple[int, bool]: ...


class ObservedRadio(Protocol):
    async def observe_output(self) -> _OutputSnapshot | None: ...


Exchange = Callable[[Mapping[str, object]], Awaitable[dict[str, object]]]
_ControlMilestone = Literal[
    "held", "radio_prepared", "silent_pull_verified", "radio_readback_verified", "output_released",
]
RadioScope = Callable[[Callable[[], None], Callable[[], Awaitable[None]]],
                      AbstractAsyncContextManager[ObservedRadio]]


@dataclass(frozen=True)
class State:
    phase: TimedOutputPhase
    active_generation: TimedOutputGeneration | None
    held_generation: TimedOutputGeneration | None
    has_silent_pull: bool
    expires_ns: int | None
    last_producer_generation: TimedOutputGeneration | None
    close_reason: str | None
    startup_pcm_band: str | None = None
    startup_pcm_frames: int = 0
    first_pcm_sent_ms: int | None = None
    first_signal_sent_ms: int | None = None

    @classmethod
    def decode(cls, result: Mapping[str, object]) -> State:
        output, producer = result.get("output"), result.get("producer")
        if result.get("status") != "OK" or not isinstance(output, dict) or not isinstance(producer, dict):
            raise TimedLabOwnerError("AIRPLAY_TIMED_CONTROL_READBACK_MISSING")
        try:
            phase = TimedOutputPhase(output["phase"])
            held = output["generation"]
            active = producer["active"]
            pull = output["has_silent_pull"]
            expires = output["expires_monotonic_ns"]
            reason = output.get("close_reason")
            epoch, sequence = producer.get("process_epoch"), producer.get("session_generation")
            producer_generation = (
                TimedOutputGeneration(epoch, sequence)
                if type(epoch) is int and type(sequence) is int else None
            )
            if (type(active) is not bool or type(pull) is not bool
                    or (producer_generation is None and (active or epoch is not None or sequence is not None))
                    or (expires is not None and type(expires) is not int)
                    or (reason is not None and not isinstance(reason, str))
                    or (held is not None and (not isinstance(held, dict)
                        or set(held) != {"process_epoch", "session_generation"}))):
                raise ValueError("shape")
            band = output.get("startup_pcm_band")
            failure = output.get("provider_failure")
            if (phase is TimedOutputPhase.CLOSED and reason == "PROVIDER_FAILED"
                    and failure in ("APSERVER_BUFFER_FULL", "PRODUCER_BUFFER_FULL")):
                reason = failure
            frames = output.get("startup_pcm_frames")
            if (not isinstance(band, str) or band not in STARTUP_PCM_BANDS
                    or type(frames) is not int or not 1 <= frames <= STARTUP_PCM_FRAMES):
                band, frames = None, 0
            first = output.get("first_pcm_sent_ms")
            signal = output.get("first_signal_sent_ms")
            if type(first) is not int or not 0 <= first <= 600_000:
                first = signal = None
            elif type(signal) is not int or not first <= signal <= 600_000:
                signal = None
            return cls(phase, producer_generation if active else None,
                       TimedOutputGeneration(**held) if held is not None else None,
                       pull, expires, producer_generation, reason, band, frames, first, signal)
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            raise TimedLabOwnerError("AIRPLAY_TIMED_CONTROL_READBACK_INVALID") from exc


class TimedLabOwner:
    def __init__(self, *, owner_digest: str, instance: str, exchange: Exchange,
                 radio_scope: RadioScope,
                 poll_volume: Callable[[TimedOutputGeneration], Awaitable[None]] | None = None,
                 observe_volume: Callable[[tuple[int, bool]], Awaitable[None]] | None = None,
                 pair_start: TimedPairRendezvous | None = None,
                 project_display: Callable[[TimedOutputGeneration], Awaitable[None]] | None = None) -> None:
        self.owner_digest = owner_digest
        self.instance = instance
        self.exchange = exchange
        self.radio_scope = radio_scope
        self._project_display = project_display
        self._poll_volume = poll_volume
        self._observe_volume = observe_volume
        self._pair_start = pair_start
        self._generation: TimedOutputGeneration | None = None
        self._lease: State | None = None
        self._used = False
        self._closing = False
        self._closed = False
        self._generation_close_verified = False
        self._failed = False
        self._producer_end = asyncio.Event()
        self._possible_lease_end_ns = 0
        self._requests = asyncio.Lock()
        self.trial_stage = "WAITING_FOR_PRODUCER"
        self.producer_seen = False
        self.startup_status_timeouts = 0
        self._producer_ns: int | None = None
        self.producer_wait_ms: int | None = None
        self.since_producer_ms: dict[str, int] = {}
        self.terminal_cause: str | None = None
        self.readback_verified = False
        self.audio_released = False
        self.startup_pcm_band: str | None = None
        self.startup_pcm_frames = 0
        self.first_pcm_sent_ms: int | None = None
        self.first_signal_sent_ms: int | None = None

    @property
    def producer_ended(self) -> bool:
        """A fenced native END after release, not evidence of audible playback."""
        return self._producer_end.is_set()

    @property
    def released_output_closed(self) -> bool:
        """Lease timeout alone does not confirm the receiver closed our generation."""
        return self.audio_released and self._closed and (self._generation_close_verified or self.producer_ended)

    def _mark(self, milestone: _ControlMilestone) -> None:
        """Cumulative control times, not sender timestamps or acoustic latency.

        Record only completed milestones, within the ten-minute LAB lifetime.
        For example, the pull time is when this owner verified the silent
        samples, not when the other process first wrote them to its socket.
        """
        if self._producer_ns is None:
            return
        elapsed = time.monotonic_ns() - self._producer_ns
        if 0 <= elapsed <= 600_000_000_000:
            self.since_producer_ms.setdefault(milestone, elapsed // 1_000_000)

    async def _command(
        self, kind: str, *, unless_stopping: asyncio.Event | None = None, verify_held: bool = False,
    ) -> State:
        async with self._requests:
            if unless_stopping is not None and unless_stopping.is_set():
                raise _StopBeforeDispatch("AIRPLAY_TIMED_OWNER_STOPPING")
            request: dict[str, object] = {"owner": self.owner_digest, "instance": self.instance,
                                          "operation": kind}
            if kind in ("hold", "release", "renew"):
                generation = self._generation
                if generation is None or self._closing or self._closed or self._failed:
                    raise TimedLabOwnerError("AIRPLAY_TIMED_GENERATION_NOT_OWNED")
                if kind != "hold":
                    # The radio read or waiting for the request lock may have
                    # outlived the grant. Never try to revive an expired lease.
                    self.guard()
                if kind == "release" and (
                    not self.readback_verified or self._lease is None
                    or self._lease.phase is not TimedOutputPhase.HELD or not self._lease.has_silent_pull
                ):
                    raise TimedLabOwnerError("AIRPLAY_TIMED_RELEASE_UNVERIFIED")
                not_after = time.monotonic_ns() + TIMED_OUTPUT_COMMAND_MAX_NS
                request.update(epoch=generation.process_epoch, generation=generation.session_generation,
                               not_after_monotonic_ns=not_after)
                # The command may be accepted even if its acknowledgement is
                # lost. The provider cannot accept it past the shared monotonic
                # deadline; the resulting lease is also strictly bounded.
                self._possible_lease_end_ns = max(
                    self._possible_lease_end_ns, not_after + TIMED_OUTPUT_LEASE_MAX_NS,
                )
            try:
                async with asyncio.timeout(TIMED_OUTPUT_COMMAND_MAX_NS / 1e9):
                    state = State.decode(await self.exchange(request))
            except TimeoutError as exc:
                if kind == "status" and self._generation is not None:
                    # Once claimed, even a read may be fencing an expired lease.
                    raise TimedLabOwnerError("AIRPLAY_TIMED_CONTROL_READBACK_TIMEOUT") from exc
                raise
            if kind in ("hold", "renew", "release"):
                expected = TimedOutputPhase.HELD
                if kind == "release" or (kind == "renew" and self.audio_released):
                    expected = TimedOutputPhase.RELEASED
                self._validate_lease(state, expected)
                if state.expires_ns is None or state.expires_ns > self._possible_lease_end_ns:
                    raise TimedLabOwnerError("AIRPLAY_TIMED_LEASE_READBACK_OUT_OF_RANGE")
                self._lease = state
                self._possible_lease_end_ns = state.expires_ns
            elif kind == "status" and verify_held:
                # The pull poll can observe a terminal failure before the
                # heartbeat. Keep its bounded cause, never a grant to play.
                if self._closed_for_generation(state):
                    self.terminal_cause = self._safe_close_cause(state.close_reason)
                self._validate_lease(state, TimedOutputPhase.HELD)
                if self._lease is None or state.expires_ns != self._lease.expires_ns:
                    raise TimedLabOwnerError("AIRPLAY_TIMED_LEASE_READBACK_OUT_OF_RANGE")
                self._lease = state
            if (self.audio_released and self._generation is not None and state.held_generation == self._generation
                    and state.phase in {TimedOutputPhase.RELEASED, TimedOutputPhase.CLOSED}):
                if state.startup_pcm_frames > self.startup_pcm_frames:
                    self.startup_pcm_frames = state.startup_pcm_frames
                    self.startup_pcm_band = state.startup_pcm_band
                if self.first_pcm_sent_ms is None:
                    self.first_pcm_sent_ms = state.first_pcm_sent_ms
                if self.first_signal_sent_ms is None and state.first_pcm_sent_ms == self.first_pcm_sent_ms:
                    self.first_signal_sent_ms = state.first_signal_sent_ms
            return state

    def _validate_lease(self, state: State, expected: TimedOutputPhase) -> None:
        if (self._generation is None or state.held_generation != self._generation
                or state.active_generation != self._generation
                or state.phase is not expected or state.close_reason is not None
                or (expected is TimedOutputPhase.RELEASED and not state.has_silent_pull)
                or state.expires_ns is None or not time.monotonic_ns() < state.expires_ns):
            raise TimedLabOwnerError("AIRPLAY_TIMED_GENERATION_NOT_OWNED")

    @property
    def progress_stage(self) -> str:
        # A past release is not evidence that the lease is still live.
        return "CLOSING" if self._closing or self._closed or self._failed else self.trial_stage

    def guard(self) -> None:
        state = self._lease
        if self._closing or self._closed or self._failed or state is None:
            raise TimedLabOwnerError("AIRPLAY_TIMED_OUTPUT_NOT_ARMED")
        self._validate_lease(state, TimedOutputPhase.RELEASED if self.audio_released else TimedOutputPhase.HELD)

    async def verify_silent_descriptor(self) -> None:
        """A descriptor may open only an actively held, generation-bound zero feed."""
        self.guard()
        if self.trial_stage != "PREPARING_RADIO" or self.audio_released or self.readback_verified:
            raise TimedLabOwnerError("AIRPLAY_TIMED_DESCRIPTOR_OUT_OF_PHASE")
        await self._command("status", verify_held=True)
        self.guard()

    def _closed_for_generation(self, state: State) -> bool:
        # A live sender can outlast an explicit owner close. The closed
        # output must still refer to this lease, not another session.
        return (
            self._generation is not None
            and state.phase is TimedOutputPhase.CLOSED
            and state.held_generation == self._generation
            and state.last_producer_generation == self._generation
            and state.expires_ns is None
            and (state.close_reason == "OWNER_CLOSED" or self._safe_close_cause(state.close_reason) is not None)
        )

    async def close(self) -> None:
        if self._pair_start is not None:
            self._pair_start._abort_pending()
        async with asyncio.timeout(6):
            self._closing = True
            if self._closed or self._generation is None:
                return
            try:
                state = await self._command("close")
                if self._closed_for_generation(state):
                    self._generation_close_verified = state.has_silent_pull and state.close_reason in {
                        "OWNER_CLOSED", TIMED_OUTPUT_PRODUCER_END,
                    }
                    self._closed = True
                    return
            except (OSError, RuntimeError, TimeoutError):
                pass
            # A local control failure must not race restoration with audio.
            # After the known last lease deadline no new packet can be sent.
            await asyncio.sleep(max(0, (self._possible_lease_end_ns - time.monotonic_ns()) / 1e9) + .1)
            self._closed = True

    @staticmethod
    def _safe_close_cause(reason: str | None) -> str | None:
        return reason if reason in {
            "OWNER_LEASE_EXPIRED", "PRODUCER_GENERATION_ENDED", TIMED_OUTPUT_PRODUCER_END,
            "PROVIDER_FAILED", "RUNTIME_STOPPED", "APSERVER_DISCONNECTED",
            "APSERVER_BUFFER_FULL", "PRODUCER_BUFFER_FULL",
            "APSERVER_QUEUE_CHANGED_DURING_PULL", "APSERVER_SEND_TIMEOUT", "APSERVER_PULL_TIMEOUT",
        } else None

    async def _record_renew_rejection(self) -> None:
        # This is read-only and records fixed categories, not address-bearing
        # errors. The caller has already fenced further use of its old lease.
        self.terminal_cause = "CONTROL_RENEW_REJECTED"
        try:
            state = await self._command("status")
        except Exception:
            return
        if self._closed_for_generation(state):
            self.terminal_cause = self._safe_close_cause(state.close_reason) or self.terminal_cause

    async def _heartbeat(self, work: asyncio.Task[object], stop: asyncio.Event) -> None:
        while not self._closing and not stop.is_set() and not work.done():
            await asyncio.sleep(.35)
            if self._closing or stop.is_set() or work.done():
                return
            try:
                await self._command("renew", unless_stopping=stop)
            except Exception:
                # The host can withdraw the receiver while the app is already
                # stopping. A late renew rejection must not interrupt that
                # shutdown or turn it into a playback failure.
                if self._closing or stop.is_set() or work.done():
                    return
                if self.audio_released and await self._observe_producer_end():
                    return
                if self._closing or work.done():
                    return
                self._failed = True
                if not self.audio_released:
                    await self._record_renew_rejection()
                # The restore scope stays active until its finally block
                # has closed or expired the PCM lease.
                work.cancel("AIRPLAY_TIMED_OWNER_HEARTBEAT_FAILED")
                return

    async def confirm_display_end(self, generation: TimedOutputGeneration) -> bool:
        """A missing title alone is never evidence that playback ended."""
        if self._generation != generation or not self.audio_released or self._closing:
            return False
        return self.producer_ended or await self._observe_producer_end(optional=True)

    async def _observe_producer_end(self, *, optional: bool = False) -> bool:
        # A rejected renew may mean a clean END or a lost/faulted receiver.
        # Make one bounded read-only query; a failure never retries the grant.
        if not optional:
            self.terminal_cause = "CONTROL_RENEW_REJECTED"
        try:
            state = await self._command("status")
        except Exception:
            return False
        if not self._closed_for_generation(state):
            return False
        self.terminal_cause = self._safe_close_cause(state.close_reason) or self.terminal_cause
        if (
            self._closing
            or state.active_generation is not None
            or not state.has_silent_pull
            or state.close_reason != TIMED_OUTPUT_PRODUCER_END
        ):
            return False
        self._closed = True
        self._producer_end.set()
        return True

    async def _run_radio(self, stop: asyncio.Event) -> object:
        self.trial_stage = "PREPARING_RADIO"
        async with self.radio_scope(self.guard, self.close) as radio:
            self._mark("radio_prepared")
            self.trial_stage = "WAITING_FOR_SILENT_PULL"
            async with asyncio.timeout(4):
                while not stop.is_set():
                    self.guard()
                    state = await self._command("status", verify_held=True)
                    if state.has_silent_pull:
                        self._mark("silent_pull_verified")
                        break
                    await asyncio.sleep(.1)
            if stop.is_set():
                return None
            if self._pair_start is not None:
                await self._pair_start._meet(stop)
                if stop.is_set():
                    return None
                # The earlier proof may have been invalidated by a FLUSH
                # during the wait. No barrier is allowed after radio readback.
                self.guard()
                held = await self._command("status", verify_held=True)
                if not held.has_silent_pull:
                    raise TimedLabOwnerError("AIRPLAY_TIMED_PAIR_SILENT_PULL_LOST")
                await self._pair_start._meet(stop)
                if stop.is_set():
                    return None
            # The receiver may have waited for a valid APServer pull. Check
            # the radio's measured listening level after that wait, immediately
            # before granting non-silent PCM, not earlier in preparation.
            self.trial_stage = "VERIFYING_RADIO"
            self.guard()
            await radio.observe_output()
            self.readback_verified = True
            self._mark("radio_readback_verified")
            if stop.is_set():
                return None
            self.trial_stage = "RELEASING_AUDIO"
            try:
                await self._command("release", unless_stopping=stop)
            except _StopBeforeDispatch:
                return None
            self.audio_released = True
            if self._pair_start is not None:
                self._pair_start._acknowledge(self.instance)
            self._mark("output_released")
            self.trial_stage = "STREAMING"
            finished = (asyncio.create_task(stop.wait()),
                        asyncio.create_task(self._producer_end.wait()))
            try:
                while not stop.is_set() and not self.producer_ended:
                    self.guard()
                    # The foreground task still owns the verified radio lock.
                    # A text observation must never establish an audio grant.
                    if self._project_display is not None and self._generation is not None:
                        await self._project_display(self._generation)
                    # The short heartbeat stays independent from radio reads.
                    # Re-check externally changed radio state while still live.
                    if self._poll_volume is None:
                        done, _ = await asyncio.wait(finished, timeout=1, return_when=asyncio.FIRST_COMPLETED)
                    else:
                        # Only poll the local Unix socket at this cadence. The
                        # owning task (not a new worker) holds the device lock.
                        assert self._generation is not None
                        until = asyncio.get_running_loop().time() + 1
                        while True:
                            if stop.is_set() or self.producer_ended:
                                return None
                            try:
                                await self._poll_volume(self._generation)
                            except TimedLabControlError:
                                # A clean native END can win the race with a
                                # slider read. Require the exact closed lease.
                                if stop.is_set() or self.producer_ended or await self._observe_producer_end():
                                    return None
                                raise
                            remaining = until - asyncio.get_running_loop().time()
                            done, _ = await asyncio.wait(finished, timeout=max(0, min(.12, remaining)),
                                                         return_when=asyncio.FIRST_COMPLETED)
                            if done or remaining <= .12:
                                break
                    if not done and not stop.is_set():
                        # Reuse the periodic verified snapshot. The receiver
                        # must never start another radio poller for feedback.
                        observed = await radio.observe_output()
                        if self._observe_volume is not None and not stop.is_set() and not self.producer_ended:
                            if observed is None:
                                raise TimedLabOwnerError("AIRPLAY_TIMED_RADIO_SNAPSHOT_UNAVAILABLE")
                            try:
                                await self._observe_volume(observed.volume)
                            except TimedLabControlError:
                                if stop.is_set() or self.producer_ended or await self._observe_producer_end():
                                    return None
                                raise
            finally:
                for signal in finished:
                    signal.cancel()
                await asyncio.gather(*finished, return_exceptions=True)
            return None

    async def _startup_status(self, stop: asyncio.Event, deadline: float, *, idle_seen: bool) -> State | None:
        # Both rooms share a serial control socket. Only the read before
        # claiming a generation may be repeated, at most once per owner.
        loop = asyncio.get_running_loop()
        while True:
            window = asyncio.timeout_at(deadline)
            try:
                async with window:
                    state = await self._command("status")
                if loop.time() >= deadline:
                    if idle_seen:
                        return None
                    raise TimeoutError
                return state
            except TimeoutError as exc:
                # The selection window can truncate a normal last poll.
                # This is distinct from a timeout on the control connection.
                if window.expired() and idle_seen:
                    return None
                self.startup_status_timeouts += 1
                last_start = deadline - TIMED_OUTPUT_COMMAND_MAX_NS / 1e9
                if (self.startup_status_timeouts == 1 and not stop.is_set()
                        and loop.time() + _PRODUCER_POLL_SECONDS < last_start):
                    await asyncio.sleep(_PRODUCER_POLL_SECONDS)
                    if not stop.is_set() and loop.time() < last_start:
                        idle_seen = False  # A missed read needs fresh evidence.
                        continue
                # No reply is not proof of an idle receiver.
                raise TimedLabOwnerError("AIRPLAY_TIMED_CONTROL_READBACK_TIMEOUT") from exc

    async def run(self, stop: asyncio.Event, *, wait_seconds: float = 45) -> bool:
        if self._used or not 1 <= wait_seconds <= 90:
            raise TimedLabOwnerError("AIRPLAY_TIMED_OWNER_ONE_USE")
        self._used = True
        if self._pair_start is not None:
            self._pair_start._register(self.owner_digest, self.instance, stop)
        try:
            return await self._run(stop, wait_seconds)
        finally:
            # Also wake a partner if we never got as far as a radio scope.
            if self._pair_start is not None:
                self._pair_start._abort_pending()

    async def _run(self, stop: asyncio.Event, wait_seconds: float) -> bool:
        waiting_since_ns = time.monotonic_ns()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        idle_seen = False
        while not stop.is_set() and loop.time() < deadline:
            state = await self._startup_status(stop, deadline, idle_seen=idle_seen)
            if state is None:
                return False
            if (state.phase is not TimedOutputPhase.WAITING or state.held_generation is not None
                    or state.has_silent_pull or state.expires_ns is not None or state.close_reason is not None):
                raise TimedLabOwnerError("AIRPLAY_TIMED_OUTPUT_NOT_FRESH")
            if state.active_generation is not None:
                self._producer_ns = time.monotonic_ns()
                # Selection time at the phone is not audio startup latency.
                waited = self._producer_ns - waiting_since_ns
                if 0 <= waited <= wait_seconds * 1_000_000_000:
                    self.producer_wait_ms = waited // 1_000_000
                self.producer_seen = True
                self._generation = state.active_generation
                break
            idle_seen = True
            await asyncio.sleep(min(_PRODUCER_POLL_SECONDS, deadline - loop.time()))
        if stop.is_set() or self._generation is None:
            return False
        self.trial_stage = "HOLDING_OUTPUT"
        try:
            if (await self._command("hold")).phase is not TimedOutputPhase.HELD:
                raise TimedLabOwnerError("AIRPLAY_TIMED_HOLD_UNVERIFIED")
            self._mark("held")
            if stop.is_set():
                return False
            work = asyncio.create_task(self._run_radio(stop))
            heartbeat = asyncio.create_task(self._heartbeat(work, stop))
            try:
                await work
            except asyncio.CancelledError:
                if self._failed:
                    raise TimedLabOwnerError("AIRPLAY_TIMED_OWNER_HEARTBEAT_FAILED") from None
                raise
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
        finally:
            await self.close()
        return self.audio_released
