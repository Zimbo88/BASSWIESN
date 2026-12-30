"""Bounded receiver-event projection for the timed AirPlay LAB path.

This module joins the existing allowlisted metadata decoder, playback state
machine and display adapter.  It performs no file, FIFO, network, database or
radio I/O.  A runtime supervisor may feed bytes read from one exact metadata
FIFO and publish the resulting secret-free observation through its private,
owner-bound channel.

The Apple session, radio selection and physical playback remain independent
evidence.  In particular, a metadata event never grants permission to start a
radio or proves that a speaker produced sound.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import math
import re

from .lifecycle import PilotPlayback, ends_stream
from .metadata import TEXT_CODES, BridgeMetadata
from .metadata_wire import MetadataWireDecoder


MAX_SEQUENCE = 2**53 - 1
_SESSION = re.compile(r"[a-f0-9]{32}\Z")


class TimedReceiverEventError(ValueError):
    """The private receiver event stream crossed its bounded contract."""


@dataclass(frozen=True)
class TimedReceiverObservation:
    """Secret-free point-in-time state from one exact receiver process."""

    session: str
    sequence: int
    observed_monotonic: float
    active: bool
    terminal: bool
    playback_state: str
    playback_sequence: int
    buffer_epoch: int
    fields: dict[str, str]
    volume_sequence: int
    airplay_db: float | None
    metadata_discarded: int
    schema: int = 1
    hardware_validation: str = "NOT_RUN"

    def as_private_payload(self) -> dict[str, object]:
        """Return the bounded observation expected by owner-side adapters."""

        self.validate()
        return {
            "version": self.schema,
            "session": self.session,
            "sequence": self.sequence,
            "observed_monotonic": self.observed_monotonic,
            "active": self.active,
            "fields": dict(self.fields),
        }

    def validate(self) -> None:
        if (
            self.schema != 1
            or self.hardware_validation != "NOT_RUN"
            or _SESSION.fullmatch(self.session) is None
            or type(self.sequence) is not int
            or not 0 <= self.sequence <= MAX_SEQUENCE
            or type(self.observed_monotonic) not in (int, float)
            or not math.isfinite(self.observed_monotonic)
            or self.observed_monotonic < 0
            or type(self.active) is not bool
            or type(self.terminal) is not bool
            or self.terminal == self.active
            or self.playback_state not in {"WAITING", "PLAYING", "PAUSED", "ENDED"}
            or type(self.playback_sequence) is not int
            or not 0 <= self.playback_sequence <= MAX_SEQUENCE
            or type(self.buffer_epoch) is not int
            or not 0 <= self.buffer_epoch <= self.playback_sequence
            or not set(self.fields) <= {"track", "artist", "album", "genre"}
            or any(
                type(value) is not str
                or len(value) > 256
                or any(not character.isprintable() for character in value)
                for value in self.fields.values()
            )
            or type(self.volume_sequence) is not int
            or not 0 <= self.volume_sequence <= MAX_SEQUENCE
            or (
                self.airplay_db is not None
                and (
                    type(self.airplay_db) not in (int, float)
                    or not math.isfinite(self.airplay_db)
                    or not (-30 <= self.airplay_db <= 0 or self.airplay_db == -144)
                )
            )
            or type(self.metadata_discarded) is not int
            or not 0 <= self.metadata_discarded <= MAX_SEQUENCE
        ):
            raise TimedReceiverEventError("invalid timed receiver observation")
        if self.terminal and (
            self.playback_state != "ENDED"
            or self.fields
            or self.airplay_db is not None
        ):
            raise TimedReceiverEventError("terminal observation retained session state")


class TimedReceiverEventAdapter:
    """One-use parser/state owner for a single receiver activation nonce."""

    def __init__(self, *, session: str, receiver_name: str) -> None:
        if (
            type(session) is not str
            or _SESSION.fullmatch(session) is None
            or type(receiver_name) is not str
            or not receiver_name.strip()
            or len(receiver_name.encode("utf-8")) > 256
            or any(not character.isprintable() for character in receiver_name)
        ):
            raise TimedReceiverEventError("invalid receiver event identity")
        self.session = session
        self.playback = PilotPlayback()
        self.metadata = BridgeMetadata(receiver_name)
        self.metadata_generation = self.metadata.begin()
        self.decoder = MetadataWireDecoder(on_discard=self.metadata.abort_pending)
        self.event_sequence = 0
        self.observation_sequence = 0
        self.volume_sequence = 0
        self.airplay_db: float | None = None
        self.terminal = False
        self._startup_open = True

    def prime_title(self, fields: dict[str, bytes]) -> bool:
        """Seed only a fresh display. Do not synthesize playback or volume events."""
        if self.terminal or not self._startup_open:
            return False
        self._startup_open = False
        if (not fields or not fields.keys() <= TEXT_CODES.keys()
                or any(type(v) is not bytes or len(v) > 1024 for v in fields.values())
                or self.event_sequence > MAX_SEQUENCE - len(fields) - 2):
            return False
        # Use the normal all-or-nothing text sanitizer; do not concatenate
        # bytes with the FIFO decoder or complete an outstanding track.
        self.event_sequence += 1
        self.metadata.apply(self.metadata_generation, self.event_sequence, "ssnc", "mdst")
        for code, value in fields.items():
            self.event_sequence += 1
            self.metadata.apply(self.metadata_generation, self.event_sequence, "core", code, value)
        self.event_sequence += 1
        return self.metadata.apply(self.metadata_generation, self.event_sequence, "ssnc", "mden")

    def feed(
        self,
        chunk: bytes,
        *,
        observed_monotonic: float,
        observed_at: datetime | None = None,
    ) -> TimedReceiverObservation:
        """Apply one bounded FIFO chunk and return a current observation.

        A terminal session may still receive late bytes from an already-open
        FIFO.  They are parsed for framing containment but can never rearm the
        playback, display or volume state.
        """

        if type(chunk) is not bytes:
            raise TimedReceiverEventError("metadata chunk must be bytes")
        now = self._time(observed_monotonic)
        timestamp = observed_at or datetime.now(UTC)
        if timestamp.tzinfo is None:
            raise TimedReceiverEventError("metadata timestamp must be timezone aware")

        for kind, code, value in self.decoder.iter_events(chunk):
            if self.event_sequence >= MAX_SEQUENCE:
                self.close()
                raise TimedReceiverEventError("receiver event sequence exhausted")
            self.event_sequence += 1
            if self.terminal:
                continue
            if kind == "core" or code in {"mdst", "mden"}:
                # Even a new empty batch supersedes an older startup title.
                self._startup_open = False
            self.playback.apply(kind, code)
            if ends_stream(kind, code):
                self.metadata.end(self.metadata_generation)
                self.airplay_db = None
                self.terminal = True
                continue
            if kind == "ssnc" and code == "pvol":
                if self.volume_sequence >= MAX_SEQUENCE:
                    self.close()
                    raise TimedReceiverEventError("receiver volume sequence exhausted")
                self.volume_sequence += 1
                try:
                    self.airplay_db = float(value.decode("ascii", errors="strict"))
                except (UnicodeError, ValueError) as exc:
                    self.close()
                    raise TimedReceiverEventError("invalid normalized volume event") from exc
                continue
            self.metadata.apply(
                self.metadata_generation,
                self.event_sequence,
                kind,
                code,
                value,
                observed_at=timestamp,
            )
        return self.snapshot(observed_monotonic=now)

    def heartbeat(self, *, observed_monotonic: float) -> TimedReceiverObservation:
        """Publish freshness without treating time passage as playback proof."""

        return self.snapshot(observed_monotonic=self._time(observed_monotonic))

    def close(self) -> None:
        """Irreversibly retire the one-use event adapter."""

        if not self.terminal:
            self.metadata.end(self.metadata_generation)
            self.airplay_db = None
            # Use the normal terminal transition so a PlaybackCursor sees a
            # strictly newer sequence and buffer epoch instead of stale state.
            self.playback.apply("ssnc", "pend")
            self.terminal = True

    def snapshot(self, *, observed_monotonic: float) -> TimedReceiverObservation:
        now = self._time(observed_monotonic)
        if self.observation_sequence >= MAX_SEQUENCE:
            self.close()
            raise TimedReceiverEventError("receiver observation sequence exhausted")
        self.observation_sequence += 1
        playback = self.playback.snapshot()
        observation = TimedReceiverObservation(
            session=self.session,
            sequence=self.observation_sequence,
            observed_monotonic=now,
            active=not self.terminal,
            terminal=self.terminal,
            playback_state=str(playback["state"]),
            playback_sequence=int(playback["sequence"]),
            buffer_epoch=int(playback["buffer_epoch"]),
            fields=self.metadata.text_fields(),
            volume_sequence=self.volume_sequence,
            airplay_db=self.airplay_db,
            metadata_discarded=self.decoder.discarded,
        )
        observation.validate()
        return observation

    @staticmethod
    def _time(value: float) -> float:
        if (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or value < 0
        ):
            raise TimedReceiverEventError("invalid observation time")
        return float(value)
