"""Join reviewed AirPlay LAB plans without starting or provisioning anything."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .multi_instance_topology import MultiInstanceTopology
from .shairport_runtime_config import (
    build_shairport_receiver_spec,
    render_shairport_config,
)
from .timed_provider_plan import TimedProviderPilotPlan
from .timed_runtime_supervisor import (
    TimedReceiverLaunchSpec,
    TimedRuntimeError,
    TimedRuntimeLaunchSpec,
)


@dataclass(frozen=True)
class PreparedTimedLaunch:
    """Private sidecar inputs, still missing a separately provisioned lease."""

    spec: TimedRuntimeLaunchSpec
    configurations: tuple[tuple[Path, str], ...]


def prepare_timed_launch(
    topology: MultiInstanceTopology,
    provider_plan: TimedProviderPilotPlan,
    *,
    activation_nonce: str,
    runtime_root: Path,
    config_root: Path,
    shared_root: Path,
    code_manifest_sha256: str,
    initial_volumes: Mapping[str, int] | None = None,
) -> PreparedTimedLaunch:
    """Produce all Shairport config texts and one runtime launch specification.

    This does not create config files, generate a network lease, open a socket,
    or grant a radio write. The caller must stage the configs read-only and the
    runtime must prove actual namespace and endpoint ownership before starting.
    """

    topology.validate()
    provider_plan.validate()
    if (
        topology.topology_id != provider_plan.topology_id
        or topology.runtime_artifact != provider_plan.artifact
        or {item.device_id for item in topology.receivers}
        != {item.device_id for item in provider_plan.targets}
    ):
        raise TimedRuntimeError("topology and provider plan do not match")

    levels: dict[str, int] = {}
    if initial_volumes is not None:
        if not isinstance(initial_volumes, Mapping):
            raise TimedRuntimeError("initial volumes must be keyed by receiver device ID")
        levels = dict(initial_volumes)
        if (levels.keys() != {item.device_id for item in topology.receivers}
                or any(type(level) is not int for level in levels.values())):
            raise TimedRuntimeError("initial volumes must match all receiver device IDs")

    receivers = tuple(
        TimedReceiverLaunchSpec(
            role=f"receiver-{item.backend_instance}",
            shairport=build_shairport_receiver_spec(
                topology,
                provider_plan,
                item.device_id,
                config_path=config_root / f"{item.backend_instance}.conf",
                initial_volume=levels.get(item.device_id),
            ),
        )
        for item in topology.receivers
    )
    spec = TimedRuntimeLaunchSpec(
        activation_nonce=activation_nonce,
        deployment_digest=provider_plan.deployment_digest,
        artifact=provider_plan.artifact,
        interface=provider_plan.listen_interface,
        namespace_address=receivers[0].listen_address,
        runtime_root=runtime_root,
        config_root=config_root,
        shared_root=shared_root,
        network_lease_path=config_root / "network-lease.json",
        code_manifest_sha256=code_manifest_sha256,
        receivers=receivers,
    )
    spec.validate()
    return PreparedTimedLaunch(
        spec=spec,
        configurations=tuple(
            (item.configuration_path, render_shairport_config(item.shairport))
            for item in receivers
        ),
    )
