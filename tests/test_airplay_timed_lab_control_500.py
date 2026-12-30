"""Private timed LAB control tests. No LAN or hardware transports are opened."""

from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import socket
import stat
import time
from unittest.mock import Mock

import pytest

from basswiesn.app.services.airplay_bridge import timed_lab_control
from basswiesn.app.services.airplay_bridge.timed_lab_control import (
    TimedLabControl,
    TimedLabControlError,
    timed_control_request,
)
from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
    TimedOutputGeneration,
    TimedOutputPhase,
    TimedOutputReadback,
    TimedProviderRuntime,
    TimedProviderRuntimeError,
    TimedProviderSessionReadback,
)


_OWNER = "a" * 64
_DEPLOYMENT = "c" * 64
_INSTANCE = "lab-fixture"
_GEN = TimedOutputGeneration(41, 5)


def _request(operation: str, **fields: object) -> dict[str, object]:
    request: dict[str, object] = {"owner": _OWNER, "instance": _INSTANCE, "operation": operation}
    if operation in {"hold", "release", "renew"}:
        request["not_after_monotonic_ns"] = time.monotonic_ns() + 500_000_000
    return {**request, **fields}


def _wire_request(operation: str, **fields: object) -> dict[str, object]:
    return {"deployment_digest": _DEPLOYMENT, **_request(operation, **fields)}


def _display_packet(**overrides: object) -> dict[str, object]:
    return {
        "version": 1, "session": "e" * 32, "sequence": 3,
        "observed_monotonic": time.monotonic(), "active": True,
        "fields": {"track": "音楽", "artist": "München"}, **overrides,
    }


def _display_control(directory: Path, reader: Mock | None) -> tuple[TimedLabControl, Mock]:
    directory.chmod(0o700)
    runtime = Mock(spec=TimedProviderRuntime)
    runtime.output_readback = TimedOutputReadback(
        TimedOutputPhase.RELEASED, _GEN, True, time.monotonic_ns() + 3_000_000_000, None,
    )
    runtime.session_readback = TimedProviderSessionReadback(41, 5, 3, 73, True)
    control = TimedLabControl(
        directory / "control.sock", owner_digest=_OWNER, uid=os.geteuid(),
        deployment_digest=_DEPLOYMENT, runtimes={_INSTANCE: runtime}, display_reader=reader,
    )
    return control, runtime


def _display_request(path: Path) -> dict[str, object]:
    return timed_control_request(
        path, uid=os.geteuid(), deployment_digest=_DEPLOYMENT,
        request=_request("display", epoch=41, generation=5),
    )


def test_display_is_private_read_only_and_bound_to_active_output(tmp_path: Path) -> None:
    observation = _display_packet()
    reader = Mock(return_value=observation)
    control, runtime = _display_control(tmp_path, reader)
    control.start()
    try:
        assert _display_request(control.path) == {
            "status": "OK", "deployment_digest": _DEPLOYMENT, "instance": _INSTANCE,
            "epoch": 41, "generation": 5, "display": observation,
        }
        reader.assert_called_once_with(_INSTANCE, _GEN)
        reader.return_value = None
        assert _display_request(control.path)["display"] is None
        terminal = _display_packet(active=False, fields={})
        reader.return_value = terminal
        assert _display_request(control.path)["display"] == terminal
        assert runtime.mock_calls == []
    finally:
        control.stop()


def test_display_without_reader_never_exposes_runtime_state(tmp_path: Path) -> None:
    control, runtime = _display_control(tmp_path, None)
    result = control.dispatch(_wire_request("display", epoch=41, generation=5))
    assert result["display"] is None
    assert "producer" not in result and "output" not in result
    assert runtime.mock_calls == []


@pytest.mark.parametrize("invalid", [
    {"epoch": 42}, {"generation": 6}, {"generation": True}, {"epoch": 41.0},
    {"instance": "another-room"}, {"owner": "b" * 64}, {"deployment_digest": "d" * 64},
    {"not_after_monotonic_ns": 10}, {"fields": {}},
])
def test_unowned_display_never_calls_reader(tmp_path: Path, invalid: dict[str, object]) -> None:
    reader = Mock()
    control, runtime = _display_control(tmp_path, reader)
    with pytest.raises(TimedLabControlError):
        control.dispatch({**_wire_request("display", epoch=41, generation=5), **invalid})
    reader.assert_not_called()
    assert runtime.mock_calls == []


