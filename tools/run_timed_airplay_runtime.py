#!/usr/bin/env python3
"""Explicit owner for the isolated timed AirPlay LAB sidecar.

This tool is intentionally not wired into the BASSWIESN web process,
application startup, Docker socket or radio-write paths.  Its default mode
only validates an owner-only launch bundle.  Starting listeners requires the
literal ``activate-lab`` command and the sidecar's fixed UID/GID/isolation
preflight still has to pass.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from collections.abc import Iterator
import json
from pathlib import Path
import secrets


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("verify", "activate-lab"):
        subparser = commands.add_parser(command)
        subparser.add_argument("--bundle", type=Path, required=True)
    commands.choices["activate-lab"].add_argument(
        "--confirm",
        choices=("EXPLICIT_TIMED_AIRPLAY_LAB",),
        required=True,
        help="literal acknowledgement; does not bypass any runtime gate",
    )
    commands.choices["activate-lab"].add_argument(
        "--guarded-output", action="store_true",
        help="start the private, fail-closed timed LAB output control socket",
    )
    return parser


def _safe_result(status: str, **fields: object) -> None:
    print(json.dumps({"status": status, **fields}, sort_keys=True))


def main() -> int:
    args = _parser().parse_args()
    # The raw nonce exists only in this process. The bundle, owner lock,
    # receipt and metadata observations contain domain-separated digests.
    activation_nonce = secrets.token_hex(16)
    try:
        from basswiesn.app.services.airplay_bridge.timed_provider import (
            TimedBosePullProvider,
        )
        from basswiesn.app.services.airplay_bridge.timed_lab_control import TimedLabControl
        from basswiesn.app.services.airplay_bridge.runtime_contract import (
            BACKEND_PATCH_SHA256,
            RADIO_VOLUME_PATCH_SHA256,
        )
        from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
            TimedProviderRuntime,
        )
        from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import (
            load_launch_bundle,
        )
        from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import (
            SERVICE_UID,
            TimedRuntimeSupervisor,
            run_until_signal,
        )

        spec = load_launch_bundle(args.bundle, activation_nonce=activation_nonce)
        if args.command == "verify":
            _safe_result(
                "VERIFIED_NOT_STARTED",
                hardware_validation="NOT_RUN",
                radio_writes=0,
                receiver_count=len(spec.receivers),
                activation_owner_digest=spec.owner_digest,
            )
            return 0

        runtimes = {
            receiver.instance_id: TimedProviderRuntime(
                TimedBosePullProvider(instance_id=receiver.instance_id),
                backend_socket=receiver.backend_socket,
                backend_uid=SERVICE_UID,
                provider_host=receiver.provider_host,
                provider_port=receiver.provider_port,
                expected_apserver_ips=frozenset({receiver.radio_ip}),
                receiver_only=True,
                guarded_output=args.guarded_output,
                radio_volume=args.guarded_output and BACKEND_PATCH_SHA256 == RADIO_VOLUME_PATCH_SHA256,
            )
            for receiver in spec.receivers
        }
        supervisor = TimedRuntimeSupervisor.real(spec, provider_runtimes=runtimes)

        @contextmanager
        def guarded_control() -> Iterator[None]:
            control = TimedLabControl(spec.runtime_root / "control" / "output-control.sock",
                                      owner_digest=spec.owner_digest, uid=SERVICE_UID,
                                      deployment_digest=spec.deployment_digest,
                                      runtimes=runtimes, display_reader=supervisor.display_observation)
            control.start()
            try:
                yield
            finally:
                control.stop()

        receipt = run_until_signal(
            supervisor,
            owner_control=guarded_control() if args.guarded_output else None,
        )
        _safe_result(
            str(receipt["state"]),
            hardware_validation="NOT_RUN",
            radio_writes=0,
            activation_owner_digest=spec.owner_digest,
        )
        return 0 if receipt["state"] == "STOPPED" else 1
    except Exception:
        # Paths, device identities, addresses and exception details remain in
        # the owner-only receipt; stdout is safe for a generic service log.
        _safe_result(
            "FAILED",
            error="TIMED_RUNTIME_REJECTED",
            hardware_validation="NOT_RUN",
            radio_writes=0,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
