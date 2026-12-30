#!/usr/bin/env python3
"""Stage synthetic inputs for an opt-in, Docker-internal receiver test only.

This tool creates files, not a network or listener. Do not attach this fixture
to a real radio network. All receiver names and peer IDs are synthetic.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets

from basswiesn.app.services.airplay_bridge.multi_instance_topology import ReceiverRequest, build_topology
from basswiesn.app.services.airplay_bridge.pilot_runner import PilotConfig, PilotDevice
from basswiesn.app.services.airplay_bridge.runtime_code_bundle import load_and_verify_runtime_code_manifest
from basswiesn.app.services.airplay_bridge.runtime_contract import reviewed_runtime_artifact
from basswiesn.app.services.airplay_bridge.timed_provider_plan import prepare_timed_provider_plan
from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import write_launch_bundle
from basswiesn.app.services.airplay_bridge.timed_runtime_preparation import prepare_timed_launch
from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import NETWORK_MODE


FIXTURE_IPV4 = "10.77.240.2"
CONFIG_ROOT = Path("/run/basswiesn-ap2-config")
RUNTIME_ROOT = Path("/run/basswiesn-ap2")


def stage_fixture(context: Path, architecture: str) -> None:
    code = load_and_verify_runtime_code_manifest(
        context / "python", context / "timed-python-code-manifest.json"
    )
    artifact = reviewed_runtime_artifact(architecture)
    targets = tuple(
        PilotDevice(
            f"FIXTURE{index}", f"10.77.240.{3 + index}",
            (f"FIXTURE{index}", f"10.77.240.{3 + index}", "Fixture", "27.0.6", "sm2"),
            RUNTIME_ROOT / f"legacy-{index}.sock",
        )
        for index in range(2)
    )
    pilot = PilotConfig(
        data_dir=RUNTIME_ROOT, database_path=RUNTIME_ROOT / "never-opened.db",
        devices=targets, master=targets[0].device_id,
        receiver_binary_sha256=artifact.shairport_binary_sha256,
        controller_nonce=secrets.token_hex(16),
        relay_url=f"http://{FIXTURE_IPV4}:8098/relay/fixture.mp3",
        base_url=f"http://{FIXTURE_IPV4}:1517", listen_host=FIXTURE_IPV4,
        listen_port=1517, lifetime_seconds=60, wait_seconds=10,
        test_volume=1, ipc_peer_uid=os.geteuid(),
        status_path=RUNTIME_ROOT / "status.json", receipt_path=RUNTIME_ROOT / "receipt.json",
        stop_path=RUNTIME_ROOT / "stop",
    )
    topology = build_topology([
        ReceiverRequest(
            device_id=item.device_id, display_name=f"Isolated Fixture {index + 1}",
            listen_address=FIXTURE_IPV4, listen_interface="eth0",
            identity_seed=sha256(f"disposable-fixture-{index}".encode()).digest(),
            port=7000 + index,
        )
        for index, item in enumerate(targets)
    ], runtime_artifact=artifact)
    shared = RUNTIME_ROOT / "shared"
    provider = prepare_timed_provider_plan(
        pilot, runtime_root=shared,
        provider_ports={item.device_id: 16200 + idx for idx, item in enumerate(targets)},
        artifact=artifact, topology=topology,
    )
    bundle = prepare_timed_launch(
        topology, provider, activation_nonce=secrets.token_hex(16),
        runtime_root=RUNTIME_ROOT, config_root=CONFIG_ROOT, shared_root=shared,
        code_manifest_sha256=code.document_sha256,
    )
    out = context / "fixture-config"
    out.mkdir(mode=0o700)
    for path, text in bundle.configurations:
        fixture_path = out / path.name
        fixture_path.write_text(text, encoding="utf-8")
        fixture_path.chmod(0o644)
    # This is the disposable fixture's intended lease. The supervisor still
    # verifies that Docker actually instantiated the exact interface/address.
    lease = out / "network-lease.json"
    lease.write_text(json.dumps({
        "schema": 1, "state": "BOUND", "mode": NETWORK_MODE, "interface": "eth0",
        "address": FIXTURE_IPV4, "deployment_digest": provider.deployment_digest,
    }), encoding="utf-8")
    lease.chmod(0o644)
    write_launch_bundle(out / "activation.json", bundle.spec)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True, type=Path)
    parser.add_argument("--architecture", choices=("linux/amd64", "linux/arm64"), required=True)
    args = parser.parse_args()
    stage_fixture(args.context.resolve(strict=True), args.architecture)


if __name__ == "__main__":
    main()
