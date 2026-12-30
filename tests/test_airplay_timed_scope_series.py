"""Use real private files, SQLite read-only preflight and rendered LAB plans, never radios."""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import launch_bundle_manifest
from tools import compose_timed_airplay_scope as tool
from tools.prepare_timed_airplay_lab import load_private_lab_config, parse_owned_lab

pytestmark = pytest.mark.integration
_IDS = ("AA11BB22CC33", "AB11BB22CC33")
_NAMES = ("Fixture One", "Fixture Two")
_BUILD = "27.0.6.46330.5043500"
_LEASE = "10.77.0.72"


@pytest.fixture
def outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    # Simulate the planner's filesystem owner and mount root, not its checks.
    monkeypatch.setattr(tool, "_SERVICE_UID", os.geteuid())
    monkeypatch.setattr(tool, "_SERVICE_GID", os.getegid())
    monkeypatch.setattr(tool, "_SERIES_ROOT", tmp_path)
    with app_db.SessionLocal() as db:
        for index, (identity, name) in enumerate(zip(_IDS, _NAMES, strict=True)):
            xml = (f'<info deviceID="{identity}"><type>SoundTouch 30</type><variant>mojo</variant>'
                   '<moduleType>SCM</moduleType><productID>0x0924</productID>'
                   f'<components><component><softwareVersion>{_BUILD}</softwareVersion>'
                   '</component></components></info>')
            db.add(Device(device_id=identity, name=name, ip_address=f"10.77.0.{41 + index}",
                          model="SoundTouch 30", firmware=_BUILD, info_xml=xml))
        db.commit()
    paths = [tmp_path / f"slot-{i}" / "scope.json" for i in range(5)]
    for path in paths:
        path.parent.mkdir(mode=0o700)
    return paths


def invoke(tmp_path: Path, paths: list[Path], monkeypatch: pytest.MonkeyPatch) -> int:
    argv = [
        "compose", "--database", str(tmp_path / "test.db"), "--scope-out", str(paths[0]),
        "--device", _NAMES[0], "--device", _NAMES[1], "--local-ipv4", "10.77.0.10",
        "--listen-port", "16522", "--protected-ip", "10.77.0.25", "--lan", "10.77.0.0/24",
        "--manifest-sha256", "a" * 64, "--lease-address", _LEASE,
    ]
    for path in paths[1:]:
        argv.extend(("--followup-out", str(path)))
    monkeypatch.setattr(sys, "argv", argv)
    return tool.main()


