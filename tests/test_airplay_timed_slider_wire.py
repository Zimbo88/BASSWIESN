"""Private native volume packets through an actual loopback APServer pull."""

import os
import socket
import struct
import time

import pytest

from basswiesn.app.services.airplay_bridge.timed_lab_control import (
    TimedLabControl, TimedLabControlError, timed_control_request,
)
from basswiesn.app.services.airplay_bridge.timed_provider_contract import (
    AprtPacket, BackendEvent, MUTED_MICRODB, TimedProviderContractError, TimedSlider,
)
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
    TimedOutputGeneration, TimedProviderRuntimeError,
)
from test_airplay_timed_first_title import _BEGIN, _CONFIG, _feed, _title
from test_airplay_timed_provider_500 import _blocked_reply, _receive_frame, _wait, record, request, response_fields, runtime

pytestmark = pytest.mark.unit
GEN = TimedOutputGeneration(10, 1)
BASE = -15_000_000


def slider(seq=1, value=BASE, *, epoch=10, generation=1, instance=b"sound-big", anchor=BASE):
    return struct.pack(">4sBQQQiiB", b"BWVL", 1, epoch, generation, seq, anchor, value, len(instance)) + instance


@pytest.mark.parametrize("packet", [
    slider()[:-1], slider() + b"\x00", slider(0), slider(1, -6), slider(2, 1), slider(2, -30_000_001),
    slider(3, -3000, anchor=MUTED_MICRODB), slider(instance=b"next"), slider(epoch=11), slider(generation=2),
])
def test_packet_strictly_bound(packet):
    with pytest.raises(TimedProviderContractError):
        TimedSlider.decode(packet, instance="sound-big", epoch=10, generation=1)


def test_slider_must_follow_local_begin_and_config(tmp_path):
    with pytest.raises(TimedProviderRuntimeError):
        runtime(tmp_path, radio_volume=True)
    with pytest.raises(TimedProviderContractError):
        _feed(runtime(tmp_path, guarded_output=True), _BEGIN, _CONFIG, slider())
    owner = runtime(tmp_path, guarded_output=True, radio_volume=True)
    _feed(owner, _BEGIN, _CONFIG)
    with pytest.raises(TimedProviderContractError):
        _feed(owner, slider())
    with pytest.raises(TimedProviderContractError):
        _feed(owner, _BEGIN, slider())
    with pytest.raises(TimedProviderContractError):
        _feed(owner, _BEGIN, _CONFIG, slider(), slider(2, -10, anchor=-6000))


@pytest.mark.parametrize("cut", [1, 21, 100])
def test_wire_remainder_replaced_even_when_mute_and_resume_race_in_one_wait(tmp_path, monkeypatch, cut):
    def update(owner, _feed_audio):
        owner._accept_slider(slider(2, MUTED_MICRODB), GEN)
        owner._accept_slider(slider(3), GEN)
        assert not owner.volume_observation(
            GEN, resume_sequence=3, not_after_monotonic_ns=time.monotonic_ns() + 500_000_000,
        )["blocked"]

    owner, sent = _blocked_reply(tmp_path, monkeypatch, cut=586, partial=cut,
                                 released=True, radio_volume=True, change=update)
    assert len(sent) == 3 and len(sent[1]) == cut
    packet = AprtPacket.decode(response_fields(sent[1] + sent[2])[5])
    assert len(packet.payload) == 512
    assert packet.payload[-400:] == bytes(400)
    if cut == 100:
        assert packet.payload[:20] == bytes([42]) * 20
    assert owner.output_readback.first_signal_sent_ms is None


