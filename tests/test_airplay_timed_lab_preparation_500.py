from dataclasses import replace
from ipaddress import IPv4Network
import os
from pathlib import Path

import pytest

from basswiesn.app.services.airplay_bridge.pilot_runner import PilotConfig, PilotDevice
from basswiesn.app.services.airplay_bridge.runtime_contract import reviewed_runtime_artifact
from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import load_launch_bundle
from tools.prepare_timed_airplay_lab import (
    LabReceiver,
    load_private_lab_config,
    prepare_owned_lab,
    stage_owned_lab,
)


def pilot() -> PilotConfig:
    radio = "10.20.30.11"
    item = PilotDevice("ABCD", radio, ("ABCD", radio, "Fixture", "27.0.6", "sm2"), Path("/data/old.sock"))
    artifact = reviewed_runtime_artifact("linux/arm64")
    return PilotConfig(
        data_dir=Path("/data"), database_path=Path("/data/fixture.db"), devices=(item,),
        master=item.device_id, receiver_binary_sha256=artifact.shairport_binary_sha256,
        controller_nonce="d" * 32, relay_url="http://10.20.30.1:8098/unused",
        base_url="http://10.20.30.1:16522", listen_host="10.20.30.1", listen_port=16522,
        lifetime_seconds=60, wait_seconds=15, test_volume=1, ipc_peer_uid=10001,
        status_path=Path("/data/status"), receipt_path=Path("/data/receipt"), stop_path=Path("/data/stop"),
    )


def prepare(config: PilotConfig, *, address: str = "10.20.30.50", protected: str = "10.20.30.25"):
    return prepare_owned_lab(
        config, receivers={"ABCD": LabReceiver("Fixture", b"x" * 32, 7000, 16200)},
        protected_ips=frozenset({protected}), code_manifest_sha256="f" * 64,
        lease_address=address, lan=IPv4Network("10.20.30.0/24"),
    )


def test_stages_arm64_exact_dhcp_binding(tmp_path, monkeypatch):
    staging = tmp_path / "material"
    staging.mkdir(mode=0o700)
    launch, plan = prepare(pilot())
    assert plan.targets[0].stream_url == "stream://10.20.30.50:16200?no_delay&nonblocking&id=airplay2audio"
    assert launch.spec.interface == "ap2"
    attestation = {"schema": 1, "mode": launch.spec.network_mode, "interface": "ap2",
                   "state": "BOUND", "address": "10.20.30.50", "deployment_digest": plan.deployment_digest}
    with pytest.raises(ValueError, match="readback"):
        stage_owned_lab(staging, launch, service_uid=10001,
                        current_attestation={**attestation, "address": "10.20.30.51"})
    assert not list(staging.iterdir())
    real_lstat = Path.lstat
    real_fstat = os.fstat

    def fake_chown(*_args, **_kwargs):
        pass

    monkeypatch.setattr(os, "fchown", fake_chown)
    monkeypatch.setattr(os, "chown", fake_chown)
    stage_owned_lab(staging, launch, service_uid=10001, current_attestation=attestation)
    bundle = staging / "activation.json"
    # Only the activation read runs as the simulated owner. Temporary
    # directory cleanup requires the real inode and device for samestat.
    with monkeypatch.context() as owner:
        owner.setattr(os, "fstat", lambda fd: type("Owner", (), {
            "st_uid": 10001, "st_mode": real_fstat(fd).st_mode, "st_size": real_fstat(fd).st_size,
            "st_nlink": real_fstat(fd).st_nlink,
        })())
        assert load_launch_bundle(bundle, activation_nonce="e" * 32).deployment_digest == plan.deployment_digest
    assert real_lstat(bundle).st_mode & 0o777 == 0o600
    with pytest.raises(ValueError, match="fresh"):
        stage_owned_lab(staging, launch, service_uid=10001, current_attestation=attestation)


@pytest.mark.parametrize("address,protected", [
    ("10.20.30.1", "10.20.30.25"), ("10.20.30.50", "10.20.30.11"),
    ("10.20.30.50", "10.20.30.50"), ("10.20.30.50", "10.20.31.25"),
])
def test_excludes_protected_replaced_and_out_of_scope_addresses(address, protected):
    with pytest.raises(ValueError, match="exact DHCP"):
        prepare(pilot(), address=address, protected=protected)


def test_rejects_nonpinned_build():
    with pytest.raises(ValueError, match="reviewed ARM64"):
        prepare(replace(pilot(), receiver_binary_sha256="f" * 64))


def test_private_scope_rejects_symlink_duplicate_and_public_permissions(tmp_path):
    path = tmp_path / "scope.json"
    path.write_text('{"pilot": {}, "pilot": {}}')
    path.chmod(0o600)
    with pytest.raises(ValueError, match="duplicate"):
        load_private_lab_config(path)
    symlink = tmp_path / "link.json"
    symlink.symlink_to(path)
    with pytest.raises(OSError):
        load_private_lab_config(symlink)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        load_private_lab_config(path)
