"""The optional first DMAP title must never substitute for BWAP or audio authority."""

from __future__ import annotations

import base64
from dataclasses import replace
import os
from pathlib import Path
import select
import socket
import struct
import time
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge import timed_provider_runtime, timed_runtime_supervisor
from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_provider_contract import BackendEvent
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
    TimedOutputGeneration,
    TimedOutputPhase,
    TimedProviderRuntime,
    TimedProviderRuntimeError,
)
from test_airplay_timed_provider_500 import Clock, _wait, record, runtime
from test_airplay_timed_runtime_supervisor_500 import build_spec, _wire_control, _wire_track


pytestmark = pytest.mark.unit

_GEN = TimedOutputGeneration(10, 1)
_NEXT = TimedOutputGeneration(10, 2)
_BEGIN = record(BackendEvent.BEGIN, 1).encode()
_CONFIG = record(BackendEvent.CONFIG, 2).encode()
_PCM = record(BackendEvent.AUDIO, 3, frames=128).encode()


def _title(
    track: bytes = b"private-track", *, artist: bytes = b"", album: bytes = b"", genre: bytes = b"",
    instance: bytes = b"sound-big", epoch: int = 10, session: int = 1, version: int = 1,
) -> bytes:
    # Independent wire fixture: no production serializer/decoder to mask a
    # field-order, UTF-8 byte length or endian mismatch with the producer.
    header = struct.pack(">4sBQQB", b"BWMD", version, epoch, session, len(instance))
    fields = b"".join(struct.pack(">H", len(data)) + data for data in (track, artist, album, genre))
    return header + instance + fields


def _feed(owner: TimedProviderRuntime, *packets: bytes) -> None:
    # Exercise packet boundaries synchronously. The listener test below
    # separately verifies credentials, owner lifecycle and real EOF cleanup.
    reader, writer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with reader, writer:
        writer.settimeout(1)
        for packet in packets:
            writer.sendall(packet)
        writer.shutdown(socket.SHUT_WR)
        owner._serve_backend(reader)


def _wire_now_playing(track: str, size: int) -> bytes:
    # AP2 command followed by the hub's *same-batch* picture before text.
    # Match the pinned metadata pipe, not an actual plist or a user's cover.
    def item(kind: str, code: str, value: bytes) -> bytes:
        return (
            f"<item><type>{kind.encode().hex()}</type><code>{code.encode().hex()}</code>"
            f'<length>{len(value)}</length>\n<data encoding="base64">\n'.encode()
            + base64.b64encode(value) + b"</data></item>\n"
        )

    return (
        item("ssnc", "copl", b"C" * (size + 131)) + _wire_control("mdst") + b"\n"
        + item("ssnc", "PICT", b"P" * size)
        + item("core", "minm", track.encode()) + item("core", "asar", b"Artist")
        + _wire_control("mden") + b"\n"
    )


def _send_fifo(fd: int, data: bytes) -> None:
    deadline = time.monotonic() + 3
    buf = memoryview(data)
    while buf:
        assert time.monotonic() < deadline
        if select.select([], [fd], [], 0.1)[1]:
            buf = buf[os.write(fd, buf[:4096]):]