def test_fresh_scopes_share_only_inventory_and_in_container_paths(
    tmp_path: Path, outputs: list[Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    assert invoke(tmp_path, outputs[:4], monkeypatch) == 0
    captured = capsys.readouterr()
    assert not captured.err
    assert json.loads(captured.out) == {"status": "PRIVATE_SCOPE_READY", "radio_transport_opened": False}
    nonces: set[str] = set()
    labels: set[str] = set()
    seeds: set[str] = set()
    instances: set[str] = set()
    for path in outputs[:4]:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600 and list(path.parent.iterdir()) == [path]
        raw = load_private_lab_config(path)
        pilot, launch, _plan = parse_owned_lab(raw, lease_address=_LEASE)
        assert tuple(device.device_id for device in pilot.devices) == _IDS
        assert pilot.master == _IDS[0] and not pilot.radio_volume_forwarding
        assert (pilot.status_path, pilot.receipt_path, pilot.stop_path) == (
            Path("/run/trial/status.json"), Path("/run/trial/receipt.json"), Path("/run/trial/stop"),
        )
        assert all(device.receiver_socket.parent == Path("/run/trial") for device in pilot.devices)
        nonces.add(pilot.controller_nonce)
        receivers = raw["receivers"]
        assert isinstance(receivers, dict)
        seeds.update(row["identity_seed"] for row in receivers.values())
        labels.update(row.shairport.receiver.name for row in launch.spec.receivers)
        instances.update(row.instance_id for row in launch.spec.receivers)
    assert len(nonces) == 4 and len(labels) == len(seeds) == len(instances) == 8
    assert not outputs[4].exists()


def test_host_inventory_accepts_both_composed_scopes_for_the_same_guarded_targets(
    tmp_path: Path, outputs: list[Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "modules/airplay-bridge"))
    namespace = importlib.import_module("timed_namespace")
    inventory = importlib.import_module("timed_rearm").SeriesInventory()
    assert invoke(tmp_path, outputs[:2], monkeypatch) == 0
    for index, path in enumerate(outputs[:2], 1):
        cfg = namespace.validate_owner_config({
            "trial_id": f"{index:024x}", "image_id": "sha256:" + "b" * 64,
            "run_dir": f"/run/timed-fixture/trial-{index}", "lifetime_seconds": 450,
            "host_ip": "10.77.0.10", "network": "10.77.0.0/24", "dhcp_server": "10.77.0.1",
            "protected_ips": ["10.77.0.25"], "radio_ips": ["10.77.0.41", "10.77.0.42"],
            "provider_ports": {"10.77.0.41": [16200], "10.77.0.42": [16201]},
        })
        pilot, launch, _plan = parse_owned_lab(load_private_lab_config(path), lease_address=_LEASE)
        namespace.validate_activation_targets(launch_bundle_manifest(launch.spec), cfg, _LEASE)
        with pytest.raises(ValueError, match="TIMED_SERIES_BINDING_REQUIRED"):
            inventory.add({**cfg, "host_ip": "10.77.0.11"}, path.read_bytes())
        seal = inventory.add(cfg, path.read_bytes())
        seal.check_bundle(launch_bundle_manifest(launch.spec))
        assert seal.nonce == pilot.controller_nonce
        seal.check(path.read_bytes())
        with pytest.raises(ValueError, match="TIMED_SCOPE_REPLACED"):
            seal.check(outputs[2 - index].read_bytes())


def test_single_scope_retains_original_paths_and_is_exclusive(
    tmp_path: Path, outputs: list[Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = outputs[0].with_name("standalone.json")
    assert invoke(tmp_path, [path], monkeypatch) == 0
    pilot, _, _plan = parse_owned_lab(load_private_lab_config(path), lease_address=_LEASE)
    assert pilot.status_path.parent == path.parent
    original = path.read_bytes()
    assert invoke(tmp_path, [path], monkeypatch) == 1
    assert path.read_bytes() == original


@pytest.mark.parametrize("invalid", ["too_many", "repeated", "alias", "occupied", "public", "filename", "owner"])
def test_rejects_unusable_destination_before_any_output(
    tmp_path: Path, outputs: list[Path], monkeypatch: pytest.MonkeyPatch, invalid: str,
) -> None:
    paths = outputs[:2]
    if invalid == "too_many":
        paths = outputs
    elif invalid == "repeated":
        paths[1] = paths[0]
    elif invalid == "alias":
        alias = tmp_path / "alias"
        alias.symlink_to(paths[1].parent)
        paths[1] = alias / "scope.json"
    elif invalid == "occupied":
        (paths[1].parent / "receipt.json").touch()
    elif invalid == "public":
        paths[1].parent.chmod(0o755)
    elif invalid == "filename":
        paths[1] = paths[1].with_name("other.json")
    else:
        monkeypatch.setattr(tool, "_SERVICE_UID", os.geteuid() + 1)
    assert invoke(tmp_path, paths, monkeypatch) == 1
    assert all(not path.exists() for path in paths)


@pytest.mark.parametrize("repeat", [16, 32])
def test_rejects_repeated_nonce_or_receiver_seed_before_publish(
    tmp_path: Path, outputs: list[Path], monkeypatch: pytest.MonkeyPatch, repeat: int,
) -> None:
    counters = {16: 0, 32: 0}

    def generate(size: int) -> str:
        counters[size] += 1
        # Repeat across scopes only, not inside the same pair of radios.
        index = counters[size] - 1
        if size == repeat:
            index %= 1 if size == 16 else 2
        return (index + 1).to_bytes(size, "big").hex()

    monkeypatch.setattr(tool, "secrets", SimpleNamespace(token_hex=generate))
    assert invoke(tmp_path, outputs[:2], monkeypatch) == 1
    assert not any(path.exists() for path in outputs)


def test_interrupted_publication_disables_every_scope_without_touching_replacement(
    tmp_path: Path, outputs: list[Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    chmod = os.fchmod
    displaced = outputs[1].with_name("displaced")

    def fail_last(fd: int, mode: int) -> None:
        if mode and stat.S_IMODE(outputs[1].stat().st_mode) == 0o600:
            outputs[1].rename(displaced)
            outputs[1].write_bytes(b"other file")
            raise OSError("private failure text")
        chmod(fd, mode)

    monkeypatch.setattr(os, "fchmod", fail_last)
    assert invoke(tmp_path, outputs[:2], monkeypatch) == 1
    captured = capsys.readouterr()
    assert not captured.err
    assert json.loads(captured.out) == {"status": "REJECTED", "error_type": "OSError"}
    assert outputs[1].read_bytes() == b"other file"
    for path in (outputs[0], displaced):
        assert path.stat().st_size == 0 and stat.S_IMODE(path.stat().st_mode) == 0