@pytest.fixture
def feedback_session(tmp_path):
    owner = runtime(tmp_path, guarded_output=True, radio_volume=True, owner_lease_seconds=5)
    control = TimedLabControl(
        tmp_path / "c.sock", owner_digest="1" * 64, deployment_digest="2" * 64,
        uid=os.geteuid(), runtimes={"sound-big": owner},
    )

    def report(**extra):
        fields = dict(instance="sound-big", owner="1" * 64, epoch=10, generation=1,
                      operation="volume_feedback", sequence=1, level=22,
                      not_after_monotonic_ns=time.monotonic_ns() + 500_000_000)
        reply = timed_control_request(
            control.path, uid=os.geteuid(), deployment_digest=control.deployment_digest,
            request={**fields, **extra},
        )
        assert reply == {"status": "OK", "deployment_digest": "2" * 64, "instance": "sound-big",
                         "epoch": 10, "generation": 1, "queued": reply["queued"]}
        return reply["queued"]

    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as native:
        native.connect(str(owner.backend_socket))
        native.settimeout(1)
        for packet in (_BEGIN, _CONFIG, slider()):
            native.sendall(packet)
        _wait(lambda: owner.session_readback.last_sequence == 2)
        owner.hold_output(GEN)
        control.start()
        try:
            with pytest.raises(TimedLabControlError):
                report()
            with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=2) as peer:
                _wait(lambda: owner.stats.apserver_connections == 1)
                native.sendall(record(BackendEvent.AUDIO, 3, frames=128).encode())
                _wait(lambda: owner.session_readback.last_sequence == 3)
                peer.sendall(request(sequence=1, offset=0, count=1024))
                _receive_frame(peer)
                _wait(lambda: owner.output_readback.has_silent_pull)
                owner.release_output(GEN)
                yield owner, native, report
        finally:
            control.stop()


def test_feedback_requires_matching_live_owner_and_exact_command(feedback_session):
    _, native, report = feedback_session
    for invalid in (
        {"level": True}, {"level": 1.0}, {"level": 0}, {"level": 101}, {"sequence": True},
        {"sequence": 0}, {"epoch": 11}, {"generation": 2}, {"extra": False},
        {"owner": "3" * 64}, {"instance": "other-room"},
        {"not_after_monotonic_ns": time.monotonic_ns() + 10_000_000_000},
    ):
        with pytest.raises(TimedLabControlError):
            report(**invalid)
    assert report(sequence=2) is False
    assert report(not_after_monotonic_ns=time.monotonic_ns() - 1) is False
    native.setblocking(False)
    with pytest.raises(BlockingIOError):
        native.recv(256)


def test_feedback_is_a_single_nonblocking_packet_to_the_active_producer(feedback_session, monkeypatch):
    owner, native, report = feedback_session
    released = owner.output_readback
    attempts = []
    original_send = socket.socket.send

    def full(sock, packet, flags=0):
        if packet.startswith(b"BWRL"):
            attempts.append((sock.gettimeout(), flags))
            raise BlockingIOError()
        return original_send(sock, packet, flags)

    with monkeypatch.context() as patch:
        patch.setattr(socket.socket, "send", full)
        assert report() is False
    assert attempts == [(0.0, socket.MSG_DONTWAIT)]
    deadline = time.monotonic_ns() + 500_000_000
    assert report(not_after_monotonic_ns=deadline) is True
    assert native.recv(256) == struct.pack("!4sBQQQQB", b"BWRL", 1, 10, 1, 1, deadline, 22)
    assert owner.output_readback == released
    assert owner.volume_observation(GEN)["current_microdb"] == BASE


def _feedback_echo(native, report, **fields):
    assert report(**fields)
    outbound = native.recv(256)
    assert outbound[:4] == b"BWRL" and len(outbound) == 38
    return b"BWRA" + outbound[4:]


def _next_slider(owner, native, sequence, value=BASE):
    native.sendall(slider(sequence, value))
    _wait(lambda: owner.volume_observation(GEN)["sequence"] == sequence)
    return owner.volume_observation(GEN)