@pytest.mark.parametrize("with_cover", [False, True])
def test_real_receiver_delivers_first_title_without_pause_and_fifo_changes_tracks(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, with_cover: bool,
) -> None:
    # xdist adds its worker name to the path. Don't spend the AF_UNIX
    # pathname budget on the pytest node ID before the receiver starts.
    tmp_path = tmp_path_factory.mktemp("ap2title")
    monkeypatch.setattr(timed_runtime_supervisor, "SERVICE_UID", os.geteuid())
    spec = build_spec(tmp_path, 1)
    spec.runtime_root.mkdir(mode=0o700)
    spec.shared_root.mkdir(mode=0o700)
    receiver = spec.receivers[0]
    os.mkfifo(receiver.metadata_fifo, 0o600)
    instance = receiver.instance_id
    reader = timed_runtime_supervisor.FifoEventConsumerBackend()
    owner = TimedProviderRuntime(
        TimedBosePullProvider(instance_id=instance), guarded_output=True, backend_uid=os.geteuid(),
        backend_socket=tmp_path / "r.sock", provider_host="127.0.0.1", provider_port=0,
        expected_apserver_ips=frozenset({"127.0.0.1"}),
    )
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.connect(str(owner.backend_socket))
        provider = timed_runtime_supervisor.OwnedProvider(
            instance, owner.backend_socket, 1, 2, owner.provider_host, owner.provider_port, owner,
        )
        consumer = reader.start(receiver, provider, session_seed=spec.event_session_id)
        worker = timed_runtime_supervisor._event_worker(consumer)
        writer = os.open(receiver.metadata_fifo, os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(writer, _wire_track("Unbound"))
            _wait(lambda: worker.unbound_bytes > 0)
            for event, seq in [(BackendEvent.BEGIN, 1), (BackendEvent.CONFIG, 2)]:
                backend.sendall(replace(record(event, seq), instance_id=instance).encode())
            if with_cover:
                _wait(lambda: worker.generation == (10, 1))
                _send_fifo(writer, _wire_now_playing("First", 27000))
            else:
                backend.sendall(_title(b"First", artist=b"Artist", instance=instance.encode()))
            _wait(lambda: bool(worker.display_observation(_GEN)))
            first = worker.display_observation(_GEN)
            assert first and first["fields"] == {"track": "First", "artist": "Artist"}
            assert worker.display_observation(_NEXT) is None
            assert "Artist" not in repr(reader.receipt(consumer))
            assert owner.output_readback.phase is TimedOutputPhase.WAITING
            if with_cover:
                _send_fifo(writer, _wire_now_playing("Next", 29000))
                expected = {"track": "Next", "artist": "Artist"}
            else:
                os.write(writer, _wire_track("Next"))
                expected = {"track": "Next"}
            _wait(lambda: (worker.display_observation(_GEN) or {}).get("fields") == expected)
            assert "Next" not in repr(reader.receipt(consumer))
            assert owner.output_readback.phase is TimedOutputPhase.WAITING
            backend.sendall(replace(record(BackendEvent.END, 3), instance_id=instance).encode())
            _wait(lambda: worker.latest is None)
            assert worker.display_observation(_GEN) is None
        finally:
            os.close(writer)
            assert reader.stop(consumer)


def test_first_title_is_private_generation_bound_and_cannot_release_audio(tmp_path: Path) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    fields = {"minm": b"private-track", "asar": "Künstlerin".encode(), "asgn": b"Jazz"}
    with owner, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.settimeout(1)
        backend.connect(str(owner.backend_socket))
        for packet in (_BEGIN, _CONFIG, _title(artist=fields["asar"], genre=fields["asgn"]),
                       _title(b"duplicate"), _PCM):
            backend.sendall(packet)
        _wait(lambda: owner.stats.accepted_pcm_frames == 128)
        assert owner.stats.accepted_backend_records == 3
        assert owner.session_readback.last_sequence == 3
        assert owner.provider.stats.queued_pcm_bytes == 0
        assert owner.output_readback.phase is TimedOutputPhase.WAITING
        assert not owner.stats.output_enabled
        public = repr((owner.stats, owner.provider.stats, owner.output_readback, owner.session_readback))
        assert "private-track" not in public and "Jazz" not in public
        assert owner.take_startup_title(_NEXT) is None
        assert owner.take_startup_title(_GEN) == fields
        assert owner.take_startup_title(_GEN) is None
        assert owner.hold_output(_GEN).phase is TimedOutputPhase.HELD
        with pytest.raises(TimedProviderRuntimeError):
            owner.release_output(_GEN)
        assert not owner.output_readback.has_silent_pull and not owner.stats.output_enabled
        backend.sendall(record(BackendEvent.END, 4).encode())
        _wait(lambda: not owner.session_readback.active)


@pytest.mark.parametrize("packet", [
    b"BWMD", _title(version=2), _title(epoch=9), _title(session=2),
    _title(instance=b"other"), _title(instance=b""), _title(b""),
    _title(artist=b"\xff"), _title(album=b"a" * 1025), _title()[:-1], _title() + b"x",
], ids=["short", "version", "epoch", "session", "room", "zero-name", "empty",
        "non-utf8", "oversize", "truncated", "trailing"])
def test_bad_first_title_does_not_break_audio_or_consume_a_bwap_sequence(tmp_path: Path, packet: bytes) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    _feed(owner, _BEGIN, _CONFIG, packet, _PCM)
    assert owner.take_startup_title(_GEN) is None
    assert owner.stats.accepted_backend_records == owner.session_readback.last_sequence == 3
    assert owner.stats.accepted_pcm_frames == 128
    assert owner.stats.rejected_backend_records == owner.stats.stale_backend_records == 0
    assert owner.stats.last_error is None and not owner.stats.output_enabled


@pytest.mark.parametrize("packets", [
    (_title(), _BEGIN, _CONFIG, _PCM),
    (_BEGIN, _title(), _CONFIG, _PCM),
    (_BEGIN, _CONFIG, _PCM, _title()),
    (_BEGIN, record(BackendEvent.CONFIG, 2, session=2).encode(), _title(), _PCM),
], ids=["before-begin", "before-config", "after-pcm", "unaccepted-config"])
def test_title_requires_immediately_preceding_accepted_begin_and_config(
    tmp_path: Path, packets: tuple[bytes, ...],
) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    _feed(owner, *packets)
    assert owner.take_startup_title(_GEN) is None
    assert owner.stats.accepted_pcm_frames == 128


@pytest.mark.parametrize("age_ns", [2_999_999_999, 3_000_000_000])
def test_first_title_age_uses_the_receiving_clock_not_playtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, age_ns: int,
) -> None:
    clock = Clock(7_000_000_000)
    monkeypatch.setattr(timed_provider_runtime, "time", SimpleNamespace(monotonic_ns=clock))
    owner = runtime(tmp_path, guarded_output=True)
    album = "ä".encode() * 512
    _feed(owner, _BEGIN, _CONFIG, _title(b"", album=album), _PCM)
    clock.value += age_ns
    expected = {"asal": album} if age_ns < 3_000_000_000 else None
    assert owner.take_startup_title(_GEN) == expected
    assert owner.take_startup_title(_GEN) is None


