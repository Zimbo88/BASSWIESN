"""One room's physical AirPlay volume intents, without I/O or write authority.

Only for a verified, undamped receiver. The owner must bind one instance
to one radio and one producer, fence each write against the actual device
and complete it with fresh readback, even after a transport timeout.
"""
from __future__ import annotations

from dataclasses import dataclass

from .volume import project_volume


Generation = tuple[int, int]
RadioVolume = tuple[int, bool]


def _valid_generation(value: Generation) -> bool:
    return (
        type(value) is tuple and len(value) == 2
        and all(type(part) is int and 0 <= part < 1 << 64 for part in value)
    )


def _readback(level: int, muted: bool) -> RadioVolume:
    if type(level) is not int or not 0 <= level <= 100 or type(muted) is not bool:
        raise ValueError("AIRPLAY_TIMED_VOLUME_INVALID_READBACK")
    return level, muted


@dataclass(frozen=True, slots=True)
class VolumeWrite:
    """Exactly one change: level OR mute, never both in a single request."""

    generation: Generation
    sequence: int
    previous: RadioVolume
    target: RadioVolume


class TimedVolume:
    """Serialize actions while coalescing slider events to the newest intent.

    Above the anchor (slider S, radio R) a step changes the radio one
    step. Below it, compress the range if S > R: a phone starting at
    80% on a quiet radio must not have a dead zone from 62% down to 0.

    With radio-first pickup, a sender that starts below R can catch
    up without raising R. Once sender and readback agree, follow the
    slider directly until a local change establishes a new reference.
    """

    def __init__(
        self, generation: Generation, level: int, muted: bool = False, *, align_to_radio: bool = False,
    ) -> None:
        if not _valid_generation(generation):
            raise ValueError("AIRPLAY_TIMED_VOLUME_INVALID_GENERATION")
        if type(align_to_radio) is not bool:
            raise ValueError("AIRPLAY_TIMED_VOLUME_INVALID_ALIGNMENT")
        self._align_to_radio = align_to_radio
        self._actual = _readback(level, muted)
        if muted:
            raise ValueError("AIRPLAY_TIMED_VOLUME_MUTED_AT_START")
        self._generation = generation
        self._sequence = -1
        self._position: int | None = None
        self._stream_resume = False
        self._anchor = (0, level)
        self._sender_muted = False
        self._local_mute = False
        self._want_mute = False
        self._flight: VolumeWrite | None = None
        self._flight_position: int | None = None
        self._discarded_sequence: int | None = None
        self._closed = False

    @property
    def current(self) -> RadioVolume:
        """Last confirmed radio state, never the projected slider position."""
        return self._actual

    def offer(
        self, generation: Generation, sequence: int, airplay_db: float, *, stream_resume: bool = False,
        accepted_reference: int | None = None,
    ) -> bool:
        """Accept a newer event (including anchor 0), not a write confirmation."""
        if (
            self._closed or not _valid_generation(generation) or generation != self._generation
            or type(sequence) is not int or not self._sequence < sequence < 1 << 64
        ):
            return False
        intent = project_volume(airplay_db, maximum=100)
        self._sequence = sequence
        # A released stream may have been muted before its first ordinary
        # position. Even then a fresh resume must respect a lower request.
        self._stream_resume = self._align_to_radio and stream_resume
        if intent.muted:
            # Mute is not slider position zero. A repeated mute observation
            # must not undo an intervening physical unmute.
            if not self._sender_muted:
                self._want_mute = True
            self._sender_muted = True
        else:
            if self._position is None or self._local_mute:
                self._anchor = intent.requested, self._actual[0]
            elif (self._align_to_radio and not stream_resume and not self._sender_muted
                  and type(accepted_reference) is int and 1 <= accepted_reference <= 100
                  and self._actual == (accepted_reference, False)):
                # The sender accepted the dial position but may not echo
                # it before its next gesture. Never turn that ACK into an
                # intent: only this newer slider value can change gain.
                self._anchor = accepted_reference, accepted_reference
            self._position = intent.requested
            self._sender_muted = self._want_mute = False
        return True

    def _rebase(self, actual: RadioVolume) -> None:
        self._actual = actual
        self._stream_resume = False
        self._local_mute = actual[1]
        self._want_mute = False
        if self._position is not None:
            self._anchor = self._position, actual[0]

    def _level(self, position: int) -> int:
        start, level = self._anchor
        if self._align_to_radio and level > start:
            # A fresh level after explicit stream mute must not reopen audio
            # at a higher cached amplifier value than the user requested.
            if self._stream_resume:
                return position
            # Down can take the lower absolute value now. Up must never
            # turn the room down or add the initial mismatch to the gain.
            return position if position < start else max(level, position)
        if position < start and level < start:
            if not position or not level:
                return 0
            # Match the positive half-up rounding of the incoming slider.
            return max(1, (2 * level * position + start) // (2 * start))
        return min(100, level + position - start)

    def _settle(self, position: int | None) -> None:
        if not self._align_to_radio or position is None:
            return
        start, level = self._anchor
        if position == self._actual[0] or level > start:
            # Remember reversals during pickup even when the last upward
            # movement needed no POST. Keep the low-room curve fixed so
            # rounding cannot accumulate across many small gestures.
            self._anchor = position, self._actual[0]

    def observe(self, level: int, muted: bool, *, feedback_echo: bool = False) -> bool:
        """Rebase on operator changes; discard any pending remote intent."""
        if self._closed or self._flight is not None:
            raise RuntimeError("AIRPLAY_TIMED_VOLUME_OBSERVATION_OUT_OF_ORDER")
        actual = _readback(level, muted)
        changed = actual != self._actual
        if changed or feedback_echo:
            # A matching sender notification is not a request to apply
            # the offset a second time. A newer physical level still wins.
            self._rebase(actual)
        if feedback_echo:
            self._discarded_sequence = self._sequence
        return changed

    def next_write(self) -> VolumeWrite | None:
        """Reserve at most one action until complete() or permanent close()."""
        if self._closed or self._flight is not None or self._local_mute or self._sequence == self._discarded_sequence:
            return None
        level, muted = self._actual
        if self._want_mute:
            target = level, True
        elif self._position is not None:
            wanted = self._level(self._position)
            # Don't briefly unmute at an old high level. First verify the
            # intended level while still muted, then request unmute separately.
            target = wanted, muted and wanted != level
        else:
            return None
        position = None if self._want_mute else self._position
        if target == self._actual:
            self._settle(position)
            return None
        # A newer slider event may arrive while awaiting readback.
        self._flight_position = position
        self._flight = VolumeWrite(self._generation, self._sequence, self._actual, target)
        return self._flight

    def supersede(self, write: VolumeWrite) -> None:
        """Only for expired or replaced intents proven unsent, never a lost reply."""
        if self._flight is None or write is not self._flight:
            raise RuntimeError("AIRPLAY_TIMED_VOLUME_NOT_IN_FLIGHT")
        if self._align_to_radio:
            self._discarded_sequence = write.sequence
        self._flight = None

    def complete(self, write: VolumeWrite, level: int, muted: bool) -> bool:
        """Resolve by actual state, regardless of command acknowledgement.

        A mismatch consumes even intervening slider updates: their assumed
        previous state is no longer reliable. No transport retry is scheduled.
        If readback itself fails the owner must close and reconcile.
        """
        # Two rooms can have identical levels, generations and sequences.
        if self._flight is None or write is not self._flight:
            return False
        actual = _readback(level, muted)
        self._flight = None
        if actual != write.target:
            self._rebase(actual)
            return False
        self._actual = actual
        self._settle(self._flight_position)
        return True

    def close(self) -> None:
        self._closed = True
        self._flight = None
