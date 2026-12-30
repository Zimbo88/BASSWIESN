"""Pure tests for the pinned AirPlay runtime and receiver identity contract."""

from __future__ import annotations

from dataclasses import replace

import pytest

from basswiesn.app.services.airplay_bridge.runtime_contract import (
    AddressScope,
    RuntimeContractError,
    derive_receiver_runtime_identity,
    reviewed_runtime_artifact,
    validate_numeric_ipv4,
)


pytestmark = pytest.mark.unit


def test_reviewed_architectures_have_distinct_exact_payloads() -> None:
    amd64 = reviewed_runtime_artifact("linux/amd64")
    arm64 = reviewed_runtime_artifact("linux/arm64")
    amd64.validate()
    arm64.validate()
    assert amd64.image_digest != arm64.image_digest
    assert amd64.manifest_sha256 != arm64.manifest_sha256
    assert amd64.shairport_binary_sha256 != arm64.shairport_binary_sha256
    assert amd64.nqptp_binary_sha256 != arm64.nqptp_binary_sha256
    assert amd64.dbus_binary_sha256 != arm64.dbus_binary_sha256
    assert amd64.avahi_binary_sha256 != arm64.avahi_binary_sha256
    assert amd64.python_binary_sha256 != arm64.python_binary_sha256
    assert amd64.gdbus_binary_sha256 != arm64.gdbus_binary_sha256
    assert arm64.dbus_binary_sha256 == (
        "eabee3ad85f58d4d4c016241823d7a214351ff43d6effe2359fba9a892132e44"
    )
    assert arm64.avahi_binary_sha256 == (
        "ada10e6ad3fc96a780d5a1af068507a298be9ba68e4043050b975c634c727c5d"
    )
    assert arm64.python_binary_sha256 == (
        "ee803a1f6580c9e0781433fad17d82c7af36d4bfdd01db8e07a7dca025fae914"
    )
    assert arm64.gdbus_binary_sha256 == (
        "c65536a96099d0bf5c53d9dcb7958c42befd9fdd62e146fe3d72e2fa214c7bc9"
    )
    assert amd64.smi_version == arm64.smi_version == 11


def test_well_formed_but_unreviewed_hash_is_not_a_pin() -> None:
    artifact = reviewed_runtime_artifact("linux/arm64")
    with pytest.raises(RuntimeContractError):
        replace(artifact, manifest_sha256="a" * 64).validate()
    with pytest.raises(RuntimeContractError):
        replace(artifact, image_digest="sha256:" + "b" * 64).validate()


def test_receiver_identity_is_stable_secret_free_and_locally_administered() -> None:
    seed = bytes(range(32))
    first = derive_receiver_runtime_identity(seed)
    second = derive_receiver_runtime_identity(seed)
    assert first == second
    assert first.backend_instance.startswith("bw-")
    assert first.nqptp_shared_memory_interface == "/nqptp-" + first.backend_instance
    assert seed.hex() not in repr(first).casefold()
    first_octet = int(first.airplay_device_id[:2], 16)
    assert first_octet & 0x02
    assert not first_octet & 0x01


def test_production_and_documentation_address_scopes_do_not_overlap() -> None:
    assert str(validate_numeric_ipv4("192.168.50.20")) == "192.168.50.20"
    with pytest.raises(RuntimeContractError):
        validate_numeric_ipv4("192.0.2.20")
    assert str(
        validate_numeric_ipv4(
            "192.0.2.20", scope=AddressScope.DOCUMENTATION_TEST_ONLY
        )
    ) == "192.0.2.20"
    for value in ("8.8.8.8", "255.255.255.255", "127.0.0.1", "224.0.0.1"):
        with pytest.raises(RuntimeContractError):
            validate_numeric_ipv4(value)
        with pytest.raises(RuntimeContractError):
            validate_numeric_ipv4(
                value, scope=AddressScope.DOCUMENTATION_TEST_ONLY
            )
