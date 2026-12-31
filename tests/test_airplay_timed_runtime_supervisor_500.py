"""Offline ownership and failure tests for the timed LAB supervisor."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
import errno
from hashlib import sha256
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import time

import pytest

from basswiesn.app.services.airplay_bridge.runtime_contract import (
    AddressScope,
    reviewed_runtime_artifact,
)
from basswiesn.app.services.airplay_bridge.multi_instance_topology import (
    ReceiverRequest,
    build_topology,
)
from basswiesn.app.services.airplay_bridge.pilot_runner import (
    PilotConfig,
    PilotDevice,
)
from basswiesn.app.services.airplay_bridge.shairport_runtime_config import (
    build_shairport_receiver_spec,
    render_shairport_config,
)
from basswiesn.app.services.airplay_bridge.timed_provider_plan import (
    TimedProviderPlanError,
    prepare_timed_provider_plan,
)
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
    TimedOutputGeneration,
    TimedProviderSessionReadback,
)
from basswiesn.app.services.airplay_bridge import timed_runtime_linux as linux
from basswiesn.app.services.airplay_bridge import timed_runtime_supervisor as subject
from basswiesn.app.services.airplay_bridge import timed_runtime_bundle as bundle_subject
from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import (
    load_launch_bundle,
    write_launch_bundle,
)
from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import (
    OwnedProcess,
    OwnedPath,
    OwnedEventConsumer,
    FifoEventConsumerBackend,
    LinuxReadinessBackend,
    OwnedProvider,
    PairingFingerprints,
    RuntimeState,
    TimedReceiverLaunchSpec,
    TimedRuntimeError,
    TimedRuntimeLaunchSpec,
    TimedRuntimeSupervisor,
)


pytestmark = pytest.mark.unit


def test_lab_runtime_has_a_hard_ten_minute_ceiling() -> None:
    assert subject.MAX_LAB_RUNTIME_SECONDS == 600.0


class FakeArtifacts:
    def __init__(self, events: list[str], *, fail: bool = False) -> None:
        self.events = events
        self.fail = fail

    def verify(self, _spec: TimedRuntimeLaunchSpec) -> None:
        self.events.append("artifact:verify")
        if self.fail:
            raise TimedRuntimeError("fixture artifact failure")


class FakeEnvironment:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def verify(self, spec: TimedRuntimeLaunchSpec) -> dict[str, object]:
        self.events.append("environment:verify")
        return {
            "network_namespace": "net:[fixture]",
            "interface": spec.interface,
            "address": spec.namespace_address,
            "capabilities": "NONE",
            "network_mode": subject.NETWORK_MODE,
        }


class FakeProcesses:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.next_pid = 4000
        self.running: set[int] = set()
        self.refuse_stop: set[str] = set()

    def spawn(self, role: str, argv: object, *, env: object) -> OwnedProcess:
        del env
        assert isinstance(argv, tuple)
        self.events.append("process:start:" + role)
        self.next_pid += 1
        self.running.add(self.next_pid)
        return OwnedProcess(
            role=role,
            pid=self.next_pid,
            start_ticks=self.next_pid * 10,
            cgroup_digest=sha256(role.encode()).hexdigest(),
            argv_digest=sha256(repr(argv).encode()).hexdigest(),
            handle=role,
        )

    def alive(self, process: OwnedProcess) -> bool:
        return process.pid in self.running

    def terminate(self, process: OwnedProcess) -> bool:
        self.events.append("process:stop:" + process.role)
        if process.role in self.refuse_stop:
            return False
        self.running.discard(process.pid)
        return True

    def kill(self, process: OwnedProcess) -> bool:
        self.events.append("process:kill:" + process.role)
        if process.role in self.refuse_stop:
            return False
        self.running.discard(process.pid)
        return True

    def wait(self, process: OwnedProcess, timeout: float) -> bool:
        del timeout
        return process.pid not in self.running


class FakeProviders:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.sockets: dict[str, Path] = {}
        self.refuse_stop: set[str] = set()
        self.not_ready: set[str] = set()

    def start(self, receiver: TimedReceiverLaunchSpec) -> OwnedProvider:
        self.events.append("provider:start:" + receiver.instance_id)
        receiver.backend_socket.write_bytes(b"fixture-owned-provider")
        os.chmod(receiver.backend_socket, 0o600)
        info = receiver.backend_socket.lstat()
        self.sockets[receiver.instance_id] = receiver.backend_socket
        return OwnedProvider(
            instance_id=receiver.instance_id,
            backend_socket=receiver.backend_socket,
            socket_device=info.st_dev,
            socket_inode=info.st_ino,
            provider_host=receiver.provider_host,
            provider_port=receiver.provider_port,
            handle=receiver.backend_socket,
        )

    def ready(self, provider: OwnedProvider) -> bool:
        if provider.instance_id in self.not_ready:
            return False
        try:
            info = provider.backend_socket.lstat()
        except FileNotFoundError:
            return False
        return (info.st_dev, info.st_ino) == (
            provider.socket_device,
            provider.socket_inode,
        )

    def stop(self, provider: OwnedProvider) -> bool:
        self.events.append("provider:stop:" + provider.instance_id)
        if provider.instance_id in self.refuse_stop:
            return False
        try:
            info = provider.backend_socket.lstat()
        except FileNotFoundError:
            return False
        if (info.st_dev, info.st_ino) != (provider.socket_device, provider.socket_inode):
            return False
        self.sockets.pop(provider.instance_id).unlink()
        return True


class FakeEventConsumers:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.running: set[str] = set()
        self.refuse_stop: set[str] = set()
        self.not_ready: set[str] = set()

    def start(
        self,
        receiver: TimedReceiverLaunchSpec,
        provider: OwnedProvider,
        *,
        session_seed: str,
    ) -> OwnedEventConsumer:
        assert provider.instance_id == receiver.instance_id
        assert len(session_seed) == 32
        self.events.append("events:start:" + receiver.instance_id)
        info = receiver.metadata_fifo.lstat()
        self.running.add(receiver.instance_id)
        return OwnedEventConsumer(
            receiver.instance_id,
            receiver.metadata_fifo,
            info.st_dev,
            info.st_ino,
            receiver.instance_id,
        )

    def ready(self, consumer: OwnedEventConsumer) -> bool:
        return (
            consumer.instance_id in self.running
            and consumer.instance_id not in self.not_ready
        )

    def stop(self, consumer: OwnedEventConsumer) -> bool:
        self.events.append("events:stop:" + consumer.instance_id)
        if consumer.instance_id in self.refuse_stop:
            return False
        try:
            info = consumer.metadata_fifo.lstat()
        except OSError:
            return False
        if (info.st_dev, info.st_ino) != (
            consumer.fifo_device,
            consumer.fifo_inode,
        ):
            return False
        self.running.discard(consumer.instance_id)
        return True

    def receipt(self, consumer: OwnedEventConsumer) -> dict[str, object]:
        return {
            "instance_id": consumer.instance_id,
            "alive": self.ready(consumer),
            "error": None,
            "chunks": 0,
            "bytes": 0,
            "observation": None,
        }


class FakeReadiness:
    def __init__(
        self,
        events: list[str],
        shared_memory_root: Path,
        *,
        fail_role: str | None = None,
    ) -> None:
        self.events = events
        self.shared_memory_root = shared_memory_root
        self.fail_role = fail_role
        self.duplicate_field: str | None = None

    def _record(self, kind: str, process: OwnedProcess) -> None:
        self.events.append(f"ready:{kind}:{process.role}")
        if process.role == self.fail_role:
            raise TimedRuntimeError("fixture readiness failure")

    def wait_unix_socket(
        self, path: Path, process: OwnedProcess, timeout: float
    ) -> None:
        del path, timeout
        self._record("unix", process)

    def wait_dbus_name(
        self,
        process: OwnedProcess,
        *,
        name: str,
        timeout: float,
    ) -> None:
        assert name == "org.freedesktop.Avahi"
        del timeout
        self._record("dbus-name", process)

    def wait_udp_endpoints(
        self, process: OwnedProcess, endpoints: object, timeout: float
    ) -> None:
        assert endpoints == ((None, 319), (None, 320), ("127.0.0.1", 9000))
        del timeout
        self._record("udp", process)

    def wait_tcp_endpoint(
        self,
        process: OwnedProcess,
        address: str,
        port: int,
        timeout: float,
    ) -> None:
        del address, port, timeout
        self._record("tcp", process)

    def wait_shared_memory(
        self, process: OwnedProcess, name: str, timeout: float
    ) -> OwnedPath:
        del timeout
        self._record("smi", process)
        path = self.shared_memory_root / name.removeprefix("/")
        path.write_bytes(b"fixture-smi11")
        info = path.lstat()
        return OwnedPath(path, info.st_dev, info.st_ino, "NQPTP_SHARED_MEMORY")

    def wait_avahi_registration(
        self,
        process: OwnedProcess,
        *,
        interface: str,
        address: str,
        name: str,
        airplay_device_id: str,
        port: int,
        timeout: float,
    ) -> PairingFingerprints:
        assert interface == "eth0"
        assert address == "192.168.50.205"
        assert name.startswith("AP2 Radio ")
        assert len(airplay_device_id.split(":")) == 6
        assert 7000 <= port <= 7015
        del timeout
        self._record("mdns", process)

        def fingerprint(field: str) -> bytes:
            scope = "duplicate" if self.duplicate_field == field else airplay_device_id
            return sha256(f"{field}:{scope}".encode()).digest()

        return PairingFingerprints(fingerprint("pi"), fingerprint("psi"), fingerprint("pk"))


class FakeClock:
    def __init__(self) -> None:
        self.value = 100.0

    def monotonic(self) -> float:
        self.value += 0.1
        return self.value


def build_spec(
    tmp_path: Path, count: int = 2, *, provider_base: int = 16200
) -> TimedRuntimeLaunchSpec:
    tmp_path.mkdir(mode=0o700, parents=True, exist_ok=True)
    runtime_root = tmp_path / "run"
    config_root = tmp_path / "config"
    shared_root = runtime_root / "shared"
    shared_memory_root = tmp_path / "shm"
    config_root.mkdir(mode=0o700)
    shared_memory_root.mkdir(mode=0o700)
    state = tmp_path / "pilot-state"
    state.mkdir(mode=0o700)
    devices = tuple(
        PilotDevice(
            f"DEVICE{index}",
            f"192.168.50.{40 + index}",
            (
                f"DEVICE{index}",
                f"192.168.50.{40 + index}",
                "model",
                "27.0.6",
                "sm2",
            ),
            state / f"legacy-receiver-{index}.sock",
        )
        for index in range(count)
    )
    pilot = PilotConfig(
        data_dir=tmp_path,
        database_path=tmp_path / "basswiesn.db",
        devices=devices,
        master=devices[0].device_id,
        receiver_binary_sha256="3" * 64,
        controller_nonce="4" * 32,
        relay_url="http://192.168.50.205:8098/relay/fixture.mp3",
        base_url="http://192.168.50.205:1517",
        listen_host="192.168.50.205",
        listen_port=1517,
        lifetime_seconds=60,
        wait_seconds=10,
        test_volume=1,
        ipc_peer_uid=os.geteuid(),
        status_path=state / "status.json",
        receipt_path=state / "receipt.json",
        stop_path=state / "stop",
    )
    artifact = reviewed_runtime_artifact("linux/arm64")
    topology = build_topology(
        [
            ReceiverRequest(
                device_id=device.device_id,
                display_name=f"Radio {index}",
                listen_address="192.168.50.205",
                listen_interface="eth0",
                identity_seed=sha256(f"receiver-{index}".encode()).digest(),
                port=7000 + index,
            )
            for index, device in enumerate(devices)
        ],
        runtime_artifact=artifact,
        address_scope=AddressScope.RFC1918_LAN,
    )
    provider = prepare_timed_provider_plan(
        pilot,
        runtime_root=shared_root,
        provider_ports={
            device.device_id: provider_base + index
            for index, device in enumerate(devices)
        },
        artifact=artifact,
        topology=topology,
    )
    receivers: list[TimedReceiverLaunchSpec] = []
    for index in range(count):
        config = config_root / f"receiver-{index}.conf"
        rendered_spec = build_shairport_receiver_spec(
            topology,
            provider,
            devices[index].device_id,
            config_path=config,
        )
        config.write_text(render_shairport_config(rendered_spec), encoding="utf-8")
        receivers.append(
            TimedReceiverLaunchSpec(
                role=f"receiver-{index}",
                shairport=rendered_spec,
            )
        )
    lease = config_root / "network-lease.json"
    lease.write_text("{}\n", encoding="utf-8")
    return TimedRuntimeLaunchSpec(
        activation_nonce="1" * 32,
        deployment_digest=provider.deployment_digest,
        artifact=artifact,
        interface="eth0",
        namespace_address="192.168.50.205",
        runtime_root=runtime_root,
        config_root=config_root,
        shared_root=shared_root,
        network_lease_path=lease,
        code_manifest_sha256="5" * 64,
        receivers=tuple(receivers),
        shared_memory_root=shared_memory_root,
        expected_uid=os.geteuid(),
        expected_gid=os.getegid(),
    )


@pytest.fixture(name="tmp_path")
def short_runtime_root() -> Iterator[Path]:
    # xdist's worker + test name can consume almost the entire 107-byte
    # AF_UNIX pathname before the runtime adds its receiver-specific suffix.
    # Keep one private directory per test, not a shared fixed socket path.
    with TemporaryDirectory(prefix="bw-ap2-", dir="/tmp") as directory:
        yield Path(directory)


@pytest.fixture(autouse=True)
def fixture_service_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """The production contract stays 10001; temp files belong to the test UID."""

    monkeypatch.setattr(subject, "SERVICE_UID", os.geteuid())
    monkeypatch.setattr(subject, "SERVICE_GID", os.getegid())
    monkeypatch.setattr(bundle_subject, "SERVICE_UID", os.geteuid())
    monkeypatch.setattr(bundle_subject, "SERVICE_GID", os.getegid())


def make_supervisor(
    spec: TimedRuntimeLaunchSpec,
    events: list[str],
    *,
    fail_role: str | None = None,
) -> tuple[TimedRuntimeSupervisor, FakeProcesses, FakeProviders]:
    processes = FakeProcesses(events)
    providers = FakeProviders(events)
    return (
        TimedRuntimeSupervisor(
            spec,
            processes=processes,
            providers=providers,
            event_consumers=FakeEventConsumers(events),
            readiness=FakeReadiness(
                events, spec.shared_memory_root, fail_role=fail_role
            ),
            artifacts=FakeArtifacts(events),
            environment=FakeEnvironment(events),
            clock=FakeClock(),
        ),
        processes,
        providers,
    )


def test_shared_namespace_unique_ports_start_and_stop_in_safe_order(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    supervisor, _processes, _providers = make_supervisor(build_spec(tmp_path), events)
    receipt = supervisor.start()
    assert receipt["state"] == "READY"
    assert receipt["hardware_validation"] == "NOT_RUN"
    assert receipt["radio_writes"] == 0
    assert [item["endpoint"] for item in receipt["receivers"]] == [
        "192.168.50.205:7000",
        "192.168.50.205:7001",
    ]
    assert events[:4] == [
        "artifact:verify",
        "environment:verify",
        "provider:start:" + supervisor.spec.receivers[0].instance_id,
        "provider:start:" + supervisor.spec.receivers[1].instance_id,
    ]
    assert events.index("events:start:" + supervisor.spec.receivers[1].instance_id) > events.index(
        "provider:start:" + supervisor.spec.receivers[1].instance_id
    )
    assert events.index("process:start:dbus") > events.index(
        "events:start:" + supervisor.spec.receivers[1].instance_id
    )
    assert events.count("ready:mdns:receiver-0") == 1
    assert events.count("ready:mdns:receiver-1") == 1
    assert events.index("process:start:receiver-1") < events.index("ready:mdns:receiver-0")
    supervisor.stop()
    assert supervisor.state is RuntimeState.STOPPED
    assert events[-9:] == [
        "process:stop:receiver-1",
        "process:stop:receiver-0",
        "process:stop:nqptp",
        "process:stop:avahi",
        "process:stop:dbus",
        "events:stop:" + supervisor.spec.receivers[1].instance_id,
        "events:stop:" + supervisor.spec.receivers[0].instance_id,
        "provider:stop:" + supervisor.spec.receivers[1].instance_id,
        "provider:stop:" + supervisor.spec.receivers[0].instance_id,
    ]
    assert not any(receiver.metadata_fifo.exists() for receiver in supervisor.spec.receivers)


def test_readiness_failure_rolls_back_only_started_resources(tmp_path: Path) -> None:
    events: list[str] = []
    supervisor, processes, providers = make_supervisor(
        build_spec(tmp_path), events, fail_role="receiver-1"
    )
    with pytest.raises(TimedRuntimeError, match="fixture readiness failure"):
        supervisor.start()
    assert supervisor.state is RuntimeState.FAILED
    assert not processes.running
    assert not providers.sockets
    assert events.index("process:stop:receiver-1") < events.index(
        "process:stop:receiver-0"
    )
    assert supervisor.receipt()["hardware_validation"] == "NOT_RUN"


@pytest.mark.parametrize("lost_resource", ["child", "provider", "metadata", "clock"])
def test_last_receiver_cannot_hide_a_lost_first_receiver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lost_resource: str,
) -> None:
    events: list[str] = []
    supervisor, processes, providers = make_supervisor(build_spec(tmp_path), events)
    first = supervisor.spec.receivers[0]
    original = supervisor.readiness.wait_avahi_registration

    def lose_first_room(process: OwnedProcess, **kwargs: object) -> PairingFingerprints:
        identity = original(process, **kwargs)
        if process.role != "receiver-1":
            return identity
        if lost_resource == "child":
            processes.running.remove(next(p.pid for p in supervisor.children if p.role == first.role))
        elif lost_resource == "provider":
            providers.not_ready.add(first.instance_id)
        elif lost_resource == "metadata":
            assert isinstance(supervisor.event_consumers, FakeEventConsumers)
            supervisor.event_consumers.not_ready.add(first.instance_id)
        else:
            path = supervisor.spec.shared_memory_root / first.nqptp_shared_memory_interface[1:]
            path.unlink()
        return identity

    monkeypatch.setattr(supervisor.readiness, "wait_avahi_registration", lose_first_room)
    with pytest.raises(TimedRuntimeError, match="readiness"):
        supervisor.start()
    assert supervisor.state is RuntimeState.FAILED
    assert not processes.running and not providers.sockets
    assert not supervisor.lock_path.exists()


@pytest.mark.parametrize("field", ["pk", "pi", "psi"])
def test_distinct_ports_and_names_cannot_mask_shared_pairing_identity(
    tmp_path: Path, field: str,
) -> None:
    supervisor, processes, providers = make_supervisor(build_spec(tmp_path), [])
    assert isinstance(supervisor.readiness, FakeReadiness)
    supervisor.readiness.duplicate_field = field
    with pytest.raises(TimedRuntimeError, match="pairing identity collision"):
        supervisor.start()
    assert supervisor.state is RuntimeState.FAILED
    assert not processes.running and not providers.sockets
    assert not supervisor.lock_path.exists()


def test_swapped_clock_inode_after_start_requires_reconciliation(tmp_path: Path) -> None:
    supervisor, _, _ = make_supervisor(build_spec(tmp_path), [])
    supervisor.start()
    clock = next(item for item in supervisor.owned_paths if item.kind == "NQPTP_SHARED_MEMORY")
    clock.path.rename(clock.path.with_suffix(".original"))
    clock.path.write_bytes(b"foreign")
    assert not supervisor._runtime_healthy()
    assert supervisor.stop()["state"] == "RECOVERY_REQUIRED"
    assert supervisor.lock_path.exists()
    assert clock.path.read_bytes() == b"foreign"


def test_started_provider_is_owned_before_failed_readiness(tmp_path: Path) -> None:
    events: list[str] = []
    supervisor, _processes, providers = make_supervisor(build_spec(tmp_path, 1), events)
    instance = supervisor.spec.receivers[0].instance_id
    providers.not_ready.add(instance)
    with pytest.raises(TimedRuntimeError, match="provider runtime did not become ready"):
        supervisor.start()
    assert "provider:start:" + instance in events
    assert "provider:stop:" + instance in events
    assert not providers.sockets
    assert supervisor.state is RuntimeState.FAILED


def test_real_provider_adapter_transfers_ownership_before_socket_readiness(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    spec = build_spec(tmp_path, 1)
    receiver = spec.receivers[0]

    class IncompleteRuntime:
        backend_socket = receiver.backend_socket
        provider_host = receiver.provider_host
        provider_port = receiver.provider_port
        expected_apserver_ips = frozenset({receiver.radio_ip})
        provider = type("Provider", (), {"instance_id": receiver.instance_id})()
        bound_port = receiver.provider_port
        stats = type("Stats", (), {"last_error": None})()
        closed = False

        def start(self) -> None:
            # A returned start with an invalid path must still be owned and
            # reach close() after ready() fails.
            self.backend_socket.write_text("not a socket", encoding="ascii")

        def close(self) -> None:
            self.closed = True
            self.backend_socket.unlink(missing_ok=True)

    runtime = IncompleteRuntime()
    processes = FakeProcesses(events)
    supervisor = TimedRuntimeSupervisor(
        spec,
        processes=processes,
        providers=subject.TimedProviderBackend({receiver.instance_id: runtime}),
        event_consumers=FakeEventConsumers(events),
        readiness=FakeReadiness(events, spec.shared_memory_root),
        artifacts=FakeArtifacts(events),
        environment=FakeEnvironment(events),
        clock=FakeClock(),
    )
    with pytest.raises(TimedRuntimeError, match="provider runtime did not become ready"):
        supervisor.start()
    assert runtime.closed is True
    assert not receiver.backend_socket.exists()
    assert supervisor.state is RuntimeState.FAILED


def test_unowned_process_prevents_successful_teardown(tmp_path: Path) -> None:
    events: list[str] = []
    supervisor, processes, _providers = make_supervisor(build_spec(tmp_path, 1), events)
    supervisor.start()
    processes.refuse_stop.add("receiver-0")
    receipt = supervisor.stop()
    assert receipt["state"] == "RECOVERY_REQUIRED"
    assert receipt["children"][0]["role"] == "dbus"


def test_replaced_resource_preserves_owner_lock_for_reconciliation(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    supervisor, _processes, _providers = make_supervisor(build_spec(tmp_path, 1), events)
    supervisor.start()
    fifo = supervisor.spec.receivers[0].metadata_fifo
    lock = supervisor._lock_file
    assert lock is not None
    pin, = supervisor._fifo_pins.values()
    initial = fifo.lstat()
    fifo.unlink()
    os.mkfifo(fifo, 0o600)
    assert os.fstat(pin).st_nlink == 0
    assert fifo.lstat().st_ino != initial.st_ino
    assert not supervisor._runtime_healthy()
    assert supervisor.stop()["state"] == "RECOVERY_REQUIRED"
    assert supervisor.lock_path.exists()
    assert fifo.exists()
    assert lock.closed and not supervisor._fifo_pins
    with pytest.raises(OSError) as exc:
        os.fstat(pin)
    assert exc.value.errno == errno.EBADF
    assert supervisor.stop()["state"] == "RECOVERY_REQUIRED"
    assert supervisor.lock_path.exists() and fifo.exists()


def test_metadata_pins_neither_open_fifo_ends_nor_survive_stop(tmp_path: Path) -> None:
    supervisor, _, _ = make_supervisor(build_spec(tmp_path), [])
    supervisor.start()
    pins = list(supervisor._fifo_pins.values())
    assert len(pins) == len(supervisor.spec.receivers)
    try:
        for receiver, fd in zip(supervisor.spec.receivers, pins, strict=True):
            assert not os.get_inheritable(fd)
            # Fake consumers never open a reader. A writer must still get
            # ENXIO and a reader must immediately see EOF, not EAGAIN.
            with pytest.raises(OSError) as exc:
                os.open(receiver.metadata_fifo, os.O_WRONLY | os.O_NONBLOCK)
            assert exc.value.errno == errno.ENXIO
            reader = os.open(receiver.metadata_fifo, os.O_RDONLY | os.O_NONBLOCK)
            try:
                assert os.read(reader, 1) == b""
            finally:
                os.close(reader)
    finally:
        supervisor.stop()
    assert supervisor.state is RuntimeState.STOPPED
    assert not supervisor.lock_path.exists()
    for fd in pins:
        with pytest.raises(OSError) as exc:
            os.fstat(fd)
        assert exc.value.errno == errno.EBADF


def test_failure_to_pin_second_fifo_does_not_authorize_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    supervisor, _, _ = make_supervisor(build_spec(tmp_path), [])
    target = supervisor.spec.receivers[1].metadata_fifo
    original = os.open
    pins: list[int] = []

    def fail_pin(path, flags, *args, **kwargs):
        if path == target and flags & os.O_PATH:
            raise OSError(errno.EMFILE, "no descriptors")
        fd = original(path, flags, *args, **kwargs)
        if flags & os.O_PATH:
            pins.append(fd)
        return fd

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", fail_pin)
        with pytest.raises(TimedRuntimeError, match="activation failed"):
            supervisor.start()
    assert supervisor.state is RuntimeState.RECOVERY_REQUIRED
    assert supervisor.lock_path.exists() and supervisor._lock_file is None
    assert target.exists() and len(pins) == 1
    with pytest.raises(OSError) as exc:
        os.fstat(pins[0])
    assert exc.value.errno == errno.EBADF


def test_provider_stop_failure_requires_recovery(tmp_path: Path) -> None:
    events: list[str] = []
    supervisor, _processes, providers = make_supervisor(build_spec(tmp_path, 1), events)
    supervisor.start()
    providers.refuse_stop.add(supervisor.spec.receivers[0].instance_id)
    assert supervisor.stop()["state"] == "RECOVERY_REQUIRED"


def test_dead_owned_child_is_cleaned_but_reported_failed(tmp_path: Path) -> None:
    events: list[str] = []
    supervisor, processes, _providers = make_supervisor(build_spec(tmp_path, 1), events)
    supervisor.start()
    receiver = next(item for item in supervisor.children if item.role == "receiver-0")
    processes.running.discard(receiver.pid)
    assert supervisor.stop()["state"] == "FAILED"
    assert not processes.running


def test_failed_but_owned_metadata_reader_allows_complete_teardown(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    supervisor, _processes, providers = make_supervisor(build_spec(tmp_path, 1), events)
    supervisor.start()
    consumer = supervisor.owned_event_consumers[0]
    assert isinstance(supervisor.event_consumers, FakeEventConsumers)
    supervisor.event_consumers.running.discard(consumer.instance_id)
    assert supervisor.stop()["state"] == "FAILED"
    assert not providers.sockets
    assert any(item.startswith("provider:stop:") for item in events)


def test_unstoppable_metadata_reader_preserves_provider_for_reconciliation(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    supervisor, _processes, providers = make_supervisor(build_spec(tmp_path, 1), events)
    supervisor.start()
    consumer = supervisor.owned_event_consumers[0]
    assert isinstance(supervisor.event_consumers, FakeEventConsumers)
    supervisor.event_consumers.refuse_stop.add(consumer.instance_id)
    assert supervisor.stop()["state"] == "RECOVERY_REQUIRED"
    assert providers.sockets
    assert not any(item.startswith("provider:stop:") for item in events)


def test_existing_metadata_fifo_is_never_replaced(tmp_path: Path) -> None:
    events: list[str] = []
    spec = build_spec(tmp_path, 1)
    spec.runtime_root.mkdir(mode=0o700)
    spec.shared_root.mkdir(mode=0o700)
    spec.receivers[0].metadata_fifo.write_text("foreign", encoding="utf-8")
    supervisor, _processes, _providers = make_supervisor(spec, events)
    with pytest.raises(TimedRuntimeError, match="metadata FIFO already exists"):
        supervisor.start()
    assert spec.receivers[0].metadata_fifo.read_text(encoding="utf-8") == "foreign"


def test_duplicate_receiver_endpoint_is_rejected(tmp_path: Path) -> None:
    spec = build_spec(tmp_path)
    duplicate_receiver = replace(spec.receivers[0], role="receiver-copy")
    with pytest.raises(TimedRuntimeError, match="ownership collision"):
        replace(spec, receivers=(spec.receivers[0], duplicate_receiver)).validate()


@pytest.mark.parametrize("role", ["dbus", "nqptp", "avahi"])
def test_receiver_cannot_alias_a_shared_daemon_role(tmp_path: Path, role: str) -> None:
    spec = build_spec(tmp_path, 1)
    with pytest.raises(TimedRuntimeError, match="ownership collision"):
        replace(spec, receivers=(replace(spec.receivers[0], role=role),)).validate()


def test_receiver_and_provider_endpoint_overlap_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(TimedProviderPlanError, match="unique and unowned"):
        build_spec(tmp_path, provider_base=7000).validate()


def test_paths_interface_and_identity_are_fail_closed(tmp_path: Path) -> None:
    spec = build_spec(tmp_path, 1)
    with pytest.raises(TimedRuntimeError):
        replace(spec, interface='eth0"; include "/tmp/x"').validate()
    with pytest.raises(TimedRuntimeError):
        replace(spec, expected_uid=os.geteuid() + 1).validate()
    escaped = replace(
        spec.receivers[0],
        shairport=replace(
            spec.receivers[0].shairport,
            target=replace(
                spec.receivers[0].shairport.target,
                metadata_fifo=tmp_path / "foreign",
            ),
        ),
    )
    with pytest.raises(TimedRuntimeError):
        replace(spec, receivers=(escaped,)).validate()


def test_real_fifo_consumer_feeds_allowlisted_adapter_and_stops_cleanly(
    tmp_path: Path,
) -> None:
    spec = build_spec(tmp_path, 1)
    spec.runtime_root.mkdir(mode=0o700)
    spec.shared_root.mkdir(mode=0o700)
    receiver = spec.receivers[0]
    os.mkfifo(receiver.metadata_fifo, 0o600)
    backend = FifoEventConsumerBackend()
    runtime = FakeGenerationRuntime()
    provider = OwnedProvider(
        receiver.instance_id,
        receiver.backend_socket,
        1,
        2,
        receiver.provider_host,
        receiver.provider_port,
        runtime,
    )
    consumer = backend.start(
        receiver,
        provider,
        session_seed=spec.event_session_id,
    )
    writer = os.open(receiver.metadata_fifo, os.O_WRONLY | os.O_NONBLOCK)
    try:
        os.write(
            writer,
            b"<item><type>73736e63</type><code>70626567</code>"
            b"<length>0</length><data encoding=\"base64\"></data></item>",
        )
        deadline = time.monotonic() + 2
        while backend.receipt(consumer)["chunks"] == 0:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        evidence = backend.receipt(consumer)
        assert evidence["error"] is None
        assert evidence["observation"]["active"] is True
        assert backend.stop(consumer)
    finally:
        os.close(writer)


def test_receiver_event_sessions_are_distinct_with_equal_provider_generations(
    tmp_path: Path,
) -> None:
    spec = build_spec(tmp_path, 2)
    spec.runtime_root.mkdir(mode=0o700)
    spec.shared_root.mkdir(mode=0o700)
    backend = FifoEventConsumerBackend()
    consumers: list[OwnedEventConsumer] = []
    writers: list[int] = []
    try:
        for receiver in spec.receivers:
            os.mkfifo(receiver.metadata_fifo, 0o600)
            runtime = FakeGenerationRuntime()
            provider = OwnedProvider(
                receiver.instance_id,
                receiver.backend_socket,
                1,
                2,
                receiver.provider_host,
                receiver.provider_port,
                runtime,
            )
            consumer = backend.start(
                receiver,
                provider,
                session_seed=spec.event_session_id,
            )
            consumers.append(consumer)
            writers.append(os.open(receiver.metadata_fifo, os.O_WRONLY | os.O_NONBLOCK))

        for writer in writers:
            os.write(writer, _wire_control("pbeg"))
        deadline = time.monotonic() + 2
        while any(backend.receipt(item)["chunks"] == 0 for item in consumers):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        sessions = {
            str(backend.receipt(item)["observation"]["session"])
            for item in consumers
        }
        assert len(sessions) == 2
    finally:
        for consumer in consumers:
            assert backend.stop(consumer)
        for writer in writers:
            os.close(writer)


class FakeGenerationRuntime:
    def __init__(self) -> None:
        self.process_epoch = 1
        self.session_generation = 1
        self.active = True
        self.stats = self
        self.last_error: str | None = None

    @property
    def session_readback(self) -> TimedProviderSessionReadback:
        return TimedProviderSessionReadback(
            process_epoch=self.process_epoch,
            session_generation=self.session_generation,
            queue_generation=1,
            last_sequence=1,
            active=self.active,
        )


def _wire_control(code: str) -> bytes:
    return (
        "<item><type>73736e63</type><code>"
        + code.encode("ascii").hex()
        + "</code><length>0</length><data encoding=\"base64\"></data></item>"
    ).encode("ascii")


def _wire_track(track: str) -> bytes:
    data = track.encode()
    return (
        _wire_control("mdst")
        + b"<item><type>636f7265</type><code>6d696e6d</code>"
        + f'<length>{len(data)}</length><data encoding="base64">'.encode()
        + base64.b64encode(data)
        + b"</data></item>"
        + _wire_control("mden")
    )


def _await(predicate: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 2.5
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.01)


@contextmanager
def _metadata_fixture(
    tmp_path: Path, *, active: bool = True,
) -> Iterator[tuple[TimedRuntimeSupervisor, FakeGenerationRuntime, OwnedEventConsumer, int]]:
    spec = build_spec(tmp_path, 1)
    spec.runtime_root.mkdir(mode=0o700)
    spec.shared_root.mkdir(mode=0o700)
    receiver = spec.receivers[0]
    os.mkfifo(receiver.metadata_fifo, 0o600)
    runtime = FakeGenerationRuntime()
    runtime.active = active
    provider = OwnedProvider(
        receiver.instance_id, receiver.backend_socket, 1, 2,
        receiver.provider_host, receiver.provider_port, runtime,
    )
    supervisor, _, _ = make_supervisor(spec, [])
    backend = FifoEventConsumerBackend()
    supervisor.event_consumers = backend
    supervisor.owned_providers.append(provider)
    consumer = backend.start(receiver, provider, session_seed=spec.event_session_id)
    supervisor.owned_event_consumers.append(consumer)
    supervisor.state = RuntimeState.READY
    writer = os.open(receiver.metadata_fifo, os.O_WRONLY | os.O_NONBLOCK)
    try:
        yield supervisor, runtime, consumer, writer
    finally:
        os.close(writer)
        assert backend.stop(consumer)


@pytest.mark.parametrize("change", ["idle", "session", "process", "backwards", "invalid", "error"])
def test_worker_retires_text_without_waiting_for_more_fifo_events(tmp_path: Path, change: str) -> None:
    with _metadata_fixture(tmp_path) as (_, runtime, consumer, writer):
        worker = subject._event_worker(consumer)
        os.write(writer, _wire_track("Private previous title"))
        _await(lambda: worker.snapshot()["chunks"] == 1)
        assert worker.snapshot()["observation"] is not None
        if change == "idle":
            runtime.active = False
        elif change == "session":
            runtime.session_generation += 1
        elif change == "process":
            runtime.process_epoch += 1
        elif change == "backwards":
            runtime.session_generation -= 1
        elif change == "error":
            runtime.last_error = "BACKEND_CONNECTION_FAILED"
        else:
            runtime.active = None  # type: ignore[assignment]
        _await(lambda: worker.snapshot()["observation"] is None)
        assert worker.latest is None
        if change in {"backwards", "invalid", "error"}:
            _await(lambda: not worker.thread.is_alive())
            assert worker.snapshot()["error"] == (
                "PROVIDER_GENERATION_READBACK_FAILED" if change == "error" else "METADATA_READER_FAILED"
            )
        elif change == "idle":
            assert worker.snapshot()["provider_generation"] is None
            assert worker.adapter is None
            runtime.active = True
            os.write(writer, _wire_track("Late same-generation title"))
            _await(lambda: worker.unbound_bytes > 0)
            assert worker.latest is None
        else:
            _await(lambda: worker.snapshot()["provider_generation"] == [
                runtime.process_epoch, runtime.session_generation,
            ])


def test_unbound_and_cross_session_fifo_bytes_are_not_replayed(monkeypatch: pytest.MonkeyPatch) -> None:
    # Drive real nonblocking pipe reads deterministically, including the
    # case where an entire old batch was queued before a producer switch.
    read_fd, write_fd = os.pipe2(os.O_NONBLOCK)
    runtime = FakeGenerationRuntime()
    runtime.active = False
    worker = subject._FifoEventWorker(
        fd=read_fd, receiver_name="AP2 Radio", session_seed="a" * 32,
        generation_reader=lambda: runtime.session_readback, clock=FakeClock(),
    )
    try:
        old = _wire_track("Before provider start")
        os.write(write_fd, old)
        runtime.active = True
        worker._poll()
        assert worker.unbound_bytes == len(old)
        assert worker.adapter is None and worker.latest is None
        worker._poll()
        assert worker.generation == (1, 1)
        os.write(write_fd, _wire_track("First title"))
        worker._poll()
        assert worker.latest is not None and worker.latest.fields == {"track": "First title"}
        first_session = worker.latest.session
        split = _wire_track("Unfinished")
        os.write(write_fd, split[:-4])
        worker._poll()
        stale = split[-4:] + _wire_track("Queued before restart")
        os.write(write_fd, stale)
        runtime.session_generation = 2
        worker._poll()
        assert worker.latest is None and worker.adapter is None
        assert worker.unbound_bytes == len(old) + len(stale)
        worker._poll()
        assert worker.generation == (1, 2)
        os.write(write_fd, _wire_control("mden"))
        worker._poll()
        assert worker.latest is not None and not worker.latest.fields
        os.write(write_fd, _wire_track("Second title"))
        worker._poll()
        assert worker.latest.session != first_session
        assert worker.latest.fields == {"track": "Second title"}

        assert worker.adapter is not None
        feed = worker.adapter.feed

        def disconnected(chunk: bytes, *, observed_monotonic: float) -> subject.TimedReceiverObservation:
            result = feed(chunk, observed_monotonic=observed_monotonic)
            runtime.active = False
            return result

        monkeypatch.setattr(worker.adapter, "feed", disconnected)
        interrupted = _wire_track("Disconnected during processing")
        os.write(write_fd, interrupted)
        worker._poll()
        assert worker.latest is None and worker.adapter is None
        assert worker.unbound_bytes == len(old) + len(stale) + len(interrupted)
    finally:
        os.close(write_fd)
        os.close(read_fd)


def test_bound_first_title_does_not_need_a_fifo_refresh_or_replay_unbound_bytes() -> None:
    read_fd, write_fd = os.pipe2(os.O_NONBLOCK)
    runtime = FakeGenerationRuntime()
    runtime.active = False
    calls: list[TimedOutputGeneration] = []

    def take(generation: TimedOutputGeneration) -> dict[str, bytes] | None:
        calls.append(generation)
        if generation.session_generation == 1:
            return {"minm": b"Current title", "asar": b"Current artist"}
        # A player change at the handoff must invalidate the entire snapshot.
        runtime.session_generation += 1
        return {"minm": b"Interrupted"}

    worker = subject._FifoEventWorker(
        fd=read_fd, receiver_name="AP2 Radio", session_seed="a" * 32,
        generation_reader=lambda: runtime.session_readback, clock=FakeClock(), take_title=take,
    )
    try:
        os.write(write_fd, _wire_control("copl") + _wire_track("Wrong session"))
        worker._poll()
        assert not calls and worker.latest is None
        runtime.active = True
        worker._poll()
        assert calls == [TimedOutputGeneration(1, 1)]
        assert worker.latest is not None
        assert worker.latest.fields == {"track": "Current title", "artist": "Current artist"}
        assert "Current" not in repr(worker.snapshot())
        counts = worker.snapshot()["display_counts"]
        assert isinstance(counts, dict)
        assert counts["unbound_title"] == counts["native_title"] == counts["text_visible"] == 1
        assert counts["unbound_command"] == 1
        assert counts["bound_title"] == 0
        os.write(write_fd, _wire_control("copl") + _wire_control("PICT") + _wire_track("Next song"))
        worker._poll()
        assert worker.latest.fields == {"track": "Next song"}
        new_counts = worker.snapshot()["display_counts"]
        assert isinstance(new_counts, dict)
        assert new_counts["bound_batch_start"] == new_counts["bound_batch_end"] == new_counts["bound_title"] == 1
        assert new_counts["bound_command"] == new_counts["bound_picture"] == 1
        assert "Next song" not in repr(worker.snapshot()) and counts["bound_title"] == 0
        runtime.session_generation = 2
        worker._poll()
        assert calls[-1] == TimedOutputGeneration(1, 2)
        assert worker.adapter is None and worker.latest is None
    finally:
        os.close(write_fd)
        os.close(read_fd)


def test_only_live_generation_exposes_a_private_display_heartbeat(tmp_path: Path) -> None:
    with _metadata_fixture(tmp_path) as (supervisor, runtime, consumer, writer):
        worker = subject._event_worker(consumer)
        instance = consumer.instance_id
        generation = TimedOutputGeneration(1, 1)

        def display() -> dict[str, object] | None:
            return supervisor.display_observation(instance, generation)

        assert display() is None
        os.write(writer, _wire_control("pbeg"))
        _await(lambda: worker.snapshot()["chunks"] == 1)
        assert display() is None
        os.write(writer, _wire_track("Track with ü"))
        _await(lambda: worker.snapshot()["chunks"] == 2)
        first = display()
        assert first is not None
        assert set(first) == {"version", "session", "sequence", "observed_monotonic", "active", "fields"}
        assert first["version"] == 1 and first["active"] is True
        assert first["fields"] == {"track": "Track with ü"}
        assert supervisor.display_observation("another", generation) is None
        assert supervisor.display_observation(instance, TimedOutputGeneration(1, 2)) is None
        with worker.lock:
            assert display() is None
        supervisor.state = RuntimeState.STARTING
        assert display() is None
        supervisor.state = RuntimeState.READY
        assert "Track with" not in repr(supervisor.receipt())
        supervisor._write_receipt()
        assert b"Track with" not in supervisor.receipt_path.read_bytes()
        assert isinstance(first["fields"], dict)
        first["fields"].clear()
        _await(lambda: (display() or {}).get("sequence", 0) > first["sequence"])
        next_display = display()
        assert next_display is not None
        assert next_display["fields"] == {"track": "Track with ü"}
        assert next_display["observed_monotonic"] > first["observed_monotonic"]
        assert worker.snapshot()["chunks"] == 2
        os.write(writer, _wire_control("pend"))
        _await(lambda: worker.snapshot()["chunks"] == 3)
        ended = display()
        assert ended is not None and ended["active"] is False and ended["fields"] == {}
        runtime.active = False
        _await(lambda: display() is None)
    assert worker.latest is None


def test_inactive_fifo_never_grants_display_authority_or_saves_bytes(tmp_path: Path) -> None:
    with _metadata_fixture(tmp_path, active=False) as (supervisor, runtime, consumer, writer):
        worker = subject._event_worker(consumer)
        generation = TimedOutputGeneration(1, 1)
        before = _wire_track("Unbound")
        os.write(writer, before)
        _await(lambda: worker.unbound_bytes == len(before))
        assert worker.latest is None and worker.adapter is None
        assert worker.chunks == worker.bytes == 0
        assert supervisor.display_observation(consumer.instance_id, generation) is None
        runtime.active = True
        _await(lambda: worker.snapshot()["provider_generation"] == [1, 1])
        assert supervisor.display_observation(consumer.instance_id, generation) is None
        os.write(writer, _wire_track("Bound"))
        _await(lambda: worker.chunks == 1)
        assert supervisor.display_observation(consumer.instance_id, generation) is not None
        # A caller holding an old runtime handle cannot access display text
        # after another FIFO has been substituted at the expected path.
        original = consumer.metadata_fifo.with_suffix(".original")
        consumer.metadata_fifo.rename(original)
        try:
            os.mkfifo(consumer.metadata_fifo, 0o600)
            assert supervisor.display_observation(consumer.instance_id, generation) is None
        finally:
            original.replace(consumer.metadata_fifo)
    assert worker.latest is None and worker.adapter is None


def test_fifo_consumer_rearms_only_for_new_owned_provider_generation(
    tmp_path: Path,
) -> None:
    spec = build_spec(tmp_path, 1)
    spec.runtime_root.mkdir(mode=0o700)
    spec.shared_root.mkdir(mode=0o700)
    receiver = spec.receivers[0]
    os.mkfifo(receiver.metadata_fifo, 0o600)
    runtime = FakeGenerationRuntime()
    provider = OwnedProvider(
        receiver.instance_id,
        receiver.backend_socket,
        1,
        2,
        receiver.provider_host,
        receiver.provider_port,
        runtime,
    )
    backend = FifoEventConsumerBackend()
    consumer = backend.start(
        receiver,
        provider,
        session_seed=spec.event_session_id,
    )
    writer = os.open(receiver.metadata_fifo, os.O_WRONLY | os.O_NONBLOCK)

    def wait_chunks(count: int) -> dict[str, object]:
        deadline = time.monotonic() + 2
        while backend.receipt(consumer)["chunks"] < count:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return backend.receipt(consumer)

    try:
        os.write(writer, _wire_control("pbeg"))
        first = wait_chunks(1)
        first_session = first["observation"]["session"]
        assert first["observation"]["active"] is True

        os.write(writer, _wire_control("pend"))
        ended = wait_chunks(2)
        assert ended["observation"]["active"] is False
        assert ended["observation"]["session"] == first_session

        os.write(writer, _wire_control("pbeg"))
        late = wait_chunks(3)
        assert late["observation"]["active"] is False
        assert late["observation"]["session"] == first_session

        runtime.session_generation = 2
        # A new producer must first acquire an empty FIFO boundary.
        _await(lambda: backend.receipt(consumer)["provider_generation"] == [1, 2])
        os.write(writer, _wire_control("pbeg"))
        second = wait_chunks(4)
        assert second["observation"]["active"] is True
        assert second["observation"]["session"] != first_session
        assert second["provider_generation"] == [1, 2]
        assert backend.stop(consumer)
    finally:
        os.close(writer)


def test_activation_nonce_is_never_written_or_used_as_event_session(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    supervisor, _processes, _providers = make_supervisor(build_spec(tmp_path, 1), events)
    supervisor.start()
    assert supervisor.spec.activation_nonce not in supervisor.lock_path.read_text(
        encoding="ascii"
    )
    receipt = supervisor.receipt()
    assert supervisor.spec.activation_nonce not in repr(receipt)
    assert receipt["activation_owner_digest"] == supervisor.spec.owner_digest
    assert len(supervisor.spec.event_session_id) == 32
    supervisor.stop()


def test_avahi_parse_requires_exact_resolved_registration() -> None:
    assert subject._dbus_name_has_owner_command(
        Path("/usr/bin/gdbus"),
        bus_address="unix:path=/run/private-bus",
        name="org.freedesktop.Avahi",
    ) == [
        "/usr/bin/gdbus",
        "call",
        "--address=unix:path=/run/private-bus",
        "--dest",
        "org.freedesktop.DBus",
        "--object-path",
        "/org/freedesktop/DBus",
        "--method",
        "org.freedesktop.DBus.NameHasOwner",
        "org.freedesktop.Avahi",
    ]
    assert subject._avahi_resolve_command(
        Path("/usr/bin/gdbus"),
        bus_address="unix:path=/run/private-bus",
        interface_index=2,
        name="AP2 Sound Big",
    ) == [
        "/usr/bin/gdbus",
        "call",
        "--address=unix:path=/run/private-bus",
        "--dest",
        "org.freedesktop.Avahi",
        "--object-path",
        "/",
        "--method",
        "org.freedesktop.Avahi.Server.ResolveService",
        "--",
        "2",
        "0",
        "AP2 Sound Big",
        "_airplay._tcp",
        "local",
        "0",
        "0",
    ]
    output = (
        "(2, 0, 'AP2 Sound Big', '_airplay._tcp', 'local', 'host.local', "
        "0, '192.168.50.205', uint16 7000, [[byte 0x01]], uint32 13)\n"
    )
    # Parsing alone does not impose a hostname on unbound services.
    registration = subject._parse_avahi_resolve_result(output)
    assert registration.hostname == "host.local"
    assert registration.endpoint == (
        2,
        0,
        "AP2 Sound Big",
        "_airplay._tcp",
        "local",
        0,
        "192.168.50.205",
        7000,
    )
    with pytest.raises(TimedRuntimeError, match="malformed"):
        subject._parse_avahi_resolve_result("not a GVariant reply")
    with pytest.raises(TimedRuntimeError, match="malformed"):
        subject._parse_avahi_resolve_result(output.split("[byte", 1)[0])
    # GLib quotes strings containing an apostrophe with double quotes.
    quoted = output.replace("'AP2 Sound Big'", '"AP2 Mama\'s Büro"')
    assert subject._parse_avahi_resolve_result(quoted).endpoint[2] == "AP2 Mama's Büro"
    for malformed in ("[byte 0x01]", "[[byte 0xGG]]", "[[byte 0x01],]", "[[1]]"):
        with pytest.raises(TimedRuntimeError, match="malformed"):
            subject._parse_avahi_resolve_result(output.replace("[[byte 0x01]]", malformed))


def test_linux_readiness_requires_avahi_owner_on_private_bus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    processes = FakeProcesses(events)
    avahi = processes.spawn("avahi", ("fixture",), env={})
    observed: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: object) -> object:
        observed.append(argv)
        return linux.subprocess.CompletedProcess(
            argv,
            0,
            stdout=b"(true,)\n",
            stderr=b"",
        )

    monkeypatch.setattr(linux.subprocess, "run", fake_run)
    backend = LinuxReadinessBackend(
        processes,
        gdbus=Path("/usr/bin/gdbus"),
        dbus_address="unix:path=/run/private-bus",
    )
    backend.wait_dbus_name(
        avahi,
        name="org.freedesktop.Avahi",
        timeout=1.0,
    )
    assert observed == [
        subject._dbus_name_has_owner_command(
            Path("/usr/bin/gdbus"),
            bus_address="unix:path=/run/private-bus",
            name="org.freedesktop.Avahi",
        )
    ]


@pytest.mark.parametrize(
    "fault",
    [
        None, "wrong_id", "duplicate_id", "missing_txt", "short_pk", "wrong_pk",
        "bad_pi", "missing_psi", "wrong_port", "wrong_raop_name", "wrong_service", "wrong_interface",
        "default_host", "airplay_sibling_host", "raop_sibling_host", "other_address_host",
    ],
)
def test_linux_readiness_resolves_exact_service_pair_on_private_bus(
    monkeypatch: pytest.MonkeyPatch, fault: str | None,
) -> None:
    events: list[str] = []
    processes = FakeProcesses(events)
    receiver = processes.spawn("receiver-0", ("fixture",), env={})
    observed: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: object) -> object:
        observed.append(argv)
        name, service = argv[-5], argv[-4]
        interface = 2
        port = 7000
        hostname = "shairport-192-168-50-205-7000.local"
        if fault == "default_host":
            hostname = "host.local"
        if fault == "other_address_host":
            hostname = "shairport-192-168-50-206-7000.local"
        if ((fault == "airplay_sibling_host" and service == "_airplay._tcp")
                or (fault == "raop_sibling_host" and service == "_raop._tcp")):
            hostname = "shairport-192-168-50-205-7001.local"
        records = [b"pk=" + b"ab" * 32]
        if service == "_airplay._tcp":
            records.append(b"pi=invalid" if fault == "bad_pi" else b"pi=54ef82f5-f348-5c66-983c-168978f1e970")
            if fault != "missing_psi":
                records.append(b"psi=7abfda67-18af-49b3-ac40-0aa1d971777a")
            records.append(b"deviceid=02:ab:cd:01:02:03")
            if fault == "wrong_id":
                records[-1] = b"deviceid=02:ab:cd:01:02:04"
            if fault == "duplicate_id":
                records.append(b"DEVICEID=02:ab:cd:01:02:03")
            if fault == "missing_txt":
                records = []
            if fault == "short_pk":
                records[0] = b"pk=abc"
        else:
            if fault == "wrong_pk":
                records[0] = b"pk=" + b"cd" * 32
            if fault == "wrong_port":
                port = 7001
            if fault == "wrong_raop_name":
                name = "02ABCD010204@AP2 Sound Big"
            if fault == "wrong_service":
                service = "_airplay._tcp"
            if fault == "wrong_interface":
                interface = 3
        # GLib annotates only the first byte of a non-empty aay variant.
        rows = [", ".join(f"0x{octet:02x}" for octet in row) for row in records]
        txt = "[[byte " + "], [".join(rows) + "]]" if rows else "@aay []"
        return linux.subprocess.CompletedProcess(
            argv,
            0,
            stdout=(
                f"({interface}, 0, {name!r}, {service!r}, 'local', "
                f"{hostname!r}, 0, '192.168.50.205', uint16 {port}, {txt}, uint32 13)\n"
            ).encode(),
            stderr=b"",
        )

    monkeypatch.setattr(linux.socket, "if_nametoindex", lambda _value: 2)
    monkeypatch.setattr(linux.subprocess, "run", fake_run)
    backend = LinuxReadinessBackend(
        processes,
        gdbus=Path("/usr/bin/gdbus"),
        dbus_address="unix:path=/run/private-bus",
    )

    def wait_for_pair() -> PairingFingerprints:
        return backend.wait_avahi_registration(
            receiver,
            interface="eth0",
            address="192.168.50.205",
            name="AP2 Sound Big",
            airplay_device_id="02:AB:CD:01:02:03",
            port=7000,
            timeout=1.0,
        )

    if fault:
        with pytest.raises(TimedRuntimeError, match="mDNS") as exc:
            wait_for_pair()
        assert "abab" not in str(exc.value)
        return
    assert wait_for_pair() == PairingFingerprints(
        sha256(b"54ef82f5-f348-5c66-983c-168978f1e970").digest(),
        sha256(b"7abfda67-18af-49b3-ac40-0aa1d971777a").digest(),
        sha256(b"ab" * 32).digest(),
    )
    assert observed == [
        subject._avahi_resolve_command(
            Path("/usr/bin/gdbus"),
            bus_address="unix:path=/run/private-bus",
            interface_index=2,
            name="AP2 Sound Big",
        ),
        subject._avahi_resolve_command(
            Path("/usr/bin/gdbus"),
            bus_address="unix:path=/run/private-bus",
            interface_index=2,
            name="02ABCD010203@AP2 Sound Big",
            service_type="_raop._tcp",
        ),
    ]


def test_private_bundle_roundtrip_never_serializes_activation_nonce(
    tmp_path: Path,
) -> None:
    spec = build_spec(tmp_path, 1)
    bundle = tmp_path / "activation.json"
    write_launch_bundle(bundle, spec)
    data = bundle.read_text(encoding="utf-8")
    assert spec.activation_nonce not in data
    assert stat.S_IMODE(bundle.stat().st_mode) == 0o600
    fresh_nonce = "a" * 32
    loaded = load_launch_bundle(bundle, activation_nonce=fresh_nonce)
    assert loaded.activation_nonce == fresh_nonce
    assert loaded.deployment_digest == spec.deployment_digest
    assert loaded.receivers == spec.receivers


def test_private_bundle_tamper_duplicate_and_symlink_are_rejected(
    tmp_path: Path,
) -> None:
    spec = build_spec(tmp_path, 1)
    bundle = tmp_path / "activation.json"
    write_launch_bundle(bundle, spec)
    original = bundle.read_text(encoding="utf-8")
    bundle.write_text(original.replace('"status":"', '"status":"TAMPERED_'), encoding="utf-8")
    os.chmod(bundle, 0o600)
    with pytest.raises(TimedRuntimeError, match="digest mismatch"):
        load_launch_bundle(bundle, activation_nonce="a" * 32)

    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(original.replace('"schema":1', '"schema":1,"schema":1'), encoding="utf-8")
    os.chmod(duplicate, 0o600)
    with pytest.raises(TimedRuntimeError, match="duplicate"):
        load_launch_bundle(duplicate, activation_nonce="b" * 32)

    link = tmp_path / "link.json"
    link.symlink_to(duplicate)
    with pytest.raises(TimedRuntimeError, match="unavailable"):
        load_launch_bundle(link, activation_nonce="c" * 32)
