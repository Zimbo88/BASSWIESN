"""Shared, side-effect-free contracts for the timed AirPlay LAB runtime.

Nothing in this module opens a socket, reads a device or starts a process.  It
contains the reviewed build identities, receiver identity derivation and the
numeric-address policy used by every later planning layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import ipaddress
import json
import re


SHAIRPORT_VERSION = "5.6.3"
SHAIRPORT_COMMIT = "7ce90d89529dd760488f20592a7cbff626672f6c"
SHAIRPORT_SOURCE_SHA256 = (
    "f5b3b66f57197f11526de2e3c1c22e24ed6552e247242bf0ec89e5d3d7410dd5"
)
NQPTP_VERSION = "1.2.9"
NQPTP_COMMIT = "ab8fb67483411640fd7f1e193889482f2421c37c"
NQPTP_SOURCE_SHA256 = (
    "3e90e2ea1f52f5c1559a5a46b2cdadb46ac6532a08a34f8cd7e77aa39f6a90c7"
)
BACKEND_PATCH_SHA256 = (
    "25043772eb84798add9d8e03f1ec6dcbe8f0356a09a2a8a9fb95be4c06f7d861"
)
# Candidate identity only. Not added to the standard artifact allowlist:
# the private build must also pin its per-architecture image and binaries.
# Requires both the room-to-sender return channel and owned teardown
# handling. An older volume-only receiver does not implement this contract.
RADIO_VOLUME_PATCH_SHA256 = "43003c167a97ae093c4bd1535989f939d3bfecfdafd5261301de3b340e9b200c"
BASE_IMAGE_DIGEST = (
    "sha256:bed60f067bd328034ee772a597f2d2ff9f1d4d2fe95c84b8e10ff86208fa9046"
)
NQPTP_SMI_VERSION = 11
IDENTITY_SEED_BYTES = 32

_HEX_64 = re.compile(r"[a-f0-9]{64}\Z")
_INSTANCE_ID = re.compile(r"bw-[a-f0-9]{24}\Z")
_SMI_NAME = re.compile(r"/nqptp-bw-[a-f0-9]{24}\Z")
_RFC1918 = tuple(
    ipaddress.IPv4Network(value)
    for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_DOCUMENTATION = tuple(
    ipaddress.IPv4Network(value)
    for value in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")
)


class RuntimeContractError(ValueError):
    """The selected runtime or identity is outside the reviewed contract."""


class AddressScope(StrEnum):
    """Explicit numeric-address scopes accepted by offline planners."""

    RFC1918_LAN = "RFC1918_LAN"
    DOCUMENTATION_TEST_ONLY = "DOCUMENTATION_TEST_ONLY"


class AddressOwnership(StrEnum):
    """Who creates and removes a receiver's listening address."""

    EXTERNAL_PRE_RESERVED = "EXTERNAL_PRE_RESERVED"


