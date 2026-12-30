"""Offline-only tests for the timed LAB provider; no radio transport."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import os
from pathlib import Path
import socket
import struct
import threading
import time
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge import timed_provider_runtime
from basswiesn.app.services.airplay_bridge.timed_provider import (
    PreparedPull,
    TimedBosePullProvider,
    TimedProviderStateError,
)
from basswiesn.app.services.airplay_bridge.timed_provider_contract import (
    APRT_HEADER_BYTES,
    AIRPLAY_AUDIO_MESSAGE_ID,
    AprtPacket,
    AudioFlags,
    AudioPullRequest,
    BackendEvent,
    BoseEnvelope,
    TimedAudioRecord,
    TimedProviderContractError,
    encode_varint,
    parse_fields,
)
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
    TimedOutputGeneration,
    TimedOutputPhase,
    TimedProviderRuntime,
    TimedProviderRuntimeError,
)


class Clock:
    def __init__(self, value: int = 1_000_000_000) -> None:
        self.value = value

    def __call__(self) -> int:
        return self.value


def record(
    event: BackendEvent,
    sequence: int,
    *,
    session: int = 1,
    queue: int = 1,
    frames: int = 0,
    fill: int = 0x31,
    playtime: int = 1_000_000_000,
) -> TimedAudioRecord:
    payload = bytes([fill]) * frames * 4
    is_audio = event is BackendEvent.AUDIO
    return TimedAudioRecord(
        event=event,
        instance_id="sound-big",
        process_epoch=10,
        session_generation=session,
        queue_generation=queue,
        sequence=sequence,
        flags=AudioFlags.TIMED if event == BackendEvent.AUDIO else AudioFlags.NONE,
        frame_count=frames,
        rtp_timestamp=(sequence * 1024) & 0xFFFFFFFF if is_audio else 0,
        playtime_monotonic_ns=playtime if is_audio else 0,
        payload=payload,
    )


def field(number: int, value: int) -> bytes:
    return encode_varint(number << 3) + encode_varint(value)


def bytes_field(number: int, value: bytes) -> bytes:
    return (
        encode_varint((number << 3) | 2)
        + encode_varint(len(value))
        + value
    )


def request(
    *, sequence: int, count: int = 8_192, minimum: int = 1,
    offset: int | None = 0, stream_id: int = 0,
) -> bytes:
    contents = field(1, count)
    if offset is not None:
        contents += field(3, offset)
    contents += field(5, minimum) + field(6, stream_id)
    return BoseEnvelope(
        message_type=2,
        message_id=AIRPLAY_AUDIO_MESSAGE_ID,
        contents=contents,
        sequence=sequence,
        type_name="AudioServerMsgAcceptAudioDataRequest",
    ).encode()


def started(clock: Clock | None = None, **kwargs: object) -> TimedBosePullProvider:
    provider = TimedBosePullProvider(
        instance_id="sound-big",
        presentation_now_ns=clock or Clock(),
        aprt_now_ns=Clock(7_654_321_500),
        presentation_lead_ns=0,
        **kwargs,
    )
    assert provider.consume(record(BackendEvent.BEGIN, 1))
    assert provider.consume(record(BackendEvent.CONFIG, 2))
    return provider


def response_fields(frame: bytes) -> dict[int, int | bytes]:
    return parse_fields(BoseEnvelope.decode(frame).contents)


def test_record_roundtrip_and_duplicate_protobuf_field_rejection() -> None:
    value = record(BackendEvent.AUDIO, 3, frames=100)
    assert TimedAudioRecord.decode(value.encode()) == value
    with pytest.raises(TimedProviderContractError):
        parse_fields(field(1, 1) + field(1, 2))


def test_native_record_accepts_only_the_two_defined_audio_timing_classes() -> None:
    wire = bytearray(record(BackendEvent.AUDIO, 3, frames=128).encode())
    for flags in range(256):
        wire[9] = flags
        if flags in (1, 2):
            assert TimedAudioRecord.decode(bytes(wire)).flags == flags
        else:
            with pytest.raises(TimedProviderContractError):
                TimedAudioRecord.decode(bytes(wire))


@pytest.mark.parametrize("event", [event for event in BackendEvent if event != BackendEvent.AUDIO])
def test_native_control_events_cannot_smuggle_audio_flags_or_timing(event: BackendEvent) -> None:
    wire = bytearray(record(event, 1).encode())
    for index in (9, 24, 28):
        corrupt = wire.copy()
        corrupt[index] = 1
        with pytest.raises(TimedProviderContractError):
            TimedAudioRecord.decode(bytes(corrupt))


def test_numeric_protobuf_fields_require_varint_wire_type() -> None:
    for wrong_value in (b"8192", b"not-a-number"):
        contents = (
            bytes_field(1, wrong_value)
            + field(5, 1)
            + field(6, 0)
        )
        with pytest.raises(TimedProviderContractError):
            AudioPullRequest.decode(contents)

    body = (
        bytes_field(1, b"2")
        + field(2, 0)
        + field(3, AIRPLAY_AUDIO_MESSAGE_ID)
        + bytes_field(6, b"")
    )
    frame = struct.pack(">I", len(body)) + body
    with pytest.raises(TimedProviderContractError):
        BoseEnvelope.decode(frame)


def test_conflicting_32_and_64_bit_offsets_are_rejected() -> None:
    contents = (
        field(1, 8_192)
        + field(3, 0)
        + field(4, 1)
        + field(5, 1)
        + field(6, 0)
    )
    with pytest.raises(TimedProviderContractError):
        AudioPullRequest.decode(contents)


@pytest.mark.parametrize("instance_id", ["bad id", "bad\x00id", "x" * 129])
def test_instance_id_matches_native_backend_contract(instance_id: str) -> None:
    with pytest.raises(TimedProviderStateError):
        TimedBosePullProvider(instance_id=instance_id)
    with pytest.raises(TimedProviderContractError):
        replace(record(BackendEvent.BEGIN, 1), instance_id=instance_id).encode()


def test_fixed_width_contract_fields_fail_with_domain_errors() -> None:
    with pytest.raises(TimedProviderContractError):
        replace(record(BackendEvent.BEGIN, 1), process_epoch=1 << 64).encode()
    with pytest.raises(TimedProviderContractError):
        replace(record(BackendEvent.BEGIN, 1), sequence=1 << 64).encode()
    with pytest.raises(TimedProviderContractError):
        AprtPacket(timestamp=1 << 64, payload=b"").encode()


def test_explicit_first_pull_then_implicit_cursor() -> None:
    provider = started()
    connection = provider.open_connection()
    provider.consume(record(BackendEvent.AUDIO, 3, frames=5_000))
    first = provider.answer_frame(connection, request(sequence=1))
    second = provider.answer_frame(connection, request(sequence=2, offset=None))
    assert first is not None and second is not None
    assert len(response_fields(first)[5]) == 8_192
    assert len(response_fields(second)[5]) == 8_192
    assert connection.cursor == 16_384


def test_prepared_pull_cannot_be_committed_twice_or_after_fifo_replacement() -> None:
    provider = started()
    connection = provider.open_connection()
    provider.consume(record(BackendEvent.AUDIO, 3, frames=128))
    first = provider.prepare_frame(connection, request(sequence=1))
    assert first is not None
    assert (connection.last_sequence, connection.cursor, connection.pull_count) == (0, 0, 0)
    provider.discard_buffered_pcm()
    provider.consume(record(BackendEvent.AUDIO, 4, frames=128, fill=17))
    with pytest.raises(TimedProviderStateError, match="stale"):
        first.commit()
    fresh = provider.prepare_frame(connection, request(sequence=1))
    assert fresh is not None
    fresh.commit()
    with pytest.raises(TimedProviderStateError, match="stale"):
        fresh.commit()
    assert (connection.last_sequence, connection.cursor, connection.pull_count) == (1, 586, 1)


def test_aprt_uses_packaging_clock_not_apple_timestamp() -> None:
    provider = started()
    connection = provider.open_connection()
    provider.consume(record(BackendEvent.AUDIO, 3, frames=3_000))
    frame = provider.answer_frame(connection, request(sequence=1, count=16_384))
    assert frame is not None
    audio = response_fields(frame)[5]
    assert isinstance(audio, bytes)
    packet = AprtPacket.decode(audio)
    assert packet.timestamp == 7_654_322
    assert packet.payload[:4] == b"RIFF"


def test_future_audio_waits_and_flush_fences_old_queue() -> None:
    clock = Clock()
    provider = started(clock)
    connection = provider.open_connection()
    provider.consume(record(
        BackendEvent.AUDIO, 3, frames=3_000, playtime=2_000_000_000
    ))
    pending = request(sequence=1, count=16_384, minimum=8_192)
    assert provider.answer_frame(connection, pending) is None
    assert provider.consume(record(BackendEvent.FLUSH, 4, queue=2))
    assert not provider.consume(record(
        BackendEvent.AUDIO, 5, queue=1, frames=3_000
    ))
    provider.consume(record(
        BackendEvent.AUDIO, 6, queue=2, frames=3_000, fill=0x44
    ))
    clock.value = 2_000_000_000
    frame = provider.answer_frame(connection, pending)
    assert frame is not None
    audio = response_fields(frame)[5]
    assert isinstance(audio, bytes)
    assert AprtPacket.decode(audio).discontinuity == 1
    assert provider.stats.stale_records == 1


@pytest.mark.parametrize("cut", [1, 29, 30, 31, 73, 74, 75, 79, 473])
def test_plain_flush_completes_partial_aprt_before_fresh_discontinuity(cut: int) -> None:
    provider = started()
    connection = provider.open_connection()
    stale = record(BackendEvent.AUDIO, 3, frames=100, fill=0x44)
    provider.consume(stale)
    provider.consume(replace(stale, sequence=4))
    first = provider.answer_frame(connection, request(sequence=1, count=cut))
    assert first is not None
    prefix = response_fields(first)[5]
    assert isinstance(prefix, bytes) and len(prefix) == cut
    assert provider.consume(record(BackendEvent.FLUSH, 5, queue=2))
    fresh = record(BackendEvent.AUDIO, 6, queue=2, frames=100, fill=0xCC)
    provider.consume(fresh)
    second = provider.answer_frame(connection, request(sequence=2, offset=cut))
    assert second is not None
    suffix = response_fields(second)[5]
    assert isinstance(suffix, bytes)
    wire = prefix + suffix
    # A previous response may have stopped inside the APRT header, the
    # stream's one WAV header, or a single PCM sample.
    end = 30 + 44 + len(stale.payload)
    old = AprtPacket.decode(wire[:end])
    assert old.payload[:4] == b"RIFF" and old.payload[8:12] == b"WAVE"
    sent = max(0, cut - 74)
    assert old.payload[44:] == stale.payload[:sent] + bytes(len(stale.payload) - sent)
    assert connection.proof_after_offset == end
    assert AprtPacket.decode(wire[end:]) == AprtPacket(7_654_322, fresh.payload, 1)


def test_native_pause_sustains_pulls_and_resumes_only_timed_fresh_pcm() -> None:
    clock = Clock()
    provider = started(clock)
    connection = provider.open_connection()
    first = request(sequence=1)
    assert provider.answer_frame(connection, first) is None
    assert not provider.consume(record(BackendEvent.PAUSE, 3, queue=2, session=2))
    assert provider.answer_frame(connection, first) is None
    pause = record(BackendEvent.PAUSE, 4, queue=2)
    assert provider.consume(TimedAudioRecord.decode(pause.encode()))
    assert not provider.consume(record(BackendEvent.PAUSE, 5, queue=3))
    assert not provider.consume(record(BackendEvent.AUDIO, 6, queue=1, frames=128))
    assert provider.consume(record(BackendEvent.AUDIO, 7, queue=2, frames=128))
    assert provider.stats.queued_pcm_bytes == 0

    offset = 0
    for sequence in range(1, 5):
        pull = request(sequence=sequence, offset=offset)
        frame = provider.answer_frame(connection, pull)
        assert frame is not None
        data = response_fields(frame)[5]
        assert isinstance(data, bytes)
        packet = AprtPacket.decode(data)
        assert packet.payload[44 if sequence == 1 else 0:] == bytes(882 * 4)
        offset += len(data)
        assert provider.answer_frame(connection, request(sequence=sequence + 1, offset=offset)) is None
        clock.value += 3_000_000_000  # arbitrary pause longer than the ordinary producer wait

    assert provider.consume(record(BackendEvent.RESUME, 8, queue=3))
    assert not provider.paused
    assert provider.awaiting_timed_resume
    pull = request(sequence=5, offset=offset)
    assert provider.answer_frame(connection, pull) is None
    fresh = record(BackendEvent.AUDIO, 9, queue=3, frames=128, playtime=clock.value + 10_000_000)
    assert provider.consume(replace(fresh, flags=AudioFlags.SYNTHETIC_UNTIMED))
    assert provider.answer_frame(connection, pull) is None
    assert provider.consume(replace(fresh, sequence=10))
    assert provider.answer_frame(connection, pull) is None
    clock.value += 10_000_000
    frame = provider.answer_frame(connection, pull)
    assert frame is not None
    data = response_fields(frame)[5]
    assert isinstance(data, bytes)
    assert AprtPacket.decode(data) == AprtPacket(7_654_322, fresh.payload, 1)


def test_paused_pull_counts_only_queued_silence_and_propagates_overflow() -> None:
    clock = Clock()
    provider = started(clock, maximum_connection_bytes=16_384)
    connection = provider.open_connection()
    assert provider.consume(record(BackendEvent.PAUSE, 3, queue=2))
    pull = request(sequence=1, count=16_384, minimum=16_384)
    # A single outstanding pull needs five paced packets. Only four fit.
    for packets in range(1, 5):
        assert provider.prepare_frame(connection, pull) is None
        assert provider.stats.peak_connection_bytes == 44 + packets * (APRT_HEADER_BYTES + 882 * 4)
        assert provider.stats.fatal_reason is None
        clock.value += 20_000_000
    frame = provider.answer_frame(connection, pull)
    assert frame is not None
    assert response_fields(frame) == {5: b"", 6: 0, 9: 1}
    assert provider.stats.fatal_reason == "connection_buffer_overflow"
    assert provider.stats.peak_connection_bytes == 44 + 4 * (APRT_HEADER_BYTES + 882 * 4)
    assert provider.stats.peak_preroll_bytes == 0


def test_pause_completes_partial_aprt_frame_without_unsent_old_pcm() -> None:
    provider = started()
    connection = provider.open_connection()
    provider.consume(record(BackendEvent.AUDIO, 3, frames=10, fill=0x44))
    first = provider.answer_frame(connection, request(sequence=1, count=79))
    assert first is not None
    prefix = response_fields(first)[5]
    assert isinstance(prefix, bytes)
    assert provider.consume(record(BackendEvent.PAUSE, 4, queue=2))
    second = provider.answer_frame(connection, request(sequence=2, offset=len(prefix)))
    assert second is not None
    remainder = response_fields(second)[5]
    assert isinstance(remainder, bytes)
    packet = AprtPacket.decode(prefix + remainder)
    assert packet.payload[44:] == bytes([0x44]) * 5 + bytes(35)
    assert connection.proof_after_offset == len(prefix) + len(remainder)
    assert connection.discontinuity_pending


def test_session_rollover_invalidates_old_connection() -> None:
    provider = started()
    old = provider.open_connection()
    assert provider.consume(record(BackendEvent.BEGIN, 3, session=2))
    with pytest.raises(TimedProviderStateError):
        provider.answer_frame(old, request(sequence=1))


def test_bounded_overflow_is_one_explicit_terminal_failure() -> None:
    provider = started(maximum_connection_bytes=16_384)
    connection = provider.open_connection()
    provider.consume(record(BackendEvent.AUDIO, 3, frames=5_000))
    frame = provider.answer_frame(connection, request(sequence=1))
    assert frame is not None
    assert response_fields(frame) == {5: b"", 6: 0, 9: 1}
    assert provider.stats.fatal_reason == "connection_buffer_overflow"


def test_slow_consumer_pressure_is_measured_before_terminal_discard() -> None:
    provider = started(maximum_connection_bytes=16_384)
    provider.open_connection()
    for sequence in range(3, 8):
        provider.consume(record(BackendEvent.AUDIO, sequence, frames=1_000))
    assert provider.stats.fatal_reason == "connection_buffer_overflow"
    assert provider.stats.peak_connection_bytes == 44 + 4 * (APRT_HEADER_BYTES + 4000)
    assert provider.stats.peak_preroll_bytes == 4000
    assert provider.consume(record(BackendEvent.BEGIN, 1, session=2))
    assert provider.stats.peak_connection_bytes == provider.stats.peak_preroll_bytes == 0


@pytest.mark.parametrize("early_ns", [0, 1])
def test_full_preroll_releases_only_due_pcm_before_admitting_next_block(early_ns: int) -> None:
    clock = Clock()
    provider = started(clock, maximum_preroll_bytes=16_384)
    peer = provider.open_connection()
    due = clock.value + 20_000_000
    for seq in range(3, 7):
        assert provider.consume(record(
            BackendEvent.AUDIO, seq, frames=1024, playtime=due + (seq - 3) * 20_000_000, fill=seq,
        ))
    clock.value = due - early_ns
    assert provider.consume(record(BackendEvent.AUDIO, 7, frames=1024, playtime=due + 80_000_000))
    assert provider.stats.peak_preroll_bytes == 16_384
    frame = provider.answer_frame(peer, request(sequence=1))
    assert frame is not None
    if early_ns:
        assert provider.stats.fatal_reason == "preroll_overflow"
        assert provider.stats.peak_connection_bytes == 0
        assert response_fields(frame) == {5: b"", 6: 0, 9: 1}
    else:
        assert provider.stats.fatal_reason is None
        assert provider.stats.queued_pcm_bytes == 16_384
        data = response_fields(frame)[5]
        assert isinstance(data, bytes)
        assert AprtPacket.decode(data).payload[44:] == bytes([3]) * 4096


def test_preroll_drain_cannot_mask_full_connection_or_refill_terminal_queue() -> None:
    clock = Clock()
    provider = started(clock, maximum_preroll_bytes=16_384, maximum_connection_bytes=16_384)
    peer = provider.open_connection()
    assert provider.consume(record(BackendEvent.AUDIO, 3, frames=3072))
    due = clock.value + 20_000_000
    for seq in range(4, 8):
        assert provider.consume(record(BackendEvent.AUDIO, seq, frames=1024, playtime=due))
    clock.value = due
    assert provider.consume(record(BackendEvent.AUDIO, 8, frames=1024, playtime=due))
    assert peer.terminal and not peer.has_unread_bytes
    assert provider.stats.fatal_reason == "connection_buffer_overflow"
    assert provider.stats.peak_connection_bytes == 12_288 + APRT_HEADER_BYTES + 44
    assert provider.stats.queued_pcm_bytes == 0


def test_end_returns_a_short_tail_with_explicit_eos() -> None:
    provider = started()
    connection = provider.open_connection()
    assert provider.consume(record(BackendEvent.AUDIO, 3, frames=100))
    assert provider.consume(record(BackendEvent.END, 4))
    frame = provider.answer_frame(
        connection,
        request(sequence=1, count=8_192, minimum=8_192),
    )
    assert frame is not None
    fields = response_fields(frame)
    assert fields[6] == 1
    assert isinstance(fields[5], bytes) and 0 < len(fields[5]) < 8_192
    assert 9 not in fields


def test_end_before_apserver_connect_fails_closed() -> None:
    provider = started()
    assert provider.consume(record(BackendEvent.AUDIO, 3, frames=100))
    assert provider.consume(record(BackendEvent.END, 4))
    with pytest.raises(TimedProviderStateError, match="no active backend session"):
        provider.open_connection()


def _receive_frame(transport: socket.socket) -> bytes:
    header = transport.recv(4)
    assert len(header) == 4
    size = struct.unpack(">I", header)[0]
    body = bytearray()
    while len(body) < size:
        chunk = transport.recv(size - len(body))
        assert chunk
        body.extend(chunk)
    return header + body


def _wait(predicate: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 2.0
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def runtime(root: Path, **overrides: object) -> TimedProviderRuntime:
    root.chmod(0o700)
    provider = TimedBosePullProvider(
        instance_id="sound-big",
        presentation_lead_ns=5_000_000_000,
    )
    values: dict[str, object] = {
        "backend_socket": root / "bwap.sock",
        "backend_uid": os.geteuid(),
        "provider_host": "127.0.0.1",
        "provider_port": 0,
        "expected_apserver_ips": frozenset({"127.0.0.1"}),
        "producer_wait_seconds": 1.0,
        "receiver_only": False,
    }
    values.update(overrides)
    return TimedProviderRuntime(provider, **values)


def test_waiting_pull_wakes_when_buffered_audio_is_due_without_another_producer_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = runtime(tmp_path)
    clock = Clock()
    owner.provider.presentation_now_ns = clock
    owner.provider.presentation_lead_ns = 150_000_000
    assert owner.provider.consume(record(BackendEvent.BEGIN, 1))
    for sequence, due in ((2, 40_000_000), (3, 55_000_000)):
        assert owner.provider.consume(record(
            BackendEvent.AUDIO, sequence, frames=128,
            playtime=clock.value + owner.provider.presentation_lead_ns + due,
        ))
    waits: list[int] = []

    def wait(*, timeout: float) -> None:
        elapsed = round(timeout * 1_000_000_000)
        assert elapsed > 0 and len(waits) < 3
        waits.append(elapsed)
        clock.value += elapsed

    monkeypatch.setattr(owner._condition, "wait", wait)
    # A single pull requires both prequeued blocks, and no new producer
    # messages will arrive to wake the consumer ahead of its timer.
    transport, peer = socket.socketpair()
    with transport, peer:
        peer.sendall(request(sequence=1, minimum=900))
        peer.shutdown(socket.SHUT_WR)
        owner._serve_apserver(transport)
        data = response_fields(_receive_frame(peer))[5]
        assert isinstance(data, bytes) and len(data) == 74 + 512 + 30 + 512
    assert waits == [40_000_000, 15_000_000]


def test_runtime_connects_authenticated_backend_to_expected_peer(
    tmp_path: Path,
) -> None:
    owner = runtime(tmp_path)
    with owner:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
            backend.connect(str(owner.backend_socket))
            backend.sendall(record(BackendEvent.BEGIN, 1).encode())
            backend.sendall(record(BackendEvent.CONFIG, 2).encode())
            backend.sendall(record(BackendEvent.AUDIO, 3, frames=5_000).encode())
            _wait(lambda: owner.stats.accepted_backend_records == 3)
            generation = owner.session_readback
            assert generation.process_epoch == 10
            assert generation.session_generation == 1
            assert generation.queue_generation == 1
            assert generation.last_sequence == 3
            assert generation.active is True
            with socket.create_connection(("127.0.0.1", owner.bound_port)) as peer:
                peer.sendall(request(sequence=1))
                result = _receive_frame(peer)
                assert len(response_fields(result)[5]) == 8_192
                _wait(lambda: owner.stats.apserver_frames == 1)
                assert owner.stats.apserver_audio_bytes == 8_192
                assert owner.stats.hardware_validation == "NOT_RUN"
    assert not owner.backend_socket.exists()


def test_runtime_generation_changes_only_after_authenticated_bwap_begin(
    tmp_path: Path,
) -> None:
    owner = runtime(tmp_path)
    assert owner.session_readback.process_epoch is None
    with owner:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
            backend.connect(str(owner.backend_socket))
            backend.sendall(record(BackendEvent.BEGIN, 1, session=1).encode())
            _wait(lambda: owner.session_readback.session_generation == 1)
            first = owner.session_readback
            backend.sendall(record(BackendEvent.END, 2, session=1).encode())
            _wait(lambda: owner.session_readback.active is False)
            backend.sendall(record(BackendEvent.BEGIN, 3, session=2).encode())
            _wait(lambda: owner.session_readback.session_generation == 2)
            second = owner.session_readback
            assert (first.process_epoch, first.session_generation) == (10, 1)
            assert (second.process_epoch, second.session_generation) == (10, 2)
            assert second.active is True


def test_runtime_requires_same_uid_and_never_removes_existing_path(
    tmp_path: Path,
) -> None:
    with pytest.raises(TimedProviderRuntimeError, match="backend UID must match"):
        runtime(tmp_path, backend_uid=os.geteuid() + 1)

    path = tmp_path / "bwap.sock"
    path.write_text("owned by another component", encoding="utf-8")
    with pytest.raises(TimedProviderRuntimeError):
        runtime(tmp_path).start()
    assert path.read_text(encoding="utf-8") == "owned by another component"


def test_runtime_counts_stale_records_separately(tmp_path: Path) -> None:
    owner = runtime(tmp_path)
    with owner:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
            backend.connect(str(owner.backend_socket))
            backend.sendall(record(BackendEvent.BEGIN, 1).encode())
            backend.sendall(record(BackendEvent.CONFIG, 2).encode())
            backend.sendall(record(BackendEvent.CONFIG, 2).encode())
            _wait(lambda: owner.stats.stale_backend_records == 1)
            assert owner.stats.accepted_backend_records == 2
            assert owner.stats.rejected_backend_records == 0


def test_runtime_rejects_nonselected_numeric_peer(tmp_path: Path) -> None:
    owner = runtime(tmp_path)
    with owner:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as peer:
            peer.bind(("127.0.0.2", 0))
            peer.connect(("127.0.0.1", owner.bound_port))
            _wait(lambda: owner.stats.rejected_apserver_peers == 1)
            peer.settimeout(1)
            assert peer.recv(1) == b""
        assert owner.stats.apserver_connections == 0


def test_receiver_only_runtime_decodes_input_but_does_not_serve_audio(tmp_path: Path) -> None:
    owner = runtime(tmp_path, receiver_only=True)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        backend.sendall(record(BackendEvent.AUDIO, 2, frames=5_000).encode())
        _wait(lambda: owner.stats.accepted_backend_records == 2)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=1) as peer:
            assert peer.recv(1) == b""
        assert owner.session_readback.active is True
        assert owner.provider.stats.queued_pcm_bytes == 0
        assert owner.provider.stats.fatal_reason is None
        assert owner.stats.accepted_pcm_frames == 5_000
        assert owner.stats.output_enabled is False
        assert owner.stats.apserver_connections == owner.stats.apserver_audio_bytes == 0


def test_peak_classes_cover_both_channels_and_stop_at_exact_startup_boundary(tmp_path: Path) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    sample = record(BackendEvent.AUDIO, 2, frames=1)
    with owner._condition:
        owner._output = replace(owner._output, phase=TimedOutputPhase.RELEASED)
        for value, expected in (
            (0, "SILENCE_OR_DITHER"), (-1, "SILENCE_OR_DITHER"),
            (2, "BELOW_M60_DBFS"), (-32, "BELOW_M60_DBFS"),
            (-33, "M60_TO_M36_DBFS"), (519, "M60_TO_M36_DBFS"),
            (520, "M36_TO_M18_DBFS"), (-4125, "M36_TO_M18_DBFS"),
            (4126, "M18_TO_M6_DBFS"), (-16422, "M18_TO_M6_DBFS"),
            (16423, "AT_LEAST_M6_DBFS"), (-32768, "AT_LEAST_M6_DBFS"),
        ):
            owner._output = replace(owner._output, startup_pcm_frames=0, startup_pcm_band=None)
            owner._observe_startup_locked(replace(sample, payload=struct.pack("<hh", 0, value)))
            assert owner._output.startup_pcm_band == expected
        owner._output = replace(owner._output, startup_pcm_frames=132299, startup_pcm_band="BELOW_M60_DBFS")
        owner._observe_startup_locked(replace(sample, frame_count=2, payload=struct.pack("<4h", -33, 0, 0, 32767)))
        owner._observe_startup_locked(sample)
        assert owner._output.startup_pcm_band == "M60_TO_M36_DBFS"
        assert owner._output.startup_pcm_frames == 132300


def test_unguarded_runtime_cannot_serve_non_loopback(tmp_path: Path) -> None:
    with pytest.raises(TimedProviderRuntimeError, match="loopback-only"):
        runtime(tmp_path, provider_host="192.0.2.42")


def test_guarded_output_requires_silent_samples_then_releases_only_fresh_pcm(
    tmp_path: Path,
) -> None:
    owner = runtime(tmp_path, guarded_output=True, receiver_only=True)
    generation = TimedOutputGeneration(10, 1)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        backend.sendall(record(BackendEvent.AUDIO, 2, frames=128, fill=0xAB).encode())
        _wait(lambda: owner.stats.accepted_backend_records == 2)
        assert owner.output_readback.phase is TimedOutputPhase.WAITING
        assert owner.provider.stats.queued_pcm_bytes == 0
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=1) as peer:
            assert peer.recv(1) == b""
        with pytest.raises(TimedProviderRuntimeError):
            owner.hold_output(TimedOutputGeneration(10, 2))
        with pytest.raises(TimedProviderRuntimeError, match="deadline"):
            owner.hold_output(generation, not_after_monotonic_ns=time.monotonic_ns() - 1)
        assert owner.hold_output(generation).phase is TimedOutputPhase.HELD
        assert not owner.stats.output_enabled
        with pytest.raises(TimedProviderRuntimeError):
            owner.release_output(generation)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=1) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            backend.sendall(record(BackendEvent.AUDIO, 3, frames=128, fill=0xCD).encode())
            peer.sendall(request(sequence=1, count=30))
            first = response_fields(_receive_frame(peer))[5]
            assert isinstance(first, bytes) and len(first) == 30
            with pytest.raises(TimedProviderRuntimeError):
                owner.release_output(generation)
            peer.sendall(request(sequence=2, offset=len(first)))
            rest = response_fields(_receive_frame(peer))[5]
            assert isinstance(rest, bytes)
            silent = AprtPacket.decode(first + rest)
            assert silent.payload.startswith(b"RIFF")
            assert silent.payload[44:] == bytes(128 * 4)
            _wait(lambda: owner.output_readback.has_silent_pull)
            assert owner.output_readback.generation == generation
            with pytest.raises(TimedProviderRuntimeError):
                owner.release_output(TimedOutputGeneration(10, 2))
            with pytest.raises(TimedProviderRuntimeError, match="deadline"):
                owner.release_output(generation, not_after_monotonic_ns=time.monotonic_ns() - 1)
            assert owner.output_readback.phase is TimedOutputPhase.HELD
            released = owner.release_output(generation)
            assert released.phase is TimedOutputPhase.RELEASED
            assert released.startup_pcm_band is None and released.startup_pcm_frames == 0
            assert owner.stats.output_enabled
            with pytest.raises(TimedProviderRuntimeError, match="deadline"):
                owner.renew_output(generation, not_after_monotonic_ns=time.monotonic_ns() - 1)
            assert owner.output_readback.expires_monotonic_ns == released.expires_monotonic_ns
            renewed = owner.renew_output(generation)
            assert renewed.expires_monotonic_ns >= released.expires_monotonic_ns
            audio = record(BackendEvent.AUDIO, 4, frames=128, fill=0xEF)
            backend.sendall(audio.encode())
            _wait(lambda: owner.output_readback.startup_pcm_frames == 128)
            # Accepted producer data is *not* an APServer pull. A timestamp,
            # APRT prefix and single dangling S16LE byte are not signal either.
            assert owner.output_readback.first_pcm_sent_ms is None
            offset = len(first) + len(rest)
            peer.sendall(request(sequence=3, offset=offset, count=APRT_HEADER_BYTES + 1))
            prefix = response_fields(_receive_frame(peer))[5]
            assert isinstance(prefix, bytes)
            assert owner.output_readback.first_signal_sent_ms is None
            peer.sendall(request(sequence=4, offset=offset + len(prefix)))
            suffix = response_fields(_receive_frame(peer))[5]
            assert isinstance(suffix, bytes)
            played = prefix + suffix
            assert AprtPacket.decode(played).payload == audio.payload
            _wait(lambda: owner.output_readback.first_signal_sent_ms is not None)
            observed = owner.output_readback
            assert observed.first_pcm_sent_ms is not None and observed.first_signal_sent_ms is not None
            assert 0 <= observed.first_pcm_sent_ms <= observed.first_signal_sent_ms
            # 0xEFEF signed is -4113, just below the -18 dBFS boundary.
            assert owner.output_readback.startup_pcm_band == "M36_TO_M18_DBFS"
            assert owner.output_readback.startup_pcm_frames == 128
            assert owner.close_output().close_reason == "OWNER_CLOSED"
            assert peer.recv(1) == b""

        assert owner.output_readback.phase is TimedOutputPhase.CLOSED
        assert not owner.stats.output_enabled
        assert owner.provider.stats.queued_pcm_bytes == 0
        with pytest.raises(TimedProviderRuntimeError):
            owner.hold_output(generation)
        with pytest.raises(TimedProviderRuntimeError):
            owner.renew_output(generation)


@pytest.mark.parametrize("cut", [0, 79])
def test_guarded_release_skips_unsent_held_silence_but_completes_the_open_packet(
    tmp_path: Path, cut: int,
) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    clock = Clock()
    owner.provider.presentation_now_ns = clock
    owner.provider.presentation_lead_ns = 0
    generation = TimedOutputGeneration(10, 1)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.session_readback.active)
        owner.hold_output(generation)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=1) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            backend.sendall(record(BackendEvent.AUDIO, 2, frames=128).encode())
            peer.sendall(request(sequence=1))
            proof = response_fields(_receive_frame(peer))[5]
            assert isinstance(proof, bytes)
            _wait(lambda: owner.output_readback.has_silent_pull)

            # Include both serialized silence and a block not due until much later.
            for sequence in (3, 4):
                backend.sendall(record(BackendEvent.AUDIO, sequence, frames=128).encode())
            backend.sendall(record(
                BackendEvent.AUDIO, 5, frames=128, playtime=clock.value + 1_000_000_000
            ).encode())
            _wait(lambda: owner.stats.accepted_backend_records == 5)
            prefix = b""
            if cut:
                peer.sendall(request(sequence=2, offset=len(proof), count=cut))
                part = response_fields(_receive_frame(peer))[5]
                assert isinstance(part, bytes) and len(part) == cut
                prefix = part
            with pytest.raises(TimedProviderRuntimeError, match="deadline"):
                owner.release_output(generation, not_after_monotonic_ns=time.monotonic_ns() - 1)
            assert owner.provider.stats.queued_pcm_bytes == 512
            owner.release_output(generation)
            assert owner.provider.stats.queued_pcm_bytes == 0
            fresh = record(BackendEvent.AUDIO, 6, frames=128, fill=0x5C)
            backend.sendall(fresh.encode())
            _wait(lambda: owner.stats.accepted_backend_records == 6)
            peer.sendall(request(sequence=3 if cut else 2, offset=len(proof) + cut))
            data = response_fields(_receive_frame(peer))[5]
            assert isinstance(data, bytes)
            if cut:
                end = 30 + 512 - cut
                assert AprtPacket.decode(prefix + data[:end]).payload == bytes(512)
                data = data[end:]
            packet = AprtPacket.decode(data)
            assert packet.payload == fresh.payload
            assert packet.discontinuity == 1


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("expiry", "OWNER_LEASE_EXPIRED"),
        ("producer_eof", "PRODUCER_GENERATION_ENDED"),
        ("invalid_record", "PRODUCER_GENERATION_ENDED"),
        ("producer_end", "PRODUCER_END_RECEIVED"),
        ("next_generation", "PRODUCER_GENERATION_ENDED"),
        ("consumer_eof", "APSERVER_DISCONNECTED"),
        ("pull_timeout", "APSERVER_PULL_TIMEOUT"),
        ("provider_fault", "PROVIDER_FAILED"),
        ("paused_overflow", "PROVIDER_FAILED"),
        ("pending_overflow", "PROVIDER_FAILED"),
    ],
)
def test_guarded_output_closes_after_losing_authority(
    tmp_path: Path, failure: str, reason: str,
) -> None:
    owner = runtime(tmp_path, guarded_output=True, owner_lease_seconds=1.0,
                    producer_wait_seconds=0.15 if failure == "pull_timeout" else 1.0)
    if failure in {"provider_fault", "paused_overflow"}:
        owner.provider.maximum_connection_bytes = 16_384
    elif failure == "pending_overflow":
        owner.provider.maximum_preroll_bytes = 16_384
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.stats.accepted_backend_records == 1)
        owner.hold_output(TimedOutputGeneration(10, 1))
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=2) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            backend.sendall(record(BackendEvent.AUDIO, 2, frames=128).encode())
            peer.sendall(request(sequence=1))
            _receive_frame(peer)
            _wait(lambda: owner.output_readback.has_silent_pull)
            owner.release_output(TimedOutputGeneration(10, 1))
            if failure == "producer_eof":
                backend.close()
            elif failure == "invalid_record":
                backend.sendall(b"bad BWAP record")
                _wait(lambda: owner.stats.rejected_backend_records == 1)
            elif failure == "producer_end":
                backend.sendall(record(BackendEvent.END, 3).encode())
            elif failure == "next_generation":
                backend.sendall(record(BackendEvent.BEGIN, 3, session=2).encode())
            elif failure == "consumer_eof":
                peer.close()
            elif failure == "pull_timeout":
                # The peer did not disconnect: it is waiting with a valid
                # pull, but the timed source hasn't supplied enough data.
                backend.sendall(record(BackendEvent.AUDIO, 3, frames=128).encode())
                peer.sendall(request(sequence=2, offset=None, minimum=8192))
            elif failure == "paused_overflow":
                backend.sendall(record(BackendEvent.PAUSE, 3, queue=2).encode())
                _wait(lambda: owner.session_readback.queue_generation == 2)
                peer.sendall(request(sequence=2, offset=None, count=16_384, minimum=16_384))
            elif failure in {"provider_fault", "pending_overflow"}:
                backend.sendall(record(BackendEvent.AUDIO, 3, frames=5_000).encode())
            if failure != "consumer_eof":
                # The connection closes even without another API/status call.
                assert peer.recv(1) == b""
            _wait(lambda: owner.output_readback.phase is TimedOutputPhase.CLOSED)
            assert owner.output_readback.close_reason == reason
            assert owner.output_readback.provider_failure == {
                "provider_fault": "APSERVER_BUFFER_FULL", "paused_overflow": "APSERVER_BUFFER_FULL",
                "pending_overflow": "PRODUCER_BUFFER_FULL",
            }.get(failure)
            assert owner.provider.stats.queued_pcm_bytes == 0
            assert not owner.stats.output_enabled
            with pytest.raises(TimedProviderRuntimeError):
                owner.hold_output(TimedOutputGeneration(10, 2))
        # A later socket close after END, a superseding BEGIN or another
        # terminal event must not be attributed to the old output.
        backend.close()
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as next_peer:
            next_peer.connect(str(owner.backend_socket))
            _wait(lambda: owner.stats.backend_connections == 2)
            assert owner.stats.guarded_backend_eof_count == int(failure == "producer_eof")


@pytest.mark.parametrize("stop", ["producer", "producer_eof", "owner", "peer"])
def test_guarded_end_inside_a_pull_does_not_mask_peer_truncation(
    tmp_path: Path, stop: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    reading_body = threading.Event()
    original = owner._read_exact

    def split(transport: socket.socket, size: int) -> bytes | None:
        if size > 4:
            reading_body.set()
        return original(transport, size)

    monkeypatch.setattr(owner, "_read_exact", split)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.stats.accepted_backend_records == 1)
        generation = TimedOutputGeneration(10, 1)
        owner.hold_output(generation)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=2) as peer:
            peer.sendall(request(sequence=1)[:5])
            assert reading_body.wait(1)
            if stop == "producer":
                backend.sendall(record(BackendEvent.END, 2).encode())
            elif stop == "producer_eof":
                backend.close()
            elif stop == "owner":
                owner.close_output()
            else:
                peer.shutdown(socket.SHUT_WR)
            _wait(lambda: owner.output_readback.phase is TimedOutputPhase.CLOSED)
            _wait(lambda: owner._output_transport is None)
            assert owner.output_readback.close_reason == {
                "producer": "PRODUCER_END_RECEIVED", "producer_eof": "PRODUCER_GENERATION_ENDED",
                "owner": "OWNER_CLOSED", "peer": "APSERVER_DISCONNECTED",
            }[stop]
            # A truncated pull can record a secondary error after a producer
            # EOF while HELD. It must not erase the producer-side evidence.
            assert owner.stats.last_error == (
                "APSERVER_CONNECTION_FAILED" if stop in {"producer_eof", "peer"} else None
            )
            assert owner.stats.guarded_backend_eof_count == int(stop == "producer_eof")
            assert not owner.stats.output_enabled


@pytest.mark.parametrize("event", [BackendEvent.FLUSH, BackendEvent.PAUSE])
def test_guarded_pull_and_first_send_are_atomic_against_queue_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, event: BackendEvent,
) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    generation = TimedOutputGeneration(10, 1)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.session_readback.active)
        owner.hold_output(generation)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=2) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            backend.sendall(record(BackendEvent.AUDIO, 2, frames=128).encode())
            peer.sendall(request(sequence=1))
            _receive_frame(peer)
            _wait(lambda: owner.output_readback.has_silent_pull)
            owner.release_output(generation)
            original = owner._send_guarded

            def crossing(sock: socket.socket, payload: PreparedPull, queue: int | None) -> bool | None:
                # Inject the control just after the provider reserved the
                # cursor. It cannot overtake the first nonblocking send.
                if queue == 1:
                    backend.sendall(record(event, 4, queue=2).encode())
                    deadline = time.monotonic() + .15
                    while owner.stats.accepted_backend_records < 4 and time.monotonic() < deadline:
                        time.sleep(.002)
                return original(sock, payload, queue)

            monkeypatch.setattr(owner, "_send_guarded", crossing)
            backend.sendall(record(BackendEvent.AUDIO, 3, frames=128, fill=9).encode())
            peer.sendall(request(sequence=2, offset=None))
            _receive_frame(peer)
            _wait(lambda: owner.session_readback.queue_generation == 2)
            if event == BackendEvent.FLUSH:
                backend.sendall(record(BackendEvent.AUDIO, 5, queue=2, frames=128, fill=12).encode())
            peer.sendall(request(sequence=3, offset=None))
            packet = AprtPacket.decode(response_fields(_receive_frame(peer))[5])
            assert packet.payload == bytes([12 if event == BackendEvent.FLUSH else 0]) * len(packet.payload)
            assert owner.output_readback.phase is TimedOutputPhase.RELEASED


def _blocked_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, cut: int,
    change: Callable[[TimedProviderRuntime, Callable[[TimedAudioRecord], None]], None],
    released: bool = False, partial: int = 0, radio_volume: bool = False,
) -> tuple[TimedProviderRuntime, list[bytes]]:
    """No sockets: inject a state transition exactly where Condition.wait yields."""
    owner = runtime(tmp_path, guarded_output=True, radio_volume=radio_volume)
    generation = TimedOutputGeneration(10, 1)

    def feed(value: TimedAudioRecord) -> None:
        packets = iter([value.encode(), b""])

        class Backend:
            def settimeout(self, _timeout):
                pass

            def recvmsg(self, _size):
                return next(packets), (), 0, None

        owner._serve_backend(Backend())

    feed(record(BackendEvent.BEGIN, 1))
    monkeypatch.setattr(owner, "_started", True)
    owner.hold_output(generation)
    sent: list[bytes] = []
    blocked = False
    requests = [request(sequence=1, count=cut)] if cut else []
    requests.append(request(sequence=len(requests) + 1, offset=cut, minimum=587 - cut if cut else 1))
    incoming = bytearray(b"".join(requests))

    class Peer:
        def settimeout(self, _timeout):
            pass

        def setblocking(self, _blocking):
            pass

        def shutdown(self, _direction):
            pass

        def recv(self, count):
            if released and sent and owner.output_readback.phase is TimedOutputPhase.HELD:
                owner.release_output(generation)
                feed(record(BackendEvent.AUDIO, 3, frames=128, fill=42))
            data = bytes(incoming[:count])
            del incoming[:count]
            return data

        def send(self, data):
            nonlocal blocked
            if not blocked and (not cut or sent):
                if partial and len(sent) == int(bool(cut)):
                    sent.append(bytes(data[:partial]))
                    return partial
                blocked = True
                raise BlockingIOError()
            sent.append(bytes(data))
            return len(data)

    def wait(*, timeout: float) -> None:
        assert blocked and timeout > 0
        change(owner, feed)

    peer = Peer()
    monkeypatch.setattr(owner, "_output_transport", peer)
    monkeypatch.setattr(owner._condition, "wait", wait)
    feed(record(BackendEvent.AUDIO, 2, frames=128))
    if not released:
        feed(record(BackendEvent.AUDIO, 3, frames=128))
    owner._serve_apserver(peer)
    assert blocked
    return owner, sent


@pytest.mark.parametrize("event", [BackendEvent.FLUSH, BackendEvent.PAUSE])
@pytest.mark.parametrize("cut", [0, 29, 73, 79, 586])
def test_unsent_reply_can_follow_a_queue_change_without_advancing_the_pull(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: int, event: BackendEvent,
) -> None:
    def update(owner, feed):
        feed(record(event, 4, queue=2))
        if event == BackendEvent.FLUSH:
            feed(record(BackendEvent.AUDIO, 5, queue=2, frames=128, fill=12))

    owner, sent = _blocked_reply(tmp_path, monkeypatch, cut=cut, change=update)
    assert owner.output_readback.phase is TimedOutputPhase.HELD
    assert [BoseEnvelope.decode(frame).sequence for frame in sent] == ([1, 2] if cut else [1])
    wire = b"".join(response_fields(frame)[5] for frame in sent)
    if cut:
        assert AprtPacket.decode(wire[:586]).payload[44:] == bytes(512)
        wire = wire[586:]
    packet = AprtPacket.decode(wire)
    assert packet.discontinuity == 1
    assert packet.payload[0 if cut else 44:] == bytes(512 if event == BackendEvent.FLUSH else 3528)
    assert owner.output_readback.has_silent_pull is (event == BackendEvent.FLUSH)


@pytest.mark.parametrize("released", [False, True])
def test_unsent_reply_drops_held_silence_on_release_or_old_pcm_on_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, released: bool,
) -> None:
    def update(owner, feed):
        if released:
            feed(record(BackendEvent.FLUSH, 4, queue=2))
        else:
            owner.release_output(TimedOutputGeneration(10, 1))
        feed(record(BackendEvent.AUDIO, 5, queue=2 if released else 1, frames=128, fill=12))

    owner, sent = _blocked_reply(tmp_path, monkeypatch, cut=586, change=update, released=released)
    assert owner.output_readback.phase is TimedOutputPhase.RELEASED
    assert len(sent) == 2 and BoseEnvelope.decode(sent[1]).sequence == 2
    assert AprtPacket.decode(response_fields(sent[1])[5]).payload == bytes([12]) * 512


def test_unsent_reply_with_unchanged_fifo_keeps_the_same_sequence_and_samples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, sent = _blocked_reply(tmp_path, monkeypatch, cut=586, change=lambda *_: None, released=True)
    assert owner.output_readback.phase is TimedOutputPhase.RELEASED
    assert owner.stats.apserver_frames == len(sent) == 2
    assert BoseEnvelope.decode(sent[1]).sequence == 2
    assert AprtPacket.decode(response_fields(sent[1])[5]).payload == bytes([42]) * 512


@pytest.mark.parametrize("reason,partial", [
    ("OWNER_CLOSED", 0), ("OWNER_LEASE_EXPIRED", 0), ("PRODUCER_GENERATION_ENDED", 0),
    ("APSERVER_SEND_TIMEOUT", 0),
    ("APSERVER_QUEUE_CHANGED_DURING_PULL", 1), ("APSERVER_QUEUE_CHANGED_DURING_PULL", 4),
])
def test_backpressure_never_replays_a_partial_reply_or_revives_lost_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str, partial: int,
) -> None:
    def update(owner, feed):
        if reason == "OWNER_CLOSED":
            owner.close_output()
        elif reason == "OWNER_LEASE_EXPIRED":
            owner._output = replace(owner._output, expires_monotonic_ns=0)
        elif reason == "PRODUCER_GENERATION_ENDED":
            feed(record(BackendEvent.BEGIN, 1, session=2))
        elif reason == "APSERVER_SEND_TIMEOUT":
            # Move past the one-second request deadline, not the three-second
            # owner lease. A new peek cannot buy a fresh send window.
            future = time.monotonic_ns() + 1_500_000_000
            monkeypatch.setattr(timed_provider_runtime, "time", SimpleNamespace(
                monotonic=lambda: future / 1e9, monotonic_ns=lambda: future,
            ))
        else:
            feed(record(BackendEvent.FLUSH, 4, queue=2))

    owner, sent = _blocked_reply(tmp_path, monkeypatch, cut=586, change=update, released=True, partial=partial)
    assert owner.output_readback.close_reason == reason
    assert owner.stats.apserver_frames == 1
    assert sum(map(len, sent[1:])) == partial
    assert owner.output_readback.first_pcm_sent_ms is None
    assert owner.output_readback.first_signal_sent_ms is None


def test_blocked_partial_reply_cannot_outlive_a_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = runtime(tmp_path, guarded_output=True, producer_wait_seconds=1)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.session_readback.active)
        owner.hold_output(TimedOutputGeneration(10, 1))
        original = socket.socket.send
        blocked = threading.Event()
        sent = []

        def partial(sock, data, *args):
            if sock is not owner._output_transport:
                return original(sock, data, *args)
            if not sent:
                sent.append(bytes(data[:4]))
                return original(sock, data[:4])
            blocked.set()
            raise BlockingIOError()

        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=2) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            monkeypatch.setattr(socket.socket, "send", partial)
            backend.sendall(record(BackendEvent.AUDIO, 2, frames=128).encode())
            peer.sendall(request(sequence=1))
            assert blocked.wait(1)
            backend.sendall(record(BackendEvent.FLUSH, 3, queue=2).encode())
            _wait(lambda: owner.output_readback.phase is TimedOutputPhase.CLOSED)
            assert owner.output_readback.close_reason == "APSERVER_QUEUE_CHANGED_DURING_PULL"
            assert peer.recv(4, socket.MSG_WAITALL) == sent[0] and not peer.recv(1)
            assert not owner.output_readback.has_silent_pull


def test_guarded_output_requires_fresh_silent_pull_after_flush(tmp_path: Path) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    generation = TimedOutputGeneration(10, 1)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.session_readback.active)
        owner.hold_output(generation)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=1) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            backend.sendall(record(BackendEvent.AUDIO, 2, frames=128).encode())
            peer.sendall(request(sequence=1))
            first = response_fields(_receive_frame(peer))[5]
            assert isinstance(first, bytes)
            _wait(lambda: owner.output_readback.has_silent_pull)
            backend.sendall(record(BackendEvent.FLUSH, 3, queue=2).encode())
            _wait(lambda: owner.session_readback.queue_generation == 2)
            assert not owner.output_readback.has_silent_pull
            with pytest.raises(TimedProviderRuntimeError):
                owner.release_output(generation)
            stale = record(BackendEvent.AUDIO, 4, queue=1, frames=128, fill=0xBC)
            fresh = record(BackendEvent.AUDIO, 5, queue=2, frames=128, fill=0xFE)
            backend.sendall(stale.encode())
            backend.sendall(fresh.encode())
            peer.sendall(request(sequence=2, offset=len(first)))
            second = response_fields(_receive_frame(peer))[5]
            assert isinstance(second, bytes)
            after_flush = AprtPacket.decode(second)
            assert after_flush.discontinuity == 1
            assert after_flush.payload == bytes(len(fresh.payload))
            _wait(lambda: owner.output_readback.has_silent_pull)
            assert owner.stats.stale_backend_records == 1
            assert owner.release_output(generation).phase is TimedOutputPhase.RELEASED
            backend.sendall(record(BackendEvent.FLUSH, 6, queue=3).encode())
            _wait(lambda: owner.session_readback.queue_generation == 3)
            backend.sendall(record(BackendEvent.END, 7, queue=2).encode())
            _wait(lambda: owner.stats.stale_backend_records == 2)
            assert owner.output_readback.phase is TimedOutputPhase.RELEASED
            assert owner.output_readback.close_reason is None


def test_guarded_output_paces_long_native_pause_without_granting_audibility(tmp_path: Path) -> None:
    owner = runtime(tmp_path, guarded_output=True, producer_wait_seconds=0.1)
    generation = TimedOutputGeneration(10, 1)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.session_readback.active)
        owner.hold_output(generation)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=1) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            backend.sendall(record(BackendEvent.PAUSE, 2, queue=2).encode())
            _wait(lambda: owner.session_readback.queue_generation == 2)
            offset = 0
            for sequence in range(1, 10):
                # Nine 20-ms packets cannot fit in the 100-ms ordinary producer window.
                peer.sendall(request(sequence=sequence, offset=offset, minimum=3_500))
                data = response_fields(_receive_frame(peer))[5]
                assert isinstance(data, bytes)
                pcm = AprtPacket.decode(data).payload[44 if sequence == 1 else 0:]
                assert pcm == bytes(882 * 4)
                offset += len(data)
            assert not owner.output_readback.has_silent_pull
            with pytest.raises(TimedProviderRuntimeError, match="requires a held silent pull"):
                owner.release_output(generation)

            backend.sendall(record(BackendEvent.RESUME, 3, queue=3).encode())
            backend.sendall(record(BackendEvent.AUDIO, 4, queue=3, frames=128).encode())
            peer.sendall(request(sequence=10, offset=offset))
            fresh = response_fields(_receive_frame(peer))[5]
            assert isinstance(fresh, bytes)
            assert AprtPacket.decode(fresh).discontinuity == 1
            _wait(lambda: owner.output_readback.has_silent_pull)
            assert owner.release_output(generation).phase is TimedOutputPhase.RELEASED


def test_pause_silence_and_rejected_resume_audio_are_not_startup_measurements(tmp_path: Path) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    generation = TimedOutputGeneration(10, 1)
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: owner.session_readback.active)
        owner.hold_output(generation)
        with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=2) as peer:
            _wait(lambda: owner.stats.apserver_connections == 1)
            backend.sendall(record(BackendEvent.AUDIO, 2, frames=128).encode())
            peer.sendall(request(sequence=1))
            _receive_frame(peer)
            _wait(lambda: owner.output_readback.has_silent_pull)
            owner.release_output(generation)

            backend.sendall(record(BackendEvent.PAUSE, 3, queue=2).encode())
            backend.sendall(record(BackendEvent.AUDIO, 4, queue=2, frames=128, fill=0x70).encode())
            _wait(lambda: owner.session_readback.last_sequence == 4)
            peer.sendall(request(sequence=2, offset=None))
            assert AprtPacket.decode(response_fields(_receive_frame(peer))[5]).payload == bytes(882 * 4)
            backend.sendall(record(BackendEvent.RESUME, 5, queue=3).encode())
            late = record(BackendEvent.AUDIO, 6, queue=3, frames=128, fill=0x70)
            backend.sendall(replace(late, flags=AudioFlags.SYNTHETIC_UNTIMED).encode())
            _wait(lambda: owner.session_readback.last_sequence == 6)
            assert owner.output_readback.startup_pcm_frames == 0
            assert owner.output_readback.startup_pcm_band is None
            assert owner.output_readback.first_pcm_sent_ms is None
            assert owner.output_readback.first_signal_sent_ms is None

            fresh = record(BackendEvent.AUDIO, 7, queue=3, frames=128, fill=1)
            backend.sendall(fresh.encode())
            peer.sendall(request(sequence=3, offset=None))
            assert AprtPacket.decode(response_fields(_receive_frame(peer))[5]).payload == fresh.payload
            _wait(lambda: owner.output_readback.first_signal_sent_ms is not None)
            assert owner.output_readback.startup_pcm_band == "M60_TO_M36_DBFS"
            assert owner.output_readback.startup_pcm_frames == 128


def test_constructing_provider_and_runtime_performs_no_io(tmp_path: Path) -> None:
    owner = runtime(tmp_path)
    assert not owner.backend_socket.exists()
    with pytest.raises(TimedProviderRuntimeError):
        _ = owner.bound_port


def test_partial_thread_start_failure_rolls_back_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = runtime(tmp_path)
    real_start = threading.Thread.start
    starts = 0

    def fail_second_start(thread: threading.Thread) -> None:
        nonlocal starts
        starts += 1
        if starts == 2:
            raise RuntimeError("injected thread start failure")
        real_start(thread)

    monkeypatch.setattr(threading.Thread, "start", fail_second_start)
    with pytest.raises(RuntimeError, match="injected thread start failure"):
        owner.start()
    assert not owner.backend_socket.exists()
    assert all(not thread.is_alive() for thread in owner._threads)
    with pytest.raises(TimedProviderRuntimeError):
        _ = owner.bound_port


def test_malformed_allowed_peer_does_not_kill_accept_loop(tmp_path: Path) -> None:
    owner = runtime(tmp_path)
    with owner:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
            backend.connect(str(owner.backend_socket))
            backend.sendall(record(BackendEvent.BEGIN, 1).encode())
            backend.sendall(record(BackendEvent.CONFIG, 2).encode())
            _wait(lambda: owner.stats.accepted_backend_records == 2)

            malformed_contents = (
                bytes_field(1, b"not-a-number")
                + field(5, 1)
                + field(6, 0)
            )
            malformed = BoseEnvelope(
                message_type=2,
                message_id=AIRPLAY_AUDIO_MESSAGE_ID,
                contents=malformed_contents,
                sequence=1,
                type_name="AudioServerMsgAcceptAudioDataRequest",
            ).encode()
            with socket.create_connection(("127.0.0.1", owner.bound_port)) as peer:
                peer.sendall(malformed)
                peer.settimeout(1)
                assert peer.recv(1) == b""
            _wait(lambda: owner.stats.last_error == "APSERVER_CONNECTION_FAILED")

            backend.sendall(record(BackendEvent.AUDIO, 3, frames=5_000).encode())
            _wait(lambda: owner.stats.accepted_backend_records == 3)
            with socket.create_connection(("127.0.0.1", owner.bound_port)) as peer:
                peer.sendall(request(sequence=1))
                assert len(response_fields(_receive_frame(peer))[5]) == 8_192


def test_unexpected_peer_handler_error_is_contained(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = runtime(tmp_path)
    original_prepare = owner.provider.prepare_frame
    fail_once = True

    def injected_prepare(*args: object, **kwargs: object) -> object:
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise ValueError("injected unexpected parser failure")
        return original_prepare(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(owner.provider, "prepare_frame", injected_prepare)
    with owner:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
            backend.connect(str(owner.backend_socket))
            backend.sendall(record(BackendEvent.BEGIN, 1).encode())
            backend.sendall(record(BackendEvent.CONFIG, 2).encode())
            _wait(lambda: owner.stats.accepted_backend_records == 2)

            with socket.create_connection(("127.0.0.1", owner.bound_port)) as peer:
                peer.sendall(request(sequence=1))
                peer.settimeout(1)
                assert peer.recv(1) == b""
            _wait(lambda: owner.stats.last_error == "APSERVER_CONNECTION_UNEXPECTED")

            backend.sendall(record(BackendEvent.AUDIO, 3, frames=5_000).encode())
            _wait(lambda: owner.stats.accepted_backend_records == 3)
            with socket.create_connection(("127.0.0.1", owner.bound_port)) as peer:
                peer.sendall(request(sequence=1))
                assert len(response_fields(_receive_frame(peer))[5]) == 8_192


def test_close_interrupts_a_continuously_dripping_allowed_peer(
    tmp_path: Path,
) -> None:
    owner = runtime(tmp_path)
    owner.start()
    backend = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    backend.connect(str(owner.backend_socket))
    backend.sendall(record(BackendEvent.BEGIN, 1).encode())
    backend.sendall(record(BackendEvent.CONFIG, 2).encode())
    _wait(lambda: owner.stats.accepted_backend_records == 2)
    peer = socket.create_connection(("127.0.0.1", owner.bound_port))
    stop_writer = threading.Event()
    writer: threading.Thread | None = None
    try:
        _wait(lambda: owner.stats.apserver_connections == 1)
        # A complete maximum-size header followed by a byte stream prevents a
        # timeout-only shutdown implementation from observing the stop event.
        peer.sendall(struct.pack(">I", 1_000_000) + b"x")

        def drip() -> None:
            while not stop_writer.is_set():
                try:
                    peer.sendall(b"x")
                except OSError:
                    return
                time.sleep(0.005)

        writer = threading.Thread(target=drip, daemon=True)
        writer.start()
        started_at = time.monotonic()
        owner.close()
        assert time.monotonic() - started_at < 1.5
        assert all(not thread.is_alive() for thread in owner._threads)
    finally:
        stop_writer.set()
        peer.close()
        backend.close()
        if writer is not None:
            writer.join(timeout=1)
        owner.close()


def test_close_interrupts_idle_peer_and_runtime_cannot_restart(tmp_path: Path) -> None:
    owner = runtime(tmp_path)
    owner.start()
    backend = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    peer: socket.socket | None = None
    try:
        backend.connect(str(owner.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        backend.sendall(record(BackendEvent.CONFIG, 2).encode())
        _wait(lambda: owner.stats.accepted_backend_records == 2)
        peer = socket.create_connection(("127.0.0.1", owner.bound_port))
        _wait(lambda: owner.stats.apserver_connections == 1)
        started = time.monotonic()
        owner.close()
        assert time.monotonic() - started < 1.5
        assert all(not thread.is_alive() for thread in owner._threads)
        with pytest.raises(TimedProviderRuntimeError):
            owner.start()
    finally:
        backend.close()
        if peer is not None:
            peer.close()
        owner.close()
