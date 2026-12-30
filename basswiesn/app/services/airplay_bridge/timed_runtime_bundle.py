"""Private, strict serialization for an explicit timed-runtime activation.

The bundle contains derived receiver identities and radio fingerprints, so it
is owner-only configuration, not a public status document.  Loading it does
not start a process, open a socket or contact a radio.
"""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from .multi_instance_topology import ReceiverPlan
from .runtime_contract import AddressOwnership, reviewed_runtime_artifact
from .shairport_runtime_config import (
    SHAIRPORT_BINARY,
    ShairportReceiverSpec,
)
from .timed_provider_plan import TimedProviderTargetPlan
from .timed_runtime_supervisor import (
    NETWORK_MODE,
    SERVICE_GID,
    SERVICE_UID,
    TimedReceiverLaunchSpec,
    TimedRuntimeError,
    TimedRuntimeLaunchSpec,
)


MAX_BUNDLE_BYTES = 262_144
_ROOT_FIELDS = {
    "schema",
    "status",
    "deployment_digest",
    "architecture",
    "interface",
    "namespace_address",
    "runtime_root",
    "config_root",
    "shared_root",
    "network_lease_path",
    "code_manifest_sha256",
    "receivers",
    "bundle_digest",
}
_RECEIVER_FIELDS = {
    "role",
    "topology_id",
    "runtime_contract_digest",
    "configuration_digest",
    "config_path",
    "receiver",
    "target",
}
_PLAN_FIELDS = {
    "device_id",
    "name",
    "listen_address",
    "listen_interface",
    "port",
    "airplay_device_id",
    "backend_instance",
    "nqptp_shared_memory_interface",
    "identity_key_id",
    "address_ownership",
    "mdns_backend",
}
_TARGET_FIELDS = {
    "device_id",
    "fingerprint",
    "radio_ip",
    "instance_id",
    "nqptp_interface",
    "airplay_device_id",
    "identity_key_id",
    "backend_socket",
    "metadata_fifo",
    "provider_host",
    "provider_port",
    "stream_url",
}


def _receiver_payload(value: TimedReceiverLaunchSpec) -> dict[str, object]:
    spec = value.shairport
    receiver = spec.receiver
    target = spec.target
    return {
        "role": value.role,
        "topology_id": spec.topology_id,
        "runtime_contract_digest": spec.runtime_contract_digest,
        "configuration_digest": spec.configuration_digest,
        **({"initial_volume": spec.initial_volume} if spec.initial_volume is not None else {}),
        "config_path": str(spec.config_path),
        "receiver": {
            "device_id": receiver.device_id,
            "name": receiver.name,
            "listen_address": receiver.listen_address,
            "listen_interface": receiver.listen_interface,
            "port": receiver.port,
            "airplay_device_id": receiver.airplay_device_id,
            "backend_instance": receiver.backend_instance,
            "nqptp_shared_memory_interface": receiver.nqptp_shared_memory_interface,
            "identity_key_id": receiver.identity_key_id,
            "address_ownership": receiver.address_ownership.value,
            "mdns_backend": receiver.mdns_backend,
        },
        "target": {
            "device_id": target.device_id,
            "fingerprint": list(target.fingerprint),
            "radio_ip": target.radio_ip,
            "instance_id": target.instance_id,
            "nqptp_interface": target.nqptp_interface,
            "airplay_device_id": target.airplay_device_id,
            "identity_key_id": target.identity_key_id,
            "backend_socket": str(target.backend_socket),
            "metadata_fifo": str(target.metadata_fifo),
            "provider_host": target.provider_host,
            "provider_port": target.provider_port,
            "stream_url": target.stream_url,
        },
    }