@dataclass(frozen=True)
class PinnedRuntimeArtifact:
    """One exact locally reviewed architecture-specific runtime payload."""

    architecture: str
    image_digest: str
    manifest_sha256: str
    shairport_binary_sha256: str
    nqptp_binary_sha256: str
    dbus_binary_sha256: str
    avahi_binary_sha256: str
    python_binary_sha256: str
    gdbus_binary_sha256: str
    shairport_version: str = SHAIRPORT_VERSION
    shairport_commit: str = SHAIRPORT_COMMIT
    shairport_source_sha256: str = SHAIRPORT_SOURCE_SHA256
    nqptp_version: str = NQPTP_VERSION
    nqptp_commit: str = NQPTP_COMMIT
    nqptp_source_sha256: str = NQPTP_SOURCE_SHA256
    backend_patch_sha256: str = BACKEND_PATCH_SHA256
    base_image_digest: str = BASE_IMAGE_DIGEST
    smi_version: int = NQPTP_SMI_VERSION

    def validate(self) -> None:
        expected = reviewed_runtime_artifact(self.architecture)
        if self != expected:
            raise RuntimeContractError("runtime does not match a reviewed LAB artifact")

    @property
    def contract_digest(self) -> str:
        payload = json.dumps(
            self.__dict__, allow_nan=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        return sha256(payload).hexdigest()


_RUNTIME_PAYLOADS: dict[str, dict[str, str]] = {
    "linux/amd64": {
        "image_digest": (
            "sha256:38019ea423e1fa1dcdc549c5866a8413182ad50dc98cedfc9e9548496611eeaf"
        ),
        "manifest_sha256": (
            "f038047fa390eb436e8e6c461b0afab355a5875c6edc2a588bc1a3587c286b23"
        ),
        "shairport_binary_sha256": (
            "9cd19634c35c5bc72bafbf640aa936f011f0f39f170c66df0be4cf0b22235435"
        ),
        "nqptp_binary_sha256": (
            "2627631e4977fbb665ff9a7bbdb146066e231a6ea39a77cf0a4f859496c999d0"
        ),
        "dbus_binary_sha256": (
            "12820b9fccdbdca47a7e08034498e277890a7ec3ae9b8a1186bd1652a4852e07"
        ),
        "avahi_binary_sha256": (
            "32c5aeedfbfd7cd5b63da9d091be7c0d4ee61080c3f8f960f6f2742d6beb66d9"
        ),
        "python_binary_sha256": (
            "e92c3cdfa77dc515e0a089306a06c957a24a1e8953488a90db538a4006c0833c"
        ),
        "gdbus_binary_sha256": (
            "56b231f06b3b90ebee55868508e6b0f9018dcbe9657802b077c12eba0fff2fa3"
        ),
    },
    "linux/arm64": {
        "image_digest": (
            "sha256:bdba48bab4cda11eda28b082703e353394d6556a2ba9b72c1c06e17f2e8d46ff"
        ),
        "manifest_sha256": (
            "cb9e7b50675768e95a45560da2fb788f2888cdaaf8b1d79a501af538b6babc09"
        ),
        "shairport_binary_sha256": (
            "ec83975c7ea85a2bccb6b1bdc36fe5aec612766a27dbc7f798df04eca21987cf"
        ),
        "nqptp_binary_sha256": (
            "d2a257f311503882b93d54703a9138a2d68fc2e0b6d5b58a458f153e810fb220"
        ),
        "dbus_binary_sha256": (
            "eabee3ad85f58d4d4c016241823d7a214351ff43d6effe2359fba9a892132e44"
        ),
        "avahi_binary_sha256": (
            "ada10e6ad3fc96a780d5a1af068507a298be9ba68e4043050b975c634c727c5d"
        ),
        "python_binary_sha256": (
            "ee803a1f6580c9e0781433fad17d82c7af36d4bfdd01db8e07a7dca025fae914"
        ),
        "gdbus_binary_sha256": (
            "c65536a96099d0bf5c53d9dcb7958c42befd9fdd62e146fe3d72e2fa214c7bc9"
        ),
    },
}


def reviewed_runtime_artifact(architecture: str) -> PinnedRuntimeArtifact:
    """Return the immutable baseline; arbitrary claimed hashes are rejected."""

    try:
        values = _RUNTIME_PAYLOADS[architecture]
    except KeyError as exc:
        raise RuntimeContractError("unsupported runtime architecture") from exc
    artifact = PinnedRuntimeArtifact(
        architecture=architecture,
        image_digest=values["image_digest"],
        manifest_sha256=values["manifest_sha256"],
        shairport_binary_sha256=values["shairport_binary_sha256"],
        nqptp_binary_sha256=values["nqptp_binary_sha256"],
        dbus_binary_sha256=values["dbus_binary_sha256"],
        avahi_binary_sha256=values["avahi_binary_sha256"],
        python_binary_sha256=values["python_binary_sha256"],
        gdbus_binary_sha256=values["gdbus_binary_sha256"],
    )
    for value in (
        artifact.manifest_sha256,
        artifact.shairport_binary_sha256,
        artifact.nqptp_binary_sha256,
        artifact.dbus_binary_sha256,
        artifact.avahi_binary_sha256,
        artifact.python_binary_sha256,
        artifact.gdbus_binary_sha256,
        artifact.shairport_source_sha256,
        artifact.nqptp_source_sha256,
        artifact.backend_patch_sha256,
    ):
        if _HEX_64.fullmatch(value) is None:
            raise RuntimeContractError("reviewed runtime catalog is malformed")
    return artifact


@dataclass(frozen=True)
class ReceiverRuntimeIdentity:
    """Stable BASSWIESN-owned identity shared by receiver and PCM provider."""

    airplay_device_id: str
    backend_instance: str
    nqptp_shared_memory_interface: str
    identity_key_id: str
    derivation: str = "BASSWIESN-AIRPLAY2-RECEIVER-V1"

    def validate(self) -> None:
        if (
            re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", self.airplay_device_id)
            is None
            or _INSTANCE_ID.fullmatch(self.backend_instance) is None
            or _SMI_NAME.fullmatch(self.nqptp_shared_memory_interface) is None
            or self.nqptp_shared_memory_interface != "/nqptp-" + self.backend_instance
            or _HEX_64.fullmatch(self.identity_key_id) is None
            or self.derivation != "BASSWIESN-AIRPLAY2-RECEIVER-V1"
        ):
            raise RuntimeContractError("invalid receiver runtime identity")


def derive_receiver_runtime_identity(seed: bytes) -> ReceiverRuntimeIdentity:
    """Derive a stable identity without exposing or reusing a Bose identity."""

    if type(seed) is not bytes or len(seed) != IDENTITY_SEED_BYTES:
        raise RuntimeContractError("receiver identity seed must be exactly 32 bytes")
    digest = sha256(b"BASSWIESN-AIRPLAY2-RECEIVER-V1\0" + seed).digest()
    address = bytearray(digest[:6])
    address[0] = (address[0] | 0x02) & 0xFE
    token = digest.hex()[:24]
    identity = ReceiverRuntimeIdentity(
        airplay_device_id=":".join(f"{byte:02X}" for byte in address),
        backend_instance=f"bw-{token}",
        nqptp_shared_memory_interface=f"/nqptp-bw-{token}",
        identity_key_id=sha256(b"BASSWIESN-AIRPLAY2-KEY-ID\0" + seed).hexdigest(),
    )
    identity.validate()
    return identity


def validate_numeric_ipv4(
    value: str, *, scope: AddressScope = AddressScope.RFC1918_LAN
) -> ipaddress.IPv4Address:
    """Validate an explicit unicast address for planning, never discover it.

    Production plans accept RFC1918 addresses only. RFC 5737 addresses are
    available solely through the loudly named test scope and cannot be mixed
    with RFC1918 addresses in the same scope.
    """

    if type(scope) is not AddressScope:
        raise RuntimeContractError("explicit address scope required")
    try:
        address = ipaddress.IPv4Address(value)
    except (ipaddress.AddressValueError, TypeError) as exc:
        raise RuntimeContractError("numeric IPv4 address required") from exc
    forbidden = (
        address.is_unspecified
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address == ipaddress.IPv4Address("255.255.255.255")
    )
    networks = _RFC1918 if scope is AddressScope.RFC1918_LAN else _DOCUMENTATION
    if forbidden or not any(address in network for network in networks):
        raise RuntimeContractError(f"address outside {scope.value}")
    return address