def test_feedback_ack_is_not_a_sender_event_and_only_next_real_gesture_carries_it(feedback_session):
    owner, native, report = feedback_session
    original = owner.volume_observation(GEN)
    receipt = _feedback_echo(native, report, level=27)
    native.sendall(receipt)
    # A subsequent BWAP packet fences the read without inventing slider input.
    native.sendall(record(BackendEvent.AUDIO, 4, frames=128).encode())
    _wait(lambda: owner.session_readback.last_sequence == 4)
    assert owner.volume_observation(GEN) == original
    native.sendall(slider())  # duplicate, not a gesture
    current = _next_slider(owner, native, 3, -21_000_000)
    assert current["accepted_reference"] == 27 and current["current_microdb"] == -21_000_000
    native.sendall(receipt)  # replay cannot attach the same reference again
    native.sendall(_feedback_echo(native, report, sequence=3, level=32))
    native.sendall(record(BackendEvent.AUDIO, 5, frames=128).encode())
    _wait(lambda: owner.session_readback.last_sequence == 5)
    assert owner.volume_observation(GEN) == current
    assert _next_slider(owner, native, 4)["accepted_reference"] == 32
    assert "accepted_reference" not in _next_slider(owner, native, 5)


def test_feedback_ack_requires_latest_exact_packet_and_cannot_replay(feedback_session):
    owner, native, report = feedback_session
    old = _feedback_echo(native, report, level=27)
    newest = _feedback_echo(native, report, level=14)
    for rejected in (old, newest[:-1], newest + b"x", newest[:-1] + b"\x20", b"BWRA"):
        native.sendall(rejected)
    assert "accepted_reference" not in _next_slider(owner, native, 2)
    native.sendall(newest)
    assert "accepted_reference" not in _next_slider(owner, native, 3)
    assert owner.stats.last_error is None


def test_feedback_ack_survives_coalesced_burst_until_first_owner_poll(feedback_session):
    owner, native, report = feedback_session
    native.sendall(_feedback_echo(native, report, level=27))
    for sequence in range(2, 9):
        native.sendall(slider(sequence, -22_000_000 + 100_000 * sequence))
    native.sendall(record(BackendEvent.AUDIO, 4, frames=128).encode())
    _wait(lambda: owner.session_readback.last_sequence == 4)
    sample = owner.volume_observation(GEN)
    assert sample["sequence"] == 8 and sample["accepted_reference"] == 27
    assert owner.volume_observation(GEN) == sample
    assert "accepted_reference" not in _next_slider(owner, native, 9)


def test_feedback_ack_after_deadline_is_ignored_even_without_an_intervening_gesture(feedback_session):
    owner, native, report = feedback_session
    deadline = time.monotonic_ns() + 150_000_000
    echo = _feedback_echo(native, report, not_after_monotonic_ns=deadline)
    time.sleep(max(0, deadline - time.monotonic_ns()) / 1e9)
    native.sendall(echo)
    assert "accepted_reference" not in _next_slider(owner, native, 2)
    assert owner.stats.last_error is None


def test_feedback_ack_does_not_cross_stream_mute(feedback_session):
    owner, native, report = feedback_session
    native.sendall(_feedback_echo(native, report))
    muted = _next_slider(owner, native, 2, MUTED_MICRODB)
    assert muted["blocked"] and "accepted_reference" not in muted
    blocked = _next_slider(owner, native, 3)
    assert blocked["blocked"] and "accepted_reference" not in blocked
    owner.volume_observation(GEN, resume_sequence=3, not_after_monotonic_ns=time.monotonic_ns() + 500_000_000)
    assert "accepted_reference" not in _next_slider(owner, native, 4)


