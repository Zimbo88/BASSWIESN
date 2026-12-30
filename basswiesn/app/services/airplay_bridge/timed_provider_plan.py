"""Pure composition plan for the optional timed AirPlay LAB provider.

This module deliberately stops before process startup, listener creation or a
radio source write.  It binds an exact :class:`PilotConfig` snapshot to one
private BWAP socket and one stock-APServer endpoint per radio.  Activation is
still a separate, hardware-gated transaction with identity and read-back.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .multi_instance_topology import MultiInstanceTopology, TopologyPlanError
from .runtime_contract import (
    AddressScope,
    BACKEND_PATCH_SHA256 as BACKEND_PATCH_SHA256,
    NQPTP_COMMIT as NQPTP_COMMIT,
    NQPTP_SMI_VERSION as SMI_VERSION,  # noqa: F401 - existing runtime pin API
    PinnedRuntimeArtifact as TimedRuntimeArtifact,
    ReceiverRuntimeIdentity,
    RuntimeContractError,
    SHAIRPORT_COMMIT as SHAIRPORT_COMMIT,
    validate_numeric_ipv4,
)
from .timed_provider import TimedBosePullProvider
from .timed_provider_runtime import TimedProviderRuntime

if TYPE_CHECKING:
    from .pilot_runner import PilotConfig


ACTIVATION_GATES = (
    "BOUNDED_EXPLICIT_SESSION_REQUIRED",
    "EXACT_DEVICE_PREFLIGHT_REQUIRED",
    "PROTECTED_DEVICE_GATE_REQUIRED",
    "ARTIFACT_FILE_HASH_READBACK_REQUIRED",
    "PROVIDER_LISTENER_READINESS_REQUIRED",
    "CAPTURED_STATE_BACKUP_REQUIRED",
    "EXPECTED_PREVIOUS_STATE_REQUIRED",
    "PER_DEVICE_SOURCE_WRITE_READBACK_REQUIRED",
    "AUDIBLE_HARDWARE_VALIDATION_REQUIRED",
    "RESTORE_OR_RECONCILIATION_REQUIRED",
)


class TimedProviderPlanError(ValueError):
    """The offline composition cannot be activated without correction."""


@dataclass(frozen=True)
class TimedProviderTargetPlan:
    device_id: str
    fingerprint: tuple[str, ...]
    radio_ip: str
    instance_id: str
    nqptp_interface: str
    airplay_device_id: str
    identity_key_id: str
    backend_socket: Path
    metadata_fifo: Path
    provider_host: str
    provider_port: int
    stream_url: str

    def validate(self) -> None:
        try:
            radio = validate_numeric_ipv4(self.radio_ip)
            host = validate_numeric_ipv4(self.provider_host)
            identity = ReceiverRuntimeIdentity(
                airplay_device_id=self.airplay_device_id,
                backend_instance=self.instance_id,
                nqptp_shared_memory_interface=self.nqptp_interface,
                identity_key_id=self.identity_key_id,
            )
            identity.validate()
        except RuntimeContractError as exc:
            raise TimedProviderPlanError(str(exc)) from exc
        if (
            not self.device_id
            or len(self.fingerprint) != 5
            or self.fingerprint[:2] != (self.device_id, self.radio_ip)
            or radio == host
            or type(self.provider_port) is not int
            or not 1024 <= self.provider_port <= 65535
            or not self.backend_socket.is_absolute()
            or ".." in self.backend_socket.parts
            or not 0 < len(os.fsencode(self.backend_socket)) <= 107
            or not self.metadata_fifo.is_absolute()
            or ".." in self.metadata_fifo.parts
            or not 0 < len(os.fsencode(self.metadata_fifo)) <= 1024
            or self.metadata_fifo == self.backend_socket
            or self.stream_url != (
                f"stream://{host}:{self.provider_port}"
                "?no_delay&nonblocking&id=airplay2audio"
            )
        ):
            raise TimedProviderPlanError("timed-provider target binding changed")


@dataclass(frozen=True)
class TimedProviderPilotPlan:
    pilot_configuration_digest: str
    topology_id: str
    deployment_digest: str
    listen_interface: str
    artifact: TimedRuntimeArtifact
    targets: tuple[TimedProviderTargetPlan, ...]
    maturity: str = "LAB"
    hardware_validation: str = "MANUAL_REQUIRED"
    radio_writes_planned: bool = False
    listeners_opened: bool = False
    activation_gates: tuple[str, ...] = ACTIVATION_GATES

    def validate(self) -> None:
        try:
            self.artifact.validate()
        except RuntimeContractError as exc:
            raise TimedProviderPlanError(str(exc)) from exc
        if (
            re.fullmatch(r"[a-f0-9]{64}", self.pilot_configuration_digest) is None
            or re.fullmatch(r"[a-f0-9]{64}", self.topology_id) is None
            or re.fullmatch(r"[a-f0-9]{64}", self.deployment_digest) is None
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}", self.listen_interface)
            is None
            or self.maturity != "LAB"
            or self.hardware_validation != "MANUAL_REQUIRED"
            or self.radio_writes_planned is not False
            or self.listeners_opened is not False
            or self.activation_gates != ACTIVATION_GATES
            or not 1 <= len(self.targets) <= 16
        ):
            raise TimedProviderPlanError("unsafe or unbound timed-provider plan")
        if self.deployment_digest != _deployment_digest(
            self.pilot_configuration_digest,
            self.topology_id,
            self.listen_interface,
            self.artifact,
            self.targets,
        ):
            raise TimedProviderPlanError("timed-provider deployment binding changed")
        if (
            len({item.provider_host for item in self.targets}) != 1
            or len({item.device_id for item in self.targets}) != len(self.targets)
            or len({item.radio_ip for item in self.targets}) != len(self.targets)
            or len({item.instance_id for item in self.targets}) != len(self.targets)
            or len({item.nqptp_interface for item in self.targets}) != len(self.targets)
            or len({item.airplay_device_id for item in self.targets}) != len(self.targets)
            or len({item.identity_key_id for item in self.targets}) != len(self.targets)
            or len({item.backend_socket for item in self.targets}) != len(self.targets)
            or len({item.metadata_fifo for item in self.targets}) != len(self.targets)
            or len({item.provider_port for item in self.targets}) != len(self.targets)
        ):
            raise TimedProviderPlanError("timed-provider target ownership overlaps")
        runtime_paths = [
            path
            for item in self.targets
            for path in (item.backend_socket, item.metadata_fifo)
        ]
        if len(runtime_paths) != len(set(runtime_paths)):
            raise TimedProviderPlanError("timed-provider runtime paths overlap")
        for item in self.targets:
            item.validate()

    def target(self, device_id: str) -> TimedProviderTargetPlan:
        matches = [item for item in self.targets if item.device_id == device_id]
        if len(matches) != 1:
            raise TimedProviderPlanError("target is not part of this exact pilot")
        return matches[0]


@dataclass(frozen=True)
class PreparedTimedRuntime:
    """Constructed but unopened provider boundary for one exact target."""

    pilot_configuration_digest: str
    topology_id: str
    deployment_digest: str
    artifact: TimedRuntimeArtifact
    target: TimedProviderTargetPlan
    runtime: TimedProviderRuntime
    hardware_validation: str = "NOT_RUN"
    source_write_authorized: bool = False


def _deployment_digest(
    pilot_configuration_digest: str,
    topology_id: str,
    listen_interface: str,
    artifact: TimedRuntimeArtifact,
    targets: tuple[TimedProviderTargetPlan, ...],
) -> str:
    payload = {
        "pilot_configuration_digest": pilot_configuration_digest,
        "topology_id": topology_id,
        "listen_interface": listen_interface,
        "runtime_contract_digest": artifact.contract_digest,
        "targets": [
            {
                "device_id": item.device_id,
                "fingerprint": item.fingerprint,
                "radio_ip": item.radio_ip,
                "instance_id": item.instance_id,
                "nqptp_interface": item.nqptp_interface,
                "airplay_device_id": item.airplay_device_id,
                "identity_key_id": item.identity_key_id,
                "backend_socket": str(item.backend_socket),
                "metadata_fifo": str(item.metadata_fifo),
                "provider_host": item.provider_host,
                "provider_port": item.provider_port,
                "stream_url": item.stream_url,
            }
            for item in targets
        ],
    }
    encoded = json.dumps(
        payload, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def prepare_timed_provider_plan(
    config: PilotConfig,
    *,
    runtime_root: Path,
    provider_ports: Mapping[str, int],
    artifact: TimedRuntimeArtifact,
    topology: MultiInstanceTopology,
    provider_host: str | None = None,
) -> TimedProviderPilotPlan:
    """Validate and return a side-effect-free per-radio runtime plan."""

    config.validate()
    try:
        artifact.validate()
        topology.validate()
    except (RuntimeContractError, TopologyPlanError) as exc:
        raise TimedProviderPlanError(str(exc)) from exc
    if topology.address_scope is not AddressScope.RFC1918_LAN:
        raise TimedProviderPlanError("documentation-only topology cannot be activated")
    if topology.runtime_artifact != artifact:
        raise TimedProviderPlanError("topology and provider runtime artifacts differ")
    if (
        not runtime_root.is_absolute()
        or ".." in runtime_root.parts
        or runtime_root == Path("/")
    ):
        raise TimedProviderPlanError("private runtime root must be an absolute child path")
    device_ids = {item.device_id for item in config.devices}
    if set(provider_ports) != device_ids:
        raise TimedProviderPlanError("one explicit provider port is required per target")
    topology_by_device = {item.device_id: item for item in topology.receivers}
    if set(topology_by_device) != device_ids:
        raise TimedProviderPlanError("topology and pilot target sets differ")
    interfaces = {item.listen_interface for item in topology.receivers}
    if len(interfaces) != 1:
        raise TimedProviderPlanError(
            "timed receivers must share one sidecar interface"
        )
    listen_interface = next(iter(interfaces))
    ports = tuple(provider_ports[item.device_id] for item in config.devices)
    owned_ports = {config.listen_port}
    for url in (config.base_url, config.relay_url):
        parsed = urlsplit(url)
        if parsed.hostname == config.listen_host and parsed.port is not None:
            owned_ports.add(parsed.port)
    rtsp_ports = {item.port for item in topology.receivers}
    if not owned_ports.isdisjoint(rtsp_ports):
        raise TimedProviderPlanError("receiver RTSP port overlaps an owned port")
    if (
        any(type(port) is not int or not 1024 <= port <= 65535 for port in ports)
        or len(set(ports)) != len(ports)
        or not set(ports).isdisjoint(owned_ports | rtsp_ports)
    ):
        raise TimedProviderPlanError("provider ports must be unique and unowned")
    try:
        # A timed deployment may keep the device-facing BMX HTTP listener
        # on the Pi while the PCM/RTSP listeners live in a DHCP namespace.
        host = validate_numeric_ipv4(config.listen_host if provider_host is None else provider_host)
    except RuntimeContractError as exc:
        raise TimedProviderPlanError(str(exc)) from exc
    if any(
        item.listen_address != str(host)
        for item in topology.receivers
    ):
        raise TimedProviderPlanError(
            "timed provider and every receiver must share the sidecar address"
        )

    reserved_paths = {
        config.database_path,
        config.status_path,
        config.receipt_path,
        config.stop_path,
        *(item.receiver_socket for item in config.devices),
    }
    targets: list[TimedProviderTargetPlan] = []
    for device, port in zip(config.devices, ports, strict=True):
        try:
            validate_numeric_ipv4(device.ip_address)
        except RuntimeContractError as exc:
            raise TimedProviderPlanError(str(exc)) from exc
        topology_receiver = topology_by_device[device.device_id]
        identity = topology_receiver.runtime_identity
        instance = identity.backend_instance
        backend_socket = runtime_root / f"{instance}.sock"
        metadata_fifo = runtime_root / f"{instance}.metadata"
        if backend_socket in reserved_paths or metadata_fifo in reserved_paths:
            raise TimedProviderPlanError("runtime path collides with pilot state")
        if len(os.fsencode(backend_socket)) > 107:
            raise TimedProviderPlanError("backend socket exceeds the Linux sun_path limit")
        if len(os.fsencode(metadata_fifo)) > 1024:
            raise TimedProviderPlanError("metadata FIFO path is excessive")
        nqptp_interface = identity.nqptp_shared_memory_interface
        if len(nqptp_interface.encode("ascii")) > 63:
            raise TimedProviderPlanError("NQPTP interface name is excessive")
        stream_url = (
            f"stream://{host}:{port}"
            "?no_delay&nonblocking&id=airplay2audio"
        )
        targets.append(TimedProviderTargetPlan(
            device_id=device.device_id,
            fingerprint=device.fingerprint,
            radio_ip=device.ip_address,
            instance_id=instance,
            nqptp_interface=nqptp_interface,
            airplay_device_id=identity.airplay_device_id,
            identity_key_id=identity.identity_key_id,
            backend_socket=backend_socket,
            metadata_fifo=metadata_fifo,
            provider_host=str(host),
            provider_port=port,
            stream_url=stream_url,
        ))

    # Import locally to keep the existing session-service dependency direction.
    from .session_service import configuration_digest

    pilot_digest = configuration_digest(config)
    target_tuple = tuple(targets)
    plan = TimedProviderPilotPlan(
        pilot_configuration_digest=pilot_digest,
        topology_id=topology.topology_id,
        deployment_digest=_deployment_digest(
            pilot_digest,
            topology.topology_id,
            listen_interface,
            artifact,
            target_tuple,
        ),
        listen_interface=listen_interface,
        artifact=artifact,
        targets=target_tuple,
    )
    plan.validate()
    return plan


def compose_timed_runtime(
    plan: TimedProviderPilotPlan,
    device_id: str,
    *,
    backend_uid: int | None = None,
) -> PreparedTimedRuntime:
    """Construct one unopened runtime; this grants no source-write authority."""

    plan.validate()
    target = plan.target(device_id)
    provider = TimedBosePullProvider(instance_id=target.instance_id)
    runtime = TimedProviderRuntime(
        provider,
        backend_socket=target.backend_socket,
        backend_uid=os.geteuid() if backend_uid is None else backend_uid,
        provider_host=target.provider_host,
        provider_port=target.provider_port,
        expected_apserver_ips=frozenset({target.radio_ip}),
        receiver_only=True,
    )
    return PreparedTimedRuntime(
        pilot_configuration_digest=plan.pilot_configuration_digest,
        topology_id=plan.topology_id,
        deployment_digest=plan.deployment_digest,
        artifact=plan.artifact,
        target=target,
        runtime=runtime,
    )
