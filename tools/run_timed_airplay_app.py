#!/usr/bin/env python3
"""Explicit timed LAB radio transaction owner; never normal BASSWIESN startup."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Mapping
import json
import os
from pathlib import Path
import re

from sqlalchemy.orm import sessionmaker

from basswiesn.app.services.airplay_bridge.pilot_runner import check_only, database, safe_error
from basswiesn.app.services.airplay_bridge.timed_lab_control import timed_control_request
from basswiesn.app.services.airplay_bridge.timed_lab_owner import State
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TimedOutputPhase
from tools.prepare_timed_airplay_lab import load_private_lab_config, parse_owned_lab


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    for mode in ("verify", "probe", "verify-control", "arm"):
        option = sub.add_parser(mode)
        option.add_argument("--scope", type=Path, required=True)
        option.add_argument("--lease-address", required=True)
    for mode in ("verify-control", "arm"):
        control = sub.choices[mode]
        control.add_argument("--control", type=Path, required=True)
        control.add_argument("--owner-digest", required=True)
    arm = sub.choices["arm"]
    sub.choices["probe"].add_argument("--initial-volumes", action="store_true",
                                      help="private host pipe only: verified room levels for the initial AirPlay offer")
    arm.add_argument("--trial-held-station", action="store_true",
                     help="LAB: resolve each held zero-only endpoint separately; pairs require a pair profile")
    arm.add_argument("--trial-joint-start", action="store_true",
                     help="LAB: simultaneous start of two explicitly selected held rooms only")
    arm.add_argument("--trial-radio-volume", action="store_true",
                     help="LAB: preserve current levels, allow subsequent slider changes on the matching backend")
    buffering = arm.add_mutually_exclusive_group()
    buffering.add_argument("--trial-pair-realtime", action="store_true",
                           help="LAB: request the normal realtime buffer on a joint held pair")
    buffering.add_argument("--trial-pair-buffer", action="store_true",
                           help="LAB: request non-realtime buffering on exactly two independent radios")
    buffering.add_argument("--trial-nonrealtime", action="store_true",
                     help="one-room LAB comparison: request a non-realtime BMX buffer profile")
    arm.add_argument("--confirm", choices=("EXPLICIT_TIMED_RADIO_TRIAL",), required=True)
    for mode in ("probe", "arm"):
        volume = sub.choices[mode].add_mutually_exclusive_group()
        volume.add_argument("--preserve-existing-levels", dest="volume_policy", action="store_const",
                            const="live", help="use each radio's current level (default)")
        volume.add_argument("--quiet-test", dest="volume_policy", action="store_const", const="quiet",
                            help="use the configured quiet-test level instead of current radio levels")
        volume.add_argument("--preserve-volume", type=int, choices=range(1, 6),
                            help="legacy mode: require a specific master test level")
    return root


async def run(args: argparse.Namespace) -> int:
    pilot, _, plan = parse_owned_lab(load_private_lab_config(args.scope), lease_address=args.lease_address)
    if args.command == "verify":
        report = check_only(pilot)
        print(json.dumps({"status": report["status"], "radio_transport_opened": False,
                          "deployment_digest": plan.deployment_digest}, sort_keys=True))
        return 0
    if args.command == "probe":
        from basswiesn.app.services.airplay_bridge.timed_lab_preflight import (
            TimedPreflightRejected, verify_live_timed_targets,
        )

        if args.initial_volumes and (args.preserve_volume is not None or args.volume_policy == "quiet"):
            raise ValueError("AIRPLAY_TIMED_INITIAL_LEVEL_POLICY")
        probe_engine = database(pilot, readonly=True)
        try:
            try:
                checked = await verify_live_timed_targets(
                    pilot, sessionmaker(bind=probe_engine, expire_on_commit=False),
                    preserve_targets=frozenset({pilot.master}) if args.preserve_volume is not None else frozenset(),
                )
            finally:
                probe_engine.dispose()
        except TimedPreflightRejected as exc:
            if not args.initial_volumes:
                raise
            print(json.dumps({"status": "PREFLIGHT_REJECTED", "error_code": exc.code,
                              "radio_writes": 0}, sort_keys=True))
            return 1
        if args.initial_volumes:
            # The host captures this one private pipe. It is not a progress
            # report, a staging volume, or authorization to change a device.
            if set(checked) != {device.device_id for device in pilot.devices}:
                raise ValueError("AIRPLAY_TIMED_INITIAL_LEVEL_SCOPE")
            levels = {key: item.current_volume for key, item in checked.items()}
            if any(type(value) is not int or not 0 <= value <= 100 for value in levels.values()):
                raise ValueError("AIRPLAY_TIMED_INITIAL_LEVEL_RANGE")
            print(json.dumps(levels, sort_keys=True))
            return 0
        # Report an observation, not the provisional silent staging level.
        observed = checked[pilot.master].current_volume
        if args.preserve_volume is not None and args.preserve_volume != observed:
            raise ValueError("AIRPLAY_TIMED_PREFLIGHT_PRESERVE_LEVEL_CHANGED")
        print(json.dumps({"status": "RADIO_READBACK_VERIFIED", "target_count": len(checked),
                          "master_volume": observed, "radio_writes": 0},
                         sort_keys=True))
        return 0
    if os.geteuid() != 10001 or not re.fullmatch(r"[a-f0-9]{64}", args.owner_digest):
        raise ValueError("AIRPLAY_TIMED_EXACT_OWNER_REQUIRED")
    from basswiesn.app.services.airplay_bridge.timed_lab_app import TimedLabApp

    async def exchange(message: Mapping[str, object]) -> dict[str, object]:
        return await asyncio.to_thread(
            timed_control_request, args.control, uid=10001,
            deployment_digest=plan.deployment_digest, request=message,
        )

    for target in plan.targets:
        ready = State.decode(await exchange({"instance": target.instance_id, "owner": args.owner_digest,
                                             "operation": "status"}))
        if ready.phase is not TimedOutputPhase.WAITING or ready.active_generation is not None:
            raise ValueError("AIRPLAY_TIMED_FRESH_INACTIVE_RECEIVER_REQUIRED")
    if args.command == "verify-control":
        print('{"status":"CONTROL_VERIFIED_SILENT","radio_writes":0}')
        return 0
    pinned_volume = args.preserve_volume
    preserved = {pilot.master: pinned_volume} if pinned_volume is not None else {}
    preserve_current_levels = args.volume_policy != "quiet" and pinned_volume is None
    engine = database(pilot, readonly=False)
    try:
        owner = TimedLabApp(pilot, sessionmaker(bind=engine, expire_on_commit=False), plan=plan,
                            exchange=exchange, owner_digest=args.owner_digest,
                            preserve_volumes=preserved, preserve_current_levels=preserve_current_levels,
                            trial_nonrealtime=args.trial_nonrealtime, trial_pair_buffer=args.trial_pair_buffer,
                            trial_pair_realtime=args.trial_pair_realtime,
                            trial_radio_volume=args.trial_radio_volume, trial_held_station=args.trial_held_station,
                            trial_joint_start=args.trial_joint_start)
        result = await owner.run()
        print(json.dumps(result, sort_keys=True))
        return 0 if result.get("status") == "FINISHED" else 1
    finally:
        engine.dispose()


def main() -> int:
    try:
        return asyncio.run(run(parser().parse_args()))
    except Exception as exc:
        print(json.dumps({"status": "REJECTED", **safe_error(exc)}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