def launch_bundle_manifest(spec: TimedRuntimeLaunchSpec) -> dict[str, object]:
    """Return a deterministic owner-only manifest for a reviewed launch spec."""

    spec.validate()
    payload: dict[str, object] = {
        "schema": 1,
        "status": "EXPLICIT_LAB_ACTIVATION",
        "deployment_digest": spec.deployment_digest,
        "architecture": spec.artifact.architecture,
        "interface": spec.interface,
        "namespace_address": spec.namespace_address,
        "runtime_root": str(spec.runtime_root),
        "config_root": str(spec.config_root),
        "shared_root": str(spec.shared_root),
        "network_lease_path": str(spec.network_lease_path),
        "code_manifest_sha256": spec.code_manifest_sha256,
        "receivers": [_receiver_payload(item) for item in spec.receivers],
    }
    encoded = json.dumps(
        payload, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    payload["bundle_digest"] = sha256(encoded).hexdigest()
    return payload


def write_launch_bundle(path: Path, spec: TimedRuntimeLaunchSpec) -> None:
    """Create and fsync, but never replace, one private activation bundle."""

    if not path.is_absolute() or path == Path("/") or ".." in path.parts:
        raise TimedRuntimeError("unsafe activation bundle path")
    data = json.dumps(
        launch_bundle_manifest(spec),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8") + b"\n"
    if len(data) > MAX_BUNDLE_BYTES:
        raise TimedRuntimeError("activation bundle is excessive")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError as exc:
        raise TimedRuntimeError("activation bundle already exists or is unavailable") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise TimedRuntimeError("duplicate activation bundle field")
        result[key] = value
    return result


def _object(value: object, fields: set[str], label: str) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != fields:
        raise TimedRuntimeError(f"{label} schema mismatch")
    return value


def _string(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise TimedRuntimeError(f"{label} must be a string")
    return value


def _integer(value: object, label: str) -> int:
    if type(value) is not int:
        raise TimedRuntimeError(f"{label} must be an integer")
    return value


def _path(value: object, label: str) -> Path:
    return Path(_string(value, label))


def _decode_receiver(raw: object, *, deployment_digest: str) -> TimedReceiverLaunchSpec:
    fields = _RECEIVER_FIELDS
    if isinstance(raw, dict) and "initial_volume" in raw:
        fields = fields | {"initial_volume"}
    item = _object(raw, fields, "receiver activation")
    receiver_raw = _object(item["receiver"], _PLAN_FIELDS, "receiver plan")
    target_raw = _object(item["target"], _TARGET_FIELDS, "provider target")
    fingerprint_raw = target_raw["fingerprint"]
    if (
        not isinstance(fingerprint_raw, list)
        or len(fingerprint_raw) != 5
        or any(not isinstance(value, str) for value in fingerprint_raw)
    ):
        raise TimedRuntimeError("provider fingerprint schema mismatch")
    try:
        address_ownership = AddressOwnership(
            _string(receiver_raw["address_ownership"], "address ownership")
        )
    except ValueError as exc:
        raise TimedRuntimeError("address ownership is unsupported") from exc
    receiver = ReceiverPlan(
        device_id=_string(receiver_raw["device_id"], "device ID"),
        name=_string(receiver_raw["name"], "receiver name"),
        listen_address=_string(receiver_raw["listen_address"], "listen address"),
        listen_interface=_string(receiver_raw["listen_interface"], "listen interface"),
        port=_integer(receiver_raw["port"], "listen port"),
        airplay_device_id=_string(receiver_raw["airplay_device_id"], "AirPlay ID"),
        backend_instance=_string(receiver_raw["backend_instance"], "backend instance"),
        nqptp_shared_memory_interface=_string(
            receiver_raw["nqptp_shared_memory_interface"], "NQPTP interface"
        ),
        identity_key_id=_string(receiver_raw["identity_key_id"], "identity key ID"),
        address_ownership=address_ownership,
        mdns_backend=_string(receiver_raw["mdns_backend"], "mDNS backend"),
    )
    target = TimedProviderTargetPlan(
        device_id=_string(target_raw["device_id"], "target device ID"),
        fingerprint=tuple(fingerprint_raw),
        radio_ip=_string(target_raw["radio_ip"], "radio IP"),
        instance_id=_string(target_raw["instance_id"], "target instance"),
        nqptp_interface=_string(target_raw["nqptp_interface"], "target NQPTP interface"),
        airplay_device_id=_string(target_raw["airplay_device_id"], "target AirPlay ID"),
        identity_key_id=_string(target_raw["identity_key_id"], "target identity key ID"),
        backend_socket=_path(target_raw["backend_socket"], "backend socket"),
        metadata_fifo=_path(target_raw["metadata_fifo"], "metadata FIFO"),
        provider_host=_string(target_raw["provider_host"], "provider host"),
        provider_port=_integer(target_raw["provider_port"], "provider port"),
        stream_url=_string(target_raw["stream_url"], "stream URL"),
    )
    shairport = ShairportReceiverSpec(
        topology_id=_string(item["topology_id"], "topology ID"),
        deployment_digest=deployment_digest,
        runtime_contract_digest=_string(
            item["runtime_contract_digest"], "runtime contract digest"
        ),
        receiver=receiver,
        target=target,
        config_path=_path(item["config_path"], "receiver config path"),
        shairport_binary=SHAIRPORT_BINARY,
        configuration_digest=_string(
            item["configuration_digest"], "configuration digest"
        ),
        initial_volume=(
            _integer(item["initial_volume"], "initial volume")
            if "initial_volume" in item else None
        ),
    )
    shairport.validate()
    return TimedReceiverLaunchSpec(
        role=_string(item["role"], "receiver role"),
        shairport=shairport,
    )


def launch_spec_from_manifest(
    raw: Mapping[str, object], *, activation_nonce: str
) -> TimedRuntimeLaunchSpec:
    """Bind a private static plan to a fresh, memory-only activation nonce."""

    item = _object(dict(raw), _ROOT_FIELDS, "activation bundle")
    claimed_digest = _string(item["bundle_digest"], "bundle digest")
    unsigned = {key: value for key, value in item.items() if key != "bundle_digest"}
    encoded = json.dumps(
        unsigned, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    if sha256(encoded).hexdigest() != claimed_digest:
        raise TimedRuntimeError("activation bundle digest mismatch")
    if item["schema"] != 1 or item["status"] != "EXPLICIT_LAB_ACTIVATION":
        raise TimedRuntimeError("activation bundle version or status mismatch")
    deployment_digest = _string(item["deployment_digest"], "deployment digest")
    architecture = _string(item["architecture"], "runtime architecture")
    receivers_raw = item["receivers"]
    if not isinstance(receivers_raw, list):
        raise TimedRuntimeError("activation receivers must be a list")
    receivers = tuple(
        _decode_receiver(value, deployment_digest=deployment_digest)
        for value in receivers_raw
    )
    spec = TimedRuntimeLaunchSpec(
        activation_nonce=activation_nonce,
        deployment_digest=deployment_digest,
        artifact=reviewed_runtime_artifact(architecture),
        interface=_string(item["interface"], "runtime interface"),
        namespace_address=_string(item["namespace_address"], "namespace address"),
        runtime_root=_path(item["runtime_root"], "runtime root"),
        config_root=_path(item["config_root"], "configuration root"),
        shared_root=_path(item["shared_root"], "shared root"),
        network_lease_path=_path(item["network_lease_path"], "network lease"),
        code_manifest_sha256=_string(
            item["code_manifest_sha256"], "code manifest SHA-256"
        ),
        receivers=receivers,
        expected_uid=SERVICE_UID,
        expected_gid=SERVICE_GID,
        network_mode=NETWORK_MODE,
    )
    spec.validate()
    return spec


def load_launch_bundle(
    path: Path, *, activation_nonce: str
) -> TimedRuntimeLaunchSpec:
    """Read an owner-only regular file without following links or FIFOs."""

    flags = os.O_RDONLY | os.O_NONBLOCK
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise TimedRuntimeError("activation bundle is unavailable") from exc
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in {0, SERVICE_UID}
            or info.st_mode & 0o077
            or info.st_size > MAX_BUNDLE_BYTES
            or info.st_nlink != 1
        ):
            raise TimedRuntimeError("owner-only activation bundle required")
        data = handle.read(MAX_BUNDLE_BYTES + 1)
    if len(data) > MAX_BUNDLE_BYTES:
        raise TimedRuntimeError("activation bundle is excessive")
    try:
        value = json.loads(data, object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise TimedRuntimeError("activation bundle JSON is invalid") from exc
    if not isinstance(value, dict):
        raise TimedRuntimeError("activation bundle root must be an object")
    return launch_spec_from_manifest(value, activation_nonce=activation_nonce)