def test_config_from_another_socket_does_not_authorize_title(tmp_path: Path) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    _feed(owner, _BEGIN)
    _feed(owner, _CONFIG, _title(), _PCM)
    assert owner.stats.accepted_backend_records == 3
    assert owner.take_startup_title(_GEN) is None


def test_observation_only_does_not_retain_private_text(tmp_path: Path) -> None:
    owner = runtime(tmp_path, receiver_only=True)
    _feed(owner, _BEGIN, _CONFIG, _title(), _PCM)
    assert owner.stats.accepted_pcm_frames == 128
    assert not owner.stats.output_enabled
    assert owner.take_startup_title(_GEN) is None


@pytest.mark.parametrize("end_first", [False, True])
def test_unclaimed_title_never_crosses_end_or_superseding_begin(tmp_path: Path, end_first: bool) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    _feed(owner, _BEGIN, _CONFIG, _title(), _PCM)
    if end_first:
        _feed(owner, record(BackendEvent.END, 4).encode())
        assert owner.take_startup_title(_GEN) is None
    _feed(owner, record(BackendEvent.BEGIN, 1, session=2).encode(),
          record(BackendEvent.CONFIG, 2, session=2).encode(),
          _title(b"new-session", session=2),
          record(BackendEvent.AUDIO, 3, frames=64, session=2).encode())
    assert owner.take_startup_title(_GEN) is None
    assert owner.take_startup_title(_NEXT) == {"minm": b"new-session"}
    assert owner.stats.accepted_pcm_frames == 192


def test_broken_backend_connection_forgets_unclaimed_title(tmp_path: Path) -> None:
    owner = runtime(tmp_path, guarded_output=True)
    with owner:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
            backend.connect(str(owner.backend_socket))
            for packet in (_BEGIN, _CONFIG, _title(), _PCM):
                backend.sendall(packet)
            _wait(lambda: owner.stats.accepted_pcm_frames == 128)
            assert owner.session_readback.active
        _wait(lambda: not owner.session_readback.active)
        assert owner.take_startup_title(_GEN) is None