def test_feedback_never_resumes_audio_or_survives_eof(feedback_session):
    owner, native, report = feedback_session
    native.sendall(slider(2, MUTED_MICRODB))
    _wait(lambda: owner.volume_observation(GEN)["blocked"])
    assert report(sequence=2) is False
    native.sendall(slider(3, -9_000_000))
    _wait(lambda: owner.volume_observation(GEN)["sequence"] == 3)
    assert report(sequence=3) is False
    assert owner.volume_observation(GEN)["blocked"]
    owner.volume_observation(
        GEN, resume_sequence=3, not_after_monotonic_ns=time.monotonic_ns() + 500_000_000,
    )
    assert report(sequence=1) is False
    native.setblocking(False)
    with pytest.raises(BlockingIOError):
        native.recv(256)
    native.close()
    _wait(lambda: not owner.session_readback.active)
    with pytest.raises(TimedLabControlError):
        report(sequence=3)


def test_stream_mute_discards_partial_audio_resume_needs_current_ack_and_live_lease(tmp_path):
    owner = runtime(tmp_path, guarded_output=True, radio_volume=True, owner_lease_seconds=5)
    control = TimedLabControl(
        tmp_path / "c.sock", owner_digest="1" * 64, deployment_digest="2" * 64,
        uid=os.geteuid(), runtimes={"sound-big": owner},
    )

    def read(**extra):
        msg = dict(instance="sound-big", owner="1" * 64, epoch=10, generation=1, operation="volume")
        return timed_control_request(
            control.path, uid=os.geteuid(), deployment_digest=control.deployment_digest,
            request={**msg, **extra},
        )["volume"]

    def resume(seq, ttl=500_000_000):
        return read(operation="volume_resume", sequence=seq, not_after_monotonic_ns=time.monotonic_ns() + ttl)

    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as native:
        native.connect(str(owner.backend_socket))
        for packet in (_BEGIN, _CONFIG, _title(), slider()):
            native.sendall(packet)
        _wait(lambda: owner.session_readback.last_sequence == 2)
        owner.hold_output(GEN)
        control.start()
        try:
            with pytest.raises(TimedLabControlError):
                read()
            with socket.create_connection(("127.0.0.1", owner.bound_port), timeout=2) as peer:
                _wait(lambda: owner.stats.apserver_connections == 1)
                pos, seq = 0, 0

                def pull(count=1024):
                    nonlocal pos, seq
                    seq += 1
                    peer.sendall(request(sequence=seq, offset=pos, count=count))
                    payload = response_fields(_receive_frame(peer))[5]
                    pos += len(payload)
                    return payload

                def audio(number):
                    native.sendall(record(BackendEvent.AUDIO, number, frames=128, fill=0x40).encode())
                    _wait(lambda: owner.session_readback.last_sequence == number)

                audio(3)
                assert AprtPacket.decode(pull()).payload[44:] == bytes(512)
                _wait(lambda: owner.output_readback.has_silent_pull)
                owner.release_output(GEN)
                assert owner.take_startup_title(GEN)["minm"] == b"private-track"
                assert read()["current_microdb"] == BASE
                for invalid in ({"owner": "3" * 64}, {"sequence": 2}, {"epoch": True}, {"generation": 2}):
                    with pytest.raises(TimedLabControlError):
                        read(**invalid)
                audio(4)
                prefix = pull(38)
                native.sendall(slider(2, MUTED_MICRODB))
                audio(5)
                assert read()["blocked"]
                assert AprtPacket.decode(prefix + pull(504)).payload == bytes([0x40]) * 8 + bytes(504)
                assert AprtPacket.decode(pull()).payload == bytes(512)
                native.sendall(slider(4, -12_000_000))
                native.sendall(slider(3, BASE))
                audio(6)
                assert resume(3)["blocked"]
                with pytest.raises(TimedLabControlError):
                    resume(4, -1)
                assert AprtPacket.decode(pull()).payload == bytes(512)
                assert resume(4)["blocked"] is False
                audio(7)
                assert AprtPacket.decode(pull()).payload == bytes([0x40]) * 512
                native.sendall(record(BackendEvent.END, 8).encode())
                _wait(lambda: owner.session_readback.last_sequence == 8)
                with pytest.raises(TimedLabControlError):
                    resume(4)
        finally:
            control.stop()
