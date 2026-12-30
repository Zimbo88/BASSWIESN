"""Bounded timed-PCM to stock-APServer provider state machine.

This module starts no listener and performs no radio I/O.  Transport wrappers
must remain explicit, target-bound LAB owners.  A successful frame exchange is
not hardware or audible-playback validation.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
import time

from .timed_provider_contract import (
    AIRPLAY_AUDIO_MESSAGE_ID,
    APRT_HEADER_BYTES,
    AprtPacket,
    AudioFlags,
    AudioPullRequest,
    AudioPullResponse,
    BackendEvent,
    BoseEnvelope,
    CONFIRMED_CHANNELS,
    CONFIRMED_RATE,
    TimedAudioRecord,
    TimedProviderContractError,
    streaming_wav_header,
    validate_instance_id,
)

_PAUSED_PACE_NS = 20_000_000
_PAUSED_MAX_JITTER_NS = _PAUSED_PACE_NS // 4
_PAUSED_PCM = bytes(CONFIRMED_RATE * 20 // 1_000 * CONFIRMED_CHANNELS * 2)


class TimedProviderStateError(TimedProviderContractError):
    """The provider lifecycle or bounded-resource contract was violated."""


def monotonic_raw_ns() -> int:
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)


@dataclass(frozen=True)
class TimedProviderStats:
    accepted_records: int
    stale_records: int
    queued_pcm_bytes: int
    connection_count: int
    fatal_reason: str | None
    peak_preroll_bytes: int
    peak_connection_bytes: int


class _GenerationFence:
    def __init__(self) -> None:
        self.process_epoch: int | None = None
        self.session_generation: int | None = None
        self.queue_generation: int | None = None
        self.last_sequence: int | None = None
        self.active = False

    def accept(self, record: TimedAudioRecord) -> bool:
        if record.event == BackendEvent.BEGIN:
            if self.process_epoch is not None and record.process_epoch < self.process_epoch:
                raise TimedProviderStateError("process epoch moved backwards")
            self.process_epoch = record.process_epoch
            self.session_generation = record.session_generation
            self.queue_generation = record.queue_generation
            self.last_sequence = record.sequence
            self.active = True
            return True
        if not self.active:
            return False
        if (
            record.process_epoch != self.process_epoch
            or record.session_generation != self.session_generation
            or record.sequence <= (self.last_sequence or 0)
        ):
            return False
        assert self.queue_generation is not None
        if record.event == BackendEvent.FLUSH:
            if record.queue_generation <= self.queue_generation:
                return False
            self.queue_generation = record.queue_generation
        elif record.event in {BackendEvent.PAUSE, BackendEvent.RESUME}:
            if record.queue_generation != self.queue_generation + 1:
                return False
            self.queue_generation = record.queue_generation
        elif record.queue_generation != self.queue_generation:
            return False
        self.last_sequence = record.sequence
        if record.event == BackendEvent.END:
            self.active = False
        return True


class TimedProviderConnection:
    """One stock-APServer connection with a connection-scoped cursor."""

    def __init__(self, *, maximum_unread_bytes: int) -> None:
        if not 16_384 <= maximum_unread_bytes <= 4 * 1_048_576:
            raise TimedProviderStateError("invalid connection buffer bound")
        self.maximum_unread_bytes = maximum_unread_bytes
        self.base_offset = 0
        self.cursor = 0
        self._data = bytearray()
        self._packet_offsets: deque[tuple[int, int, int]] = deque()
        self._fifo_revision = 0
        self.last_sequence = 0
        self.pull_count = 0
        self.end_of_stream = False
        self.terminal = False
        self.detached = False
        self.fatal_reason: str | None = None
        self.needs_wav_header = True
        self.discontinuity_pending = False
        self.proof_after_offset = 0

    def append_record(self, record: TimedAudioRecord, *, timestamp_us: int) -> None:
        self.append_pcm(record.payload, timestamp_us=timestamp_us)

    def append_pcm(self, payload: bytes, *, timestamp_us: int) -> None:
        if self.end_of_stream or self.terminal:
            raise TimedProviderStateError("cannot append to a closed connection")
        prefix = APRT_HEADER_BYTES
        if self.needs_wav_header:
            wav_header = streaming_wav_header()
            prefix += len(wav_header)
            payload = wav_header + payload
            self.needs_wav_header = False
        packet = AprtPacket(
            timestamp=timestamp_us,
            payload=payload,
            discontinuity=int(self.discontinuity_pending),
        ).encode()
        self.discontinuity_pending = False
        if len(self._data) + len(packet) > self.maximum_unread_bytes:
            self.mark_fatal("connection_buffer_overflow")
            return
        start = self.cursor + len(self._data)
        self._packet_offsets.append((start, start + prefix, start + len(packet)))
        self._data.extend(packet)

    @property
    def has_unread_bytes(self) -> bool:
        return bool(self._data)

    def discard_for_flush(self) -> None:
        if not self.terminal:
            # A release can replace held silence without changing the BWAP
            # generation or the peer cursor. Invalidate reservations as well.
            self._fifo_revision += 1
            self.base_offset = self.cursor
            partial = self._packet_offsets[0] if self._packet_offsets else None
            self._packet_offsets.clear()
            if partial is not None and partial[0] < self.cursor:
                # The peer already has a prefix of this APRT record. Complete
                # its declared bytes, but never send buffered pre-fence PCM.
                _, pcm_start, end = partial
                header_remaining = max(0, pcm_start - self.cursor)
                remaining = end - self.cursor
                del self._data[remaining:]
                self._data[header_remaining:] = bytes(remaining - header_remaining)
                self._packet_offsets.append(partial)
                self.proof_after_offset = end
            else:
                self._data.clear()
                self.proof_after_offset = self.cursor
                if self.cursor == 0:
                    self.needs_wav_header = True
            self.discontinuity_pending = True

    def finish(self) -> None:
        if not self.terminal:
            self.end_of_stream = True

    def detach(self) -> None:
        self.base_offset = self.cursor
        self._data.clear()
        self._packet_offsets.clear()
        self.detached = True

    def mark_fatal(self, reason: str) -> None:
        if not reason:
            raise TimedProviderStateError("empty fatal reason")
        self._fifo_revision += 1
        self.base_offset = self.cursor
        self._data.clear()
        self._packet_offsets.clear()
        self.fatal_reason = reason
        self.terminal = True

    def answer(
        self,
        request: AudioPullRequest,
        *,
        sequence: int,
    ) -> AudioPullResponse | None:
        response = self._peek(request, sequence=sequence)
        if response is not None:
            self._consume(response, sequence=sequence)
        return response

    def _peek(
        self, request: AudioPullRequest, *, sequence: int,
    ) -> AudioPullResponse | None:
        if self.detached:
            raise TimedProviderStateError("connection is detached")
        if request.stream_id != 0:
            raise TimedProviderStateError("symbolic provider requires stream_id=0")
        if type(sequence) is not int or sequence <= self.last_sequence:
            raise TimedProviderStateError("non-monotonic pull sequence")
        explicit = request.explicit_offset()
        if self.pull_count == 0:
            if explicit != 0:
                raise TimedProviderStateError("first pull must start at zero")
        elif explicit is not None and explicit != self.cursor:
            raise TimedProviderStateError("pull offset diverged")
        offset = self.cursor if explicit is None else explicit
        if offset != self.cursor or offset < self.base_offset:
            raise TimedProviderStateError("pull cursor mismatch")

        if self.terminal:
            return AudioPullResponse(
                b"", offset & 0xFFFFFFFF, offset, 0, slave_underflow=True
            )
        available = len(self._data)
        if (
            (available == 0 or available < request.minimum_byte_count)
            and not self.end_of_stream
        ):
            return None
        count = min(request.byte_count, available)
        data = bytes(self._data[:count])
        return AudioPullResponse(
            data, offset & 0xFFFFFFFF, offset, 0,
            end_of_stream=self.end_of_stream and count == available,
        )

    def _consume(self, response: AudioPullResponse, *, sequence: int) -> None:
        if self.detached or sequence <= self.last_sequence or response.byte_offset_64 != self.cursor:
            raise TimedProviderStateError("stale pull commit")
        count = len(response.data)
        del self._data[:count]
        self.cursor += count
        while self._packet_offsets and self._packet_offsets[0][2] <= self.cursor:
            self._packet_offsets.popleft()
        self.base_offset = self.cursor
        self.last_sequence = sequence
        self.pull_count += 1


@dataclass(frozen=True, repr=False)
class PreparedPull:
    """Single-lock reservation. Never retain one across a condition wait."""

    wire: bytes
    connection: TimedProviderConnection
    reply: AudioPullResponse
    sequence: int
    revision: int

    def pcm_windows(self) -> Iterator[memoryview]:
        """Complete S16LE samples in this reply, before committing its cursor."""
        data = memoryview(self.reply.data)
        start = self.connection.cursor
        stop = start + len(data)
        for _, pcm, end in self.connection._packet_offsets:
            if pcm >= stop:
                break
            # A request can end in an APRT or WAV header, the middle of
            # a sample, or a zero-filled pre-release/FLUSH packet tail.
            lo = max(start, pcm, self.connection.proof_after_offset)
            hi = min(stop, end)
            lo += (lo - pcm) % 2
            hi -= (hi - pcm) % 2
            if hi > lo:
                yield data[lo - start:hi - start]

    def muted_wire(self) -> bytes:
        """A framing-identical fallback for a partially sent pull crossing MUTE.

        Capture before commit: the cursor advance can remove the packet map.
        Mask *all* sample bytes, including incomplete samples at either edge.
        """
        start = self.connection.cursor
        data = bytearray(self.reply.data)
        stop = start + len(data)
        for _, pcm, end in self.connection._packet_offsets:
            if pcm >= stop:
                break
            left, right = max(start, pcm), min(stop, end)
            if left < right:
                data[left - start:right - start] = bytes(right - left)
        return replace(self.reply, data=bytes(data)).envelope(self.sequence)

    def commit(self) -> None:
        if self.connection._fifo_revision != self.revision:
            raise TimedProviderStateError("stale pull FIFO")
        self.connection._consume(self.reply, sequence=self.sequence)


class TimedBosePullProvider:
    """One receiver generation feeding one explicitly selected radio."""

    def __init__(
        self,
        *,
        instance_id: str,
        presentation_now_ns: Callable[[], int] = monotonic_raw_ns,
        aprt_now_ns: Callable[[], int] = time.monotonic_ns,
        presentation_lead_ns: int = 150_000_000,
        maximum_preroll_bytes: int = 524_288,
        maximum_connection_bytes: int = 1_048_576,
        maximum_reconnects: int = 3,
    ) -> None:
        try:
            validate_instance_id(instance_id)
        except TimedProviderContractError as exc:
            raise TimedProviderStateError("invalid instance ID") from exc
        if not 0 <= presentation_lead_ns <= 5_000_000_000:
            raise TimedProviderStateError("invalid presentation lead")
        if not 16_384 <= maximum_preroll_bytes <= 4 * 1_048_576:
            raise TimedProviderStateError("invalid preroll bound")
        if not 16_384 <= maximum_connection_bytes <= 4 * 1_048_576:
            raise TimedProviderStateError("invalid connection bound")
        if not 0 <= maximum_reconnects <= 16:
            raise TimedProviderStateError("invalid reconnect bound")
        self.instance_id = instance_id
        self.presentation_now_ns = presentation_now_ns
        self.aprt_now_ns = aprt_now_ns
        self.presentation_lead_ns = presentation_lead_ns
        self.maximum_preroll_bytes = maximum_preroll_bytes
        self.maximum_connection_bytes = maximum_connection_bytes
        self.maximum_reconnects = maximum_reconnects
        self.fence = _GenerationFence()
        self._pending: deque[TimedAudioRecord] = deque()
        self._queued_pcm_bytes = 0
        self._peak_preroll_bytes = 0
        self._peak_connection_bytes = 0
        self._active: TimedProviderConnection | None = None
        self._connection_count = 0
        self._accepted_records = 0
        self._stale_records = 0
        self._fatal_reason: str | None = None
        self._backend_ended = False
        self._paused = False
        self._await_timed_resume = False
        self._next_paused_ns = 0

    @property
    def paused(self) -> bool:
        return self._paused and self.fence.active

    @property
    def awaiting_timed_resume(self) -> bool:
        return self._await_timed_resume and self.fence.active

    @property
    def stats(self) -> TimedProviderStats:
        return TimedProviderStats(
            self._accepted_records,
            self._stale_records,
            self._queued_pcm_bytes,
            self._connection_count,
            self._fatal_reason,
            self._peak_preroll_bytes,
            self._peak_connection_bytes,
        )

    def consume_packet(self, packet: bytes, *, retain_pcm: bool = True) -> bool:
        return self.consume(TimedAudioRecord.decode(packet), retain_pcm=retain_pcm)

    def consume(self, record: TimedAudioRecord, *, retain_pcm: bool = True) -> bool:
        if record.instance_id != self.instance_id:
            raise TimedProviderStateError("record belongs to another receiver")
        if record.event == BackendEvent.BEGIN:
            if self.fence.process_epoch is not None:
                current = (
                    self.fence.process_epoch,
                    self.fence.session_generation or 0,
                )
                if (record.process_epoch, record.session_generation) <= current:
                    self._stale_records += 1
                    return False
            accepted = self.fence.accept(record)
            if self._active is not None:
                self._active.detach()
                self._active = None
            self._pending.clear()
            self._queued_pcm_bytes = 0
            self._peak_preroll_bytes = 0
            self._peak_connection_bytes = 0
            self._connection_count = 0
            self._fatal_reason = None
            self._backend_ended = False
            self._paused = False
            self._await_timed_resume = False
            self._next_paused_ns = 0
            self._accepted_records += 1
            return accepted

        if (
            (record.event == BackendEvent.PAUSE and self._paused)
            or (record.event == BackendEvent.RESUME and not self._paused)
            or not self.fence.accept(record)
        ):
            self._stale_records += 1
            return False
        self._accepted_records += 1
        if record.event == BackendEvent.AUDIO:
            if self._paused or not retain_pcm or self._fatal_reason is not None:
                return True
            if self._await_timed_resume:
                if not record.flags & AudioFlags.TIMED:
                    return True
                self._await_timed_resume = False
            size = len(record.payload)
            if size > self.maximum_preroll_bytes - self._queued_pcm_bytes:
                # The producer may wake before the next pull at the exact
                # presentation boundary. Move only already-eligible PCM to
                # the bounded connection before declaring preroll exhausted.
                self.pump()
                if self._fatal_reason is not None:
                    return True  # Preserve a terminal connection failure.
                if size > self.maximum_preroll_bytes - self._queued_pcm_bytes:
                    self._mark_fatal("preroll_overflow")
                    return True
            self._pending.append(record)
            self._queued_pcm_bytes += size
            self._peak_preroll_bytes = max(self._peak_preroll_bytes, self._queued_pcm_bytes)
            self.pump()
        elif record.event in {BackendEvent.FLUSH, BackendEvent.PAUSE, BackendEvent.RESUME}:
            rate_change = record.event != BackendEvent.FLUSH
            if rate_change:
                self._paused = record.event == BackendEvent.PAUSE
                self._await_timed_resume = not self._paused
                self._next_paused_ns = 0
            self.discard_buffered_pcm(force_discontinuity=True)
        elif record.event == BackendEvent.END:
            self._backend_ended = True
            self.pump()
        elif record.event != BackendEvent.CONFIG:
            raise TimedProviderStateError("unsupported backend event")
        return True

    def open_connection(self) -> TimedProviderConnection:
        if not self.fence.active:
            raise TimedProviderStateError("no active backend session")
        if self._active is not None:
            raise TimedProviderStateError("provider already has an APServer")
        if self._connection_count >= 1 + self.maximum_reconnects:
            raise TimedProviderStateError("reconnect limit reached")
        connection = TimedProviderConnection(
            maximum_unread_bytes=self.maximum_connection_bytes
        )
        self._connection_count += 1
        self._active = connection
        if self._fatal_reason is not None:
            connection.mark_fatal(self._fatal_reason)
        else:
            self.pump()
        return connection

    def disconnect(self, connection: TimedProviderConnection) -> None:
        if connection is self._active:
            connection.detach()
            self._active = None
            self._pending.clear()
            self._queued_pcm_bytes = 0

    def discard_buffered_pcm(self, *, force_discontinuity: bool = False) -> None:
        """Skip queued PCM without detaching the peer or changing its cursor."""
        connection = self._active
        if connection is not None and (
            force_discontinuity or self._pending or connection.has_unread_bytes
        ):
            connection.discard_for_flush()
        self._pending.clear()
        self._queued_pcm_bytes = 0

    def discard_output(self) -> None:
        """Forget all untransmitted bytes without weakening the BWAP fence."""
        self._pending.clear()
        self._queued_pcm_bytes = 0
        if self._active is not None:
            self._active.detach()
            self._active = None

    def next_pull_wait_seconds(self) -> float | None:
        """Time until a waiting pull can progress without another producer event."""
        if self.paused:
            due_ns = self._next_paused_ns
        elif self._pending:
            due_ns = self._pending[0].playtime_monotonic_ns - self.presentation_lead_ns
        else:
            return None
        # Compare absolute times only in Shairport's presentation clock domain.
        return max(0, due_ns - self.presentation_now_ns()) / 1_000_000_000

    def _account_connection_append(self, connection: TimedProviderConnection) -> None:
        # Native PCM and paced pause silence share one unread byte budget.
        # A terminal discard must preserve the peak without counting the rejected packet.
        self._peak_connection_bytes = max(self._peak_connection_bytes, len(connection._data))
        if connection.terminal:
            self._mark_fatal(connection.fatal_reason or "connection_failed")

    def pump(self) -> int:
        connection = self._active
        if connection is None or connection.terminal:
            return 0
        released = 0
        threshold = self.presentation_now_ns() + self.presentation_lead_ns
        while self._pending:
            record = self._pending[0]
            if (
                record.flags & AudioFlags.TIMED
                and record.playtime_monotonic_ns > threshold
            ):
                break
            self._pending.popleft()
            self._queued_pcm_bytes -= len(record.payload)
            connection.append_record(
                record,
                timestamp_us=(self.aprt_now_ns() + 500) // 1_000,
            )
            self._account_connection_append(connection)
            released += 1
            if connection.terminal:
                break
        if self._backend_ended and not self._pending and not connection.terminal:
            connection.finish()
        return released

    def answer_frame(
        self,
        connection: TimedProviderConnection,
        request_frame: bytes,
    ) -> bytes | None:
        prepared = self.prepare_frame(connection, request_frame)
        if prepared is None:
            return None
        prepared.commit()
        return prepared.wire

    def prepare_frame(
        self, connection: TimedProviderConnection, request_frame: bytes,
    ) -> PreparedPull | None:
        if connection is not self._active or connection.detached:
            raise TimedProviderStateError("request belongs to inactive APServer")
        envelope = BoseEnvelope.decode(request_frame)
        if (
            envelope.message_type != 2
            or envelope.message_id != AIRPLAY_AUDIO_MESSAGE_ID
            or envelope.type_name != "AudioServerMsgAcceptAudioDataRequest"
        ):
            raise TimedProviderStateError("unexpected APServer request")
        self.pump()
        pull = AudioPullRequest.decode(envelope.contents)
        response = connection._peek(
            pull,
            sequence=envelope.sequence,
        )
        if response is None and self.paused:
            # Only a generation-bound native rate=0 can sustain an empty pull.
            # No pull means no generated PCM; there is never a catch-up burst.
            now = self.presentation_now_ns()
            due = self._next_paused_ns
            if now >= due:
                connection.append_pcm(_PAUSED_PCM, timestamp_us=(self.aprt_now_ns() + 500) // 1_000)
                self._account_connection_append(connection)
                # Repeated wake-up jitter would shorten the silence by a
                # different amount in each room. Keep the 20 ms grid for
                # small delays only. Re-anchor after a stall: missed blocks
                # are never replayed, and the next block is at least 15 ms away.
                base = due if due and now - due <= _PAUSED_MAX_JITTER_NS else now
                self._next_paused_ns = base + _PAUSED_PACE_NS
                response = connection._peek(pull, sequence=envelope.sequence)
        if response is None:
            return None
        return PreparedPull(
            response.envelope(envelope.sequence), connection, response, envelope.sequence, connection._fifo_revision,
        )

    def _mark_fatal(self, reason: str) -> None:
        self._fatal_reason = reason
        self._pending.clear()
        self._queued_pcm_bytes = 0
        if self._active is not None and not self._active.terminal:
            self._active.mark_fatal(reason)
