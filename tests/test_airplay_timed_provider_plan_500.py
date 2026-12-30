"""Pure composition tests for the pinned timed-provider LAB seam.

No test in this module opens a socket, starts a process, contacts a radio or
grants source-write authority.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import socket

import pytest

from basswiesn.app.services.airplay_bridge.pilot_runner import (
    PilotConfig,
    PilotDevice,
)
from basswiesn.app.services.airplay_bridge.multi_instance_topology import (
    ReceiverRequest,
    build_topology,
)
from basswiesn.app.services.airplay_bridge.runtime_contract import (
    AddressScope,
    reviewed_runtime_artifact,
)
from basswiesn.app.services.airplay_bridge.session_service import (
    configuration_digest,
)
from basswiesn.app.services.airplay_bridge.timed_provider_plan import (
    ACTIVATION_GATES,
    BACKEND_PATCH_SHA256,
    NQPTP_COMMIT,
    SHAIRPORT_COMMIT,
    SMI_VERSION,
    TimedProviderPilotPlan,
    TimedProviderPlanError,
    TimedRuntimeArtifact,
    compose_timed_runtime,
    prepare_timed_provider_plan as _prepare_timed_provider_plan,
)


def pilot(root: Path, **overrides: object) -> PilotConfig:
    state = root / "state"
    devices = (
        PilotDevice(
            "AABBCCDDEEFF",
            "10.77.0.41",
            ("AABBCCDDEEFF", "10.77.0.41", "model-a", "27.0.6", "sm2"),
            state / "receiver-a.sock",
        ),
        PilotDevice(
            "112233445566",
            "10.77.0.42",
            ("112233445566", "10.77.0.42", "model-b", "27.0.6", "scm"),
            state / "receiver-b.sock",
        ),
    )
    values: dict[str, object] = {
        "data_dir": root,
        "database_path": root / "basswiesn.db",
        "devices": devices,
        "master": devices[0].device_id,
        "receiver_binary_sha256": "1" * 64,
        "controller_nonce": "2" * 32,
        "relay_url": "http://10.77.0.10:8098/relay/example.mp3",
        "base_url": "http://10.77.0.10:1517",
        "listen_host": "10.77.0.10",
        "listen_port": 1517,
        "lifetime_seconds": 60,
        "wait_seconds": 10,
        "test_volume": 1,
        "ipc_peer_uid": os.geteuid(),
        "status_path": state / "status.json",
        "receipt_path": state / "receipt.json",
        "stop_path": state / "stop",
    }
    values.update(overrides)
    return PilotConfig(**values)  # type: ignore[arg-type]


def artifact(**overrides: object) -> TimedRuntimeArtifact:
    return replace(reviewed_runtime_artifact("linux/arm64"), **overrides)


def ports(config: PilotConfig) -> dict[str, int]:
    return {
        config.devices[0].device_id: 18091,
        config.devices[1].device_id: 18092,
    }


def runtime_root() -> Path:
    # Unix-domain paths are limited to 107 encoded bytes on Linux. A short,
    # lexical-only path also proves that plan creation does not create it.
    return Path("/tmp/bw-timed-plan")


def topology(config: PilotConfig, payload: TimedRuntimeArtifact, *, rtsp_base: int = 7000):
    requests = [
        ReceiverRequest(
            device_id=device.device_id,
            display_name=f"Room {index}",
            listen_address="10.77.0.10",
            listen_interface="eth0",
            identity_seed=sha256(
                b"BASSWIESN-TEST-IDENTITY\0" + device.device_id.encode()
            ).digest(),
            port=rtsp_base + index,
        )
        for index, device in enumerate(config.devices)
    ]
    return build_topology(
        requests,
        runtime_artifact=payload,
        address_scope=AddressScope.RFC1918_LAN,
    )


def prepare_timed_provider_plan(
    config: PilotConfig,
    *,
    runtime_root: Path,
    provider_ports: Mapping[str, int],
    artifact: TimedRuntimeArtifact,
):
    return _prepare_timed_provider_plan(
        config,
        runtime_root=runtime_root,
        provider_ports=provider_ports,
        artifact=artifact,
        topology=topology(config, artifact),
    )


def test_plan_binds_exact_pilot_artifact_targets_and_per_radio_endpoints(
    tmp_path: Path,
) -> None:
    config = pilot(tmp_path)
    payload = artifact()
    plan = prepare_timed_provider_plan(
        config,
        runtime_root=runtime_root(),
        provider_ports=ports(config),
        artifact=payload,
    )

    assert plan.pilot_configuration_digest == configuration_digest(config)
    assert plan.artifact == payload
    assert plan.listen_interface == "eth0"
    assert plan.topology_id == topology(config, payload).topology_id
    assert len(plan.deployment_digest) == 64
    assert plan.maturity == "LAB"
    assert plan.hardware_validation == "MANUAL_REQUIRED"
    assert plan.radio_writes_planned is False
    assert plan.listeners_opened is False
    assert plan.activation_gates == ACTIVATION_GATES
    assert len(plan.targets) == 2
    assert len({item.instance_id for item in plan.targets}) == 2
    assert len({item.backend_socket for item in plan.targets}) == 2
    assert len({item.metadata_fifo for item in plan.targets}) == 2
    assert len({item.nqptp_interface for item in plan.targets}) == 2
    assert [item.stream_url for item in plan.targets] == [
        "stream://10.77.0.10:18091?no_delay&nonblocking&id=airplay2audio",
        "stream://10.77.0.10:18092?no_delay&nonblocking&id=airplay2audio",
    ]
    for source, target in zip(config.devices, plan.targets, strict=True):
        receiver = next(
            item
            for item in topology(config, payload).receivers
            if item.device_id == source.device_id
        )
        assert target.device_id == source.device_id
        assert target.fingerprint == source.fingerprint
        assert target.radio_ip == source.ip_address
        assert target.instance_id == receiver.backend_instance
        assert target.nqptp_interface == receiver.nqptp_shared_memory_interface
        assert target.airplay_device_id == receiver.airplay_device_id
        assert target.identity_key_id == receiver.identity_key_id
        assert target.metadata_fifo == runtime_root() / f"{target.instance_id}.metadata"


def test_cross_plan_identity_reaches_constructed_provider_without_rederivation(
    tmp_path: Path,
) -> None:
    config = pilot(tmp_path)
    payload = artifact()
    receiver_topology = topology(config, payload)
    plan = _prepare_timed_provider_plan(
        config,
        runtime_root=runtime_root(),
        provider_ports=ports(config),
        artifact=payload,
        topology=receiver_topology,
    )
    prepared = compose_timed_runtime(plan, config.devices[0].device_id)
    receiver = next(
        item
        for item in receiver_topology.receivers
        if item.device_id == config.devices[0].device_id
    )
    assert prepared.runtime.provider.instance_id == receiver.backend_instance
    assert prepared.target.nqptp_interface == receiver.nqptp_shared_memory_interface
    assert prepared.target.airplay_device_id == receiver.airplay_device_id
    assert prepared.target.identity_key_id == receiver.identity_key_id


def test_composition_constructs_an_unopened_exact_peer_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = pilot(tmp_path)
    plan = prepare_timed_provider_plan(
        config,
        runtime_root=runtime_root(),
        provider_ports=ports(config),
        artifact=artifact(),
    )

    def forbidden_socket(*_args: object, **_kwargs: object) -> socket.socket:
        raise AssertionError("composition must not open a socket")

    monkeypatch.setattr(socket, "socket", forbidden_socket)
    prepared = compose_timed_runtime(
        plan,
        config.devices[1].device_id,
        backend_uid=os.geteuid(),
    )

    assert prepared.pilot_configuration_digest == configuration_digest(config)
    assert prepared.topology_id == plan.topology_id
    assert prepared.deployment_digest == plan.deployment_digest
    assert prepared.artifact == plan.artifact
    assert prepared.target == plan.targets[1]
    assert prepared.hardware_validation == "NOT_RUN"
    assert prepared.source_write_authorized is False
    assert prepared.runtime.expected_apserver_ips == frozenset({"10.77.0.42"})
    assert prepared.runtime.provider_host == "10.77.0.10"
    assert prepared.runtime.provider_port == 18092
    assert prepared.runtime.backend_uid == os.geteuid()
    assert prepared.runtime.provider.instance_id == plan.targets[1].instance_id
    assert prepared.runtime._started is False
    assert prepared.runtime._backend_listener is None
    assert prepared.runtime._provider_listener is None
    assert prepared.runtime.stats.output_enabled is False


def test_plan_is_deterministic_but_changes_with_the_pilot_grant(
    tmp_path: Path,
) -> None:
    config = pilot(tmp_path)
    kwargs = {
        "runtime_root": runtime_root(),
        "provider_ports": ports(config),
        "artifact": artifact(),
    }
    first = prepare_timed_provider_plan(config, **kwargs)
    second = prepare_timed_provider_plan(config, **kwargs)
    changed = prepare_timed_provider_plan(
        replace(config, controller_nonce="9" * 32),
        **kwargs,
    )
    assert first == second
    assert first.pilot_configuration_digest != changed.pilot_configuration_digest
    assert first.deployment_digest != changed.deployment_digest


@pytest.mark.parametrize(
    "provider_ports",
    [
        {},
        {"AABBCCDDEEFF": 18091},
        {"AABBCCDDEEFF": 18091, "112233445566": 18091},
        {"AABBCCDDEEFF": 1517, "112233445566": 18092},
        {"AABBCCDDEEFF": 8098, "112233445566": 18092},
        {"AABBCCDDEEFF": 7000, "112233445566": 18092},
        {"AABBCCDDEEFF": 18091, "112233445566": 7001},
        {"AABBCCDDEEFF": 0, "112233445566": 18092},
        {"AABBCCDDEEFF": True, "112233445566": 18092},
    ],
)
def test_plan_rejects_missing_duplicate_or_already_owned_ports(
    tmp_path: Path,
    provider_ports: dict[str, int],
) -> None:
    with pytest.raises(TimedProviderPlanError):
        prepare_timed_provider_plan(
            pilot(tmp_path),
            runtime_root=runtime_root(),
            provider_ports=provider_ports,
            artifact=artifact(),
        )


@pytest.mark.parametrize("host", ["127.0.0.1", "169.254.1.1", "0.0.0.0", "::1", "radio.local"])
def test_plan_requires_one_explicit_private_ipv4_host(
    tmp_path: Path,
    host: str,
) -> None:
    config = pilot(tmp_path, listen_host=host)
    with pytest.raises((TimedProviderPlanError, ValueError)):
        prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root(),
            provider_ports=ports(config),
            artifact=artifact(),
        )


def test_plan_rejects_receiver_provider_address_split(tmp_path: Path) -> None:
    config = pilot(tmp_path)
    payload = artifact()
    split_topology = build_topology(
        [
            ReceiverRequest(
                device_id=device.device_id,
                display_name=f"Room {index}",
                listen_address="10.78.0.20",
                listen_interface="eth0",
                identity_seed=sha256(
                    b"BASSWIESN-TEST-SPLIT\0" + device.device_id.encode()
                ).digest(),
                port=7000 + index,
            )
            for index, device in enumerate(config.devices)
        ],
        runtime_artifact=payload,
        address_scope=AddressScope.RFC1918_LAN,
    )

    with pytest.raises(TimedProviderPlanError, match="share the sidecar address"):
        _prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root(),
            provider_ports=ports(config),
            artifact=payload,
            topology=split_topology,
        )


def test_plan_rejects_multiple_receiver_interfaces(tmp_path: Path) -> None:
    config = pilot(tmp_path)
    payload = artifact()
    mixed_topology = build_topology(
        [
            ReceiverRequest(
                device_id=device.device_id,
                display_name=f"Room {index}",
                listen_address="10.77.0.10",
                listen_interface="eth0" if index == 0 else "eth1",
                identity_seed=sha256(
                    b"BASSWIESN-TEST-INTERFACE\0" + device.device_id.encode()
                ).digest(),
                port=7000 + index,
            )
            for index, device in enumerate(config.devices)
        ],
        runtime_artifact=payload,
        address_scope=AddressScope.RFC1918_LAN,
    )

    with pytest.raises(TimedProviderPlanError, match="one sidecar interface"):
        _prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root(),
            provider_ports=ports(config),
            artifact=payload,
            topology=mixed_topology,
        )


def test_plan_rejects_rtsp_port_overlap_with_the_existing_http_owner(tmp_path: Path) -> None:
    config = pilot(tmp_path)
    payload = artifact()
    with pytest.raises(TimedProviderPlanError, match="RTSP port overlaps"):
        _prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root(),
            provider_ports=ports(config),
            artifact=payload,
            topology=topology(config, payload, rtsp_base=config.listen_port),
        )


@pytest.mark.parametrize("runtime_root", [Path("relative"), Path("/"), Path("/tmp/a/../b")])
def test_plan_rejects_ambiguous_runtime_roots(
    tmp_path: Path,
    runtime_root: Path,
) -> None:
    config = pilot(tmp_path)
    with pytest.raises(TimedProviderPlanError):
        prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root,
            provider_ports=ports(config),
            artifact=artifact(),
        )


def test_plan_rejects_socket_path_collision_and_kernel_path_overflow(
    tmp_path: Path,
) -> None:
    baseline = pilot(tmp_path)
    payload = artifact()
    first_instance = topology(baseline, payload).receivers[0].backend_instance
    root = runtime_root()
    collision = replace(
        baseline,
        devices=(
            replace(
                baseline.devices[0],
                receiver_socket=root / f"{first_instance}.sock",
            ),
            baseline.devices[1],
        ),
    )
    with pytest.raises(TimedProviderPlanError, match="collides"):
        prepare_timed_provider_plan(
            collision,
            runtime_root=root,
            provider_ports=ports(collision),
            artifact=payload,
        )
    with pytest.raises(TimedProviderPlanError, match="sun_path"):
        prepare_timed_provider_plan(
            baseline,
            runtime_root=tmp_path / ("x" * 100),
            provider_ports=ports(baseline),
            artifact=payload,
        )


@pytest.mark.parametrize(
    "change",
    [
        {"architecture": "linux/386"},
        {"manifest_sha256": "not-a-hash"},
        {"shairport_binary_sha256": "A" * 64},
        {"nqptp_binary_sha256": ""},
        {"shairport_commit": "0" * 40},
        {"nqptp_commit": "0" * 40},
        {"backend_patch_sha256": "0" * 64},
        {"smi_version": 10},
        {"smi_version": True},
    ],
)
def test_plan_rejects_unpinned_or_unverifiable_runtime_artifacts(
    tmp_path: Path,
    change: dict[str, object],
) -> None:
    config = pilot(tmp_path)
    payload = artifact()
    with pytest.raises(TimedProviderPlanError):
        _prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root(),
            provider_ports=ports(config),
            artifact=artifact(**change),
            topology=topology(config, payload),
        )


def test_plan_rejects_forged_or_different_topology_binding(tmp_path: Path) -> None:
    config = pilot(tmp_path)
    payload = artifact()
    receiver_topology = topology(config, payload)
    with pytest.raises(TimedProviderPlanError):
        _prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root(),
            provider_ports=ports(config),
            artifact=payload,
            topology=replace(receiver_topology, topology_id="0" * 64),
        )
    amd64 = reviewed_runtime_artifact("linux/amd64")
    with pytest.raises(TimedProviderPlanError):
        _prepare_timed_provider_plan(
            config,
            runtime_root=runtime_root(),
            provider_ports=ports(config),
            artifact=amd64,
            topology=receiver_topology,
        )


def test_pins_are_the_reviewed_cleanroom_baseline() -> None:
    assert SHAIRPORT_COMMIT == "7ce90d89529dd760488f20592a7cbff626672f6c"
    assert NQPTP_COMMIT == "ab8fb67483411640fd7f1e193889482f2421c37c"
    assert BACKEND_PATCH_SHA256 == (
        "25043772eb84798add9d8e03f1ec6dcbe8f0356a09a2a8a9fb95be4c06f7d861"
    )
    assert SMI_VERSION == 11
    arm = artifact()
    assert arm.image_digest == (
        "sha256:bdba48bab4cda11eda28b082703e353394d6556a2ba9b72c1c06e17f2e8d46ff"
    )
    assert arm.manifest_sha256 == (
        "cb9e7b50675768e95a45560da2fb788f2888cdaaf8b1d79a501af538b6babc09"
    )
    assert arm.shairport_binary_sha256 == (
        "ec83975c7ea85a2bccb6b1bdc36fe5aec612766a27dbc7f798df04eca21987cf"
    )
    assert arm.nqptp_binary_sha256 == (
        "d2a257f311503882b93d54703a9138a2d68fc2e0b6d5b58a458f153e810fb220"
    )
    amd = reviewed_runtime_artifact("linux/amd64")
    assert amd.image_digest == (
        "sha256:38019ea423e1fa1dcdc549c5866a8413182ad50dc98cedfc9e9548496611eeaf"
    )
    assert amd.manifest_sha256 == (
        "f038047fa390eb436e8e6c461b0afab355a5875c6edc2a588bc1a3587c286b23"
    )
    assert amd.shairport_binary_sha256 == (
        "9cd19634c35c5bc72bafbf640aa936f011f0f39f170c66df0be4cf0b22235435"
    )


def test_unknown_target_cannot_acquire_a_runtime(tmp_path: Path) -> None:
    config = pilot(tmp_path)
    plan = prepare_timed_provider_plan(
        config,
        runtime_root=runtime_root(),
        provider_ports=ports(config),
        artifact=artifact(),
    )
    with pytest.raises(TimedProviderPlanError):
        compose_timed_runtime(plan, "FFEEDDCCBBAA")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda plan: replace(plan, radio_writes_planned=True),
        lambda plan: replace(plan, listeners_opened=True),
        lambda plan: replace(plan, maturity="PRODUCTION"),
        lambda plan: replace(plan, hardware_validation="PASS"),
        lambda plan: replace(plan, activation_gates=()),
        lambda plan: replace(plan, topology_id="0" * 64),
        lambda plan: replace(plan, deployment_digest="0" * 64),
        lambda plan: replace(
            plan,
            targets=(
                replace(plan.targets[0], stream_url="stream://10.77.0.10:1"),
                plan.targets[1],
            ),
        ),
        lambda plan: replace(
            plan,
            targets=(
                replace(plan.targets[0], radio_ip=plan.targets[1].radio_ip),
                plan.targets[1],
            ),
        ),
        lambda plan: replace(
            plan,
            targets=(
                replace(plan.targets[0], metadata_fifo=plan.targets[1].metadata_fifo),
                plan.targets[1],
            ),
        ),
    ],
)
def test_composition_revalidates_manually_forged_plan_objects(
    tmp_path: Path,
    mutate: Callable[[TimedProviderPilotPlan], TimedProviderPilotPlan],
) -> None:
    config = pilot(tmp_path)
    plan = prepare_timed_provider_plan(
        config,
        runtime_root=runtime_root(),
        provider_ports=ports(config),
        artifact=artifact(),
    )
    changed = mutate(plan)
    with pytest.raises(TimedProviderPlanError):
        compose_timed_runtime(changed, config.devices[0].device_id)