@pytest.mark.parametrize("during", [False, True])
@pytest.mark.parametrize("change", ["hold", "expired", "different", "inactive", "no_pull", "producer"])
def test_display_loses_authority_before_or_during_read(
    tmp_path: Path, during: bool, change: str,
) -> None:
    reader = Mock()
    control, runtime = _display_control(tmp_path, reader)

    def interrupt(*_: object) -> dict[str, object]:
        mutations = {
            "hold": {"phase": TimedOutputPhase.HELD},
            "expired": {"expires_monotonic_ns": time.monotonic_ns() - 1},
            "different": {"generation": TimedOutputGeneration(41, 6)},
            "no_pull": {"has_silent_pull": False},
        }
        if change in mutations:
            runtime.output_readback = replace(runtime.output_readback, **mutations[change])
        elif change == "inactive":
            runtime.session_readback = replace(runtime.session_readback, active=False)
        else:
            runtime.session_readback = replace(runtime.session_readback, session_generation=6)
        return _display_packet()

    if during:
        reader.side_effect = interrupt
    else:
        interrupt()
    with pytest.raises(TimedLabControlError):
        control.dispatch(_wire_request("display", epoch=41, generation=5))
    assert reader.call_count == int(during)
    assert runtime.mock_calls == []


@pytest.mark.parametrize("invalid", [
    {"version": True}, {"active": False}, {"sequence": True}, {"sequence": 1 << 53},
    {"session": "not-a-session"}, {"observed_monotonic": float("nan")},
    {"observed_monotonic": time.monotonic() - 6}, {"fields": {"genre": "a" * 257}},
    {"fields": {"track": "bad\nline"}}, {"fields": {"image": "raw"}},
    {"fields": {"artist": 42}}, {"sender": "unexpected"},
])
def test_display_refuses_unsanitized_or_stale_observation(
    tmp_path: Path, invalid: dict[str, object],
) -> None:
    control, runtime = _display_control(tmp_path, Mock(return_value=_display_packet(**invalid)))
    with pytest.raises(TimedLabControlError):
        control.dispatch(_wire_request("display", epoch=41, generation=5))
    assert runtime.mock_calls == []


def test_wire_display_keeps_track_and_artist_within_escaped_json_limit(tmp_path: Path) -> None:
    fields = {"track": "🎶" * 256, "artist": "演" * 256, "album": "録" * 256, "genre": "🌍" * 256}
    reader = Mock(return_value=_display_packet(fields=fields))
    control, runtime = _display_control(tmp_path, reader)
    control.start()
    try:
        response = _display_request(control.path)
        assert len(timed_lab_control._encode(response)) < 2048
        display = response["display"]
        assert isinstance(display, dict)
        trimmed = display["fields"]
        assert set(trimmed) == {"track", "artist"}
        assert trimmed["track"].startswith("🎶" * 32) and trimmed["artist"].startswith("演" * 32)
        assert _display_request(control.path) == response
        assert len(fields["track"]) == 256
        assert runtime.mock_calls == []
    finally:
        control.stop()


def test_display_rejects_non_owner_peer_before_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reader = Mock(return_value=_display_packet())
    control, runtime = _display_control(tmp_path, reader)
    monkeypatch.setattr(timed_lab_control, "_peer_uid", lambda _peer: os.geteuid() + 1)
    control.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
            peer.settimeout(1)
            peer.connect(str(control.path))
            try:
                peer.sendall(json.dumps(_wire_request("display", epoch=41, generation=5)).encode())
                assert not peer.recv(2048)
            except (ConnectionResetError, BrokenPipeError):
                pass
        reader.assert_not_called()
        assert runtime.mock_calls == []
    finally:
        control.stop()


def test_display_callback_fault_does_not_leak_or_end_control_channel(tmp_path: Path) -> None:
    reader = Mock(side_effect=TypeError("unexpected private text"))
    control, runtime = _display_control(tmp_path, reader)
    control.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
            peer.settimeout(1)
            peer.connect(str(control.path))
            peer.sendall(json.dumps(_wire_request("display", epoch=41, generation=5)).encode())
            assert json.loads(peer.recv(2048)) == {"status": "REJECTED", "deployment_digest": _DEPLOYMENT}
        reader.side_effect = None
        reader.return_value = None
        assert _display_request(control.path)["display"] is None
        assert runtime.mock_calls == []
    finally:
        control.stop()


def test_wire_display_client_rejects_unbound_or_tampered_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    control, runtime = _display_control(tmp_path, Mock(return_value=_display_packet()))
    original = control.dispatch
    edits: dict[str, object] = {}

    def tamper(request: dict[str, object]) -> dict[str, object]:
        return {**original(request), **edits}

    monkeypatch.setattr(control, "dispatch", tamper)
    control.start()
    try:
        for edits in (
            {"epoch": 42}, {"generation": 5.0}, {"instance": "another-room"},
            {"deployment_digest": "d" * 64}, {"output": {}},
            {"display": _display_packet(fields={"private": "unexpected"})},
        ):
            with pytest.raises(TimedLabControlError):
                _display_request(control.path)
        assert runtime.mock_calls == []
    finally:
        control.stop()


