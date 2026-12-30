"""Explicit LAB listener wrapper for :mod:`timed_provider`.

Constructing this object opens nothing.  ``start`` must be called by a trusted
session owner with a private Unix path, receiver UID, numeric bind address and
exact radio peer.  It has no discovery or radio-write capability.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass, replace
from enum import Enum
import ipaddress
import os
from pathlib import Path
import socket
import stat
import struct
import sys
import threading
import time
from typing import Final

from .timed_provider import PreparedPull, TimedBosePullProvider, TimedProviderStateError
from .timed_provider_contract import (
    AprtPacket,
    BackendEvent,
    BoseEnvelope,
    CONFIRMED_RATE,
    MAX_ENVELOPE_BYTES,
    MAX_INSTANCE_BYTES,
    MAX_PAYLOAD_BYTES,
    MUTED_MICRODB,
    STARTUP_TITLE_MAGIC,
    TimedAudioRecord,
    TimedProviderContractError,
    TimedSlider,
    VOLUME_MAGIC,
    decode_startup_title,
    parse_fields,
    streaming_wav_header,
)


_PEERCRED: Final[struct.Struct] = struct.Struct("3i")
_RADIO_LEVEL: Final[struct.Struct] = struct.Struct("!4sBQQQQB")
MAX_BWAP_PACKET_BYTES: Final[int] = 512 + MAX_INSTANCE_BYTES + MAX_PAYLOAD_BYTES
TIMED_OUTPUT_COMMAND_MAX_NS: Final = 700_000_000
TIMED_OUTPUT_LEASE_MAX_NS: Final = 5_000_000_000
SLIDER_FRESH_NS: Final = 2_000_000_000
TIMED_OUTPUT_PRODUCER_END: Final = "PRODUCER_END_RECEIVED"
STARTUP_PCM_FRAMES: Final = 3 * CONFIRMED_RATE
_TITLE_LIFETIME_NS: Final = 3_000_000_000
STARTUP_PCM_BANDS: Final = (
    "SILENCE_OR_DITHER", "BELOW_M60_DBFS", "M60_TO_M36_DBFS",
    "M36_TO_M18_DBFS", "M18_TO_M6_DBFS", "AT_LEAST_M6_DBFS",
)
# A partial APRT or WAV header alone is not proof that silent samples were sent.
_FIRST_SAMPLE_END: Final[int] = len(AprtPacket(0, b"").encode()) + len(streaming_wav_header()) + 4


class TimedProviderRuntimeError(RuntimeError):
    """The runtime's ownership or peer contract was violated."""


@dataclass(frozen=True)
class TimedOutputGeneration:
    process_epoch: int
    session_generation: int

    def __post_init__(self) -> None:
        if any(
            type(value) is not int or not 0 <= value < 1 << 64
            for value in (self.process_epoch, self.session_generation)
        ):
            raise TimedProviderRuntimeError("invalid output generation")


class TimedOutputPhase(str, Enum):
    WAITING = "WAITING"
    HELD = "HELD"
    RELEASED = "RELEASED"
    CLOSED = "CLOSED"


@dataclass(frozen=True)
class TimedOutputReadback:
    """Local provider state, not measured audio or proof of radio state."""

    phase: TimedOutputPhase
    generation: TimedOutputGeneration | None
    has_silent_pull: bool
    expires_monotonic_ns: int | None
    close_reason: str | None
    startup_pcm_band: str | None = None
    startup_pcm_frames: int = 0
    first_pcm_sent_ms: int | None = None
    first_signal_sent_ms: int | None = None
    provider_failure: str | None = None


@dataclass(frozen=True)
class TimedProviderRuntimeStats:
    backend_connections: int
    rejected_backend_peers: int
    accepted_backend_records: int
    stale_backend_records: int
    rejected_backend_records: int
    accepted_pcm_frames: int
    apserver_connections: int
    rejected_apserver_peers: int
    apserver_frames: int
    apserver_audio_bytes: int
    last_error: str | None
    output_enabled: bool
    hardware_validation: str = "NOT_RUN"
    # One-shot output: 1 only when an empty BWAP read closed a live gate.
    # This cannot identify the native writer's reason for disconnecting.
    guarded_backend_eof_count: int = 0


@dataclass(frozen=True)
class TimedProviderSessionReadback:
    """Owner-side BWAP generation fence; not Apple identity or audio proof."""

    process_epoch: int | None
    session_generation: int | None
    queue_generation: int | None
    last_sequence: int | None
    active: bool


