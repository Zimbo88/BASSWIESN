"""Pure AirPlay 2 multi-instance planning for the optional LAB runtime.

The planner opens no sockets, starts no processes and performs no discovery.
It turns explicitly supplied, already reserved addresses and BASSWIESN-owned
identity seeds into a deterministic plan for Shairport Sync 5.6.3 and NQPTP
1.2.9 (shared-memory interface revision 11).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
import unicodedata

from .planning import SHAIRPORT_NAME_MAX_BYTES, receiver_name
from .runtime_contract import (
    AddressOwnership,
    AddressScope,
    NQPTP_SMI_VERSION,
    NQPTP_VERSION,
    PinnedRuntimeArtifact,
    ReceiverRuntimeIdentity,
    RuntimeContractError,
    SHAIRPORT_VERSION,
    derive_receiver_runtime_identity,
    validate_numeric_ipv4,
)


MAX_RECEIVERS = 16
_DEVICE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_INTERFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}\Z")


class TopologyPlanError(ValueError):
    """The requested topology is ambiguous or cannot fail closed."""


@dataclass(frozen=True)
class ReceiverRequest:
    """One explicitly reserved receiver target.

    ``identity_seed`` is a 32-byte BASSWIESN-owned secret. It must not be a
    radio MAC address, Bose device ID or copied AirPlay identity.
    """

    device_id: str
    display_name: str
    listen_address: str
    listen_interface: str
    identity_seed: bytes = field(repr=False)
    address_ownership: AddressOwnership = AddressOwnership.EXTERNAL_PRE_RESERVED
    port: int = 7000


@dataclass(frozen=True)
class ReceiverPlan:
    device_id: str
    name: str
    listen_address: str
    listen_interface: str
    port: int
    airplay_device_id: str
    backend_instance: str
    nqptp_shared_memory_interface: str
    identity_key_id: str
    address_ownership: AddressOwnership
    mdns_backend: str = "avahi"

    @property
    def endpoint(self) -> str:
        return f"{self.listen_address}:{self.port}"

    @property
    def runtime_identity(self) -> ReceiverRuntimeIdentity:
        identity = ReceiverRuntimeIdentity(
            airplay_device_id=self.airplay_device_id,
            backend_instance=self.backend_instance,
            nqptp_shared_memory_interface=self.nqptp_shared_memory_interface,
            identity_key_id=self.identity_key_id,
        )
        identity.validate()
        return identity

    def validate(self, address_scope: AddressScope = AddressScope.RFC1918_LAN) -> None:
        try:
            validate_numeric_ipv4(self.listen_address, scope=address_scope)
            self.runtime_identity.validate()
        except RuntimeContractError as exc:
            raise TopologyPlanError(str(exc)) from exc
        if (
            _DEVICE_ID.fullmatch(self.device_id) is None
            or _INTERFACE.fullmatch(self.listen_interface) is None
            or not self.name.startswith("AP2 ")
            or not self.name.removeprefix("AP2 ").strip()
            or "%" in self.name
            or any(not character.isprintable() for character in self.name)
            or len(self.name.encode("utf-8")) > SHAIRPORT_NAME_MAX_BYTES
            or type(self.port) is not int
            or not 1024 <= self.port <= 65535
            or self.address_ownership is not AddressOwnership.EXTERNAL_PRE_RESERVED
            or self.mdns_backend != "avahi"
        ):
            raise TopologyPlanError("receiver topology binding changed")


@dataclass(frozen=True)
class TeardownStep:
    order: int
    action: str
    resource: str
    expected_owner: str
    verification: str


@dataclass(frozen=True)
class MultiInstanceTopology:
    topology_id: str
    runtime_artifact: PinnedRuntimeArtifact
    address_scope: AddressScope
    receivers: tuple[ReceiverPlan, ...]
    teardown: tuple[TeardownStep, ...]

    def validate(self) -> None:
        try:
            self.runtime_artifact.validate()
        except RuntimeContractError as exc:
            raise TopologyPlanError(str(exc)) from exc
        if (
            type(self.address_scope) is not AddressScope
            or not 1 <= len(self.receivers) <= MAX_RECEIVERS
        ):
            raise TopologyPlanError("invalid topology scope or receiver count")
        plans = list(self.receivers)
        for item in plans:
            item.validate(self.address_scope)
        unique_fields: tuple[tuple[str, ...], ...] = (
            tuple(item.device_id.casefold() for item in plans),
            tuple(
                unicodedata.normalize("NFC", item.name).casefold()
                for item in plans
            ),
            tuple(item.endpoint for item in plans),
            tuple(item.airplay_device_id for item in plans),
            tuple(item.backend_instance for item in plans),
            tuple(item.nqptp_shared_memory_interface for item in plans),
            tuple(item.identity_key_id for item in plans),
        )
        if any(len(values) != len(set(values)) for values in unique_fields):
            raise TopologyPlanError("receiver identity, name or endpoint collision")
        if (
            self.topology_id
            != _topology_digest(self.runtime_artifact, self.address_scope, plans)
            or self.teardown != _teardown(plans)
        ):
            raise TopologyPlanError("topology digest or teardown binding changed")

    def manifest(self) -> dict[str, object]:
        """Return a secret-free, JSON-serializable preview and teardown plan."""

        self.validate()
        return {
            "schema": 3,
            "status": "LAB_NOT_HARDWARE_VALIDATED",
            "topology_id": self.topology_id,
            "configuration_digest": self.topology_id,
            "runtime_artifact": {
                "architecture": self.runtime_artifact.architecture,
                "contract_digest": self.runtime_artifact.contract_digest,
                "image_digest": self.runtime_artifact.image_digest,
                "manifest_sha256": self.runtime_artifact.manifest_sha256,
                "shairport_binary_sha256": (
                    self.runtime_artifact.shairport_binary_sha256
                ),
                "nqptp_binary_sha256": self.runtime_artifact.nqptp_binary_sha256,
            },
            "activation_owner": {
                "state": "UNBOUND",
                "require_fresh_nonce": True,
                "required_readback": [
                    "PID_OR_CGROUP",
                    "SOCKET_INODE",
                    "LISTEN_ENDPOINT",
                    "ADDRESS_INTERFACE_OWNERSHIP",
                ],
            },
            "address_scope": self.address_scope.value,
            "shared_services": {
                "nqptp": {
                    "instances": 1,
                    "version": NQPTP_VERSION,
                    "smi_version": NQPTP_SMI_VERSION,
                    "interfaces": [
                        item.nqptp_shared_memory_interface
                        for item in self.receivers
                    ],
                    "owner": "UNBOUND_ACTIVATION_OWNER",
                },
                "avahi": {
                    "responders": 1,
                    "mode": "SHARED_RUNTIME_RESPONDER",
                    "owner": "UNBOUND_ACTIVATION_OWNER",
                    "teardown": "RESOLVED_BY_RUNTIME_SUPERVISOR",
                },
            },
            "receivers": [
                {
                    "device_id": item.device_id,
                    "name": item.name,
                    "endpoint": item.endpoint,
                    "listen_address": item.listen_address,
                    "listen_interface": item.listen_interface,
                    "airplay_device_id": item.airplay_device_id,
                    "backend_instance": item.backend_instance,
                    "nqptp_shared_memory_interface": (
                        item.nqptp_shared_memory_interface
                    ),
                    "identity_key_id": item.identity_key_id,
                    "identity_seed_lifecycle": {
                        "persistence": "PRESERVE_ACROSS_UPGRADES_AND_REINSTALLS",
                        "backup": "OWNER_ONLY_OR_ENCRYPTED",
                        "rotation": "EXPLICIT_REPAIR_REQUIRED",
                    },
                    "address_ownership": item.address_ownership.value,
                    "mdns_backend": item.mdns_backend,
                    "shairport_version": SHAIRPORT_VERSION,
                }
                for item in self.receivers
            ],
            "teardown": [
                {
                    "order": item.order,
                    "action": item.action,
                    "resource": item.resource,
                    "expected_owner": item.expected_owner,
                    "verification": item.verification,
                }
                for item in self.teardown
            ],
            "hardware_validation": "NOT_RUN",
        }


def _request_plan(request: ReceiverRequest, address_scope: AddressScope) -> ReceiverPlan:
    if type(request.device_id) is not str or _DEVICE_ID.fullmatch(request.device_id) is None:
        raise TopologyPlanError("invalid stable device ID")
    if type(request.display_name) is not str or not request.display_name.strip():
        raise TopologyPlanError("receiver display name is empty")
    if any(not character.isprintable() for character in request.display_name):
        raise TopologyPlanError("receiver display name contains controls")
    if (
        type(request.listen_interface) is not str
        or _INTERFACE.fullmatch(request.listen_interface) is None
    ):
        raise TopologyPlanError("invalid receiver interface")
    if request.address_ownership is not AddressOwnership.EXTERNAL_PRE_RESERVED:
        raise TopologyPlanError("only externally pre-reserved addresses are supported")
    try:
        address = validate_numeric_ipv4(request.listen_address, scope=address_scope)
        identity = derive_receiver_runtime_identity(request.identity_seed)
    except RuntimeContractError as exc:
        raise TopologyPlanError(str(exc)) from exc
    if type(request.port) is not int or not 1024 <= request.port <= 65535:
        raise TopologyPlanError("invalid receiver port")
    name = receiver_name(request.display_name)
    return ReceiverPlan(
        device_id=request.device_id,
        name=name,
        listen_address=str(address),
        listen_interface=request.listen_interface,
        port=request.port,
        airplay_device_id=identity.airplay_device_id,
        backend_instance=identity.backend_instance,
        nqptp_shared_memory_interface=identity.nqptp_shared_memory_interface,
        identity_key_id=identity.identity_key_id,
        address_ownership=request.address_ownership,
    )


def _topology_digest(
    runtime_artifact: PinnedRuntimeArtifact,
    address_scope: AddressScope,
    plans: list[ReceiverPlan],
) -> str:
    value = {
        "runtime_contract_digest": runtime_artifact.contract_digest,
        "shairport": SHAIRPORT_VERSION,
        "nqptp": NQPTP_VERSION,
        "smi": NQPTP_SMI_VERSION,
        "address_scope": address_scope.value,
        "receivers": [
            {
                "device_id": item.device_id,
                "name": item.name,
                "endpoint": item.endpoint,
                "listen_address": item.listen_address,
                "listen_interface": item.listen_interface,
                "airplay_device_id": item.airplay_device_id,
                "backend_instance": item.backend_instance,
                "smi": item.nqptp_shared_memory_interface,
                "identity_key_id": item.identity_key_id,
                "address_ownership": item.address_ownership.value,
            }
            for item in plans
        ],
    }
    encoded = json.dumps(
        value, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _teardown(plans: list[ReceiverPlan]) -> tuple[TeardownStep, ...]:
    steps: list[TeardownStep] = []
    order = 1
    for item in reversed(plans):
        steps.append(TeardownStep(
            order,
            "STOP_RECEIVER",
            item.backend_instance,
            "FRESH_ACTIVATION_OWNER",
            "PID_OR_CGROUP_EXIT_AND_ENDPOINT_SOCKET_CLOSED",
        ))
        order += 1
    steps.append(TeardownStep(
        order,
        "STOP_SHARED_NQPTP",
        "nqptp-smi11",
        "FRESH_ACTIVATION_OWNER",
        "PROCESS_EXIT_AFTER_ALL_RECEIVERS",
    ))
    order += 1
    steps.append(TeardownStep(
        order,
        "VERIFY_SHARED_MEMORY_RELEASED",
        ",".join(item.nqptp_shared_memory_interface for item in plans),
        "FRESH_ACTIVATION_OWNER",
        "NO_OWNED_SMI_REMAINS",
    ))
    order += 1
    preserved_addresses: set[str] = set()
    for item in reversed(plans):
        if item.listen_address in preserved_addresses:
            continue
        preserved_addresses.add(item.listen_address)
        steps.append(TeardownStep(
            order,
            "PRESERVE_EXTERNAL_ADDRESS",
            item.listen_address,
            "EXTERNAL_ADDRESS_MANAGER",
            "ADDRESS_INTERFACE_OWNER_UNCHANGED",
        ))
        order += 1
    return tuple(steps)


def build_topology(
    requests: list[ReceiverRequest],
    *,
    runtime_artifact: PinnedRuntimeArtifact,
    address_scope: AddressScope = AddressScope.RFC1918_LAN,
) -> MultiInstanceTopology:
    """Build a deterministic, non-activating multi-receiver LAB plan."""

    if not 1 <= len(requests) <= MAX_RECEIVERS:
        raise TopologyPlanError("receiver count outside bounded LAB scope")
    try:
        runtime_artifact.validate()
    except RuntimeContractError as exc:
        raise TopologyPlanError(str(exc)) from exc
    if type(address_scope) is not AddressScope:
        raise TopologyPlanError("explicit address scope required")
    plans = sorted(
        (_request_plan(request, address_scope) for request in requests),
        key=lambda item: item.device_id.casefold(),
    )
    unique_fields: tuple[tuple[str, ...], ...] = (
        tuple(item.device_id.casefold() for item in plans),
        tuple(unicodedata.normalize("NFC", item.name).casefold() for item in plans),
        tuple(item.endpoint for item in plans),
        tuple(item.airplay_device_id for item in plans),
        tuple(item.backend_instance for item in plans),
        tuple(item.nqptp_shared_memory_interface for item in plans),
        tuple(item.identity_key_id for item in plans),
    )
    if any(len(values) != len(set(values)) for values in unique_fields):
        raise TopologyPlanError("receiver identity, name or endpoint collision")
    topology_id = _topology_digest(runtime_artifact, address_scope, plans)
    topology = MultiInstanceTopology(
        topology_id=topology_id,
        runtime_artifact=runtime_artifact,
        address_scope=address_scope,
        receivers=tuple(plans),
        teardown=_teardown(plans),
    )
    topology.validate()
    return topology
