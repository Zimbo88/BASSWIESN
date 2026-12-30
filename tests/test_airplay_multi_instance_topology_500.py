"""Offline-only AirPlay multi-instance planning tests."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from basswiesn.app.services.airplay_bridge.multi_instance_topology import (
    NQPTP_SMI_VERSION,
    ReceiverRequest,
    TopologyPlanError,
    build_topology,
)
from basswiesn.app.services.airplay_bridge.runtime_contract import (
    AddressOwnership,
    AddressScope,
    reviewed_runtime_artifact,
)


pytestmark = pytest.mark.unit
def request(
    device_id: str,
    name: str,
    address: str,
    seed: int,
    *,
    port: int = 7000,
) -> ReceiverRequest:
    return ReceiverRequest(
        device_id=device_id,
        display_name=name,
        listen_address=address,
        listen_interface="eth0",
        identity_seed=bytes([seed]) * 32,
        port=port,
    )


def build(
    items: list[ReceiverRequest],
    *,
    scope: AddressScope = AddressScope.DOCUMENTATION_TEST_ONLY,
):
    return build_topology(
        items,
        runtime_artifact=reviewed_runtime_artifact("linux/arm64"),
        address_scope=scope,
    )


def pair() -> list[ReceiverRequest]:
    return [
        request("AP2-FIXTURE-BIG", "Sound Big", "192.0.2.42", 0x11),
        request("AP2-FIXTURE-SIDE", "Sideboard", "192.0.2.43", 0x22),
    ]


def test_plan_has_one_shared_clock_owner_and_one_shared_responder() -> None:
    plan = build(pair())
    value = plan.manifest()
    assert value["schema"] == 3
    assert value["status"] == "LAB_NOT_HARDWARE_VALIDATED"
    assert value["hardware_validation"] == "NOT_RUN"
    assert value["activation_owner"]["state"] == "UNBOUND"
    assert value["activation_owner"]["require_fresh_nonce"] is True
    shared = value["shared_services"]
    assert shared["nqptp"]["instances"] == 1
    assert shared["nqptp"]["smi_version"] == NQPTP_SMI_VERSION == 11
    assert shared["nqptp"]["owner"] == "UNBOUND_ACTIVATION_OWNER"
    assert shared["avahi"] == {
        "responders": 1,
        "mode": "SHARED_RUNTIME_RESPONDER",
        "owner": "UNBOUND_ACTIVATION_OWNER",
        "teardown": "RESOLVED_BY_RUNTIME_SUPERVISOR",
    }
    assert len(shared["nqptp"]["interfaces"]) == 2
    assert len(set(shared["nqptp"]["interfaces"])) == 2


def test_receiver_identity_and_plan_are_stable_across_input_order() -> None:
    first = build(pair())
    second = build(list(reversed(pair())))
    assert first == second
    assert first.topology_id == second.topology_id
    assert [item.device_id for item in first.receivers] == [
        "AP2-FIXTURE-BIG",
        "AP2-FIXTURE-SIDE",
    ]
    assert all(item.name.startswith("AP2 ") for item in first.receivers)
    assert len({item.airplay_device_id for item in first.receivers}) == 2
    assert len({item.endpoint for item in first.receivers}) == 2


def test_identity_is_basswiesn_owned_and_independent_of_radio_fields() -> None:
    base = request("AP2-FIXTURE-BIG", "Sound Big", "192.0.2.42", 0x11)
    moved = request("AP2-FIXTURE-BIG", "Renamed", "192.0.2.99", 0x11)
    first = build([base]).receivers[0]
    second = build([moved]).receivers[0]
    assert first.airplay_device_id == second.airplay_device_id
    assert first.backend_instance == second.backend_instance
    assert first.airplay_device_id != "AP:2F:IX:TU:RE"
    first_octet = int(first.airplay_device_id[:2], 16)
    assert first_octet & 0x02 and not first_octet & 0x01


def test_smi_names_obey_posix_and_upstream_length_bounds() -> None:
    item = request(
        "AP2-LONG",
        "Äußerst langer Empfängername " * 20,
        "192.0.2.42",
        0x33,
    )
    receiver = build([item]).receivers[0]
    smi = receiver.nqptp_shared_memory_interface
    assert smi.startswith("/nqptp-bw-")
    assert smi.count("/") == 1
    assert len(smi.encode("ascii")) <= 63
    assert len(receiver.name.encode("utf-8")) <= 50


def test_manifest_and_repr_never_expose_identity_seed() -> None:
    item = request("AP2-ONE", "One", "192.0.2.42", 0x7A)
    plan = build([item])
    serialized = json.dumps(plan.manifest(), sort_keys=True)
    assert ("7a" * 32) not in serialized.casefold()
    assert "identity_seed" not in repr(item)
    receiver = plan.manifest()["receivers"][0]
    assert receiver["identity_seed_lifecycle"] == {
        "persistence": "PRESERVE_ACROSS_UPGRADES_AND_REINSTALLS",
        "backup": "OWNER_ONLY_OR_ENCRYPTED",
        "rotation": "EXPLICIT_REPAIR_REQUIRED",
    }


def test_teardown_is_receiver_first_and_defers_avahi_to_runtime_supervisor() -> None:
    plan = build(pair())
    actions = [step.action for step in plan.teardown]
    assert actions[:2] == ["STOP_RECEIVER", "STOP_RECEIVER"]
    assert actions[2:5] == [
        "STOP_SHARED_NQPTP",
        "VERIFY_SHARED_MEMORY_RELEASED",
        "PRESERVE_EXTERNAL_ADDRESS",
    ]
    assert actions[5:] == ["PRESERVE_EXTERNAL_ADDRESS"]
    assert [step.order for step in plan.teardown] == list(
        range(1, len(plan.teardown) + 1)
    )
    assert plan.teardown[-1].expected_owner == "EXTERNAL_ADDRESS_MANAGER"
    assert plan.teardown[-1].verification == "ADDRESS_INTERFACE_OWNER_UNCHANGED"
    assert all(
        step.expected_owner != plan.topology_id
        for step in plan.teardown
    )


@pytest.mark.parametrize(
    "items",
    [
        [request("AP2-ONE", "Same", "192.0.2.42", 1),
         request("AP2-TWO", "same", "192.0.2.43", 2)],
        [request("AP2-ONE", "One", "192.0.2.42", 1),
         request("AP2-TWO", "Two", "192.0.2.42", 2)],
        [request("AP2-ONE", "One", "192.0.2.42", 1),
         request("AP2-TWO", "Two", "192.0.2.43", 1)],
        [request("AP2-ONE", "One", "192.0.2.42", 1),
         request("ap2-one", "Two", "192.0.2.43", 2)],
    ],
)
def test_identity_name_address_and_device_collisions_fail_closed(
    items: list[ReceiverRequest],
) -> None:
    with pytest.raises(TopologyPlanError, match="collision"):
        build(items)


@pytest.mark.parametrize(
    "item",
    [
        ReceiverRequest("AP2-ONE", "One", "192.0.2.42", "eth0", b"short"),
        request("../escape", "One", "192.0.2.42", 1),
        request("AP2-ONE", "One\nInjected", "192.0.2.42", 1),
        request("AP2-ONE", "One", "127.0.0.1", 1),
        request("AP2-ONE", "One", "not-an-address", 1),
        request("AP2-ONE", "One", "192.0.2.42", 1, port=80),
    ],
)
def test_unsafe_receiver_request_is_rejected(item: ReceiverRequest) -> None:
    with pytest.raises(TopologyPlanError):
        build([item])


def test_runtime_artifact_must_match_reviewed_catalog() -> None:
    artifact = reviewed_runtime_artifact("linux/arm64")
    with pytest.raises(TopologyPlanError):
        build_topology(
            pair(),
            runtime_artifact=replace(artifact, image_digest="sha256:" + "a" * 64),
            address_scope=AddressScope.DOCUMENTATION_TEST_ONLY,
        )


def test_production_scope_accepts_only_rfc1918_and_docs_are_explicit() -> None:
    with pytest.raises(TopologyPlanError):
        build(pair(), scope=AddressScope.RFC1918_LAN)
    production = [
        request("AP2-ONE", "One", "192.168.50.20", 1),
        request("AP2-TWO", "Two", "192.168.50.21", 2),
    ]
    assert len(build(production, scope=AddressScope.RFC1918_LAN).receivers) == 2
    for bad in ("8.8.8.8", "255.255.255.255"):
        with pytest.raises(TopologyPlanError):
            build([request("AP2-BAD", "Bad", bad, 3)])


def test_only_external_pre_reserved_address_ownership_is_supported() -> None:
    item = request("AP2-ONE", "One", "192.0.2.42", 1)
    forged = replace(item, address_ownership="BASSWIESN_ALLOCATED")
    with pytest.raises(TopologyPlanError):
        build([forged])
    assert item.address_ownership is AddressOwnership.EXTERNAL_PRE_RESERVED


def test_same_address_is_allowed_when_receiver_ports_are_unique() -> None:
    plan = build([
        request("AP2-ONE", "One", "192.0.2.42", 1, port=7000),
        request("AP2-TWO", "Two", "192.0.2.42", 2, port=7001),
    ])
    assert sorted(item.endpoint for item in plan.receivers) == [
        "192.0.2.42:7000",
        "192.0.2.42:7001",
    ]
    assert len({item.listen_address for item in plan.receivers}) == 1
    assert [step.action for step in plan.teardown].count("STOP_RECEIVER") == 2
    assert [step.action for step in plan.teardown].count("PRESERVE_EXTERNAL_ADDRESS") == 1


@pytest.mark.parametrize("interface", ["", "../eth0", "eth0;reboot", "a" * 16])
def test_invalid_or_ambiguous_interface_is_rejected(interface: str) -> None:
    item = replace(request("AP2-ONE", "One", "192.0.2.42", 1), listen_interface=interface)
    with pytest.raises(TopologyPlanError, match="interface"):
        build([item])


def test_forged_topology_digest_or_teardown_is_rejected() -> None:
    plan = build(pair())
    with pytest.raises(TopologyPlanError):
        replace(plan, topology_id="0" * 64).manifest()
    with pytest.raises(TopologyPlanError):
        replace(plan, teardown=()).manifest()


def test_receiver_count_is_bounded() -> None:
    with pytest.raises(TopologyPlanError):
        build([])
    with pytest.raises(TopologyPlanError):
        build(
            [
                request(f"AP2-{index}", f"Room {index}", f"192.0.2.{index + 10}", index)
                for index in range(17)
            ]
        )
