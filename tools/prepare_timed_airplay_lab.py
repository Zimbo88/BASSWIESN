#!/usr/bin/env python3
"""Join a real DHCP readback and an exact owner allowlist; never contact a device."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
from ipaddress import IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

from basswiesn.app.services.airplay_bridge.multi_instance_topology import ReceiverRequest, build_topology
from basswiesn.app.services.airplay_bridge.pilot_runner import PilotConfig
from basswiesn.app.services.airplay_bridge.runtime_contract import reviewed_runtime_artifact, validate_numeric_ipv4
from basswiesn.app.services.airplay_bridge.timed_provider_plan import TimedProviderPilotPlan, prepare_timed_provider_plan
from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import write_launch_bundle
from basswiesn.app.services.airplay_bridge.timed_runtime_preparation import PreparedTimedLaunch, prepare_timed_launch
from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import NETWORK_MODE


RUNTIME_ROOT = Path("/run/basswiesn-ap2")
CONFIG_ROOT = Path("/run/basswiesn-ap2-config")


@dataclass(frozen=True)
class LabReceiver:
    display_name: str
    identity_seed: bytes
    rtsp_port: int
    pcm_port: int


def load_private_lab_config(path: Path) -> dict[str, object]:
    def unique_fields(items: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate LAB config field")
            result[key] = value
        return result

    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 64_000 or info.st_nlink != 1):
            raise ValueError("private LAB config required")
        data = handle.read(64_001)
        if len(data) > 64_000:
            raise ValueError("private LAB config is excessive")
        raw: object = json.loads(data, object_pairs_hook=unique_fields)
    if not isinstance(raw, dict):
        raise ValueError("LAB config object required")
    return raw


def _receiver_config(raw: object) -> LabReceiver:
    if not isinstance(raw, dict) or set(raw) != {"display_name", "identity_seed", "rtsp_port", "pcm_port"}:
        raise ValueError("LAB receiver schema mismatch")
    name, seed = raw["display_name"], raw["identity_seed"]
    rtsp, pcm = raw["rtsp_port"], raw["pcm_port"]
    if (type(name) is not str or type(seed) is not str or not re.fullmatch(r"[a-f0-9]{64}", seed)
            or type(rtsp) is not int or type(pcm) is not int):
        raise ValueError("LAB receiver field mismatch")
    return LabReceiver(name, bytes.fromhex(seed), rtsp, pcm)


def parse_owned_lab(raw: Mapping[str, object], *, lease_address: str,
                    initial_volumes: Mapping[str, int] | None = None) -> tuple[
    PilotConfig, PreparedTimedLaunch, TimedProviderPilotPlan
]:
    """Use the fresh DHCP address, not a guessed host or a stored LAN IP."""
    fields = {"pilot", "receivers", "protected_ips", "lan", "code_manifest_sha256"}
    if set(raw) != fields:
        raise ValueError("LAB config schema mismatch")
    pilot_raw, names, exclusions = raw["pilot"], raw["receivers"], raw["protected_ips"]
    lan, code = raw["lan"], raw["code_manifest_sha256"]
    if (not isinstance(pilot_raw, dict) or "listen_host" not in pilot_raw or not isinstance(names, dict)
            or not isinstance(exclusions, list) or not all(type(ip) is str for ip in exclusions)
            or type(lan) is not str or type(code) is not str):
        raise ValueError("LAB config field mismatch")
    pilot = PilotConfig.parse(pilot_raw)
    preparation, provider = prepare_owned_lab(
        pilot, receivers={key: _receiver_config(value) for key, value in names.items()},
        protected_ips=frozenset(exclusions), code_manifest_sha256=code, lease_address=lease_address,
        lan=IPv4Network(lan), initial_volumes=initial_volumes,
    )
    return pilot, preparation, provider


def prepare_owned_lab(
    pilot: PilotConfig, *, receivers: Mapping[str, LabReceiver], protected_ips: frozenset[str],
    code_manifest_sha256: str, lease_address: str, lan: IPv4Network,
    initial_volumes: Mapping[str, int] | None = None,
) -> tuple[PreparedTimedLaunch, TimedProviderPilotPlan]:
    """The host owner still has to re-read the lease when installing the bundle."""
    pilot.validate()
    address = validate_numeric_ipv4(lease_address)
    application_address = validate_numeric_ipv4(pilot.listen_host)
    protected = {validate_numeric_ipv4(item) for item in protected_ips}
    radios = {validate_numeric_ipv4(item.ip_address) for item in pilot.devices}
    if (address == application_address or address not in lan or not protected
            or address in radios | protected or radios & protected
            or application_address in radios | protected
            or len(receivers) not in (1, 2)
            or any(item not in lan or item in (lan.network_address, lan.broadcast_address)
                   for item in radios | protected | {address, application_address})
            or set(receivers) != {item.device_id for item in pilot.devices}
            or any(item.display_name.startswith("AP2 ") for item in receivers.values())
            or not re.fullmatch(r"[a-f0-9]{64}", code_manifest_sha256)):
        raise ValueError("exact DHCP and device scope required")
    artifact = reviewed_runtime_artifact("linux/arm64")
    if pilot.receiver_binary_sha256 != artifact.shairport_binary_sha256:
        raise ValueError("reviewed ARM64 receiver artifact required")
    topology = build_topology([
        ReceiverRequest(
            device_id=device_id, display_name=item.display_name, listen_address=str(address),
            listen_interface="ap2", identity_seed=item.identity_seed, port=item.rtsp_port,
        )
        for device_id, item in receivers.items()
    ], runtime_artifact=artifact)
    shared = RUNTIME_ROOT / "shared"
    provider = prepare_timed_provider_plan(
        pilot, runtime_root=shared, provider_ports={key: item.pcm_port for key, item in receivers.items()},
        artifact=artifact, topology=topology, provider_host=str(address),
    )
    return prepare_timed_launch(
        topology, provider, activation_nonce=secrets.token_hex(16), runtime_root=RUNTIME_ROOT,
        config_root=CONFIG_ROOT, shared_root=shared, code_manifest_sha256=code_manifest_sha256,
        initial_volumes=initial_volumes,
    ), provider


def stage_owned_lab(
    directory: Path, launch: PreparedTimedLaunch,
    *, current_attestation: Mapping[str, object], service_uid: int,
) -> None:
    """Write into the host owner's fresh, already-bound, read-only mount source."""
    spec = launch.spec
    spec.validate()
    if dict(current_attestation) != {
        "schema": 1, "state": "BOUND", "mode": NETWORK_MODE,
        "interface": spec.interface, "address": spec.namespace_address,
        "deployment_digest": spec.deployment_digest,
    }:
        raise ValueError("current readback differs from prepared lease")
    node = directory.lstat()
    if (not directory.is_absolute() or directory.resolve() != directory
            or not stat.S_ISDIR(node.st_mode) or node.st_uid != os.geteuid()
            or node.st_mode & 0o022 or any(directory.iterdir())
            or service_uid != spec.expected_uid):
        raise ValueError("fresh owner-managed config directory required")

    def stage(name: str, data: str) -> None:
        path = directory / name
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchown(handle.fileno(), service_uid, spec.expected_gid)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())

    for path, data in launch.configurations:
        if path.parent != spec.config_root:
            raise ValueError("configuration path outside the sidecar root")
        stage(path.name, data)
    stage(spec.network_lease_path.name, json.dumps(dict(current_attestation), sort_keys=True) + "\n")
    # This file appears last: partial staging cannot activate. Both the JSON
    # digest and the staged file ownership are checked again by the launcher.
    bundle = directory / "activation.json"
    write_launch_bundle(bundle, spec)
    os.chown(bundle, service_uid, spec.expected_gid, follow_symlinks=False)


