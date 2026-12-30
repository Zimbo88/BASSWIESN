"""Linux process ownership and readiness for the dedicated AirPlay LAB receiver.

These are adapters, not a launch policy. The supervisor owns the explicit
approval, lifecycle, evidence and teardown. Keep the staged import closure
independent of the BASSWIESN application and its third-party dependencies.
"""
from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import time
from typing import Protocol

from .runtime_contract import RuntimeContractError, validate_numeric_ipv4

SERVICE_UID = 10001
_INTERFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,14}\Z")
_ROLE = re.compile(r"[a-z][a-z0-9-]{0,47}\Z")


class TimedRuntimeError(RuntimeError):
    """The explicit LAB runtime could not prove a safe state transition."""


@dataclass(frozen=True)
class OwnedProcess:
    role: str
    pid: int
    start_ticks: int
    cgroup_digest: str
    argv_digest: str
    handle: object


@dataclass(frozen=True)
class OwnedPath:
    path: Path
    device: int
    inode: int
    kind: str


@dataclass(frozen=True, repr=False)
class PairingFingerprints:
    """Ephemeral equality checks only. Never written to the runtime receipt."""

    pi: bytes
    psi: bytes
    pk: bytes


def _owned_path(path: Path, kind: str) -> OwnedPath:
    info = path.lstat()
    return OwnedPath(path=path, device=info.st_dev, inode=info.st_ino, kind=kind)


class ProcessBackend(Protocol):
    def spawn(
        self,
        role: str,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
    ) -> OwnedProcess: ...

    def alive(self, process: OwnedProcess) -> bool: ...

    def terminate(self, process: OwnedProcess) -> bool: ...

    def kill(self, process: OwnedProcess) -> bool: ...

    def wait(self, process: OwnedProcess, timeout: float) -> bool: ...


class ReadinessBackend(Protocol):
    def wait_unix_socket(
        self, path: Path, process: OwnedProcess, timeout: float
    ) -> None: ...

    def wait_dbus_name(
        self,
        process: OwnedProcess,
        *,
        name: str,
        timeout: float,
    ) -> None: ...

    def wait_udp_endpoints(
        self,
        process: OwnedProcess,
        endpoints: Sequence[tuple[str | None, int]],
        timeout: float,
    ) -> None: ...

    def wait_tcp_endpoint(
        self,
        process: OwnedProcess,
        address: str,
        port: int,
        timeout: float,
    ) -> None: ...

    def wait_shared_memory(
        self, process: OwnedProcess, name: str, timeout: float
    ) -> OwnedPath: ...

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
    ) -> PairingFingerprints: ...


class SubprocessBackend:
    """No-shell subprocess owner with PID-reuse and cgroup readback."""

    def spawn(
        self,
        role: str,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
    ) -> OwnedProcess:
        if _ROLE.fullmatch(role) is None or not argv or any(type(item) is not str for item in argv):
            raise TimedRuntimeError("invalid child process request")
        process = subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            env=dict(env),
            start_new_session=True,
        )
        try:
            start_ticks, cgroup_digest = _process_identity(process.pid)
        except Exception:
            process.terminate()
            process.wait(timeout=2)
            raise
        return OwnedProcess(
            role=role,
            pid=process.pid,
            start_ticks=start_ticks,
            cgroup_digest=cgroup_digest,
            argv_digest=sha256(
                json.dumps(list(argv), separators=(",", ":")).encode("utf-8")
            ).hexdigest(),
            handle=process,
        )

    def alive(self, process: OwnedProcess) -> bool:
        handle = _popen(process)
        return handle.poll() is None and _same_process(process)

    def terminate(self, process: OwnedProcess) -> bool:
        if not self.alive(process):
            return _popen(process).poll() is not None
        _popen(process).terminate()
        return True

    def kill(self, process: OwnedProcess) -> bool:
        if not self.alive(process):
            return _popen(process).poll() is not None
        _popen(process).kill()
        return True

    def wait(self, process: OwnedProcess, timeout: float) -> bool:
        try:
            _popen(process).wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return True


def _popen(process: OwnedProcess) -> subprocess.Popen[bytes]:
    if not isinstance(process.handle, subprocess.Popen):
        raise TimedRuntimeError("process handle type changed")
    return process.handle


def _process_identity(pid: int) -> tuple[int, str]:
    try:
        stat_fields = Path(f"/proc/{pid}/stat").read_text(encoding="ascii").split()
        cgroup = Path(f"/proc/{pid}/cgroup").read_bytes()
    except OSError as exc:
        raise TimedRuntimeError("child process identity is unavailable") from exc
    if len(stat_fields) < 22:
        raise TimedRuntimeError("child process identity is malformed")
    return int(stat_fields[21]), sha256(cgroup).hexdigest()


