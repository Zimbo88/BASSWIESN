"""Use in-memory children; no receiver processes, sockets or hardware."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge import timed_runtime_linux as linux
from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import (
    OwnedProcess, SubprocessBackend, TimedRuntimeError,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("changed", ["start_ticks", "cgroup", "unavailable", "exited", "unchanged"])
def test_shutdown_never_signals_a_reused_or_unconfirmed_child(
    monkeypatch: pytest.MonkeyPatch, changed: str,
) -> None:
    signals: list[str] = []

    class Child:
        def poll(self) -> int | None:
            return 0 if changed == "exited" else None

        def kill(self) -> None:
            signals.append("kill")

        def terminate(self) -> None:
            signals.append("terminate")

    def observe(pid: int) -> tuple[int, str]:
        assert pid == 234
        if changed == "unavailable":
            raise TimedRuntimeError("test process disappeared")
        return (99 if changed == "start_ticks" else 7, "other" if changed == "cgroup" else "parent")

    # Do not replace subprocess.Popen globally, including pytest's own helpers.
    monkeypatch.setattr(linux, "subprocess", SimpleNamespace(Popen=Child))
    monkeypatch.setattr(linux, "_process_identity", observe)
    owner = SubprocessBackend()
    process = OwnedProcess("receiver", 234, 7, "parent", "args", Child())
    assert owner.alive(process) == (changed == "unchanged")
    assert owner.terminate(process) == (changed in {"unchanged", "exited"})
    assert owner.kill(process) == (changed in {"unchanged", "exited"})
    assert signals == (["terminate", "kill"] if changed == "unchanged" else [])


def test_readiness_does_not_accept_a_stale_endpoint_after_exit() -> None:
    process = OwnedProcess("receiver", 234, 7, "parent", "args", object())

    class StoppedProcesses(SubprocessBackend):
        def alive(self, process: OwnedProcess) -> bool:
            return False

    readiness = linux.LinuxReadinessBackend(StoppedProcesses())
    with pytest.raises(TimedRuntimeError, match="exited during readiness"):
        readiness.wait_tcp_endpoint(process, "192.0.2.15", 7000, 1)