def stage_receiver_material(directory: Path, launch: PreparedTimedLaunch) -> None:
    """Prepare private receiver files without minting any network attestation."""
    spec = launch.spec
    spec.validate()
    node = directory.lstat()
    if (directory.resolve() != directory or not stat.S_ISDIR(node.st_mode)
            or node.st_uid != spec.expected_uid or os.geteuid() != spec.expected_uid
            or stat.S_IMODE(node.st_mode) != 0o700 or any(directory.iterdir())):
        raise ValueError("fresh private service-owned material directory required")
    for path, data in launch.configurations:
        if path.parent != spec.config_root:
            raise ValueError("configuration path outside the sidecar root")
        fd = os.open(directory / path.name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    write_launch_bundle(directory / "activation.json", spec)


def _initial_volumes(packet: bytes) -> dict[str, int]:
    """The owner pipes in a fresh map; never load it from a saved scope."""
    def unique(pairs: list[tuple[str, object]]) -> dict[str, int]:
        values: dict[str, int] = {}
        for key, value in pairs:
            if key in values or type(value) is not int or not 0 <= value <= 100:
                raise ValueError("invalid initial level")
            values[key] = value
        return values

    if not 1 <= len(packet) <= 1024:
        raise ValueError("invalid initial levels size")
    levels = json.loads(packet, object_pairs_hook=unique)
    if not isinstance(levels, dict) or not 1 <= len(levels) <= 2:
        raise ValueError("invalid initial levels")
    return levels


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", type=Path, required=True)
    parser.add_argument("--lease-address", required=True)
    parser.add_argument("--material-dir", type=Path, required=True)
    parser.add_argument("--initial-volumes-stdin", action="store_true")
    args = parser.parse_args()
    try:
        levels = _initial_volumes(sys.stdin.buffer.read(1025)) if args.initial_volumes_stdin else None
        _, launch, _ = parse_owned_lab(load_private_lab_config(args.scope), lease_address=args.lease_address,
                                       initial_volumes=levels)
        stage_receiver_material(args.material_dir, launch)
        print('{"status":"MATERIAL_PREPARED_NO_NETWORK_AUTHORITY"}')
        return 0
    except Exception:
        print('{"status":"MATERIAL_REJECTED"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