def _same_process(process: OwnedProcess) -> bool:
    try:
        start_ticks, cgroup_digest = _process_identity(process.pid)
    except (TimedRuntimeError, ValueError):
        return False
    return start_ticks == process.start_ticks and cgroup_digest == process.cgroup_digest


class LinuxReadinessBackend:
    """Bounded process, socket and SMI ownership probes for Linux."""

    def __init__(
        self,
        processes: ProcessBackend,
        *,
        shm_root: Path = Path("/dev/shm"),
        gdbus: Path = Path("/usr/bin/gdbus"),
        dbus_address: str = "unix:path=/run/dbus/system_bus_socket",
    ) -> None:
        self.processes = processes
        self.shm_root = shm_root
        self.gdbus = gdbus
        self.dbus_address = dbus_address

    def _wait(self, process: OwnedProcess, timeout: float, predicate: object) -> None:
        if not callable(predicate):
            raise TimedRuntimeError("invalid readiness predicate")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.processes.alive(process):
                raise TimedRuntimeError(f"{process.role} exited during readiness")
            if predicate():
                return
            time.sleep(0.05)
        raise TimedRuntimeError(f"{process.role} readiness timed out")

    def wait_unix_socket(self, path: Path, process: OwnedProcess, timeout: float) -> None:
        self._wait(
            process,
            timeout,
            lambda: path.exists() and stat.S_ISSOCK(path.lstat().st_mode),
        )

    def wait_dbus_name(
        self,
        process: OwnedProcess,
        *,
        name: str,
        timeout: float,
    ) -> None:
        """Require an exact owner on the private bus, not merely a live PID."""

        if name != "org.freedesktop.Avahi":
            raise TimedRuntimeError("unsupported private D-Bus readiness name")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.processes.alive(process):
                raise TimedRuntimeError("Avahi exited during D-Bus readiness")
            remaining = max(0.1, deadline - time.monotonic())
            try:
                result = subprocess.run(
                    _dbus_name_has_owner_command(
                        self.gdbus,
                        bus_address=self.dbus_address,
                        name=name,
                    ),
                    check=False,
                    capture_output=True,
                    env={
                        "PATH": "/usr/bin:/bin",
                        "LANG": "C.UTF-8",
                        "LC_ALL": "C.UTF-8",
                    },
                    timeout=min(1.0, remaining),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                if isinstance(exc, subprocess.TimeoutExpired):
                    continue
                raise TimedRuntimeError("private D-Bus readiness probe is unavailable") from exc
            if result.returncode != 0:
                time.sleep(0.05)
                continue
            try:
                output = result.stdout.decode("utf-8", errors="strict").strip()
            except UnicodeError as exc:
                raise TimedRuntimeError("private D-Bus readiness output is malformed") from exc
            if output == "(true,)":
                return
            if output != "(false,)":
                raise TimedRuntimeError("private D-Bus readiness output is malformed")
            time.sleep(0.05)
        raise TimedRuntimeError("Avahi private D-Bus name readiness timed out")

    def wait_udp_endpoints(
        self,
        process: OwnedProcess,
        endpoints: Sequence[tuple[str | None, int]],
        timeout: float,
    ) -> None:
        if (
            not endpoints
            or any(
                type(port) is not int
                or not 1 <= port <= 65535
                or (address is not None and type(address) is not str)
                for address, port in endpoints
            )
        ):
            raise TimedRuntimeError("invalid UDP readiness contract")
        self._wait(
            process,
            timeout,
            lambda: all(
                _process_owns_socket(process, "udp", port, address)
                for address, port in endpoints
            ),
        )

    def wait_tcp_endpoint(
        self,
        process: OwnedProcess,
        address: str,
        port: int,
        timeout: float,
    ) -> None:
        self._wait(
            process,
            timeout,
            lambda: _process_owns_socket(process, "tcp", port, address),
        )

    def wait_shared_memory(
        self, process: OwnedProcess, name: str, timeout: float
    ) -> OwnedPath:
        path = self.shm_root / name.removeprefix("/")

        def ready() -> bool:
            try:
                info = path.lstat()
            except FileNotFoundError:
                return False
            return stat.S_ISREG(info.st_mode) and info.st_uid == SERVICE_UID and info.st_size > 0

        self._wait(process, timeout, ready)
        return _owned_path(path, "NQPTP_SHARED_MEMORY")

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
        """Check both local registrations, not visibility from a sender.

        Each receiver shares an IP with its siblings. The pinned Shairport
        publishes the same public pairing key on both records; checking only
        a friendly name could accept the wrong receiver or a stale record.
        """

        if (
            _INTERFACE.fullmatch(interface) is None
            or type(name) is not str
            or not name.strip()
            or len(name.encode("utf-8")) > 256
            or any(not character.isprintable() for character in name)
            or type(airplay_device_id) is not str
            or not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", airplay_device_id)
            or type(port) is not int
            or not 1024 <= port <= 65535
        ):
            raise TimedRuntimeError("invalid mDNS readiness contract")
        try:
            validate_numeric_ipv4(address)
            interface_index = socket.if_nametoindex(interface)
        except RuntimeContractError as exc:
            raise TimedRuntimeError(str(exc)) from exc
        except OSError as exc:
            raise TimedRuntimeError("mDNS interface index is unavailable") from exc
        deadline = time.monotonic() + timeout
        # The timed renderer always sets general.address. Pinned Shairport
        # 5.6.3 gives each such instance a unique SRV host, but can silently
        # fall back to Avahi's shared host if publishing its A record fails.
        expected_host = f"shairport-{address.replace('.', '-')}-{port}.local"

        def resolve(service_type: str, instance: str) -> dict[bytes, bytes]:
            registration = self._resolve_service(
                process, interface_index, instance, service_type, deadline
            )
            if registration.endpoint != (
                interface_index, 0, instance, service_type, "local", 0, address, port,
            ):
                raise TimedRuntimeError("mDNS registration readback mismatch")
            if registration.hostname != expected_host:
                raise TimedRuntimeError("mDNS receiver hostname mismatch")
            return registration.txt

        airplay = resolve("_airplay._tcp", name)
        if airplay.get(b"deviceid", b"").upper() != airplay_device_id.encode("ascii"):
            raise TimedRuntimeError("mDNS receiver identity mismatch")
        public_key = airplay.get(b"pk", b"").lower()
        if not re.fullmatch(rb"[0-9a-f]{64}", public_key):
            raise TimedRuntimeError("mDNS receiver public key is malformed")
        pi = airplay.get(b"pi", b"").lower()
        psi = airplay.get(b"psi", b"").lower()
        for identifier in (pi, psi):
            if not re.fullmatch(rb"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", identifier):
                raise TimedRuntimeError("mDNS receiver UUID is malformed")
        raop = resolve("_raop._tcp", airplay_device_id.replace(":", "") + "@" + name)
        if raop.get(b"pk", b"").lower() != public_key:
            raise TimedRuntimeError("mDNS service pair identity mismatch")
        return PairingFingerprints(sha256(pi).digest(), sha256(psi).digest(), sha256(public_key).digest())

    def _resolve_service(
        self,
        process: OwnedProcess,
        interface_index: int,
        name: str,
        service_type: str,
        deadline: float,
    ) -> _AvahiService:
        while time.monotonic() < deadline:
            if not self.processes.alive(process):
                raise TimedRuntimeError("receiver exited during mDNS readiness")
            remaining = max(0.1, deadline - time.monotonic())
            try:
                result = subprocess.run(
                    _avahi_resolve_command(
                        self.gdbus,
                        bus_address=self.dbus_address,
                        interface_index=interface_index,
                        name=name,
                        service_type=service_type,
                    ),
                    check=False,
                    capture_output=True,
                    env={
                        "PATH": "/usr/bin:/bin",
                        "LANG": "C.UTF-8",
                        "LC_ALL": "C.UTF-8",
                    },
                    timeout=min(1.0, remaining),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                if isinstance(exc, subprocess.TimeoutExpired):
                    continue
                raise TimedRuntimeError("mDNS readiness probe is unavailable") from exc
            if result.returncode != 0:
                time.sleep(0.05)
                continue
            try:
                output = result.stdout.decode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise TimedRuntimeError("mDNS readiness output is malformed") from exc
            return _parse_avahi_resolve_result(output)
        raise TimedRuntimeError("receiver mDNS registration timed out")


def _avahi_resolve_command(
    binary: Path,
    *,
    bus_address: str,
    interface_index: int,
    name: str,
    service_type: str = "_airplay._tcp",
) -> list[str]:
    """Build Avahi's exact synchronous ResolveService call without a shell."""

    return [
        str(binary),
        "call",
        "--address=" + bus_address,
        "--dest",
        "org.freedesktop.Avahi",
        "--object-path",
        "/",
        "--method",
        "org.freedesktop.Avahi.Server.ResolveService",
        "--",
        str(interface_index),
        "0",
        name,
        service_type,
        "local",
        "0",
        "0",
    ]


def _dbus_name_has_owner_command(
    binary: Path,
    *,
    bus_address: str,
    name: str,
) -> list[str]:
    """Build the exact private-bus ownership probe without a shell."""

    return [
        str(binary),
        "call",
        "--address=" + bus_address,
        "--dest",
        "org.freedesktop.DBus",
        "--object-path",
        "/org/freedesktop/DBus",
        "--method",
        "org.freedesktop.DBus.NameHasOwner",
        name,
    ]


def _process_owns_socket(
    process: OwnedProcess, protocol: str, port: int, address: str | None = None
) -> bool:
    if not _same_process(process):
        return False
    expected_address = None
    if address is not None:
        packed = socket.inet_aton(address)
        expected_address = packed[::-1].hex().upper()
    inodes: set[str] = set()
    try:
        for line in Path(f"/proc/net/{protocol}").read_text(encoding="ascii").splitlines()[1:]:
            fields = line.split()
            host_hex, port_hex = fields[1].split(":", 1)
            if int(port_hex, 16) != port:
                continue
            if protocol == "tcp" and fields[3] != "0A":
                continue
            if expected_address is not None and host_hex != expected_address:
                continue
            inodes.add(fields[9])
        for item in Path(f"/proc/{process.pid}/fd").iterdir():
            try:
                target = os.readlink(item)
            except OSError:
                continue
            if target.startswith("socket:[") and target[8:-1] in inodes:
                return True
    except OSError:
        return False
    return False


@dataclass(frozen=True)
class _AvahiService:
    endpoint: tuple[int, int, str, str, str, int, str, int]
    hostname: str
    txt: dict[bytes, bytes]


# GLib selects double quotes for a service name containing an apostrophe.
_GVARIANT_STRING = r"""(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""
_AVAHI_RESOLVE_REPLY = re.compile(
    rf"^\(\s*(?:int32\s+)?(?P<interface>-?\d+)\s*,\s*"
    rf"(?:int32\s+)?(?P<protocol>-?\d+)\s*,\s*"
    rf"(?P<name>{_GVARIANT_STRING})\s*,\s*"
    rf"(?P<type>{_GVARIANT_STRING})\s*,\s*"
    rf"(?P<domain>{_GVARIANT_STRING})\s*,\s*"
    rf"(?P<host>{_GVARIANT_STRING})\s*,\s*"
    rf"(?:int32\s+)?(?P<aprotocol>-?\d+)\s*,\s*"
    rf"(?P<address>{_GVARIANT_STRING})\s*,\s*"
    rf"(?:uint16\s+)?(?P<port>\d+)\s*,"
    r"\s*(?:@aay\s+)?\[(?P<txt>[^\r\n()]*)\]\s*,\s*(?:uint32\s+)?\d+\s*\)"
)
_AVAHI_TXT_ROW = re.compile(
    r"\s*\[\s*(?:byte\s+)?(?P<octets>0x[0-9a-fA-F]{2}"
    r"(?:\s*,\s*0x[0-9a-fA-F]{2}){0,254})\s*\]\s*(?P<separator>,|$)"
)


def _parse_avahi_txt(payload: str) -> dict[bytes, bytes]:
    """Decode gdbus aay output; a single DNS TXT string is at most 255 bytes."""

    fields: dict[bytes, bytes] = {}
    offset = 0
    while offset < len(payload):
        row = _AVAHI_TXT_ROW.match(payload, offset)
        if row is None or (row.group("separator") and row.end() == len(payload)):
            raise TimedRuntimeError("mDNS readiness TXT output is malformed")
        raw = bytes(int(token, 16) for token in row.group("octets").split(","))
        key, _, value = raw.partition(b"=")
        key = key.lower()
        if not key or key in fields:
            raise TimedRuntimeError("mDNS readiness TXT key is malformed or ambiguous")
        fields[key] = value
        offset = row.end()
    return fields


def _parse_avahi_resolve_result(output: str) -> _AvahiService:
    """Accept only a complete Avahi ResolveService reply, never a prefix."""

    if not output or len(output.encode("utf-8")) > 1_048_576:
        raise TimedRuntimeError("mDNS readiness output is malformed")
    match = _AVAHI_RESOLVE_REPLY.fullmatch(output.strip())
    if match is None:
        raise TimedRuntimeError("mDNS readiness output is malformed")

    def text(field: str) -> str:
        try:
            value = ast.literal_eval(match.group(field))
        except (SyntaxError, ValueError) as exc:
            raise TimedRuntimeError("mDNS readiness output is malformed") from exc
        if not isinstance(value, str) or any(not item.isprintable() for item in value):
            raise TimedRuntimeError("mDNS readiness output is malformed")
        return value

    try:
        endpoint = (
            int(match.group("interface"), 10),
            int(match.group("protocol"), 10),
            text("name"),
            text("type"),
            text("domain"),
            int(match.group("aprotocol"), 10),
            text("address"),
            int(match.group("port"), 10),
        )
        return _AvahiService(endpoint, text("host"), _parse_avahi_txt(match.group("txt")))
    except ValueError as exc:
        raise TimedRuntimeError("mDNS readiness output is malformed") from exc