def _control(runtime_dir: Path, **options: object) -> TimedLabControl:
    runtime = TimedProviderRuntime(
        TimedBosePullProvider(instance_id=_INSTANCE),
        backend_socket=runtime_dir / "audio.sock",
        backend_uid=os.geteuid(),
        provider_host="127.0.0.1",
        provider_port=0,
        expected_apserver_ips=frozenset({"127.0.0.1"}),
        guarded_output=True,
    )
    runtime_dir.chmod(0o700)
    return TimedLabControl(
        runtime_dir / "control.sock", owner_digest=_OWNER, uid=os.geteuid(),
        deployment_digest=_DEPLOYMENT, runtimes={_INSTANCE: runtime}, **options,
    )


def test_dispatch_binds_acknowledged_request_to_exact_instance_and_generation() -> None:
    runtime = Mock(spec=TimedProviderRuntime)
    runtime.output_readback = TimedOutputReadback(
        TimedOutputPhase.RELEASED, _GEN, True, 1000, None,
    )
    runtime.session_readback = TimedProviderSessionReadback(41, 5, 3, 73, True)
    control = TimedLabControl(
        Path("/unused"), owner_digest=_OWNER, uid=os.geteuid(),
        deployment_digest=_DEPLOYMENT, runtimes={_INSTANCE: runtime},
    )
    for operation in ("hold", "release", "renew"):
        request = _wire_request(operation, epoch=41, generation=5)
        assert control.dispatch(request) == {
            "status": "OK",
            "deployment_digest": _DEPLOYMENT,
            "output": {
                "phase": TimedOutputPhase.RELEASED,
                "generation": {"process_epoch": 41, "session_generation": 5},
                "has_silent_pull": True,
                "expires_monotonic_ns": 1000,
                "close_reason": None,
            },
            "producer": {
                "process_epoch": 41, "session_generation": 5, "queue_generation": 3,
                "last_sequence": 73, "active": True,
            },
        }
        getattr(runtime, f"{operation}_output").assert_called_once_with(
            _GEN, not_after_monotonic_ns=request["not_after_monotonic_ns"],
        )
    control.dispatch(_wire_request("status"))
    runtime.close_output.assert_not_called()
    control.dispatch(_wire_request("close"))
    runtime.close_output.assert_called_once_with()


@pytest.mark.parametrize(
    ("operation", "fields"),
    [
        ("hold", {"epoch": 41}),
        ("hold", {"epoch": "41", "generation": 5}),
        ("hold", {"epoch": True, "generation": 5}),
        ("hold", {"epoch": 1 << 64, "generation": 5}),
        ("release", {"epoch": 41, "generation": 5, "owner": "b" * 64}),
        ("release", {"epoch": 41, "generation": 5, "instance": "different-instance"}),
        ("release", {"epoch": 41, "generation": 5, "unexpected": "extra"}),
        ("release", {"epoch": 41, "generation": 5, "deployment_digest": "d" * 64}),
        ("close", {"epoch": 41, "generation": 5}),
        ("status", {"owner": "wrong"}),
        ("unsupported", {}),
    ],
)
def test_malformed_or_unowned_dispatch_never_changes_output(
    operation: str, fields: dict[str, object],
) -> None:
    runtime = Mock(spec=TimedProviderRuntime)
    control = TimedLabControl(
        Path("/unused"), owner_digest=_OWNER, uid=os.geteuid(),
        deployment_digest=_DEPLOYMENT, runtimes={_INSTANCE: runtime},
    )
    with pytest.raises((TimedLabControlError, TimedProviderRuntimeError)):
        control.dispatch(_wire_request(operation, **fields))
    assert runtime.mock_calls == []


@pytest.mark.parametrize("deadline", ["missing", "past", "too_far", True])
def test_dispatch_requires_a_fresh_bounded_command_deadline(deadline: str | bool) -> None:
    runtime = Mock(spec=TimedProviderRuntime)
    control = TimedLabControl(
        Path("/unused"), owner_digest=_OWNER, uid=os.geteuid(),
        deployment_digest=_DEPLOYMENT, runtimes={_INSTANCE: runtime},
    )
    request = _wire_request("hold", epoch=41, generation=5)
    if deadline == "missing":
        del request["not_after_monotonic_ns"]
    elif deadline == "past":
        request["not_after_monotonic_ns"] = time.monotonic_ns() - 1
    elif deadline == "too_far":
        request["not_after_monotonic_ns"] = time.monotonic_ns() + 2_000_000_000
    else:
        request["not_after_monotonic_ns"] = deadline
    with pytest.raises(TimedLabControlError):
        control.dispatch(request)
    runtime.hold_output.assert_not_called()


