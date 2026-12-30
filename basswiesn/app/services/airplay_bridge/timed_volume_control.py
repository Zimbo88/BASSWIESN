"""Translate one authenticated receiver's slider while holding the radio task lock."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
import time
from typing import TYPE_CHECKING

from .timed_provider_contract import MUTED_MICRODB, TimedSlider
from .timed_provider_runtime import SLIDER_FRESH_NS, TIMED_OUTPUT_COMMAND_MAX_NS, TimedOutputGeneration
from .timed_volume import TimedVolume
from .volume import project_volume

if TYPE_CHECKING:
    from .timed_lab_source import TimedPilotSource


class TimedLevelError(RuntimeError):
    """The owner can no longer establish a safe volume transaction."""


@dataclass(frozen=True)
class _Sample:
    slider: TimedSlider
    observed_ns: int
    blocked: bool
    accepted_reference: int | None = None

    @classmethod
    def parse(cls, raw: object) -> _Sample | None:
        if raw is None:
            return None
        fields = {"sequence", "anchor_microdb", "current_microdb", "observed_ns", "blocked"}
        if type(raw) is not dict or set(raw) not in (fields, fields | {"accepted_reference"}):
            raise TimedLevelError("AIRPLAY_TIMED_INVALID_SLIDER")
        reference = raw.get("accepted_reference")
        if "accepted_reference" in raw and (type(reference) is not int or not 1 <= reference <= 100):
            raise TimedLevelError("AIRPLAY_TIMED_INVALID_SLIDER_REFERENCE")
        slider = TimedSlider(raw["sequence"], raw["anchor_microdb"], raw["current_microdb"])
        stamp, blocked = raw["observed_ns"], raw["blocked"]
        if (type(stamp) is not int or not 0 < stamp <= time.monotonic_ns() or type(blocked) is not bool
                or (slider.current_microdb == MUTED_MICRODB and not blocked)):
            raise TimedLevelError("AIRPLAY_TIMED_UNVERIFIED_SLIDER")
        return cls(slider, stamp, blocked, reference)


class TimedLevelControl:
    """No radio I/O on idle ticks. One in-flight action, never a queue of writes."""

    def __init__(
        self, *, instance: str, owner_digest: str, deployment_digest: str, source: TimedPilotSource,
        generation: TimedOutputGeneration, exchange: Callable[[Mapping[str, object]], Awaitable[dict[str, object]]],
        guard: Callable[[], None], align_to_radio: bool = False,
    ) -> None:
        self._source, self._exchange, self._guard = source, exchange, guard
        self._instance, self._owner, self._deployment = instance, owner_digest, deployment_digest
        self._key = generation.process_epoch, generation.session_generation
        self._policy = TimedVolume(self._key, source.listening_volume, align_to_radio=align_to_radio)
        self._last: _Sample | None = None
        self._feedback_enabled = align_to_radio
        self._pending_feedback: tuple[_Sample, int] | None = None
        self._queued_reference: tuple[_Sample, int] | None = None
        # Bounded by the 100 non-zero radio steps, local to this generation.
        self._feedback_until_ns: dict[int, int] = {}
        self.feedback_attempts = 0
        self.feedback_queued = 0
        self.feedback_matches = 0
        self.feedback_references = 0
        self._closed = False
        self.verified_changes = 0
        self.superseded = 0
        self.expired = 0
        self.expired_resumes = 0
        self.floor_events = 0
        self.manual_changes = 0
        self.mutes = 0
        self.resumes = 0

    def summary(self) -> dict[str, int | bool]:
        return {
            "slider_observed": self._last is not None, "verified_level_changes": self.verified_changes,
            "superseded_before_write": self.superseded, "manual_rebases": self.manual_changes,
            "expired_before_write": self.expired, "slider_floor_events": self.floor_events,
            "expired_before_resume": self.expired_resumes,
            "stream_mutes": self.mutes, "stream_resumes": self.resumes,
            **({"feedback_attempts": self.feedback_attempts, "feedback_queued": self.feedback_queued,
                "feedback_matches": self.feedback_matches} if self.feedback_attempts else {}),
            **({"feedback_references": self.feedback_references} if self.feedback_references else {}),
        }

    def close(self) -> None:
        self._closed = True
        self._pending_feedback = None
        self._queued_reference = None
        self._feedback_until_ns.clear()
        self._policy.close()

    async def _control(self, operation: str, *, sequence: int | None = None, level: int | None = None) -> object:
        if self._closed:
            raise TimedLevelError("AIRPLAY_TIMED_SLIDER_CLOSED")
        self._guard()
        epoch, generation = self._key
        request: dict[str, object] = {
            "owner": self._owner, "instance": self._instance, "epoch": epoch,
            "generation": generation, "operation": operation,
        }
        if sequence is not None:
            request.update(sequence=sequence, not_after_monotonic_ns=time.monotonic_ns() + TIMED_OUTPUT_COMMAND_MAX_NS)
        if level is not None:
            request["level"] = level
        async with asyncio.timeout(TIMED_OUTPUT_COMMAND_MAX_NS / 1e9):
            reply = await self._exchange(request)
        self._guard()
        # A final pre-write read can still be in transit when this room
        # is deselected. A valid reply cannot revive a closed controller.
        if self._closed:
            raise TimedLevelError("AIRPLAY_TIMED_SLIDER_CLOSED")
        field = "queued" if operation == "volume_feedback" else "volume"
        if (set(reply) != {"status", "deployment_digest", "instance", "epoch", "generation", field}
                or reply["status"] != "OK" or reply["deployment_digest"] != self._deployment
                or reply["instance"] != self._instance
                or type(reply["epoch"]) is not int or reply["epoch"] != epoch
                or type(reply["generation"]) is not int or reply["generation"] != generation):
            raise TimedLevelError("AIRPLAY_TIMED_UNBOUND_SLIDER")
        return reply[field]

    async def _read(self, *, resume: int | None = None) -> _Sample | None:
        return _Sample.parse(await self._control("volume_resume" if resume is not None else "volume", sequence=resume))

    async def observe_periodic(self, actual: tuple[int, bool]) -> None:
        """Suggest stable dial changes using the owner's existing verified readback."""
        try:
            await self._observe_periodic(actual)
        except BaseException:
            self.close()
            raise

    async def _observe_periodic(self, actual: tuple[int, bool]) -> None:
        previous, self._pending_feedback = self._pending_feedback, None
        sample = self._last
        if (not self._feedback_enabled or self._closed or sample is None or sample.blocked
                or project_volume(sample.slider.current_microdb / 1_000_000, maximum=100).requested == 0
                or type(actual) is not tuple or len(actual) != 2 or actual[1] is not False
                or type(actual[0]) is not int or not 1 <= actual[0] <= 100
                or (actual == self._policy.current and previous is None)):
            return
        # A phone gesture may have arrived during the full radio snapshot.
        # Leave it to the normal slider path, including its pre-write fences.
        if await self._read() != sample:
            return
        level = actual[0]
        if self._policy.observe(*actual):
            self._queued_reference = None
            self.manual_changes += 1
            if project_volume(sample.slider.current_microdb / 1_000_000, maximum=100).requested != level:
                self._pending_feedback = sample, level
            return
        if previous != (sample, level):
            return
        # Two consecutive stable readbacks. Consume the candidate before
        # dispatch: no retry, including when a newer sequence wins the race.
        self.feedback_attempts += 1
        queued = await self._control("volume_feedback", sequence=sample.slider.sequence, level=level)
        if type(queued) is not bool:
            raise TimedLevelError("AIRPLAY_TIMED_INVALID_FEEDBACK_ACK")
        if queued:
            # Local queue acceptance proves neither delivery nor a UI change.
            self.feedback_queued += 1
            self._queued_reference = sample, level
            self._feedback_until_ns[level] = time.monotonic_ns() + SLIDER_FRESH_NS

    async def poll(self) -> None:
        try:
            await self._poll()
        except BaseException:
            # Even loss of the local reply is ambiguous. Never retry a write.
            self.close()
            raise

    def _accept(self, sample: _Sample | None) -> bool:
        last = self._last
        if sample is None:
            if last is not None:
                raise TimedLevelError("AIRPLAY_TIMED_SLIDER_LOST")
            return False
        slider = sample.slider
        if last is not None:
            if last == sample:
                return False
            if (slider.sequence <= last.slider.sequence or sample.observed_ns < last.observed_ns
                    or last.slider.anchor_microdb not in (MUTED_MICRODB, slider.anchor_microdb)):
                raise TimedLevelError("AIRPLAY_TIMED_SLIDER_REPLAY")
        self._last = sample
        self._pending_feedback = None
        self._queued_reference = None
        if slider.current_microdb == MUTED_MICRODB:
            # Native and sidecar both suppress PCM. The amplifier and its
            # physical mute switch remain entirely under the user's control.
            self.mutes += 1
            return False
        if slider.current_microdb == -30_000_000:
            # The low end of the slider is distinct from an explicit mute.
            self.floor_events += 1
        # Initial unblocked positions are only a reference, never a write.
        return (last is None and not sample.blocked) or not self._expired(sample)

    def _expired(self, sample: _Sample) -> bool:
        # Consume the sequence, not its position. Re-anchoring to an
        # expired low position could amplify the next fresh gesture.
        if time.monotonic_ns() - sample.observed_ns < SLIDER_FRESH_NS:
            return False
        if sample.blocked:
            self.expired_resumes += 1
        else:
            self.expired += 1
        return True

    async def _poll(self) -> None:
        first = self._last is None
        sample = await self._read()
        previous, queued = self._last, self._queued_reference
        if not self._accept(sample) or sample is None:
            return
        # Acknowledgement belongs to the first sequence after the dial
        # event, not necessarily the last one in this coalesced gesture.
        reference = sample.accepted_reference
        if sample.blocked or reference is None or queued != (previous, reference):
            reference = None
        actual = await self._source.observe_output()
        self._guard()
        if not first:
            # A full radio snapshot takes longer than many slider gestures.
            # Before starting a backup and settings transaction, fold in at
            # most one newer observation from the same local receiver. The
            # first position remains the anchor; the POST fence still runs.
            latest = await self._read()
            if latest != sample:
                self.superseded += 1
                if not self._accept(latest) or latest is None:
                    return
                sample = latest
            elif self._expired(sample):
                # Even a no-write pickup can move the reference. Recheck
                # freshness after the radio snapshot, before policy.offer().
                return
        slider = sample.slider
        if sample.blocked or actual.volume != (reference, False) or self._policy.current != actual.volume:
            reference = None
        sender_db = slider.current_microdb / 1_000_000
        if not self._policy.offer(
            self._key, slider.sequence, sender_db, stream_resume=sample.blocked and not first,
            accepted_reference=reference,
        ):
            raise TimedLevelError("AIRPLAY_TIMED_SLIDER_SEQUENCE")
        matching = False
        if self._feedback_until_ns:
            level = project_volume(sender_db, maximum=100).requested
            until = self._feedback_until_ns.get(level)
            # Native events deduplicate microdB, not rounded radio steps. A
            # second value mapping to the same step during mute is still
            # ambiguous. Keep the original deadline, never extend the hold.
            if until is not None and (not sample.blocked or sample.observed_ns > until):
                del self._feedback_until_ns[level]
            # A late report of the still-current physical level should
            # align the cursor, never apply a relative gain a second time.
            matching = until is not None and (sample.observed_ns <= until or (
                not sample.blocked and actual.volume == (level, False)
            ))
            if matching:
                self.feedback_matches += 1
        if reference is not None and not matching:
            # Counts accepted sender origins, not dispatched radio changes.
            self.feedback_references += 1
        if self._policy.observe(*actual.volume, feedback_echo=matching):
            self.manual_changes += 1
            if sample.blocked:
                # The physical setting changed during mute. Require another
                # gesture before unblocking at an unexpected level.
                return
        self._guard()
        if matching and sample.blocked:
            # A delayed echo can cross a new mute. It is not consent
            # to release audio; require a fresh unambiguous gesture.
            return
        if first and sample.blocked and actual.volume[0] > project_volume(sender_db, maximum=100).requested:
            # Mute and a lower position coalesced before the first poll.
            # Never change gain during startup or open at the louder level.
            # The next fresh gesture can lower the radio before resuming.
            return
        write = self._policy.next_write()
        if write is not None:
            expired = False

            async def still_current() -> bool:
                nonlocal expired
                current = await self._read()
                if current != sample:
                    return False
                if time.monotonic_ns() - sample.observed_ns >= SLIDER_FRESH_NS:
                    # The locked dispatch fence has not sent a POST yet.
                    # Slow room readback invalidates the intent, not the
                    # session. Never release muted audio on an old sample.
                    expired = True
                    return False
                return True

            confirmed = await self._source.apply_airplay_level(
                previous=write.previous[0], target=write.target[0], check_latest=still_current,
                observed=actual,
            )
            if confirmed is None:
                self._policy.supersede(write)
                if expired:
                    self.expired += 1
                else:
                    self.superseded += 1
                return
            if not self._policy.complete(write, confirmed, False):
                raise TimedLevelError("AIRPLAY_TIMED_LEVEL_DIVERGED")
            self.verified_changes += 1
        if sample.blocked:
            # Even a successful physical write is not permission to resume
            # late. No release has left this task; keep PCM blocked until a
            # fresh sequence. Ambiguity *after* dispatch is still fatal.
            if time.monotonic_ns() - sample.observed_ns >= SLIDER_FRESH_NS:
                self.expired_resumes += 1
                return
            after = await self._read(resume=slider.sequence)
            if after is None or after.slider.sequence < slider.sequence:
                raise TimedLevelError("AIRPLAY_TIMED_SLIDER_LOST")
            if after.slider.sequence == slider.sequence:
                if after.blocked or after.slider != slider or after.observed_ns != sample.observed_ns:
                    raise TimedLevelError("AIRPLAY_TIMED_RESUME_UNVERIFIED")
                self._last = after
                self.resumes += 1