class TimedProviderRuntime:
    """Two fail-closed listener boundaries around one provider generation.

    The default only observes input. Explicit guarded output binds to one
    active producer; the trusted owner must renew the short monotonic lease.
    Explicit unguarded output exists only for isolated loopback fixtures.
    """

    def __init__(
        self,
        provider: TimedBosePullProvider,
        *,
        backend_socket: Path,
        backend_uid: int,
        provider_host: str,
        provider_port: int,
        expected_apserver_ips: frozenset[str],
        producer_wait_seconds: float = 3.0,
        receiver_only: bool = True,
        guarded_output: bool = False,
        radio_volume: bool = False,
        owner_lease_seconds: float = 3.0,
    ) -> None:
        if not backend_socket.is_absolute():
            raise TimedProviderRuntimeError("backend path must be absolute")
        if type(backend_uid) is not int or backend_uid < 0:
            raise TimedProviderRuntimeError("invalid backend UID")
        if backend_uid != os.geteuid():
            raise TimedProviderRuntimeError(
                "backend UID must match owner-only runtime UID"
            )
        try:
            bind_address = ipaddress.ip_address(provider_host)
            peers = frozenset(
                str(ipaddress.ip_address(item)) for item in expected_apserver_ips
            )
        except ValueError as exc:
            raise TimedProviderRuntimeError("numeric addresses required") from exc
        if (
            not peers
            or bind_address.is_unspecified
            or bind_address.is_multicast
            or any(
                ipaddress.ip_address(item).is_unspecified
                or ipaddress.ip_address(item).is_multicast
                for item in peers
            )
            or any(
                ipaddress.ip_address(item).version != bind_address.version
                for item in peers
            )
            or not 0 <= provider_port <= 65535
            or not 0.1 <= producer_wait_seconds <= 30.0
            or type(receiver_only) is not bool
            or type(guarded_output) is not bool
            or type(radio_volume) is not bool or (radio_volume and not guarded_output)
            or type(owner_lease_seconds) not in (int, float)
            or not 0.1 <= owner_lease_seconds <= TIMED_OUTPUT_LEASE_MAX_NS / 1e9
        ):
            raise TimedProviderRuntimeError("invalid provider boundary")
        if not guarded_output and not receiver_only and (
            not bind_address.is_loopback
            or any(not ipaddress.ip_address(peer).is_loopback for peer in peers)
        ):
            raise TimedProviderRuntimeError("unguarded output is loopback-only")
        self.provider = provider
        self.backend_socket = backend_socket
        self.backend_uid = backend_uid
        self.provider_host = str(bind_address)
        self.provider_port = provider_port
        self.expected_apserver_ips = peers
        self.producer_wait_seconds = producer_wait_seconds
        self._receiver_only = receiver_only and not guarded_output
        self._guarded_output = guarded_output
        self._radio_volume = radio_volume
        self._feedback_backend: socket.socket | None = None
        self._pending_feedback: bytes | None = None
        self._accepted_feedback: tuple[int, int] | None = None
        self._slider_reference: int | None = None
        self._slider: TimedSlider | None = None
        self._slider_ns = 0
        self._mute_revision = 0
        self._stream_blocked = False
        self._owner_lease_ns = int(owner_lease_seconds * 1_000_000_000)
        self._output = TimedOutputReadback(
            TimedOutputPhase.WAITING if guarded_output else TimedOutputPhase.CLOSED,
            None,
            False,
            None,
            None if guarded_output else "OUTPUT_GATE_NOT_CONFIGURED",
        )
        self._output_transport: socket.socket | None = None
        self._held_wire_bytes = 0
        self._released_ns: int | None = None
        self._startup_sent_samples = 0
        self._producer_generation: TimedOutputGeneration | None = None
        self._startup_title: tuple[TimedOutputGeneration, int, dict[str, bytes]] | None = None
        self._guarded_backend_eof_count = 0
        self._stop = threading.Event()
        self._condition = threading.Condition(threading.RLock())
        self._backend_listener: socket.socket | None = None
        self._provider_listener: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._connections_lock = threading.Lock()
        self._active_connections: set[socket.socket] = set()
        self._owned_socket_identity: tuple[int, int] | None = None
        self._started = False
        self._stats_lock = threading.Lock()
        self._backend_connections = 0
        self._rejected_backend_peers = 0
        self._accepted_backend_records = 0
        self._stale_backend_records = 0
        self._rejected_backend_records = 0
        self._accepted_pcm_frames = 0
        self._apserver_connections = 0
        self._rejected_apserver_peers = 0
        self._apserver_frames = 0
        self._apserver_audio_bytes = 0
        self._last_error: str | None = None

    @property
    def bound_port(self) -> int:
        if self._provider_listener is None:
            raise TimedProviderRuntimeError("runtime is not started")
        return int(self._provider_listener.getsockname()[1])

    @property
    def stats(self) -> TimedProviderRuntimeStats:
        with self._condition:
            self._check_output_locked()
            guarded_backend_eof_count = self._guarded_backend_eof_count
            output_enabled = (
                self._output.phase is TimedOutputPhase.RELEASED
                if self._guarded_output else not self._receiver_only
            )
        with self._stats_lock:
            return TimedProviderRuntimeStats(
                backend_connections=self._backend_connections,
                rejected_backend_peers=self._rejected_backend_peers,
                accepted_backend_records=self._accepted_backend_records,
                stale_backend_records=self._stale_backend_records,
                rejected_backend_records=self._rejected_backend_records,
                accepted_pcm_frames=self._accepted_pcm_frames,
                apserver_connections=self._apserver_connections,
                rejected_apserver_peers=self._rejected_apserver_peers,
                apserver_frames=self._apserver_frames,
                apserver_audio_bytes=self._apserver_audio_bytes,
                last_error=self._last_error,
                output_enabled=output_enabled,
                guarded_backend_eof_count=guarded_backend_eof_count,
            )

    @property
    def session_readback(self) -> TimedProviderSessionReadback:
        """Read the exact provider generation under the transport lock.

        A metadata consumer may create a new one-use projection only after
        this independently authenticated BWAP generation changes. FIFO text
        events alone are never allowed to rearm a terminal session.
        """

        with self._condition:
            fence = self.provider.fence
            active = fence.active
            if self._guarded_output:
                active = (
                    self._producer_generation is not None
                    and self._active_generation_locked(self._producer_generation)
                )
            return TimedProviderSessionReadback(
                process_epoch=fence.process_epoch,
                session_generation=fence.session_generation,
                queue_generation=fence.queue_generation,
                last_sequence=fence.last_sequence,
                active=active,
            )

    def _reset_slider_locked(self) -> None:
        self._slider = None
        self._stream_blocked = False
        self._pending_feedback = None
        self._accepted_feedback = None
        self._slider_reference = None

    def _accept_feedback(self, connection: socket.socket, packet: bytes) -> None:
        """A sender's RTSP acknowledgement is neither a gesture nor proof of UI state."""
        with self._condition:
            if connection is not self._feedback_backend or packet != self._pending_feedback:
                return
            self._pending_feedback = None
            _, _, epoch, session, sequence, deadline, level = _RADIO_LEVEL.unpack(packet)
            generation = TimedOutputGeneration(epoch, session)
            now = time.monotonic_ns()
            if (
                self._stop.is_set() or self._stream_blocked or self._slider is None
                or self._slider.current_microdb == MUTED_MICRODB or self._slider.sequence != sequence
                or not self._active_generation_locked(generation) or self._output.generation != generation
                or self._output.phase is not TimedOutputPhase.RELEASED
                or self._output.expires_monotonic_ns is None
                or not now < deadline <= self._output.expires_monotonic_ns
            ):
                return
            self._accepted_feedback = sequence, level

    def _accept_slider(self, packet: bytes, generation: TimedOutputGeneration | None) -> None:
        if not self._radio_volume or generation is None:
            raise TimedProviderContractError("unexpected volume channel")
        sample = TimedSlider.decode(
            packet, instance=self.provider.instance_id, epoch=generation.process_epoch,
            generation=generation.session_generation,
        )
        with self._condition:
            if not self._active_generation_locked(generation) or self._output.phase is TimedOutputPhase.CLOSED:
                raise TimedProviderContractError("expired volume channel")
            previous = self._slider
            if previous is not None:
                if sample.sequence <= previous.sequence:
                    return
                if previous.anchor_microdb not in (MUTED_MICRODB, sample.anchor_microdb):
                    raise TimedProviderContractError("volume anchor changed")
            self._slider_reference = None
            if self._stream_blocked or sample.current_microdb == MUTED_MICRODB:
                self._accepted_feedback = None
            self._pending_feedback = None
            self._slider, self._slider_ns = sample, time.monotonic_ns()
            if sample.current_microdb == MUTED_MICRODB and not self._stream_blocked:
                # Never toggle a physical MUTE key. Discard unsent audio and
                # preserve any partially delivered APRT framing with zeros.
                self._stream_blocked = True
                self._mute_revision += 1
                self.provider.discard_buffered_pcm()
            self._condition.notify_all()

    def volume_observation(
        self, generation: TimedOutputGeneration, *, resume_sequence: int | None = None,
        not_after_monotonic_ns: int | None = None,
    ) -> dict[str, object] | None:
        """Only the live owner may reopen a muted stream after verified readback."""
        with self._condition:
            if (
                not self._radio_volume or not self._check_output_locked()
                or self._output.generation != generation or self._output.phase is not TimedOutputPhase.RELEASED
            ):
                raise TimedProviderRuntimeError("volume session not released")
            sample = self._slider
            if resume_sequence is not None:
                if (type(resume_sequence) is not int or not 1 <= resume_sequence < 1 << 64
                        or type(not_after_monotonic_ns) is not int
                        or not 0 < not_after_monotonic_ns - time.monotonic_ns() <= TIMED_OUTPUT_COMMAND_MAX_NS):
                    raise TimedProviderRuntimeError("invalid volume sequence")
                # A faster slider may supersede this acknowledgement. Return
                # the newer sample, but leave the output at silence.
                if (self._stream_blocked and sample is not None and resume_sequence == sample.sequence
                        and sample.current_microdb != MUTED_MICRODB):
                    if not 0 <= time.monotonic_ns() - self._slider_ns < SLIDER_FRESH_NS:
                        raise TimedProviderRuntimeError("stale volume resume")
                    self.provider.discard_buffered_pcm()
                    self._stream_blocked = False
                    self._condition.notify_all()
            if sample is None:
                return None
            # Several BWVL gestures can coalesce between polls. Bind once to
            # the first newer observation the owner actually reads, then keep
            # the snapshot stable for that sequence's dispatch fences.
            if self._accepted_feedback is not None and sample.sequence > self._accepted_feedback[0]:
                self._slider_reference = self._accepted_feedback[1]
                self._accepted_feedback = None
            return {
                "sequence": sample.sequence, "anchor_microdb": sample.anchor_microdb,
                "current_microdb": sample.current_microdb, "observed_ns": self._slider_ns,
                "blocked": self._stream_blocked,
                **({"accepted_reference": self._slider_reference} if self._slider_reference is not None else {}),
            }

    def queue_volume_feedback(
        self, generation: TimedOutputGeneration, *, sequence: int, level: int, not_after_monotonic_ns: int,
    ) -> bool:
        """One verified observation for this producer, not an audio or radio command.

        A quiet slider can be minutes old. The *readback* must be fresh and no
        new slider event may have superseded it. Queued does not mean shown.
        """
        with self._condition:
            now = time.monotonic_ns()
            sample, backend = self._slider, self._feedback_backend
            expiry = self._output.expires_monotonic_ns
            if (
                not self._radio_volume or backend is None
                or not self._check_output_locked(now) or self._output.phase is not TimedOutputPhase.RELEASED
                or self._output.generation != generation or not self._output.has_silent_pull
                or self._stream_blocked or sample is None or sample.current_microdb == MUTED_MICRODB
                or type(sequence) is not int or sequence != sample.sequence
                or type(level) is not int or not 1 <= level <= 100
                or type(not_after_monotonic_ns) is not int
                or not 0 < not_after_monotonic_ns - now <= TIMED_OUTPUT_COMMAND_MAX_NS
                or expiry is None or not_after_monotonic_ns > expiry
            ):
                return False
            packet = _RADIO_LEVEL.pack(
                b"BWRL", 1, generation.process_epoch, generation.session_generation,
                sequence, not_after_monotonic_ns, level,
            )
            try:
                # CPython polls even with MSG_DONTWAIT on a timeout socket.
                # Use the same nonblocking file description without the
                # reader's Python timeout; never stall audio or retry a send.
                with backend.dup() as tx:
                    tx.setblocking(False)
                    if tx.send(packet, socket.MSG_DONTWAIT) != len(packet):
                        return False
                    # The exact echo binds deadline and level as well as the
                    # sequence, even across several turns of the same knob.
                    self._pending_feedback = b"BWRA" + packet[4:]
                    self._accepted_feedback = None
                    return True
            except OSError:
                return False

    def take_startup_title(self, generation: TimedOutputGeneration) -> dict[str, bytes] | None:
        """One handoff to the matching worker, never a status/lease operation."""
        with self._condition:
            pending = self._startup_title
            if pending is None or pending[0] != generation:
                return None
            self._startup_title = None
            if (
                self._stop.is_set() or self._output.phase is TimedOutputPhase.CLOSED
                or not self._active_generation_locked(generation)
                or not 0 <= time.monotonic_ns() - pending[1] < _TITLE_LIFETIME_NS
            ):
                return None
            return pending[2]

    @property
    def output_readback(self) -> TimedOutputReadback:
        with self._condition:
            self._check_output_locked()
            return self._output

    def hold_output(
        self,
        generation: TimedOutputGeneration,
        *,
        not_after_monotonic_ns: int | None = None,
    ) -> TimedOutputReadback:
        """Arm once for one verified producer generation; permit silence only."""
        with self._condition:
            if (
                not self._started
                or self._stop.is_set()
                or self._output.phase is not TimedOutputPhase.WAITING
                or not self._active_generation_locked(generation)
            ):
                raise TimedProviderRuntimeError("output cannot be held for this generation")
            deadline = self._lease_deadline(time.monotonic_ns(), not_after_monotonic_ns)
            self.provider.discard_output()
            self._output = TimedOutputReadback(
                TimedOutputPhase.HELD, generation, False, deadline, None
            )
            return self._output

    def release_output(
        self,
        generation: TimedOutputGeneration,
        *,
        not_after_monotonic_ns: int | None = None,
    ) -> TimedOutputReadback:
        """Release only after owner verifies identity, source and safe volume.

        A completed local silent pull proves neither decoder readiness nor any
        volume value. These remain the responsibility of the trusted caller.
        """
        with self._condition:
            now = time.monotonic_ns()
            self._check_output_locked(now)
            if (
                self._output.phase is not TimedOutputPhase.HELD
                or self._output.generation != generation
                or not self._output.has_silent_pull
                or self.provider.paused
                or self.provider.awaiting_timed_resume
                or self._output_transport is None
            ):
                raise TimedProviderRuntimeError("release requires a held silent pull")
            deadline = self._lease_deadline(now, not_after_monotonic_ns)
            # Both queues contain only silence from HELD. It must not delay
            # new PCM once release is authorized. Keep any open APRT frame.
            self.provider.discard_buffered_pcm()
            self._released_ns = now
            self._output = replace(
                self._output,
                phase=TimedOutputPhase.RELEASED,
                expires_monotonic_ns=deadline,
            )
            self._condition.notify_all()
            return self._output

    def renew_output(
        self,
        generation: TimedOutputGeneration,
        *,
        not_after_monotonic_ns: int | None = None,
    ) -> TimedOutputReadback:
        with self._condition:
            now = time.monotonic_ns()
            if not self._check_output_locked(now) or self._output.generation != generation:
                raise TimedProviderRuntimeError("output lease cannot be renewed")
            self._output = replace(
                self._output, expires_monotonic_ns=self._lease_deadline(now, not_after_monotonic_ns),
            )
            return self._output

    def close_output(self) -> TimedOutputReadback:
        with self._condition:
            self._close_output_locked("OWNER_CLOSED")
            return self._output

    def _active_generation_locked(self, generation: TimedOutputGeneration) -> bool:
        fence = self.provider.fence
        return (
            isinstance(generation, TimedOutputGeneration)
            and generation == self._producer_generation
            and fence.active
            and (fence.process_epoch, fence.session_generation)
            == (generation.process_epoch, generation.session_generation)
        )

    def _lease_deadline(self, now: int, not_after_monotonic_ns: int | None) -> int:
        # Check under the same lock as the gate transition. The caller's
        # timeout alone does not stop delayed work in a different process.
        if not_after_monotonic_ns is not None and (
            type(not_after_monotonic_ns) is not int
            or not now < not_after_monotonic_ns <= now + TIMED_OUTPUT_COMMAND_MAX_NS
        ):
            raise TimedProviderRuntimeError("owner command deadline expired or out of range")
        return now + self._owner_lease_ns

    def _check_output_locked(self, now: int | None = None) -> bool:
        output = self._output
        if output.phase not in (TimedOutputPhase.HELD, TimedOutputPhase.RELEASED):
            return False
        if self._stop.is_set():
            self._close_output_locked("RUNTIME_STOPPED")
        elif (
            output.expires_monotonic_ns is None
            or (time.monotonic_ns() if now is None else now) >= output.expires_monotonic_ns
        ):
            self._close_output_locked("OWNER_LEASE_EXPIRED")
        elif output.generation is None or not self._active_generation_locked(output.generation):
            self._close_output_locked("PRODUCER_GENERATION_ENDED")
        elif self.provider.stats.fatal_reason is not None:
            self._close_output_locked("PROVIDER_FAILED")
        else:
            return True
        return False

    def _observe_startup_locked(self, record: TimedAudioRecord) -> None:
        # Coarse *input* evidence only. Never change gain or infer speaker
        # output. Retain neither samples nor a reconstructible timeline.
        # A valid BWAP sequence can still have been discarded on PAUSE or
        # before the first timestamped RESUME sample. Don't meter that audio.
        if self.provider.paused or self.provider.awaiting_timed_resume:
            return
        state = self._output
        frames = min(record.frame_count, STARTUP_PCM_FRAMES - state.startup_pcm_frames)
        if frames <= 0 or state.phase is not TimedOutputPhase.RELEASED:
            return
        band = STARTUP_PCM_BANDS.index(state.startup_pcm_band) if state.startup_pcm_band else 0
        if band < len(STARTUP_PCM_BANDS) - 1:
            samples = array("h", record.payload[:frames * 4])
            if sys.byteorder != "little":
                samples.byteswap()
            peak = max(-min(samples), max(samples))
            band = max(band, sum(peak >= threshold for threshold in (2, 33, 520, 4126, 16423)))
        self._output = replace(state, startup_pcm_frames=state.startup_pcm_frames + frames,
                               startup_pcm_band=STARTUP_PCM_BANDS[band])

    def _pull_observation(self, prepared: PreparedPull) -> tuple[int, bool]:
        # Count only complete samples, never framing bytes. Limit work to
        # three seconds of stereo output, independent of input pre-buffering.
        remaining = STARTUP_PCM_FRAMES * 2 - self._startup_sent_samples
        # Paced pause silence keeps APServer alive; it isn't a start sample
        # and must not spend the signal-detection budget before user PLAY.
        if (self._output.phase is not TimedOutputPhase.RELEASED or remaining <= 0
                or self.provider.paused or self.provider.awaiting_timed_resume
                or self._output.first_signal_sent_ms is not None):
            return 0, False
        count = 0
        for window in prepared.pcm_windows():
            samples = array("h")
            samples.frombytes(window[:2 * (remaining - count)])
            if sys.byteorder != "little":
                samples.byteswap()
            count += len(samples)
            if max(samples) >= 33 or min(samples) <= -33:
                return count, True
            if count == remaining:
                break
        return count, False

    def _close_output_locked(self, reason: str) -> None:
        self._startup_title = None
        self._reset_slider_locked()
        if self._output.phase is TimedOutputPhase.CLOSED:
            return
        # Capture this generation's bounded cause before detaching the
        # connection. A later BEGIN resets the provider's own counters.
        failure = None
        if reason == "PROVIDER_FAILED":
            failure = {
                "connection_buffer_overflow": "APSERVER_BUFFER_FULL",
                "preroll_overflow": "PRODUCER_BUFFER_FULL",
            }.get(self.provider.stats.fatal_reason or "")
        self._output = replace(
            self._output,
            phase=TimedOutputPhase.CLOSED,
            expires_monotonic_ns=None,
            close_reason=reason,
            provider_failure=failure,
        )
        self.provider.discard_output()
        if self._output_transport is not None:
            try:
                self._output_transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._condition.notify_all()

    def start(self) -> None:
        if self._started:
            raise TimedProviderRuntimeError("runtime already started")
        if self._stop.is_set():
            raise TimedProviderRuntimeError("runtime cannot be restarted")
        if self.backend_socket.exists() or self.backend_socket.is_symlink():
            raise TimedProviderRuntimeError("backend socket already exists")
        parent = self.backend_socket.parent
        parent_info = parent.lstat()
        if (
            not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != os.geteuid()
            or stat.S_IMODE(parent_info.st_mode) != 0o700
            or parent.resolve() != parent
        ):
            raise TimedProviderRuntimeError("owner-only runtime directory required")

        family = socket.AF_INET6 if ":" in self.provider_host else socket.AF_INET
        backend: socket.socket | None = None
        provider_listener: socket.socket | None = None
        try:
            backend = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            provider_listener = socket.socket(family, socket.SOCK_STREAM)
            backend.bind(str(self.backend_socket))
            os.chmod(self.backend_socket, 0o600)
            info = self.backend_socket.stat()
            self._owned_socket_identity = (info.st_dev, info.st_ino)
            backend.listen(1)
            backend.settimeout(0.25)
            provider_listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            provider_listener.bind((self.provider_host, self.provider_port))
            provider_listener.listen(1)
            provider_listener.settimeout(0.25)
        except BaseException:
            if backend is not None:
                backend.close()
            if provider_listener is not None:
                provider_listener.close()
            self._remove_owned_socket()
            raise
        assert backend is not None and provider_listener is not None
        self._backend_listener = backend
        self._provider_listener = provider_listener
        self._threads = [
            threading.Thread(
                target=self._backend_accept_loop,
                name=f"bwap-{self.provider.instance_id}",
                daemon=True,
            ),
            threading.Thread(
                target=self._provider_accept_loop,
                name=f"aprt-{self.provider.instance_id}",
                daemon=True,
            ),
        ]
        started_threads: list[threading.Thread] = []
        try:
            for thread in self._threads:
                thread.start()
                started_threads.append(thread)
        except BaseException as exc:
            self._stop.set()
            with self._condition:
                self._condition.notify_all()
            self._close_listeners()
            self._shutdown_active_connections()
            for thread in started_threads:
                thread.join(timeout=2.0)
            alive = [thread for thread in started_threads if thread.is_alive()]
            self._remove_owned_socket()
            self._backend_listener = None
            self._provider_listener = None
            if alive:
                self._threads = alive
                raise TimedProviderRuntimeError(
                    "runtime start rollback left a live thread"
                ) from exc
            self._threads = []
            self._stop.clear()
            raise
        self._started = True

    def close(self) -> None:
        self._stop.set()
        with self._condition:
            self._close_output_locked("RUNTIME_STOPPED")
            self._condition.notify_all()
        self._close_listeners()
        self._shutdown_active_connections()
        for thread in self._threads:
            if thread.ident is not None:
                thread.join(timeout=2.0)
        alive = [thread for thread in self._threads if thread.is_alive()]
        self._remove_owned_socket()
        self._backend_listener = None
        self._provider_listener = None
        self._started = False
        if alive:
            self._error("RUNTIME_THREAD_SHUTDOWN_TIMEOUT")
            raise TimedProviderRuntimeError("runtime thread did not stop")

    def __enter__(self) -> "TimedProviderRuntime":
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _close_listeners(self) -> None:
        for listener in (self._backend_listener, self._provider_listener):
            if listener is not None:
                try:
                    listener.close()
                except OSError:
                    pass

    def _track_connection(self, connection: socket.socket) -> None:
        with self._connections_lock:
            self._active_connections.add(connection)

    def _untrack_connection(self, connection: socket.socket) -> None:
        with self._connections_lock:
            self._active_connections.discard(connection)

    def _shutdown_active_connections(self) -> None:
        with self._connections_lock:
            connections = tuple(self._active_connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                connection.close()
            except OSError:
                pass

    def _backend_accept_loop(self) -> None:
        assert self._backend_listener is not None
        while not self._stop.is_set():
            try:
                connection, _ = self._backend_listener.accept()
            except socket.timeout:
                continue
            except OSError:
                if not self._stop.is_set():
                    self._error("BACKEND_ACCEPT_FAILED")
                return
            self._track_connection(connection)
            with self._stats_lock:
                self._backend_connections += 1
            try:
                _pid, uid, _gid = _PEERCRED.unpack(
                    connection.getsockopt(
                        socket.SOL_SOCKET, socket.SO_PEERCRED, _PEERCRED.size
                    )
                )
                if uid != self.backend_uid:
                    with self._stats_lock:
                        self._rejected_backend_peers += 1
                    continue
                backend_eof = False
                try:
                    if self._radio_volume:
                        with self._condition:
                            self._feedback_backend = connection
                    self._serve_backend(connection)
                    # The only normal return other than shutdown is recvmsg
                    # returning no data. Rejected records and I/O errors raise.
                    backend_eof = not self._stop.is_set()
                finally:
                    if self._guarded_output:
                        with self._condition:
                            previous_phase = self._output.phase
                            self._feedback_backend = None
                            self._producer_generation = None
                            self._startup_title = None
                            self._reset_slider_locked()
                            self._check_output_locked()
                            # Count only this transition. END or a newer BEGIN
                            # already closed the gate before a subsequent EOF.
                            if (
                                backend_eof
                                and previous_phase in (TimedOutputPhase.HELD, TimedOutputPhase.RELEASED)
                                and self._output.close_reason == "PRODUCER_GENERATION_ENDED"
                            ):
                                self._guarded_backend_eof_count += 1
            except (
                OSError,
                TimedProviderContractError,
                TimedProviderStateError,
                TimedProviderRuntimeError,
            ):
                if not self._stop.is_set():
                    self._error("BACKEND_CONNECTION_FAILED")
            except Exception:
                if not self._stop.is_set():
                    self._error("BACKEND_CONNECTION_UNEXPECTED")
            finally:
                self._untrack_connection(connection)
                connection.close()

    def _serve_backend(self, connection: socket.socket) -> None:
        connection.settimeout(0.25)
        # A cold receiver may supply a single player-bound snapshot before
        # PCM. Both fences must have been accepted on this very socket.
        began: TimedOutputGeneration | None = None
        configured: TimedOutputGeneration | None = None
        slider_generation: TimedOutputGeneration | None = None
        configured_ns = 0
        while not self._stop.is_set():
            try:
                packet, _ancillary, flags, _address = connection.recvmsg(
                    MAX_BWAP_PACKET_BYTES
                )
            except socket.timeout:
                continue
            if not packet:
                return
            if self._radio_volume and packet.startswith(b"BWRA"):
                if not flags & socket.MSG_TRUNC:
                    self._accept_feedback(connection, packet)
                continue
            if flags & socket.MSG_TRUNC:
                with self._stats_lock:
                    self._rejected_backend_records += 1
                raise TimedProviderRuntimeError("truncated BWAP packet")
            if packet.startswith(STARTUP_TITLE_MAGIC):
                if configured is not None and 0 <= time.monotonic_ns() - configured_ns < _TITLE_LIFETIME_NS:
                    fields = decode_startup_title(
                        packet, instance=self.provider.instance_id, epoch=configured.process_epoch,
                        generation=configured.session_generation,
                    )
                    with self._condition:
                        if (fields and self._active_generation_locked(configured)
                                and self._output.phase is not TimedOutputPhase.CLOSED):
                            self._startup_title = (configured, configured_ns, fields)
                began = configured = None
                continue
            try:
                if packet.startswith(VOLUME_MAGIC):
                    self._accept_slider(packet, slider_generation)
                    began = configured = None
                    continue
                record = TimedAudioRecord.decode(packet)
                with self._condition:
                    retain_pcm = not self._receiver_only
                    if self._guarded_output:
                        retain_pcm = self._check_output_locked() and self._output_transport is not None
                        if (
                            retain_pcm
                            and (self._output.phase is TimedOutputPhase.HELD or self._stream_blocked)
                            and record.event is BackendEvent.AUDIO
                        ):
                            # Preserve wire framing and original timestamps. Never
                            # queue real preroll while a target is being verified.
                            record = replace(record, payload=bytes(len(record.payload)))
                    accepted = self.provider.consume(record, retain_pcm=retain_pcm)
                    if self._guarded_output:
                        configured = began if accepted and record.event is BackendEvent.CONFIG else None
                        if configured is not None:
                            configured_ns = time.monotonic_ns()
                            slider_generation = configured
                        began = None
                        if accepted and record.event in (BackendEvent.BEGIN, BackendEvent.END):
                            self._startup_title = None
                            self._reset_slider_locked()
                            slider_generation = None
                        if accepted and record.event is BackendEvent.BEGIN:
                            self._producer_generation = TimedOutputGeneration(
                                record.process_epoch, record.session_generation
                            )
                            began = self._producer_generation
                        if (
                            accepted
                            and record.event is BackendEvent.END
                            and self._output.phase in (TimedOutputPhase.HELD, TimedOutputPhase.RELEASED)
                            and self._output.generation == TimedOutputGeneration(
                                record.process_epoch, record.session_generation
                            )
                        ):
                            # EOF, superseding BEGIN and expiry are separate
                            # failure paths. Only a fenced END proves lifecycle.
                            self._close_output_locked(TIMED_OUTPUT_PRODUCER_END)
                        if (
                            accepted
                            and record.event in {BackendEvent.FLUSH, BackendEvent.PAUSE, BackendEvent.RESUME}
                            and self._output.phase is TimedOutputPhase.HELD
                        ):
                            self._held_wire_bytes = 0
                            self._output = replace(self._output, has_silent_pull=False)
                        if self._check_output_locked() and accepted and record.event is BackendEvent.AUDIO:
                            self._observe_startup_locked(record)
                    self._condition.notify_all()
                with self._stats_lock:
                    if accepted:
                        self._accepted_backend_records += 1
                        if record.event == BackendEvent.AUDIO:
                            self._accepted_pcm_frames += record.frame_count
                    else:
                        self._stale_backend_records += 1
            except (TimedProviderContractError, TimedProviderStateError):
                with self._stats_lock:
                    self._rejected_backend_records += 1
                raise

    def _provider_accept_loop(self) -> None:
        assert self._provider_listener is not None
        while not self._stop.is_set():
            try:
                connection, address = self._provider_listener.accept()
            except socket.timeout:
                if self._guarded_output:
                    with self._condition:
                        self._check_output_locked()
                continue
            except OSError:
                if not self._stop.is_set():
                    self._error("APSERVER_ACCEPT_FAILED")
                return
            self._track_connection(connection)
            peer = str(ipaddress.ip_address(address[0]))
            if peer not in self.expected_apserver_ips:
                with self._stats_lock:
                    self._rejected_apserver_peers += 1
                self._untrack_connection(connection)
                connection.close()
                continue
            with self._condition:
                allowed = (
                    self._check_output_locked() if self._guarded_output else not self._receiver_only
                )
                if allowed and self._guarded_output:
                    self._output_transport = connection
            if not allowed:
                # The isolated launcher owns the receiver, not the radio's
                # source/volume transaction. Never answer pulls without the gate.
                self._untrack_connection(connection)
                connection.close()
                continue
            with self._stats_lock:
                self._apserver_connections += 1
            try:
                self._serve_apserver(connection)
            except (
                OSError,
                TimedProviderContractError,
                TimedProviderStateError,
                TimedProviderRuntimeError,
            ):
                if not self._stop.is_set():
                    self._error("APSERVER_CONNECTION_FAILED")
            except Exception:
                if not self._stop.is_set():
                    self._error("APSERVER_CONNECTION_UNEXPECTED")
            finally:
                if self._guarded_output:
                    with self._condition:
                        self._close_output_locked("APSERVER_DISCONNECTED")
                        self._output_transport = None
                self._untrack_connection(connection)
                connection.close()

    def _serve_apserver(self, transport: socket.socket) -> None:
        transport.settimeout(0.5)
        with self._condition:
            if self._guarded_output and not self._check_output_locked():
                return
            connection = self.provider.open_connection()
        try:
            while not self._stop.is_set():
                request = self._read_envelope(transport)
                if request is None:
                    return
                deadline = time.monotonic() + self.producer_wait_seconds
                blocked = False
                with self._condition:
                    while True:
                        if self._guarded_output and not self._check_output_locked():
                            return
                        if blocked and time.monotonic() >= deadline:
                            self._close_output_locked("APSERVER_SEND_TIMEOUT")
                            return
                        cursor_before = connection.cursor
                        prepared = self.provider.prepare_frame(connection, request)
                        if prepared is not None:
                            queue_generation = self.provider.fence.queue_generation
                            if self._guarded_output:
                                sent = self._send_guarded(transport, prepared, queue_generation)
                                if sent is None:
                                    # No byte escaped. Drop the peek before yielding:
                                    # a FLUSH or release may replace its entire FIFO.
                                    del prepared
                                    blocked = True
                                    remaining = deadline - time.monotonic()
                                    if remaining > 0:
                                        self._condition.wait(timeout=min(remaining, 0.01))
                                    continue
                                if not sent:
                                    return
                            else:
                                prepared.commit()
                            response = prepared.wire
                            held_proof_bytes = 0
                            if (
                                self._output.phase is TimedOutputPhase.HELD
                                and not self.provider.paused
                                and not self.provider.awaiting_timed_resume
                            ):
                                held_proof_bytes = max(0, connection.cursor - max(
                                    cursor_before, connection.proof_after_offset
                                ))
                            break
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or self._stop.is_set():
                            if self._guarded_output and self._check_output_locked():
                                # A complete request is pending but cannot be
                                # filled. Do not blame an APServer disconnect
                                # merely because cleanup closes the socket.
                                self._close_output_locked("APSERVER_PULL_TIMEOUT")
                            raise TimedProviderRuntimeError("producer wait expired")
                        # A buffered burst can end before its first block is
                        # due. No further notification is guaranteed then.
                        wait = min(remaining, 0.25)
                        next_due = self.provider.next_pull_wait_seconds()
                        if next_due is not None:
                            wait = min(wait, next_due)
                        self._condition.wait(timeout=wait)
                fields = parse_fields(BoseEnvelope.decode(response).contents)
                audio = fields.get(5, b"")
                wire_bytes = len(audio) if isinstance(audio, bytes) else 0
                if self._guarded_output:
                    if held_proof_bytes and wire_bytes:
                        with self._condition:
                            if (
                                self._check_output_locked()
                                and self._output.phase is TimedOutputPhase.HELD
                                and queue_generation == self.provider.fence.queue_generation
                            ):
                                self._held_wire_bytes += held_proof_bytes
                                if self._held_wire_bytes >= _FIRST_SAMPLE_END:
                                    self._output = replace(self._output, has_silent_pull=True)
                else:
                    transport.sendall(response)
                with self._stats_lock:
                    self._apserver_frames += 1
                    self._apserver_audio_bytes += wire_bytes
        finally:
            with self._condition:
                self.provider.disconnect(connection)

    def _send_guarded(
        self, transport: socket.socket, prepared: PreparedPull, queue_generation: int | None
    ) -> bool | None:
        """None only on zero-byte backpressure. Partial wire frames are irrevocable."""
        # A blocking sendall could outlive a close, FLUSH or lease expiry.
        # Check again under the owner lock for every nonblocking wire write.
        deadline = time.monotonic() + self.producer_wait_seconds
        pending = memoryview(prepared.wire)
        muted_tail: bytes | None = None
        revision = self._mute_revision
        committed = False
        observed, signal = 0, False
        transport.setblocking(False)
        try:
            while pending:
                with self._condition:
                    if not self._check_output_locked():
                        return False
                    if queue_generation != self.provider.fence.queue_generation:
                        self._close_output_locked("APSERVER_QUEUE_CHANGED_DURING_PULL")
                        return False
                    if muted_tail is not None and revision != self._mute_revision:
                        # The peer owns the prefix. Finish the declared frame
                        # without leaking queued PCM, even after rapid resume.
                        pending = memoryview(muted_tail)[-len(pending):]
                        muted_tail = None
                        observed, signal = 0, False
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self._close_output_locked("APSERVER_SEND_TIMEOUT")
                        return False
                    try:
                        sent = transport.send(pending)
                    except BlockingIOError:
                        if not committed:
                            return None
                        self._condition.wait(timeout=min(remaining, 0.01))
                        continue
                    if sent <= 0:
                        return False
                    if not committed:
                        # The peer now owns the frame prefix. Advance the
                        # cursor under the exact lock used for the first send.
                        observed, signal = self._pull_observation(prepared)
                        if self._radio_volume and sent < len(pending):
                            muted_tail = prepared.muted_wire()
                        prepared.commit()
                        committed = True
                    pending = pending[sent:]
                    if not pending and observed and self._released_ns is not None:
                        # Do not claim a partial failed socket send. The full
                        # response reached the local kernel, not necessarily
                        # the decoder, amplifier, or listener.
                        self._startup_sent_samples += observed
                        elapsed = max(0, time.monotonic_ns() - self._released_ns) // 1_000_000
                        first = self._output.first_pcm_sent_ms
                        self._output = replace(self._output, first_pcm_sent_ms=elapsed if first is None else first,
                                               first_signal_sent_ms=elapsed if signal else None)
            return True
        finally:
            transport.settimeout(0.5)

    def _local_read_cancelled(self, transport: socket.socket) -> bool:
        # A fenced END (or the owner stopping) shuts down this exact socket
        # immediately. It may interrupt a perfectly valid length-prefixed pull
        # between header and body. A peer EOF or expired lease is not an END.
        with self._condition:
            return (self._guarded_output and self._output_transport is transport
                    and self._output.phase is TimedOutputPhase.CLOSED
                    and self._output.close_reason in {TIMED_OUTPUT_PRODUCER_END, "OWNER_CLOSED"})

    def _read_envelope(self, transport: socket.socket) -> bytes | None:
        header = self._read_exact(transport, 4)
        if header is None:
            return None
        if len(header) != 4:
            if self._local_read_cancelled(transport):
                return None
            raise TimedProviderRuntimeError("truncated APServer frame header")
        size = struct.unpack(">I", header)[0]
        if size == 0 or size > MAX_ENVELOPE_BYTES:
            raise TimedProviderRuntimeError("invalid APServer frame size")
        body = self._read_exact(transport, size)
        if body is None or len(body) != size:
            if self._local_read_cancelled(transport):
                return None
            raise TimedProviderRuntimeError("truncated APServer frame")
        return header + body

    def _read_exact(self, transport: socket.socket, size: int) -> bytes | None:
        data = bytearray()
        while len(data) < size:
            if self._stop.is_set():
                return None if not data else bytes(data)
            if self._guarded_output:
                with self._condition:
                    if not self._check_output_locked():
                        return None
            try:
                chunk = transport.recv(size - len(data))
            except socket.timeout:
                if self._stop.is_set():
                    return None if not data else bytes(data)
                continue
            if not chunk:
                return None if not data else bytes(data)
            data.extend(chunk)
        return bytes(data)

    def _error(self, reason: str) -> None:
        with self._stats_lock:
            self._last_error = reason

    def _remove_owned_socket(self) -> None:
        identity = self._owned_socket_identity
        if identity is None:
            return
        try:
            current = self.backend_socket.lstat()
            if (
                (current.st_dev, current.st_ino) == identity
                and stat.S_ISSOCK(current.st_mode)
            ):
                self.backend_socket.unlink()
        except FileNotFoundError:
            pass
        finally:
            self._owned_socket_identity = None