def test_unix_control_close_is_terminal_and_cleans_only_owned_socket(tmp_path: Path) -> None:
    control = _control(tmp_path)
    uid = os.geteuid()
    control.start()
    try:
        assert stat.S_IMODE(control.path.lstat().st_mode) == 0o600
        reply = timed_control_request(
            control.path, uid=uid, deployment_digest=_DEPLOYMENT, request=_request("status"),
        )
        assert reply["deployment_digest"] == _DEPLOYMENT
        assert isinstance(reply["output"], dict)
        assert reply["output"]["phase"] == "WAITING"
        assert isinstance(reply["producer"], dict)
        assert reply["producer"]["active"] is False
        with pytest.raises(TimedLabControlError, match="rejected"):
            timed_control_request(
                control.path, uid=uid, deployment_digest=_DEPLOYMENT,
                request=_request("release", epoch=41, generation=5),
            )
        assert control.runtimes[_INSTANCE].output_readback.phase is TimedOutputPhase.WAITING
        reply = timed_control_request(
            control.path, uid=uid, deployment_digest=_DEPLOYMENT, request=_request("close"),
        )
        assert reply["deployment_digest"] == _DEPLOYMENT
        assert isinstance(reply["output"], dict)
        assert reply["output"]["phase"] == "CLOSED"
        current_socket = control.path.with_name("old-socket")
        control.path.rename(current_socket)
        control.path.write_text("unowned replacement", encoding="utf-8")
    finally:
        control.stop()
    assert control.path.read_text(encoding="utf-8") == "unowned replacement"


def test_unix_control_ignores_duplicate_and_oversized_packets(tmp_path: Path) -> None:
    control = _control(tmp_path)
    packets = (
        json.dumps(_wire_request("close")).encode()[:-1] + b', "operation": "close"}',
        b"z" * 4096,
        b"{malformed",
        b"[]",
    )
    control.start()
    try:
        for packet in packets:
            with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
                peer.settimeout(1)
                peer.connect(str(control.path))
                peer.sendall(packet)
                assert json.loads(peer.recv(1024)) == {
                    "status": "REJECTED", "deployment_digest": _DEPLOYMENT,
                }
        assert control.runtimes[_INSTANCE].output_readback.phase is TimedOutputPhase.WAITING
    finally:
        control.stop()
    assert not control.path.exists()
    assert control.runtimes[_INSTANCE].output_readback.phase is TimedOutputPhase.CLOSED


def test_unix_control_refuses_insecure_parent_or_socket(tmp_path: Path) -> None:
    control = _control(tmp_path)
    tmp_path.chmod(0o755)
    with pytest.raises(TimedLabControlError, match="private control directory"):
        control.start()
    tmp_path.chmod(0o700)
    control.start()
    try:
        control.path.chmod(0o666)
        with pytest.raises(TimedLabControlError, match="private control socket"):
            timed_control_request(
                control.path, uid=os.geteuid(), deployment_digest=_DEPLOYMENT, request=_request("status"),
            )
    finally:
        control.stop()


@pytest.mark.parametrize("digest", ["", "c" * 63, "C" * 64, "z" * 64])
def test_control_constructor_rejects_noncanonical_deployment_digest(digest: str) -> None:
    with pytest.raises(TimedLabControlError, match="invalid deployment digest"):
        TimedLabControl(
            Path("/unused"), owner_digest=_OWNER, uid=os.geteuid(),
            deployment_digest=digest, runtimes={_INSTANCE: Mock(spec=TimedProviderRuntime)},
        )


def test_unix_control_rejects_stale_deployment_before_state_change(tmp_path: Path) -> None:
    control = _control(tmp_path)
    control.start()
    try:
        for operation in ("status", "close"):
            with pytest.raises(TimedLabControlError, match="deployment mismatch"):
                timed_control_request(
                    control.path, uid=os.geteuid(), deployment_digest="d" * 64,
                    request=_request(operation),
                )
        assert control.runtimes[_INSTANCE].output_readback.phase is TimedOutputPhase.WAITING
    finally:
        control.stop()


def test_unix_client_requires_deployment_attestation_in_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    control = _control(tmp_path)
    dispatch = control.dispatch

    def unbound_reply(request: dict[str, object]) -> dict[str, object]:
        response = dispatch(request)
        response.pop("deployment_digest")
        return response

    monkeypatch.setattr(control, "dispatch", unbound_reply)
    control.start()
    try:
        with pytest.raises(TimedLabControlError, match="deployment mismatch"):
            timed_control_request(
                control.path, uid=os.geteuid(), deployment_digest=_DEPLOYMENT,
                request=_request("status"),
            )
    finally:
        control.stop()
