"""Explicit, ownership-bound supervisor for the timed AirPlay LAB runtime.

This module is deliberately not imported by the application lifespan and it
does not touch a radio.  It owns only the unprivileged receiver-side processes
inside an already provisioned, dedicated L2 network namespace.  Address and
interface provisioning remain an external, privileged host responsibility.

The safe default of the pinned runtime image remains verification-only.  A
caller must construct an exact :class:`TimedRuntimeLaunchSpec`, supply a fresh
activation nonce and invoke :meth:`TimedRuntimeSupervisor.start` explicitly.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import stat
import threading
import time
from typing import IO, Protocol, cast
import unicodedata
from xml.sax.saxutils import escape as xml_escape

from .runtime_contract import (
    PinnedRuntimeArtifact,
    RADIO_VOLUME_PATCH_SHA256,
    RuntimeContractError,
    validate_numeric_ipv4,
)
from .runtime_code_bundle import (
    RuntimeCodeBundleError,
    load_and_verify_runtime_code_manifest,
)
from .shairport_runtime_config import (
    ShairportConfigError,
    ShairportReceiverSpec,
    render_shairport_command,
    render_shairport_config,
)
from .timed_provider_runtime import TimedOutputGeneration, TimedProviderRuntime
from .timed_receiver_events import (
    TimedReceiverEventAdapter,
    TimedReceiverEventError,
    TimedReceiverObservation,
)
from .timed_runtime_interface import (
    TimedRuntimeInterfaceError,
    read_interface_ipv4,
)
# Preserve the receiver-side API for the staged launcher and LAB fixtures.
from .timed_runtime_linux import (
    SERVICE_UID as SERVICE_UID,
    LinuxReadinessBackend as LinuxReadinessBackend,
    OwnedPath as OwnedPath,
    OwnedProcess as OwnedProcess,
    PairingFingerprints as PairingFingerprints,
    ProcessBackend as ProcessBackend,
    ReadinessBackend as ReadinessBackend,
    SubprocessBackend as SubprocessBackend,
    TimedRuntimeError as TimedRuntimeError,
    _INTERFACE, _ROLE, _owned_path,
    _avahi_resolve_command as _avahi_resolve_command,
    _dbus_name_has_owner_command as _dbus_name_has_owner_command,
    _parse_avahi_resolve_result as _parse_avahi_resolve_result,
)


SERVICE_GID = 10001
SCHEMA_VERSION = 1
NETWORK_MODE = "DEDICATED_L2_NAMESPACE"
HARDWARE_VALIDATION = "NOT_RUN"
MAX_RECEIVERS = 16
MAX_START_SECONDS = 30.0
MAX_STOP_SECONDS = 10.0
MAX_LAB_RUNTIME_SECONDS = 600.0
_HEX_32 = re.compile(r"[a-f0-9]{32}\Z")
_HEX_64 = re.compile(r"[a-f0-9]{64}\Z")
_INSTANCE = re.compile(r"bw-[a-f0-9]{24}\Z")
_SMI = re.compile(r"/nqptp-bw-[a-f0-9]{24}\Z")


class RuntimeState(StrEnum):
    PLANNED = "PLANNED"
    PREFLIGHTED = "PREFLIGHTED"
    STARTING = "STARTING"
    READY = "READY"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"


class MonotonicClock(Protocol):
    def monotonic(self) -> float: ...


class ProviderIdentity(Protocol):
    @property
    def instance_id(self) -> str: ...


class ProviderRuntimeStats(Protocol):
    @property
    def last_error(self) -> str | None: ...


class ProviderRuntimeHandle(Protocol):
    backend_socket: Path
    provider_host: str
    provider_port: int

    @property
    def expected_apserver_ips(self) -> Collection[str]: ...

    @property
    def provider(self) -> ProviderIdentity: ...

    @property
    def bound_port(self) -> int: ...

    @property
    def stats(self) -> ProviderRuntimeStats: ...

    @property
    def session_readback(self) -> object: ...

    def start(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class RuntimeBinaryPaths:
    """Exact paths inside the pinned runtime image."""

    manifest: Path = Path("/opt/basswiesn-ap2/runtime/build-manifest.json")
    shairport: Path = Path("/opt/basswiesn-ap2/runtime/shairport-sync-basswiesn")
    nqptp: Path = Path("/opt/basswiesn-ap2/runtime/nqptp-smi11")
    dbus: Path = Path("/usr/bin/dbus-daemon")
    avahi: Path = Path("/usr/sbin/avahi-daemon")
    gdbus: Path = Path("/usr/bin/gdbus")
    python: Path = Path("/usr/bin/python3.12")
    code_manifest: Path = Path(
        "/opt/basswiesn-ap2/runtime/timed-python-code-manifest.json"
    )
    code_root: Path = Path("/opt/basswiesn-ap2/python")

    def validate(self) -> None:
        for value in (
            self.manifest,
            self.shairport,
            self.nqptp,
            self.dbus,
            self.avahi,
            self.gdbus,
            self.python,
            self.code_manifest,
            self.code_root,
        ):
            if not value.is_absolute() or ".." in value.parts:
                raise TimedRuntimeError("runtime binary path is not absolute")


@dataclass(frozen=True)
class TimedReceiverLaunchSpec:
    """One pre-rendered and digest-bound Shairport receiver process."""

    role: str
    shairport: ShairportReceiverSpec

    @property
    def instance_id(self) -> str:
        return self.shairport.target.instance_id

    @property
    def listen_address(self) -> str:
        return self.shairport.receiver.listen_address

    @property
    def listen_port(self) -> int:
        return self.shairport.receiver.port

    @property
    def nqptp_shared_memory_interface(self) -> str:
        return self.shairport.receiver.nqptp_shared_memory_interface

    @property
    def configuration_path(self) -> Path:
        return self.shairport.config_path

    @property
    def backend_socket(self) -> Path:
        return self.shairport.target.backend_socket

    @property
    def metadata_fifo(self) -> Path:
        return self.shairport.target.metadata_fifo

    @property
    def provider_host(self) -> str:
        return self.shairport.target.provider_host

    @property
    def provider_port(self) -> int:
        return self.shairport.target.provider_port

    @property
    def radio_ip(self) -> str:
        return self.shairport.target.radio_ip

    @property
    def endpoint(self) -> str:
        return f"{self.listen_address}:{self.listen_port}"

    def validate(self, *, config_root: Path, shared_root: Path) -> None:
        try:
            self.shairport.validate()
            validate_numeric_ipv4(self.listen_address)
            validate_numeric_ipv4(self.provider_host)
            validate_numeric_ipv4(self.radio_ip)
        except (RuntimeContractError, ShairportConfigError) as exc:
            raise TimedRuntimeError(str(exc)) from exc
        if (
            _ROLE.fullmatch(self.role) is None
            or _INSTANCE.fullmatch(self.instance_id) is None
            or _SMI.fullmatch(self.nqptp_shared_memory_interface) is None
            or self.nqptp_shared_memory_interface != "/nqptp-" + self.instance_id
            or type(self.listen_port) is not int
            or not 1024 <= self.listen_port <= 65535
            or type(self.provider_port) is not int
            or not 1024 <= self.provider_port <= 65535
        ):
            raise TimedRuntimeError("invalid receiver launch contract")
        _require_child(self.configuration_path, config_root, "receiver configuration")
        _require_child(self.backend_socket, shared_root, "BWAP socket")
        _require_child(self.metadata_fifo, shared_root, "metadata FIFO")
        if self.backend_socket == self.metadata_fifo:
            raise TimedRuntimeError("receiver runtime paths overlap")


@dataclass(frozen=True)
class TimedRuntimeLaunchSpec:
    """Complete non-secret activation plan for one dedicated namespace."""

    activation_nonce: str
    deployment_digest: str
    artifact: PinnedRuntimeArtifact
    interface: str
    namespace_address: str
    runtime_root: Path
    config_root: Path
    shared_root: Path
    network_lease_path: Path
    code_manifest_sha256: str
    receivers: tuple[TimedReceiverLaunchSpec, ...]
    shared_memory_root: Path = Path("/dev/shm")
    binaries: RuntimeBinaryPaths = RuntimeBinaryPaths()
    expected_uid: int = SERVICE_UID
    expected_gid: int = SERVICE_GID
    start_timeout_seconds: float = 15.0
    stop_timeout_seconds: float = 5.0
    network_mode: str = NETWORK_MODE

    def validate(self) -> None:
        try:
            self.artifact.validate()
            address = validate_numeric_ipv4(self.namespace_address)
        except RuntimeContractError as exc:
            raise TimedRuntimeError(str(exc)) from exc
        self.binaries.validate()
        if (
            _HEX_32.fullmatch(self.activation_nonce) is None
            or _HEX_64.fullmatch(self.deployment_digest) is None
            or self.activation_nonce == self.deployment_digest[:32]
            or _INTERFACE.fullmatch(self.interface) is None
            or self.network_mode != NETWORK_MODE
            or _HEX_64.fullmatch(self.code_manifest_sha256) is None
            or type(self.expected_uid) is not int
            or type(self.expected_gid) is not int
            or self.expected_uid != SERVICE_UID
            or self.expected_gid != SERVICE_GID
            or type(self.start_timeout_seconds) not in (int, float)
            or not 0.1 <= self.start_timeout_seconds <= MAX_START_SECONDS
            or type(self.stop_timeout_seconds) not in (int, float)
            or not 0.1 <= self.stop_timeout_seconds <= MAX_STOP_SECONDS
            or not 1 <= len(self.receivers) <= MAX_RECEIVERS
        ):
            raise TimedRuntimeError("invalid timed-runtime activation envelope")
        for root, label in (
            (self.runtime_root, "runtime root"),
            (self.config_root, "configuration root"),
            (self.shared_root, "shared runtime root"),
            (self.shared_memory_root, "shared memory root"),
        ):
            if not root.is_absolute() or root == Path("/") or ".." in root.parts:
                raise TimedRuntimeError(f"unsafe {label}")
        _require_child(self.shared_root, self.runtime_root, "shared runtime root")
        _require_child(self.network_lease_path, self.config_root, "network lease")
        endpoints: set[str] = set()
        provider_endpoints: set[str] = set()
        radio_addresses: set[str] = set()
        roles = {"dbus", "avahi", "nqptp"}
        service_names: set[str] = set()
        airplay_ids: set[str] = set()
        instances: set[str] = set()
        smis: set[str] = set()
        configs: set[Path] = set()
        sockets: set[Path] = set()
        fifos: set[Path] = set()
        with_initial_volumes = self.receivers[0].shairport.initial_volume is not None
        if with_initial_volumes and self.artifact.backend_patch_sha256 != RADIO_VOLUME_PATCH_SHA256:
            raise TimedRuntimeError("initial volume requires the radio-volume backend")
        for receiver in self.receivers:
            receiver.validate(config_root=self.config_root, shared_root=self.shared_root)
            if (receiver.shairport.initial_volume is not None) != with_initial_volumes:
                raise TimedRuntimeError("incomplete initial volume set")
            if (
                receiver.shairport.deployment_digest != self.deployment_digest
                or receiver.shairport.runtime_contract_digest
                != self.artifact.contract_digest
                or receiver.shairport.receiver.listen_interface != self.interface
                or receiver.shairport.shairport_binary != self.binaries.shairport
            ):
                raise TimedRuntimeError("receiver renderer binding changed")
            if ipaddress.IPv4Address(receiver.listen_address) != address:
                raise TimedRuntimeError("receiver address is outside the runtime namespace")
            if ipaddress.IPv4Address(receiver.provider_host) != address:
                raise TimedRuntimeError("provider address is outside the runtime namespace")
            string_values = (
                (receiver.endpoint, endpoints),
                (f"{receiver.provider_host}:{receiver.provider_port}", provider_endpoints),
                (receiver.radio_ip, radio_addresses),
                (receiver.role, roles),
                (unicodedata.normalize("NFC", receiver.shairport.receiver.name).casefold(), service_names),
                (receiver.shairport.receiver.airplay_device_id, airplay_ids),
                (receiver.instance_id, instances),
                (receiver.nqptp_shared_memory_interface, smis),
            )
            path_values = (
                (receiver.configuration_path, configs),
                (receiver.backend_socket, sockets),
                (receiver.metadata_fifo, fifos),
            )
            for value, collection in string_values:
                if value in collection:
                    raise TimedRuntimeError("receiver ownership collision")
                collection.add(value)
            for path_value, path_collection in path_values:
                if path_value in path_collection:
                    raise TimedRuntimeError("receiver ownership collision")
                path_collection.add(path_value)
        if endpoints.intersection(provider_endpoints):
            raise TimedRuntimeError("receiver and provider endpoints overlap")
        if sockets.intersection(fifos):
            raise TimedRuntimeError("receiver runtime resources overlap")

    @property
    def owner_digest(self) -> str:
        return sha256(
            ("BASSWIESN-AP2-ACTIVATION-V1\0" + self.activation_nonce).encode("ascii")
        ).hexdigest()

    @property
    def event_session_id(self) -> str:
        """Return a non-secret, domain-separated event correlation ID."""

        return sha256(
            ("BASSWIESN-AP2-EVENT-SESSION-V1\0" + self.activation_nonce).encode(
                "ascii"
            )
        ).hexdigest()[:32]


@dataclass(frozen=True)
class OwnedProvider:
    instance_id: str
    backend_socket: Path
    socket_device: int
    socket_inode: int
    provider_host: str
    provider_port: int
    handle: ProviderRuntimeHandle


@dataclass(frozen=True)
class OwnedEventConsumer:
    instance_id: str
    metadata_fifo: Path
    fifo_device: int
    fifo_inode: int
    handle: object


class ProviderBackend(Protocol):
    def start(self, receiver: TimedReceiverLaunchSpec) -> OwnedProvider: ...

    def ready(self, provider: OwnedProvider) -> bool: ...

    def stop(self, provider: OwnedProvider) -> bool: ...


class EventConsumerBackend(Protocol):
    def start(
        self,
        receiver: TimedReceiverLaunchSpec,
        provider: OwnedProvider,
        *,
        session_seed: str,
    ) -> OwnedEventConsumer: ...

    def ready(self, consumer: OwnedEventConsumer) -> bool: ...

    def stop(self, consumer: OwnedEventConsumer) -> bool: ...

    def receipt(self, consumer: OwnedEventConsumer) -> dict[str, object]: ...


class ArtifactVerifier(Protocol):
    def verify(self, spec: TimedRuntimeLaunchSpec) -> None: ...


class EnvironmentVerifier(Protocol):
    def verify(self, spec: TimedRuntimeLaunchSpec) -> dict[str, object]: ...


class TimedProviderBackend:
    """Owner adapter for precomposed :class:`TimedProviderRuntime` objects.

    Composition remains outside the supervisor so radio fingerprints and the
    generation-fenced provider contract stay in ``timed_provider_plan``.  The
    adapter nevertheless owns start/readiness/stop; an already running,
    externally owned provider is rejected.
    """

    def __init__(self, runtimes: Mapping[str, object]) -> None:
        self.runtimes = dict(runtimes)

    def start(self, receiver: TimedReceiverLaunchSpec) -> OwnedProvider:
        try:
            runtime = cast(
                ProviderRuntimeHandle,
                self.runtimes[receiver.instance_id],
            )
        except KeyError as exc:
            raise TimedRuntimeError("provider runtime is missing") from exc
        if (
            getattr(runtime, "backend_socket", None) != receiver.backend_socket
            or getattr(runtime, "provider_host", None) != receiver.provider_host
            or getattr(runtime, "provider_port", None) != receiver.provider_port
            or getattr(getattr(runtime, "provider", None), "instance_id", None)
            != receiver.instance_id
            or set(getattr(runtime, "expected_apserver_ips", ())) != {receiver.radio_ip}
        ):
            raise TimedRuntimeError("provider runtime binding mismatch")
        if receiver.backend_socket.exists() or receiver.backend_socket.is_symlink():
            raise TimedRuntimeError("provider socket is already present")
        try:
            runtime.start()
        except Exception as exc:
            try:
                runtime.close()
            except Exception:
                pass
            raise TimedRuntimeError("provider runtime failed to start") from exc
        # Ownership transfers as soon as the runtime's transactional start()
        # returns.  Readiness belongs in ready(), after the supervisor has
        # appended this handle to its rollback set.  A missing socket is
        # represented explicitly so even that failure still reaches close().
        try:
            info = receiver.backend_socket.lstat()
            socket_device, socket_inode = info.st_dev, info.st_ino
        except OSError:
            socket_device, socket_inode = -1, -1
        return OwnedProvider(
            instance_id=receiver.instance_id,
            backend_socket=receiver.backend_socket,
            socket_device=socket_device,
            socket_inode=socket_inode,
            provider_host=receiver.provider_host,
            provider_port=receiver.provider_port,
            handle=runtime,
        )

    def ready(self, provider: OwnedProvider) -> bool:
        try:
            info = provider.backend_socket.lstat()
            return (
                stat.S_ISSOCK(info.st_mode)
                and info.st_uid == SERVICE_UID
                and stat.S_IMODE(info.st_mode) == 0o600
                and (info.st_dev, info.st_ino)
                == (provider.socket_device, provider.socket_inode)
                and provider.handle.bound_port == provider.provider_port
                and provider.handle.stats.last_error is None
            )
        except (AttributeError, OSError, RuntimeError):
            return False

    def stop(self, provider: OwnedProvider) -> bool:
        ownership_changed = False
        try:
            info = provider.backend_socket.lstat()
            ownership_changed = (info.st_dev, info.st_ino) != (
                provider.socket_device,
                provider.socket_inode,
            )
        except FileNotFoundError:
            pass
        except OSError:
            ownership_changed = True
        try:
            provider.handle.close()
        except Exception:
            return False
        return (
            not ownership_changed
            and not provider.backend_socket.exists()
            and not provider.backend_socket.is_symlink()
        )


class _FifoEventWorker:
    def __init__(
        self,
        *,
        fd: int,
        receiver_name: str,
        session_seed: str,
        generation_reader: Callable[[], object],
        clock: MonotonicClock,
        take_title: Callable[[TimedOutputGeneration], dict[str, bytes] | None] | None = None,
    ) -> None:
        self.fd = fd
        self.receiver_name = receiver_name
        self.session_seed = session_seed
        self.generation_reader = generation_reader
        self.take_title = take_title
        self.clock = clock
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.error: str | None = None
        self.chunks = 0
        self.bytes = 0
        self.unbound_bytes = 0
        # Count only complete tag markers, never keep anonymous payloads
        # across reads. Split markers can be missed; zero is inconclusive.
        self._text_counts = dict.fromkeys((
            "unbound_title", "unbound_artist", "bound_title", "bound_artist",
            "unbound_command", "unbound_picture", "bound_command", "bound_picture",
            "bound_batch_start", "bound_batch_end", "native_title", "text_visible",
            "discarded_items", "terminal",
        ), 0)
        self.latest: TimedReceiverObservation | None = None
        self._has_text = False
        self.generation: tuple[int, int] | None = None
        self._last_generation: tuple[int, int] | None = None
        self.adapter: TimedReceiverEventAdapter | None = None
        self.thread = threading.Thread(
            target=self._run,
            name="ap2-metadata-" + session_seed[:8],
            daemon=True,
        )

    def _read_generation(self) -> tuple[int, int] | None:
        readback = self.generation_reader()
        process_epoch = getattr(readback, "process_epoch", None)
        session_generation = getattr(readback, "session_generation", None)
        active = getattr(readback, "active", None)
        if type(active) is not bool:
            raise TimedReceiverEventError("provider generation readback is invalid")
        if not active:
            return None
        if (
            type(process_epoch) is not int
            or not 0 <= process_epoch < 1 << 64
            or type(session_generation) is not int
            or not 0 <= session_generation < 1 << 64
        ):
            raise TimedReceiverEventError("provider generation readback is invalid")
        return process_epoch, session_generation

    def _retire(self) -> None:
        # Drop the projection and its identity together. Keep only the
        # generation high-water mark to fence delayed BEGIN/FIFO events.
        with self.lock:
            adapter = self.adapter
            self.adapter = None
            self.generation = None
            self.latest = None
            self._has_text = False
            self._text_counts["text_visible"] = 0
        if adapter is not None:
            adapter.close()

    def _read_chunk(self) -> bytes:
        try:
            return os.read(self.fd, 16384)
        except BlockingIOError:
            return b""

    def _discard_unbound(self, chunk: bytes) -> None:
        with self.lock:
            self.unbound_bytes += len(chunk)
            self._text_counts["unbound_title"] += chunk.count(b"<code>6d696e6d</code>")
            self._text_counts["unbound_artist"] += chunk.count(b"<code>61736172</code>")
            self._text_counts["unbound_command"] += chunk.count(b"<code>636f706c</code>")
            self._text_counts["unbound_picture"] += chunk.count(b"<code>50494354</code>")

    def _refresh_generation(self) -> None:
        generation = self._read_generation()
        if generation == self.generation:
            return
        self._retire()
        if generation is None or generation == self._last_generation:
            return
        if self._last_generation is not None and generation < self._last_generation:
            raise TimedReceiverEventError("provider generation moved backwards")
        # Unlike BWAP, FIFO items carry no generation. Queued bytes may
        # belong to the previous producer (including a partial metadata
        # batch). Require an empty boundary before binding the new reader.
        pending = self._read_chunk()
        if pending:
            self._discard_unbound(pending)
            return
        if self._read_generation() != generation:
            return
        process_epoch, session_generation = generation
        session = sha256(
            (
                "BASSWIESN-AP2-PROVIDER-SESSION-V1\0"
                f"{self.session_seed}\0{process_epoch}\0{session_generation}"
            ).encode("ascii")
        ).hexdigest()[:32]
        adapter = TimedReceiverEventAdapter(
            session=session,
            receiver_name=self.receiver_name,
        )
        with self.lock:
            self.adapter = adapter
            self.generation = self._last_generation = generation

    def _poll(self) -> None:
        self._refresh_generation()
        adapter = self.adapter
        chunk = self._read_chunk()
        if adapter is None:
            if chunk:
                self._discard_unbound(chunk)
            return
        now = float(self.clock.monotonic())
        # Take only a bound native snapshot after the empty FIFO boundary.
        # Ordinary bytes (including a newer song) still have the last word.
        primed = False
        if self.take_title is not None and self.generation is not None:
            fields = self.take_title(TimedOutputGeneration(*self.generation))
            if fields is not None and not self._has_text:
                primed = adapter.prime_title(fields)
        if chunk:
            observation = adapter.feed(chunk, observed_monotonic=now)
        elif primed:
            observation = adapter.snapshot(observed_monotonic=now)
        else:
            # A quiet FIFO is normal during a long song. Renew an established
            # text projection, never turn time, volume or pbeg into metadata.
            if (
                not self._has_text
                or self.latest is None
                or self.latest.terminal
                or now - self.latest.observed_monotonic < 1.0
            ):
                return
            observation = adapter.heartbeat(observed_monotonic=now)
        # Verify ownership again after the nonblocking read and decode.
        # No partial decoder state may survive a change during either.
        if self._read_generation() != self.generation:
            self._retire()
            self._discard_unbound(chunk)
            return
        with self.lock:
            if chunk:
                self.chunks += 1
                self.bytes += len(chunk)
                self._text_counts["bound_title"] += chunk.count(b"<code>6d696e6d</code>")
                self._text_counts["bound_artist"] += chunk.count(b"<code>61736172</code>")
                self._text_counts["bound_batch_start"] += chunk.count(b"<code>6d647374</code>")
                self._text_counts["bound_batch_end"] += chunk.count(b"<code>6d64656e</code>")
                self._text_counts["bound_command"] += chunk.count(b"<code>636f706c</code>")
                self._text_counts["bound_picture"] += chunk.count(b"<code>50494354</code>")
            visible = any(value.strip() for value in observation.fields.values())
            self._text_counts["native_title"] += int(primed)
            self._text_counts["text_visible"] = int(visible)
            self._text_counts["discarded_items"] = observation.metadata_discarded
            self._text_counts["terminal"] = int(observation.terminal)
            self._has_text |= visible
            self.latest = observation

    def _run(self) -> None:
        try:
            # The sender writes artwork before text on a blocking FIFO.
            # Avoid a 50 ms delay per block, but keep the idle poll rate
            # and recheck ownership and shutdown between *all* reads.
            delay = 0.05
            while not self.stop_event.wait(delay):
                before = self.bytes + self.unbound_bytes
                self._poll()
                delay = 0.001 if self.bytes + self.unbound_bytes != before else 0.05
        except (OSError, TimedReceiverEventError, ValueError):
            with self.lock:
                self.error = "METADATA_READER_FAILED"
        except Exception:
            with self.lock:
                self.error = "PROVIDER_GENERATION_READBACK_FAILED"
        finally:
            self._retire()

    def display_observation(self, generation: TimedOutputGeneration) -> dict[str, object] | None:
        """Nonblocking private read; never grant a producer or renew a lease."""

        if not self.lock.acquire(blocking=False):
            return None
        try:
            if (
                self.error is not None
                or self.stop_event.is_set()
                or not self.thread.is_alive()
                or self.generation != (generation.process_epoch, generation.session_generation)
                or not self._has_text
                or self.latest is None
                or not 0 <= self.clock.monotonic() - self.latest.observed_monotonic < 5
            ):
                return None
            return self.latest.as_private_payload()
        finally:
            self.lock.release()

    def snapshot(self) -> dict[str, object]:
        with self.lock:
            return {
                "alive": self.thread.is_alive(),
                "error": self.error,
                "chunks": self.chunks,
                "bytes": self.bytes,
                "unbound_bytes": self.unbound_bytes,
                "display_counts": dict(self._text_counts),
                "provider_generation": (
                    None if self.generation is None else list(self.generation)
                ),
                # Durable status is diagnostic only. Song text, volume and
                # other sender payloads belong to no receipt or support log.
                "observation": None if self.latest is None else {
                    "session": self.latest.session,
                    "sequence": self.latest.sequence,
                    "observed_monotonic": self.latest.observed_monotonic,
                    "active": self.latest.active,
                },
            }


class FifoEventConsumerBackend:
    """Owner-bound nonblocking readers for the allowlisted metadata adapter."""

    def __init__(self, *, clock: MonotonicClock = time) -> None:
        self.clock = clock

    def start(
        self,
        receiver: TimedReceiverLaunchSpec,
        provider: OwnedProvider,
        *,
        session_seed: str,
    ) -> OwnedEventConsumer:
        try:
            before = receiver.metadata_fifo.lstat()
        except OSError as exc:
            raise TimedRuntimeError("metadata FIFO is unavailable") from exc
        if (
            not stat.S_ISFIFO(before.st_mode)
            or before.st_uid != SERVICE_UID
            or stat.S_IMODE(before.st_mode) != 0o600
        ):
            raise TimedRuntimeError("metadata FIFO ownership mismatch")
        if provider.instance_id != receiver.instance_id:
            raise TimedRuntimeError("metadata provider ownership mismatch")
        if getattr(provider.handle, "session_readback", None) is None:
            raise TimedRuntimeError("provider generation readback is unavailable")

        def generation_reader() -> object:
            if getattr(getattr(provider.handle, "stats", None), "last_error", None) is not None:
                raise TimedRuntimeError("metadata provider failed")
            return provider.handle.session_readback

        receiver_session_seed = sha256(
            (
                "BASSWIESN-AP2-RECEIVER-EVENTS-V1\0"
                f"{session_seed}\0{receiver.instance_id}"
            ).encode("ascii")
        ).hexdigest()[:32]
        flags = os.O_RDONLY | os.O_NONBLOCK
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(receiver.metadata_fifo, flags)
            after = os.fstat(fd)
        except OSError as exc:
            raise TimedRuntimeError("metadata FIFO could not be opened") from exc
        if (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino):
            os.close(fd)
            raise TimedRuntimeError("metadata FIFO changed while opening")
        try:
            worker = _FifoEventWorker(
                fd=fd,
                receiver_name=receiver.shairport.receiver.name,
                session_seed=receiver_session_seed,
                generation_reader=generation_reader,
                clock=self.clock,
                take_title=(provider.handle.take_startup_title
                            if isinstance(provider.handle, TimedProviderRuntime) else None),
            )
            # Establish the clean boundary before exposing the new handle.
            worker._refresh_generation()
            worker.thread.start()
        except Exception:
            os.close(fd)
            raise
        return OwnedEventConsumer(
            instance_id=receiver.instance_id,
            metadata_fifo=receiver.metadata_fifo,
            fifo_device=before.st_dev,
            fifo_inode=before.st_ino,
            handle=worker,
        )

    def ready(self, consumer: OwnedEventConsumer) -> bool:
        worker = _event_worker(consumer)
        try:
            info = consumer.metadata_fifo.lstat()
        except OSError:
            return False
        status = worker.snapshot()
        return (
            (info.st_dev, info.st_ino)
            == (consumer.fifo_device, consumer.fifo_inode)
            and bool(status["alive"])
            and status["error"] is None
        )

    def stop(self, consumer: OwnedEventConsumer) -> bool:
        worker = _event_worker(consumer)
        ownership_changed = False
        try:
            info = consumer.metadata_fifo.lstat()
            ownership_changed = (info.st_dev, info.st_ino) != (
                consumer.fifo_device,
                consumer.fifo_inode,
            )
        except OSError:
            ownership_changed = True
        worker.stop_event.set()
        worker.thread.join(timeout=2.0)
        if worker.thread.is_alive():
            return False
        try:
            os.close(worker.fd)
        except OSError:
            return False
        # Health is evaluated before teardown by the supervisor and controls
        # the final FAILED state.  A reader which has already failed is still
        # cleanly owned and stoppable; do not leave its provider running merely
        # because this worker recorded the original failure.  Changed/missing
        # FIFO ownership remains a reconciliation boundary.
        return not ownership_changed

    def receipt(self, consumer: OwnedEventConsumer) -> dict[str, object]:
        value = _event_worker(consumer).snapshot()
        return {
            "instance_id": consumer.instance_id,
            "metadata_fifo": str(consumer.metadata_fifo),
            "fifo_device": consumer.fifo_device,
            "fifo_inode": consumer.fifo_inode,
            **value,
        }


def _event_worker(consumer: OwnedEventConsumer) -> _FifoEventWorker:
    if not isinstance(consumer.handle, _FifoEventWorker):
        raise TimedRuntimeError("event-consumer handle type changed")
    return consumer.handle


def _require_child(path: Path, root: Path, label: str) -> None:
    if not path.is_absolute() or ".." in path.parts:
        raise TimedRuntimeError(f"unsafe {label}")
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise TimedRuntimeError(f"{label} is outside its owner root") from exc
    if path == root:
        raise TimedRuntimeError(f"{label} must name a child resource")


def _digest_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _secure_regular(
    path: Path, *, executable: bool = False, owner_uid: int | None = None
) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError as exc:
        raise TimedRuntimeError("required runtime file is unavailable") from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_mode & 0o022
        or (owner_uid is not None and info.st_uid != owner_uid)
        or (executable and not info.st_mode & 0o111)
    ):
        raise TimedRuntimeError("runtime file permissions are unsafe")
    return info


class PinnedArtifactVerifier:
    """Read back the exact reviewed manifest and receiver binaries."""

    def verify(self, spec: TimedRuntimeLaunchSpec) -> None:
        spec.artifact.validate()
        _secure_regular(spec.binaries.manifest, owner_uid=0)
        _secure_regular(spec.binaries.shairport, executable=True, owner_uid=0)
        _secure_regular(spec.binaries.nqptp, executable=True, owner_uid=0)
        _secure_regular(spec.binaries.dbus, executable=True, owner_uid=0)
        _secure_regular(spec.binaries.avahi, executable=True, owner_uid=0)
        _secure_regular(spec.binaries.gdbus, executable=True, owner_uid=0)
        _secure_regular(spec.binaries.python, executable=True, owner_uid=0)
        if (
            _digest_file(spec.binaries.manifest) != spec.artifact.manifest_sha256
            or _digest_file(spec.binaries.shairport)
            != spec.artifact.shairport_binary_sha256
            or _digest_file(spec.binaries.nqptp) != spec.artifact.nqptp_binary_sha256
            or _digest_file(spec.binaries.dbus) != spec.artifact.dbus_binary_sha256
            or _digest_file(spec.binaries.avahi) != spec.artifact.avahi_binary_sha256
            or _digest_file(spec.binaries.gdbus) != spec.artifact.gdbus_binary_sha256
            or _digest_file(spec.binaries.python) != spec.artifact.python_binary_sha256
        ):
            raise TimedRuntimeError("runtime artifact hash mismatch")
        try:
            manifest = json.loads(spec.binaries.manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise TimedRuntimeError("runtime manifest is unreadable") from exc
        if (
            not isinstance(manifest, dict)
            or manifest.get("schema") != 1
            or manifest.get("status") != "LAB_NOT_HARDWARE_VALIDATED"
            or not isinstance(manifest.get("shairport_sync"), dict)
            or not isinstance(manifest.get("nqptp"), dict)
            or manifest["shairport_sync"].get("binary_sha256")
            != spec.artifact.shairport_binary_sha256
            or manifest["nqptp"].get("binary_sha256")
            != spec.artifact.nqptp_binary_sha256
            or manifest["nqptp"].get("shared_memory_interface") != "smi11"
        ):
            raise TimedRuntimeError("runtime manifest contract mismatch")
        for receiver in spec.receivers:
            _secure_regular(receiver.configuration_path)
            expected_configuration = render_shairport_config(receiver.shairport).encode(
                "utf-8"
            )
            if _digest_file(receiver.configuration_path) != sha256(
                expected_configuration
            ).hexdigest():
                raise TimedRuntimeError("receiver configuration hash mismatch")
        try:
            load_and_verify_runtime_code_manifest(
                spec.binaries.code_root,
                spec.binaries.code_manifest,
                expected_document_sha256=spec.code_manifest_sha256,
                required_owner_uid=0,
            )
        except RuntimeCodeBundleError as exc:
            raise TimedRuntimeError("timed runtime source bundle mismatch") from exc


class DedicatedNamespaceVerifier:
    """Fail closed unless execution is unprivileged in a prepared namespace."""

    def verify(self, spec: TimedRuntimeLaunchSpec) -> dict[str, object]:
        if os.geteuid() != spec.expected_uid or os.getegid() != spec.expected_gid:
            raise TimedRuntimeError("timed runtime must use the fixed service UID/GID")
        if spec.shared_memory_root != Path("/dev/shm"):
            raise TimedRuntimeError("real runtime must use the private /dev/shm mount")
        try:
            status = {
                key: value.strip()
                for key, value in (
                    line.split(":", 1)
                    for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines()
                    if ":" in line
                )
            }
            capabilities = tuple(int(status[key], 16) for key in ("CapEff", "CapPrm", "CapBnd"))
            namespace = os.readlink("/proc/self/ns/net")
        except (OSError, KeyError, ValueError) as exc:
            raise TimedRuntimeError("runtime isolation evidence is unavailable") from exc
        if any(capabilities):
            raise TimedRuntimeError("timed runtime capabilities must be dropped")
        if not os.statvfs("/").f_flag & os.ST_RDONLY:
            raise TimedRuntimeError("timed runtime root filesystem must be read-only")
        if not os.statvfs(spec.config_root).f_flag & os.ST_RDONLY:
            raise TimedRuntimeError("timed runtime configuration must be read-only")
        try:
            avahi_runtime = Path("/run/avahi-daemon").lstat()
        except OSError as exc:
            raise TimedRuntimeError("private Avahi runtime directory is unavailable") from exc
        if (
            not stat.S_ISDIR(avahi_runtime.st_mode)
            or avahi_runtime.st_uid != spec.expected_uid
            or avahi_runtime.st_gid != spec.expected_gid
            or stat.S_IMODE(avahi_runtime.st_mode) != 0o700
        ):
            raise TimedRuntimeError("private Avahi runtime directory is unsafe")
        lease = _read_network_lease(spec.network_lease_path)
        if (
            lease.get("state") != "BOUND"
            or lease.get("mode") != NETWORK_MODE
            or lease.get("interface") != spec.interface
            or lease.get("address") != spec.namespace_address
            or lease.get("deployment_digest") != spec.deployment_digest
        ):
            raise TimedRuntimeError("network namespace lease is not bound to this deployment")
        try:
            interface_addresses = read_interface_ipv4(spec.interface).addresses
        except TimedRuntimeInterfaceError as exc:
            raise TimedRuntimeError("interface readback failed") from exc
        if interface_addresses != frozenset({spec.namespace_address}):
            raise TimedRuntimeError("runtime interface address readback mismatch")
        return {
            "network_namespace": namespace,
            "interface": spec.interface,
            "address": spec.namespace_address,
            "capabilities": "NONE",
            "network_mode": NETWORK_MODE,
        }


def _read_network_lease(path: Path) -> dict[str, object]:
    try:
        info = path.lstat()
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TimedRuntimeError("network lease is unavailable") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or not isinstance(value, dict):
        raise TimedRuntimeError("network lease permissions are unsafe")
    expected = {"schema", "state", "mode", "interface", "address", "deployment_digest"}
    if set(value) != expected or value.get("schema") != 1:
        raise TimedRuntimeError("network lease schema mismatch")
    return value


class TimedRuntimeSupervisor:
    """Start and stop only processes/resources owned by one fresh nonce."""

    def __init__(
        self,
        spec: TimedRuntimeLaunchSpec,
        *,
        processes: ProcessBackend,
        providers: ProviderBackend,
        event_consumers: EventConsumerBackend,
        readiness: ReadinessBackend,
        artifacts: ArtifactVerifier,
        environment: EnvironmentVerifier,
        clock: MonotonicClock = time,
    ) -> None:
        spec.validate()
        self.spec = spec
        self.processes = processes
        self.providers = providers
        self.event_consumers = event_consumers
        self.readiness = readiness
        self.artifacts = artifacts
        self.environment = environment
        self.clock = clock
        self.state = RuntimeState.PLANNED
        self.children: list[OwnedProcess] = []
        self.owned_providers: list[OwnedProvider] = []
        self.owned_event_consumers: list[OwnedEventConsumer] = []
        self.owned_paths: list[OwnedPath] = []
        self._fifo_pins: dict[OwnedPath, int] = {}
        self.environment_evidence: dict[str, object] = {}
        self._lock_file: IO[str] | None = None
        self._started_monotonic: float | None = None

    @classmethod
    def real(
        cls,
        spec: TimedRuntimeLaunchSpec,
        *,
        provider_runtimes: Mapping[str, object],
    ) -> TimedRuntimeSupervisor:
        processes = SubprocessBackend()
        return cls(
            spec,
            processes=processes,
            providers=TimedProviderBackend(provider_runtimes),
            event_consumers=FifoEventConsumerBackend(),
            readiness=LinuxReadinessBackend(
                processes,
                shm_root=spec.shared_memory_root,
                gdbus=spec.binaries.gdbus,
                dbus_address=(
                    "unix:path=" + str(spec.runtime_root / "dbus-system.sock")
                ),
            ),
            artifacts=PinnedArtifactVerifier(),
            environment=DedicatedNamespaceVerifier(),
        )

    @property
    def receipt_path(self) -> Path:
        return self.spec.runtime_root / "timed-runtime-receipt.json"

    @property
    def lock_path(self) -> Path:
        return self.spec.runtime_root / "timed-runtime-owner.lock"

    def start(self) -> dict[str, object]:
        if self.state is not RuntimeState.PLANNED:
            raise TimedRuntimeError("timed runtime is not in PLANNED state")
        self._prepare_root_and_lock()
        try:
            self.artifacts.verify(self.spec)
            self.environment_evidence = self.environment.verify(self.spec)
            self._verify_shared_memory_is_fresh()
            self._create_metadata_fifos()
            self._write_daemon_configs()
            self.state = RuntimeState.PREFLIGHTED
            self._write_receipt()
            self.state = RuntimeState.STARTING
            self._started_monotonic = float(self.clock.monotonic())
            self._write_receipt()
            env = self._child_environment()

            for receiver in self.spec.receivers:
                provider = self.providers.start(receiver)
                # start() transfers ownership even if readiness later fails.
                self.owned_providers.append(provider)
                if not self.providers.ready(provider):
                    raise TimedRuntimeError("provider runtime did not become ready")
                self._write_receipt(best_effort=True)
            for receiver in self.spec.receivers:
                provider = next(
                    item
                    for item in self.owned_providers
                    if item.instance_id == receiver.instance_id
                )
                consumer = self.event_consumers.start(
                    receiver,
                    provider,
                    session_seed=self.spec.event_session_id,
                )
                # A started reader must be visible to failure rollback.
                self.owned_event_consumers.append(consumer)
                if not self.event_consumers.ready(consumer):
                    raise TimedRuntimeError("metadata event consumer did not become ready")
                self._write_receipt(best_effort=True)

            dbus = self._spawn(
                "dbus",
                (
                    str(self.spec.binaries.dbus),
                    "--nofork",
                    "--config-file=" + str(self.spec.runtime_root / "dbus.conf"),
                ),
                env,
            )
            self.readiness.wait_unix_socket(
                self.spec.runtime_root / "dbus-system.sock",
                dbus,
                self.spec.start_timeout_seconds,
            )
            avahi = self._spawn(
                "avahi",
                (
                    str(self.spec.binaries.avahi),
                    "--no-chroot",
                    "--no-drop-root",
                    "--no-rlimits",
                    "--file=" + str(self.spec.runtime_root / "avahi.conf"),
                ),
                env,
            )
            self.readiness.wait_dbus_name(
                avahi,
                name="org.freedesktop.Avahi",
                timeout=self.spec.start_timeout_seconds,
            )
            nqptp = self._spawn("nqptp", (str(self.spec.binaries.nqptp),), env)
            self.readiness.wait_udp_endpoints(
                nqptp,
                ((None, 319), (None, 320), ("127.0.0.1", 9000)),
                self.spec.start_timeout_seconds,
            )
            started: list[tuple[TimedReceiverLaunchSpec, OwnedProcess]] = []
            for receiver in self.spec.receivers:
                child = self._spawn(
                    receiver.role,
                    render_shairport_command(receiver.shairport),
                    env,
                )
                shared_memory = self.readiness.wait_shared_memory(
                    child,
                    receiver.nqptp_shared_memory_interface,
                    self.spec.start_timeout_seconds,
                )
                expected_smi = (
                    self.spec.shared_memory_root
                    / receiver.nqptp_shared_memory_interface.removeprefix("/")
                )
                if shared_memory.path != expected_smi:
                    raise TimedRuntimeError("NQPTP shared-memory evidence changed")
                self.owned_paths.append(shared_memory)
                started.append((receiver, child))
            # A sibling may change Avahi's registration set. Read back the
            # complete set only once all receivers coexist in the namespace.
            pairing: list[PairingFingerprints] = []
            for receiver, child in started:
                identity = self.readiness.wait_avahi_registration(
                    child,
                    interface=self.spec.interface,
                    address=receiver.listen_address,
                    name=receiver.shairport.receiver.name,
                    airplay_device_id=receiver.shairport.receiver.airplay_device_id,
                    port=receiver.listen_port,
                    timeout=self.spec.start_timeout_seconds,
                )
                # Shairport derives pi, psi and pk per receiver. gid, unlike
                # those fields, can legitimately match in an Apple group.
                if any(
                    item.pi == identity.pi or item.psi == identity.psi or item.pk == identity.pk
                    for item in pairing
                ):
                    raise TimedRuntimeError("mDNS receiver pairing identity collision")
                pairing.append(identity)
            for receiver, child in started:
                self.readiness.wait_tcp_endpoint(
                    child,
                    receiver.listen_address,
                    receiver.listen_port,
                    self.spec.start_timeout_seconds,
                )
            if not self._runtime_healthy():
                raise TimedRuntimeError("runtime lost readiness during receiver startup")
            self.state = RuntimeState.READY
            self._write_receipt()
            return self.receipt()
        except Exception as exc:
            clean = self._stop_children_and_resources(preserve_receipt=True)
            self.state = RuntimeState.FAILED if clean else RuntimeState.RECOVERY_REQUIRED
            self._write_receipt(best_effort=True)
            if isinstance(exc, TimedRuntimeError):
                raise
            raise TimedRuntimeError("timed runtime activation failed") from exc

    def display_observation(
        self, instance: str, generation: TimedOutputGeneration,
    ) -> dict[str, object] | None:
        """Return display-only state for a control-plane verified generation.

        The private control owner checks the live producer before and after
        this callback. Do not acquire provider locks inside the worker lock.
        """

        if self.state is not RuntimeState.READY or not isinstance(generation, TimedOutputGeneration):
            return None
        for consumer in self.owned_event_consumers:
            if consumer.instance_id != instance:
                continue
            if not isinstance(consumer.handle, _FifoEventWorker):
                return None
            try:
                info = consumer.metadata_fifo.lstat()
            except OSError:
                return None
            if (info.st_dev, info.st_ino) != (consumer.fifo_device, consumer.fifo_inode):
                return None
            return consumer.handle.display_observation(generation)
        return None

    def _runtime_healthy(self) -> bool:
        if (
            any(not self.processes.alive(child) for child in self.children)
            or any(not self.event_consumers.ready(item) for item in self.owned_event_consumers)
            or any(not self.providers.ready(item) for item in self.owned_providers)
        ):
            return False
        if len(self._fifo_pins) != len(self.spec.receivers) or not all(
            self._fifo_still_owned(item) for item in self._fifo_pins
        ):
            return False
        # A live NQPTP process does not prove that each clock's private
        # shared-memory object survived startup or a receiver restart.
        clocks = [item for item in self.owned_paths if item.kind == "NQPTP_SHARED_MEMORY"]
        if len(clocks) != len(self.spec.receivers):
            return False
        for clock in clocks:
            try:
                info = clock.path.lstat()
            except OSError:
                return False
            if (
                (info.st_dev, info.st_ino) != (clock.device, clock.inode)
                or not stat.S_ISREG(info.st_mode)
                or info.st_uid != self.spec.expected_uid
                or info.st_size == 0
                or info.st_nlink != 1
            ):
                return False
        return True

    def stop(self) -> dict[str, object]:
        # Once the live pins are gone, only explicit reconciliation can
        # resolve an incomplete teardown. An inode number alone is not proof.
        if self.state is RuntimeState.RECOVERY_REQUIRED and self._lock_file is None:
            return self.receipt()
        if self.state in {RuntimeState.STOPPED, RuntimeState.FAILED}:
            return self.receipt()
        if self.state not in {
            RuntimeState.PREFLIGHTED,
            RuntimeState.STARTING,
            RuntimeState.READY,
            RuntimeState.RECOVERY_REQUIRED,
        }:
            raise TimedRuntimeError("timed runtime cannot be stopped from this state")
        failure_was_observed = (
            self.state is RuntimeState.RECOVERY_REQUIRED
            or not self._runtime_healthy()
        )
        self.state = RuntimeState.STOPPING
        self._write_receipt(best_effort=True)
        clean = self._stop_children_and_resources(preserve_receipt=True)
        self.state = (
            RuntimeState.FAILED
            if clean and failure_was_observed
            else RuntimeState.STOPPED
            if clean
            else RuntimeState.RECOVERY_REQUIRED
        )
        self._write_receipt(best_effort=True)
        return self.receipt()

    def receipt(self) -> dict[str, object]:
        elapsed = None
        if self._started_monotonic is not None:
            elapsed = max(0.0, float(self.clock.monotonic()) - self._started_monotonic)
        return {
            "schema": SCHEMA_VERSION,
            "state": self.state.value,
            "maturity": "LAB",
            "hardware_validation": HARDWARE_VALIDATION,
            "radio_writes": 0,
            "deployment_digest": self.spec.deployment_digest,
            "runtime_contract_digest": self.spec.artifact.contract_digest,
            "activation_owner_digest": self.spec.owner_digest,
            "network": dict(self.environment_evidence),
            "children": [
                {
                    "role": item.role,
                    "pid": item.pid,
                    "start_ticks": item.start_ticks,
                    "cgroup_digest": item.cgroup_digest,
                    "argv_digest": item.argv_digest,
                }
                for item in self.children
            ],
            "providers": [
                {
                    "instance_id": item.instance_id,
                    "backend_socket": str(item.backend_socket),
                    "socket_device": item.socket_device,
                    "socket_inode": item.socket_inode,
                    "endpoint": f"{item.provider_host}:{item.provider_port}",
                    **_provider_diagnostic_counters(item),
                }
                for item in self.owned_providers
            ],
            "event_consumers": [
                self.event_consumers.receipt(item)
                for item in self.owned_event_consumers
            ],
            "resources": [
                {
                    "path": str(item.path),
                    "device": item.device,
                    "inode": item.inode,
                    "kind": item.kind,
                }
                for item in self.owned_paths
            ],
            "receivers": [
                {
                    "role": item.role,
                    "instance_id": item.instance_id,
                    "endpoint": item.endpoint,
                    "nqptp_shared_memory_interface": item.nqptp_shared_memory_interface,
                    "backend_socket": str(item.backend_socket),
                    "metadata_fifo": str(item.metadata_fifo),
                    "provider_endpoint": f"{item.provider_host}:{item.provider_port}",
                    "radio_ip": item.radio_ip,
                }
                for item in self.spec.receivers
            ],
            "elapsed_seconds": elapsed,
        }

    def _prepare_root_and_lock(self) -> None:
        self.spec.runtime_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.spec.runtime_root.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != self.spec.expected_uid
            or info.st_gid != self.spec.expected_gid
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise TimedRuntimeError("runtime root ownership or mode mismatch")
        self.spec.shared_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        shared = self.spec.shared_root.lstat()
        if (
            not stat.S_ISDIR(shared.st_mode)
            or shared.st_uid != self.spec.expected_uid
            or shared.st_gid != self.spec.expected_gid
            or stat.S_IMODE(shared.st_mode) != 0o700
        ):
            raise TimedRuntimeError("shared runtime root ownership or mode mismatch")
        try:
            fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise TimedRuntimeError("timed runtime is already owned") from exc
        try:
            self._lock_file = os.fdopen(fd, "w", encoding="ascii")
            self._lock_file.write(self.spec.owner_digest + "\n")
            self._lock_file.flush()
            os.fsync(self._lock_file.fileno())
            self.owned_paths.append(_owned_path(self.lock_path, "OWNER_LOCK"))
        except Exception:
            if self._lock_file is not None:
                self._lock_file.close()
                self._lock_file = None
            try:
                self.lock_path.unlink()
            except OSError:
                pass
            raise

    def _create_metadata_fifos(self) -> None:
        for receiver in self.spec.receivers:
            try:
                os.mkfifo(receiver.metadata_fifo, 0o600)
            except FileExistsError as exc:
                raise TimedRuntimeError("metadata FIFO already exists") from exc
            owned = _owned_path(receiver.metadata_fifo, "METADATA_FIFO")
            self.owned_paths.append(owned)
            # A reader can close before the supervisor checks the pathname.
            # Keep the original inode alive even across unlink/mkfifo without
            # affecting FIFO open, EOF or backpressure in either direction.
            self._fifo_pins[owned] = os.open(
                owned.path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
            )
            if not self._fifo_still_owned(owned):
                raise TimedRuntimeError("metadata FIFO ownership changed")

    def _fifo_still_owned(self, owned: OwnedPath) -> bool:
        fd = self._fifo_pins.get(owned)
        if fd is None:
            return False
        try:
            pinned = os.fstat(fd)
            current = owned.path.lstat()
        except OSError:
            return False
        return (
            stat.S_ISFIFO(pinned.st_mode)
            and pinned.st_nlink == 1
            and pinned.st_uid == self.spec.expected_uid
            and (pinned.st_dev, pinned.st_ino) == (owned.device, owned.inode)
            == (current.st_dev, current.st_ino)
        )

    def _verify_shared_memory_is_fresh(self) -> None:
        for receiver in self.spec.receivers:
            path = (
                self.spec.shared_memory_root
                / receiver.nqptp_shared_memory_interface.removeprefix("/")
            )
            if path.exists() or path.is_symlink():
                raise TimedRuntimeError("NQPTP shared-memory interface already exists")

    def _write_daemon_configs(self) -> None:
        bus_path = self.spec.runtime_root / "dbus-system.sock"
        escaped_bus_path = xml_escape(str(bus_path), {'"': "&quot;"})
        dbus_config = (
            "<busconfig><type>system</type>"
            f"<listen>unix:path={escaped_bus_path}</listen>"
            '<policy context="default"><allow own="*"/>'
            '<allow send_destination="*"/><allow receive_sender="*"/>'
            "</policy></busconfig>\n"
        )
        avahi_config = (
            "[server]\n"
            "use-ipv4=yes\n"
            "use-ipv6=no\n"
            f"allow-interfaces={self.spec.interface}\n"
            "[wide-area]\n"
            "enable-wide-area=no\n"
            "[publish]\n"
            "publish-workstation=no\n"
            "publish-hinfo=no\n"
        )
        for path, content, kind in (
            (self.spec.runtime_root / "dbus.conf", dbus_config, "DBUS_CONFIG"),
            (self.spec.runtime_root / "avahi.conf", avahi_config, "AVAHI_CONFIG"),
        ):
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            self.owned_paths.append(_owned_path(path, kind))

    def _child_environment(self) -> dict[str, str]:
        return {
            "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "DBUS_SYSTEM_BUS_ADDRESS": (
                "unix:path=" + str(self.spec.runtime_root / "dbus-system.sock")
            ),
            "HOME": str(self.spec.runtime_root),
            "TMPDIR": str(self.spec.runtime_root),
        }

    def _spawn(
        self, role: str, argv: Sequence[str], env: Mapping[str, str]
    ) -> OwnedProcess:
        child = self.processes.spawn(role, argv, env=env)
        self.children.append(child)
        self._write_receipt(best_effort=True)
        return child

    def _stop_children_and_resources(self, *, preserve_receipt: bool) -> bool:
        # Keep ownership handles live through the last unlink. Recovery
        # retains the lock *file*, not a leaked process-local descriptor.
        with ExitStack() as handles:
            if self._lock_file is not None:
                handles.callback(self._lock_file.close)
                self._lock_file = None
            for fd in self._fifo_pins.values():
                handles.callback(os.close, fd)
            try:
                return self._teardown(preserve_receipt=preserve_receipt)
            finally:
                self._fifo_pins.clear()

    def _teardown(self, *, preserve_receipt: bool) -> bool:
        children_clean = True
        for child in reversed(self.children):
            if not self.processes.terminate(child):
                children_clean = False
                continue
            if not self.processes.wait(child, self.spec.stop_timeout_seconds):
                if not self.processes.kill(child) or not self.processes.wait(child, 1.0):
                    children_clean = False
        if children_clean:
            self.children.clear()
        consumers_clean = children_clean
        if children_clean:
            for consumer in reversed(self.owned_event_consumers):
                if not self.event_consumers.stop(consumer):
                    consumers_clean = False
        if consumers_clean:
            self.owned_event_consumers.clear()
        providers_clean = consumers_clean
        if consumers_clean:
            for provider in reversed(self.owned_providers):
                if not self.providers.stop(provider):
                    providers_clean = False
        if providers_clean:
            self.owned_providers.clear()
        clean = children_clean and consumers_clean and providers_clean
        if not clean:
            # A still-live process/provider may retain these paths. Preserve
            # every inode and the owner lock for explicit reconciliation.
            return False
        retained: list[OwnedPath] = []
        removable: list[OwnedPath] = []
        # Verify the complete cleanup set first. The owner lock must survive
        # any changed or unexpectedly missing persistent inode.
        for owned in self.owned_paths:
            if owned.kind == "METADATA_FIFO" and not self._fifo_still_owned(owned):
                return False
            try:
                info = owned.path.lstat()
            except FileNotFoundError:
                if owned.kind == "NQPTP_SHARED_MEMORY":
                    continue
                return False
            if (info.st_dev, info.st_ino) != (owned.device, owned.inode):
                return False
            if preserve_receipt and owned.path == self.receipt_path:
                retained.append(owned)
                continue
            removable.append(owned)
        owner_locks = [item for item in removable if item.path == self.lock_path]
        if len(owner_locks) != 1:
            return False
        # Delete everything else before the lock. A partial failure therefore
        # remains visibly owned and requires explicit reconciliation.
        for owned in reversed(
            [item for item in removable if item.path != self.lock_path]
        ):
            if owned.kind == "METADATA_FIFO" and not self._fifo_still_owned(owned):
                return False
            try:
                owned.path.unlink()
            except OSError:
                return False
        try:
            owner_locks[0].path.unlink()
        except OSError:
            return False
        self.owned_paths = retained
        return True

    def _write_receipt(self, *, best_effort: bool = False) -> None:
        try:
            previous = next(
                (item for item in self.owned_paths if item.path == self.receipt_path),
                None,
            )
            if previous is not None:
                info = self.receipt_path.lstat()
                if (info.st_dev, info.st_ino) != (previous.device, previous.inode):
                    raise OSError("receipt ownership changed")
            data = json.dumps(
                self.receipt(), allow_nan=False, separators=(",", ":"), sort_keys=True
            )
            temporary = self.receipt_path.with_suffix(".tmp")
            fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(data + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.receipt_path)
            self.owned_paths = [
                item for item in self.owned_paths if item.path != self.receipt_path
            ]
            self.owned_paths.append(_owned_path(self.receipt_path, "STATUS_RECEIPT"))
        except OSError:
            try:
                temporary.unlink()
            except (OSError, UnboundLocalError):
                pass
            if not best_effort:
                raise TimedRuntimeError("timed runtime receipt write failed")


def _provider_diagnostic_counters(provider: OwnedProvider) -> dict[str, object]:
    """Project fixed non-payload receiver-only counters into the receipt."""

    stats = getattr(provider.handle, "stats", None)
    accepted = getattr(stats, "accepted_pcm_frames", None)
    output_enabled = getattr(stats, "output_enabled", None)
    return {
        "accepted_pcm_frames": (
            accepted if type(accepted) is int and accepted >= 0 else None
        ),
        "output_enabled": output_enabled if type(output_enabled) is bool else None,
    }


def run_until_signal(
    supervisor: TimedRuntimeSupervisor,
    *,
    owner_control: AbstractContextManager[None] | None = None,
) -> dict[str, object]:
    """Explicit blocking LAB entry point; never used by the web application."""

    stopping = False

    def request_stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    previous = {
        signum: signal.signal(signum, request_stop)
        for signum in (signal.SIGTERM, signal.SIGINT)
    }
    try:
        supervisor.start()
        try:
            with owner_control if owner_control is not None else nullcontext():
                deadline = time.monotonic() + MAX_LAB_RUNTIME_SECONDS
                next_sample = 0.0
                last_counts: list[object] = []
                while not stopping and time.monotonic() < deadline:
                    if not supervisor._runtime_healthy():
                        supervisor.state = RuntimeState.RECOVERY_REQUIRED
                        supervisor._write_receipt(best_effort=True)
                        break
                    # The existing private receipt lives in tmpfs. Update
                    # only on a display boundary, never per PCM or heartbeat.
                    if time.monotonic() >= next_sample:
                        next_sample = time.monotonic() + 1.0
                        counts = [
                            item.handle.snapshot()["display_counts"]
                            for item in supervisor.owned_event_consumers
                            if isinstance(item.handle, _FifoEventWorker)
                        ]
                        if counts != last_counts:
                            supervisor._write_receipt(best_effort=True)
                            last_counts = counts
                    time.sleep(0.1)
        finally:
            receipt = supervisor.stop()
        return receipt
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
