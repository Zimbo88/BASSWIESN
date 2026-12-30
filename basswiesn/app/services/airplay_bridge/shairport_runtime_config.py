"""Pure Shairport Sync 5.6.3 configuration for the timed LAB runtime.

This module renders data only. It never writes a configuration file, creates a
FIFO, opens a socket, starts a process, advertises mDNS or contacts a radio.
The resulting argv tuple is intended for a later ownership-bound supervisor.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from .multi_instance_topology import (
    MultiInstanceTopology,
    ReceiverPlan,
    TopologyPlanError,
)
from .runtime_contract import RADIO_VOLUME_PATCH_SHA256
from .timed_provider_plan import (
    TimedProviderPilotPlan,
    TimedProviderTargetPlan,
    TimedProviderPlanError,
)


SHAIRPORT_BINARY = Path("/opt/basswiesn-ap2/runtime/shairport-sync-basswiesn")
_HEX_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
# The BWAP backend has no hardware mixer/mute callbacks. Let Shairport apply
# the sender's slider once, in PCM. Its default 96.3 dB range made mid-slider
# playback too quiet; 30 dB flat keeps the sender's dB value, unity at 0 dB and
# Shairport's native -144 mute. The radio owner does not forward these events.
_PCM_VOLUME_PROFILE = "flat"
_PCM_VOLUME_RANGE_DB = 30
_PCM_VOLUME_MAX_DB = 0.0
_PCM_IGNORE_VOLUME_CONTROL = False


class ShairportConfigError(ValueError):
    """The rendered receiver would escape its reviewed runtime contract."""


@dataclass(frozen=True)
class ShairportReceiverSpec:
    """One exact, non-activating Shairport process specification."""

    topology_id: str
    deployment_digest: str
    runtime_contract_digest: str
    receiver: ReceiverPlan
    target: TimedProviderTargetPlan
    config_path: Path
    shairport_binary: Path
    configuration_digest: str
    initial_volume: int | None = None

    def validate(self) -> None:
        try:
            self.receiver.validate()
            self.target.validate()
        except (TopologyPlanError, TimedProviderPlanError) as exc:
            raise ShairportConfigError(str(exc)) from exc
        if (
            _HEX_DIGEST.fullmatch(self.topology_id) is None
            or _HEX_DIGEST.fullmatch(self.deployment_digest) is None
            or _HEX_DIGEST.fullmatch(self.runtime_contract_digest) is None
            or not _safe_absolute_path(self.config_path)
            or not _safe_absolute_path(self.shairport_binary)
            or self.shairport_binary != SHAIRPORT_BINARY
            or self.receiver.device_id != self.target.device_id
            or self.receiver.backend_instance != self.target.instance_id
            or (
                self.receiver.nqptp_shared_memory_interface
                != self.target.nqptp_interface
            )
            or self.receiver.airplay_device_id != self.target.airplay_device_id
            or self.receiver.identity_key_id != self.target.identity_key_id
            or self.receiver.listen_address != self.target.provider_host
            or self.receiver.port == self.target.provider_port
            or not _safe_absolute_path(self.target.backend_socket)
            or len(os.fsencode(self.target.backend_socket)) > 107
            or not _safe_absolute_path(self.target.metadata_fifo)
            or len(os.fsencode(self.target.metadata_fifo)) > 1024
            or self.target.backend_socket == self.target.metadata_fifo
            or self.config_path in (
                self.target.backend_socket,
                self.target.metadata_fifo,
                self.shairport_binary,
            )
            or self.configuration_digest != _configuration_digest(
                topology_id=self.topology_id,
                deployment_digest=self.deployment_digest,
                runtime_contract_digest=self.runtime_contract_digest,
                receiver=self.receiver,
                target=self.target,
                config_path=self.config_path,
                shairport_binary=self.shairport_binary,
                initial_volume=self.initial_volume,
            )
        ):
            raise ShairportConfigError("Shairport receiver specification changed")


def _safe_absolute_path(path: Path) -> bool:
    return (
        isinstance(path, Path)
        and path.is_absolute()
        and path != Path("/")
        and ".." not in path.parts
        and "\x00" not in os.fspath(path)
    )


def _configuration_digest(
    *,
    topology_id: str,
    deployment_digest: str,
    runtime_contract_digest: str,
    receiver: ReceiverPlan,
    target: TimedProviderTargetPlan,
    config_path: Path,
    shairport_binary: Path,
    initial_volume: int | None = None,
) -> str:
    payload = {
        "schema": 1,
        "topology_id": topology_id,
        "deployment_digest": deployment_digest,
        "runtime_contract_digest": runtime_contract_digest,
        "receiver": {
            "device_id": receiver.device_id,
            "name": receiver.name,
            "listen_address": receiver.listen_address,
            "listen_interface": receiver.listen_interface,
            "port": receiver.port,
            "airplay_device_id": receiver.airplay_device_id,
            "backend_instance": receiver.backend_instance,
            "nqptp_shared_memory_interface": (
                receiver.nqptp_shared_memory_interface
            ),
            "identity_key_id": receiver.identity_key_id,
            "mdns_backend": receiver.mdns_backend,
        },
        "target": {
            "fingerprint": target.fingerprint,
            "radio_ip": target.radio_ip,
            "backend_socket": str(target.backend_socket),
            "metadata_fifo": str(target.metadata_fifo),
            "provider_host": target.provider_host,
            "provider_port": target.provider_port,
            "stream_url": target.stream_url,
        },
        "config_path": str(config_path),
        "shairport_binary": str(shairport_binary),
        "volume_control": {
            "mode": "shairport_pcm",
            "profile": _PCM_VOLUME_PROFILE,
            "range_db": _PCM_VOLUME_RANGE_DB,
            "max_db": _PCM_VOLUME_MAX_DB,
            "ignore_volume_control": _PCM_IGNORE_VOLUME_CONTROL,
        },
    }
    if initial_volume is not None:
        if type(initial_volume) is not int or not 0 <= initial_volume <= 100:
            raise ShairportConfigError("initial volume must be an integer in 0..100")
        # Leave the legacy no-suggestion configuration byte-for-byte unchanged.
        payload["initial_volume"] = initial_volume
    encoded = json.dumps(
        payload, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def build_shairport_receiver_spec(
    topology: MultiInstanceTopology,
    provider_plan: TimedProviderPilotPlan,
    device_id: str,
    *,
    config_path: Path,
    shairport_binary: Path = SHAIRPORT_BINARY,
    initial_volume: int | None = None,
) -> ShairportReceiverSpec:
    """Bind reviewed topology and provider plans without performing I/O."""

    try:
        topology.validate()
        provider_plan.validate()
    except (TopologyPlanError, TimedProviderPlanError) as exc:
        raise ShairportConfigError(str(exc)) from exc
    if (
        topology.topology_id != provider_plan.topology_id
        or topology.runtime_artifact != provider_plan.artifact
        or any(
            item.listen_interface != provider_plan.listen_interface
            for item in topology.receivers
        )
    ):
        raise ShairportConfigError("topology and provider plan do not match")
    if initial_volume is not None and provider_plan.artifact.backend_patch_sha256 != RADIO_VOLUME_PATCH_SHA256:
        raise ShairportConfigError("initial volume requires the radio-volume backend")
    receivers = [item for item in topology.receivers if item.device_id == device_id]
    if len(receivers) != 1:
        raise ShairportConfigError("receiver is not part of this exact topology")
    try:
        target = provider_plan.target(device_id)
    except TimedProviderPlanError as exc:
        raise ShairportConfigError(str(exc)) from exc
    receiver = receivers[0]
    digest = _configuration_digest(
        topology_id=topology.topology_id,
        deployment_digest=provider_plan.deployment_digest,
        runtime_contract_digest=provider_plan.artifact.contract_digest,
        receiver=receiver,
        target=target,
        config_path=config_path,
        shairport_binary=shairport_binary,
        initial_volume=initial_volume,
    )
    spec = ShairportReceiverSpec(
        topology_id=topology.topology_id,
        deployment_digest=provider_plan.deployment_digest,
        runtime_contract_digest=provider_plan.artifact.contract_digest,
        receiver=receiver,
        target=target,
        config_path=config_path,
        shairport_binary=shairport_binary,
        configuration_digest=digest,
        initial_volume=initial_volume,
    )
    spec.validate()
    return spec


def _libconfig_string(value: str) -> str:
    """Encode a literal for libconfig and Shairport's pre-parse expansion.

    Pinned Shairport 5.6.3 expands ``${NAME}`` before libconfig parses quoted
    strings. Its documented escape for a literal ``${`` is ``$${``. Escaping
    the libconfig quote and backslash alone would therefore be insufficient.
    """

    if type(value) is not str or any(not character.isprintable() for character in value):
        raise ShairportConfigError("configuration string contains controls")
    escaped = value.replace("${", "$${")
    escaped = escaped.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _airplay_device_integer(value: str) -> str:
    if re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", value) is None:
        raise ShairportConfigError("invalid AirPlay device ID")
    return "0x" + value.replace(":", "") + "L"


def render_shairport_config(spec: ShairportReceiverSpec) -> str:
    """Render deterministic libconfig text for the pinned 5.6.3 binary."""

    spec.validate()
    receiver = spec.receiver
    target = spec.target
    # Shairport suggests this position in /info and GET_PARAMETER. This
    # is not an amplifier command, a physical mute, or a gain in the PCM path.
    suggestion = ""
    if spec.initial_volume is not None:
        db = (spec.initial_volume - 100) * 3 / 10
        suggestion = f"  default_airplay_volume = {db:.1f};\n"
    values = {
        "name": _libconfig_string(receiver.name),
        "service_type": _libconfig_string("airplay2"),
        "output_backend": _libconfig_string("basswiesn"),
        "mdns_backend": _libconfig_string("avahi"),
        "interface": _libconfig_string(receiver.listen_interface),
        "address": _libconfig_string(receiver.listen_address),
        "smi": _libconfig_string(receiver.nqptp_shared_memory_interface),
        "volume_profile": _libconfig_string(_PCM_VOLUME_PROFILE),
        "ignore_volume_control": _libconfig_string("yes" if _PCM_IGNORE_VOLUME_CONTROL else "no"),
        "metadata_enabled": _libconfig_string("yes"),
        # Cover art is deliberately disabled until a separately bounded binary
        # path exists. The current FIFO consumer accepts text/lifecycle events.
        "cover_art": _libconfig_string("no"),
        "metadata_fifo": _libconfig_string(str(target.metadata_fifo)),
    }
    return (
        "general =\n"
        "{\n"
        f"  name = {values['name']};\n"
        f"  service_type = {values['service_type']};\n"
        f"  output_backend = {values['output_backend']};\n"
        f"  mdns_backend = {values['mdns_backend']};\n"
        f"  interface = {values['interface']};\n"
        f"  address = {values['address']};\n"
        f"  port = {receiver.port};\n"
        f"  airplay_device_id = {_airplay_device_integer(receiver.airplay_device_id)};\n"
        f"  nqptp_shared_memory_interface_name = {values['smi']};\n"
        f"  ignore_volume_control = {values['ignore_volume_control']};\n"
        f"  volume_control_profile = {values['volume_profile']};\n"
        f"  volume_range_db = {_PCM_VOLUME_RANGE_DB:d};\n"
        f"  volume_max_db = {_PCM_VOLUME_MAX_DB:.1f};\n"
        f"{suggestion}"
        "  audio_backend_latency_offset_in_seconds = 0.0;\n"
        "};\n"
        "\n"
        "metadata =\n"
        "{\n"
        f"  enabled = {values['metadata_enabled']};\n"
        f"  include_cover_art = {values['cover_art']};\n"
        f"  pipe_name = {values['metadata_fifo']};\n"
        "};\n"
    )


def render_shairport_command(spec: ShairportReceiverSpec) -> tuple[str, ...]:
    """Return argv, never a shell string, with exactly two backend arguments."""

    spec.validate()
    return (
        str(spec.shairport_binary),
        "-c",
        str(spec.config_path),
        "--",
        str(spec.target.backend_socket),
        spec.target.instance_id,
    )
