#!/usr/bin/python3
"""Separate receiver-only checks from the explicitly armed radio trial."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Address, ip_address
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import stat
import subprocess
import sys
import time
from typing import Any

from pilot_dhcp import read_root_json, root_path
from timed_lab_observation import READ_ARGS, ObservationPlan, ObservationSnapshot
from timed_rearm import Observation, SeriesInventory, TimedRearmSupervisor, TrialSeal
from timed_namespace import (
    DOCKER, ENV, NFT, RUNTIME_IMAGE, UID, TimedNamespaceOwner, _validate_runtime_receipt,
    main as owner_main,
)


class _SnapshotReplaced(ValueError):
    """The app replaced an open progress snapshot before we could read it."""


def _read_material(path: Path, *, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if info.st_nlink == 0:
            raise _SnapshotReplaced("unlinked receiver material")
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != UID or info.st_gid != UID
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_size > limit):
            raise ValueError("unowned receiver material")
        value = handle.read(limit + 1)
    if not value or len(value) > limit:
        raise ValueError("receiver material size")
    return value


def material_stager(
    candidate: Path, scope: Path, image_id: str,
    *, level_probe: Callable[[TimedNamespaceOwner, str], dict[str, int]] | None = None,
) -> Callable[[TimedNamespaceOwner, Mapping[str, Any]], None]:
    if not RUNTIME_IMAGE.fullmatch(image_id):
        raise ValueError("exact local planning image required")
    if (not re.fullmatch(r"/opt/[a-zA-Z0-9/_-]+", str(candidate))
            or not re.fullmatch(r"/run/[a-zA-Z0-9/_-]+/scope\.json", str(scope))
            or candidate.resolve(strict=True) != candidate or scope.resolve(strict=True) != scope):
        raise ValueError("invalid private staging paths")
    root_path(candidate, directory=True)
    root_path(candidate / "tools" / "prepare_timed_airplay_lab.py")
    directory = scope.parent.lstat()
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != UID or directory.st_gid != UID
            or stat.S_IMODE(directory.st_mode) != 0o700):
        raise ValueError("private scope directory required")
    _read_material(scope, limit=64_000)

    def stage(owner: TimedNamespaceOwner, lease: Mapping[str, Any]) -> None:
        # Only an explicitly armed level trial can request these readbacks.
        # Never pass them in argv, the persistent scope or a progress report.
        levels = level_probe(owner, lease["address"]) if level_probe is not None else None
        destination = owner.run_dir / "material"
        destination.mkdir(mode=0o700)
        os.chown(destination, UID, UID)
        result = subprocess.run([
            DOCKER, "run", "--pull=never", "--rm", *(["-i"] if levels is not None else []),
            "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--no-healthcheck",
            "--user", f"{UID}:{UID}", "--workdir", "/app", "--pids-limit", "32", "--env", "PYTHONPATH=/candidate",
            "--memory", "256m", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001",
            "--mount", f"type=bind,src={candidate},dst=/candidate,readonly",
            "--mount", f"type=bind,src={scope},dst=/run/lab-scope.json,readonly",
            "--mount", f"type=bind,src={destination},dst=/run/material",
            "--entrypoint", "python", image_id, "-P", "-B", "-m", "tools.prepare_timed_airplay_lab",
            "--scope", "/run/lab-scope.json", "--lease-address", lease["address"],
            "--material-dir", "/run/material",
            *(["--initial-volumes-stdin"] if levels is not None else []),
        ], check=False, capture_output=True, timeout=16, env=ENV,
            input=json.dumps(levels).encode("ascii") if levels is not None else None)
        if (result.returncode != 0 or len(result.stdout) > 1024
                or json.loads(result.stdout) != {"status": "MATERIAL_PREPARED_NO_NETWORK_AUTHORITY"}):
            raise RuntimeError("network-disabled planner rejected the private scope")
        manifest_bytes = _read_material(destination / "activation.json", limit=262_144)
        manifest = json.loads(manifest_bytes)
        receivers = manifest.get("receivers")
        if not isinstance(receivers, list) or not 1 <= len(receivers) <= 2:
            raise ValueError("receiver scope is not bounded")
        if levels is not None:
            offered = {item["target"]["device_id"]: item["initial_volume"] for item in receivers}
            if (len(offered) != len(receivers) or offered != levels
                    or any(type(value) is not int for value in offered.values())):
                raise ValueError("initial volumes do not match selected radios")
        elif any("initial_volume" in item for item in receivers):
            raise ValueError("unsolicited initial volume")
        config_names: set[str] = set()
        for item in receivers:
            path = Path(item["config_path"])
            if (path.parent != Path("/run/basswiesn-ap2-config")
                    or not re.fullmatch(r"[a-zA-Z0-9_-]{1,63}\.conf", path.name)
                    or path.name in config_names):
                raise ValueError("receiver config leaves scope")
            config_names.add(path.name)
        if {path.name for path in destination.iterdir()} != config_names | {"activation.json"}:
            raise ValueError("unexpected receiver material")
        attestation = owner.network_attestation(manifest["deployment_digest"])
        if manifest.get("namespace_address") != attestation["address"]:
            raise ValueError("lease differs from staged receivers")

        def copy(name: str, data: bytes) -> None:
            fd = os.open(owner.config_dir / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as handle:
                os.fchown(handle.fileno(), UID, UID)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())

        for name in sorted(config_names):
            copy(name, _read_material(destination / name, limit=24_000))
        copy("network-lease.json", json.dumps(attestation, sort_keys=True).encode("ascii") + b"\n")
        copy("activation.json", manifest_bytes)

    return stage


_PROTECTED_IPS = ("PROTECTED_DEVICE_IPS", "BASSWIESN_PROTECTED_DEVICE_IPS")
_PROTECTED_IDS = ("PROTECTED_DEVICE_IDS", "BASSWIESN_PROTECTED_DEVICE_IDS")
_POLICY_KEYS = _PROTECTED_IPS + _PROTECTED_IDS
_DEVICE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}")


def _installed_policy(environment: object) -> tuple[frozenset[str], frozenset[str]]:
    """Keep only denial lists. Never forward the predecessor's whole environment."""
    if not isinstance(environment, list) or not all(isinstance(row, str) for row in environment):
        raise ValueError("installed protection policy unavailable")
    seen: set[str] = set()
    ips: set[str] = set()
    ids: set[str] = set()
    for row in environment:
        key, sep, value = row.partition("=")
        if key not in _POLICY_KEYS:
            continue
        if not sep or key in seen or len(value) > 16_384 or not value.isprintable():
            raise ValueError("ambiguous installed protection policy")
        seen.add(key)
        if not value.strip():
            continue
        # Some installations concatenate an empty legacy list, a comma and
        # the prefixed list. Accept that shape only with an exact second
        # copy; missing, different or malformed denials must still abort.
        if (key in ("PROTECTED_DEVICE_IPS", "PROTECTED_DEVICE_IDS")
                and value.startswith(",") and value[1:].strip()
                and f"BASSWIESN_{key}={value[1:]}" in environment):
            value = value[1:]
        # Either alias may take precedence in an image. Shadowed denials
        # must never become implicit permissions in a separate trial.
        for token in value.split(","):
            item = token.strip()
            if key in _PROTECTED_IDS:
                if not _DEVICE_ID.fullmatch(item):
                    raise ValueError("invalid installed identity policy")
                ids.add(item.upper())
            else:
                try:
                    if "%" in item:
                        raise ValueError
                    address = ip_address(item)
                except ValueError:
                    raise ValueError("invalid installed address policy") from None
                if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
                    address = address.ipv4_mapped
                ips.add(str(address))
    return frozenset(ips), frozenset(ids)


@dataclass(frozen=True, repr=False)
class _InstalledApp:
    directory: Path
    container_id: str
    protected_ips: frozenset[str]
    protected_ids: frozenset[str]

    def app_env(self, owner: TimedNamespaceOwner) -> dict[str, str]:
        # --env NAME reads only the named variables from the Docker CLI's
        # bounded environment. No private device list in argv or receipts.
        ips = ",".join(sorted(self.protected_ips.union(owner.cfg["protected_ips"])))
        ids = ",".join(sorted(self.protected_ids))
        return {**ENV, **dict.fromkeys(_PROTECTED_IPS, ips), **dict.fromkeys(_PROTECTED_IDS, ids)}

    def checked_targets(self, owner: TimedNamespaceOwner, scope: Path) -> dict[str, str]:
        # The namespace must already exclude these addresses at DHCP time.
        # Do not silently rewrite the owner's reviewed firewall or grants.
        network = IPv4Network(owner.cfg["network"])
        if any(ip_address(ip) in network and ip not in owner.cfg["protected_ips"] for ip in self.protected_ips):
            raise ValueError("incomplete protected lease inventory")
        raw = json.loads(_read_material(scope, limit=64_000))
        devices = raw["pilot"]["devices"]
        if not isinstance(devices, list) or not 1 <= len(devices) <= 2:
            raise ValueError("invalid guarded target inventory")
        targets = {row["device_id"]: row["ip_address"] for row in devices}
        if (len(targets) != len(devices) or len(set(targets.values())) != len(devices)
                or set(targets.values()) != set(owner.cfg["provider_ports"])
                or set(targets) != set(raw["receivers"])
                or any(not _DEVICE_ID.fullmatch(key) or key.upper() in self.protected_ids for key in targets)):
            raise ValueError("installed policy or guarded target mismatch")
        return targets


def _production_data(image_id: str) -> _InstalledApp:
    result = subprocess.run([DOCKER, "container", "inspect", "basswiesn-release-basswiesn-1"],
                            capture_output=True, check=True, timeout=5, env=ENV)
    containers = json.loads(result.stdout)
    if (len(containers) != 1 or containers[0].get("Image") != image_id
            or containers[0]["State"]["Running"] is not True
            or not re.fullmatch(r"[a-f0-9]{64}", containers[0].get("Id", ""))):
        raise ValueError("exact local BASSWIESN predecessor is required")
    mounts = [row for row in containers[0]["Mounts"] if row["Destination"] == "/app/data"]
    if len(mounts) != 1 or mounts[0]["Type"] != "bind":
        raise ValueError("exact installed data mount required")
    data = Path(mounts[0]["Source"])
    if (not data.is_absolute() or data.is_symlink() or data.resolve(strict=True) != data
            or not data.joinpath("basswiesn.db").is_file() or "," in str(data)):
        raise ValueError("invalid installed data mount")
    ips, ids = _installed_policy(containers[0].get("Config", {}).get("Env"))
    return _InstalledApp(data, containers[0]["Id"], ips, ids)


class _InitialProbeRejected(ValueError):
    """Only raised on an exact rejection packet from the read-only subprocess."""


# The host cannot import or trust the candidate app. Accept canonical packets
# only; in particular, false is not zero, and extra fields are never forwarded.
_PROBE_REJECTIONS = {
    (json.dumps({"status": "PREFLIGHT_REJECTED", "error_code": code,
                 "radio_writes": 0}, sort_keys=True) + "\n").encode("ascii"): code
    for code in ("AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY", "AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDBY",
                 "AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDALONE", "AIRPLAY_TIMED_PREFLIGHT_REQUIRES_UNMUTED")
}


def _read_initial_volumes(owner: TimedNamespaceOwner, args: argparse.Namespace, address: str) -> dict[str, int]:
    if (args.confirm != "EXPLICIT_TIMED_RADIO_TRIAL" or args.verify_guarded or not args.trial_radio_volume
            or args.quiet_test or args.preserve_volume is not None):
        raise ValueError("initial volume probe requires an explicit current-level trial")
    installed = _production_data(args.planner_image)
    selected = installed.checked_targets(owner, args.scope)
    locks = installed.directory / "device-locks"
    if not locks.is_dir() or locks.resolve() != locks:
        raise ValueError("private device locks required")
    # Keep SQLite and the scope read-only. Only the existing cooperative
    # device locks need a writable share for this short, read-only probe.
    command = [
        DOCKER, "run", "--pull=never", "--rm", "--init", "--network", "host", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--no-healthcheck",
        "--log-driver", "none", "--user", f"{UID}:{UID}", "--workdir", "/app",
        "--pids-limit", "32", "--memory", "256m",
        "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001",
        "--env", "PYTHONPATH=/candidate", "--env", f"BASSWIESN_LAN_HOST={owner.cfg['host_ip']}",
        *(part for key in _POLICY_KEYS for part in ("--env", key)),
        "--mount", f"type=bind,src={args.candidate},dst=/candidate,readonly",
        "--mount", f"type=bind,src={args.scope.parent},dst=/run/trial,readonly",
        "--mount", f"type=bind,src={installed.directory},dst=/app/data,readonly",
        "--mount", f"type=bind,src={locks},dst=/app/data/device-locks",
        "--entrypoint", "python", args.planner_image, "-P", "-B", "-m", "tools.run_timed_airplay_app",
        "probe", "--scope", "/run/trial/scope.json", "--lease-address", address, "--initial-volumes",
    ]
    try:
        result = subprocess.run(command, check=True, capture_output=True, timeout=20, env=installed.app_env(owner))
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 1 and exc.stderr == b"" and exc.stdout in _PROBE_REJECTIONS:
            raise _InitialProbeRejected(_PROBE_REJECTIONS[exc.stdout]) from None
        raise
    if not 0 < len(result.stdout) <= 1024:
        raise ValueError("invalid level readback size")
    levels = json.loads(result.stdout)
    if (type(levels) is not dict or set(levels) != set(selected)
            or any(type(value) is not int or not 0 <= value <= 100 for value in levels.values())
            or result.stdout != (json.dumps(levels, sort_keys=True) + "\n").encode("ascii")):
        raise ValueError("unverified initial levels")
    return levels


def _joint_profile(args: argparse.Namespace) -> bool:
    joint = getattr(args, "trial_joint_start", False)
    short_pair = getattr(args, "trial_pair_buffer", False)
    if getattr(args, "trial_pair_realtime", False) and (not joint or short_pair):
        raise ValueError("realtime comparison requires joint start")
    if joint and (not args.trial_held_station or args.trial_nonrealtime):
        raise ValueError("joint start requires held pair")
    return bool(joint or short_pair)


def _app_command(owner: TimedNamespaceOwner, args: argparse.Namespace, data: Path,
                 digest: str, lease_address: str) -> list[str]:
    if not args.verify_guarded and args.confirm != "EXPLICIT_TIMED_RADIO_TRIAL":
        raise ValueError("explicit guarded trial confirmation required")
    name = f"bw-ap2-app-{owner.cfg['trial_id']}"
    command = "verify-control" if args.verify_guarded else "arm"
    if args.preserve_volume is not None:
        levels = ["--preserve-volume", str(args.preserve_volume)]
    else:
        # Never turn a probe's volume into an implicit command. The app
        # captures each room's actual level only under its own device lock.
        levels = ["--quiet-test" if args.quiet_test else "--preserve-existing-levels"]
    if not args.verify_guarded and args.trial_nonrealtime:
        levels.append("--trial-nonrealtime")
    if not args.verify_guarded and getattr(args, "trial_pair_buffer", False):
        if args.quiet_test or args.preserve_volume is not None:
            raise ValueError("pair comparison requires preserved current levels")
        levels.append("--trial-pair-buffer")
    if not args.verify_guarded and getattr(args, "trial_radio_volume", False):
        if args.quiet_test or args.preserve_volume is not None:
            raise ValueError("radio slider trial requires preserved current levels")
        levels.append("--trial-radio-volume")
    if getattr(args, "trial_held_station", False):
        if args.verify_guarded or not args.trial_radio_volume or args.quiet_test or args.preserve_volume is not None:
            raise ValueError("held station trial requires explicit live levels")
        levels.append("--trial-held-station")
    _joint_profile(args)
    if getattr(args, "trial_joint_start", False):
        if not args.trial_pair_buffer:
            levels.append("--trial-pair-realtime")
        levels.append("--trial-joint-start")
    return [DOCKER, "run", "--pull=never", "--rm", "--init", "--network",
            "none" if args.verify_guarded else "host", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--no-healthcheck",
            "--log-driver", "none", "--name", name, "--user", f"{UID}:{UID}",
            "--workdir", "/app", "--pids-limit", "64", "--memory", "384m",
            "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001",
            "--env", "PYTHONPATH=/candidate", "--env", f"BASSWIESN_LAN_HOST={owner.cfg['host_ip']}",
            *(part for key in _POLICY_KEYS for part in ("--env", key)),
            "--mount", f"type=bind,src={args.candidate},dst=/candidate,readonly",
            "--mount", f"type=bind,src={args.scope.parent},dst=/run/trial" + (",readonly" if args.verify_guarded else ""),
            "--mount", f"type=bind,src={owner.control_dir},dst=/run/control,readonly",
            "--mount", f"type=bind,src={data},dst=/app/data" + (",readonly" if args.verify_guarded else ""),
            "--entrypoint", "python", args.planner_image, "-P", "-B", "-m", "tools.run_timed_airplay_app",
            command, "--scope", "/run/trial/scope.json", "--lease-address", lease_address,
            "--control", "/run/control/output-control.sock", "--owner-digest", digest,
            *([] if args.verify_guarded else [*levels, "--confirm", args.confirm])]


def _read_edges(owner: TimedNamespaceOwner, plan: ObservationPlan) -> ObservationSnapshot:
    return plan.parse(owner.call([*owner._namespace(), NFT, *READ_ARGS]).stdout)


def _start_edges(owner: TimedNamespaceOwner) -> tuple[ObservationPlan, ObservationSnapshot]:
    bundle = owner.activation_bundle
    if bundle is None:
        raise ValueError("exact active receiver bundle required")
    owner.assert_lease_current()
    plan = ObservationPlan(
        bundle["namespace_address"], tuple(item["receiver"]["port"] for item in bundle["receivers"]),
        tuple(owner.cfg["receiver"]["deny_ips"]),
    )
    owner.call([*owner._namespace(), NFT, "-f", "-"], input=plan.rules().encode("ascii"))
    return plan, _read_edges(owner, plan)


@dataclass(frozen=True)
class _SeriesStep:
    supervisor: TimedRearmSupervisor
    installed: _InstalledApp
    seal: TrialSeal

    def check(self, data: _InstalledApp, scope: Path) -> None:
        if self.installed != data:
            raise ValueError("installed context changed between trials")
        self.seal.check(_read_material(scope, limit=64_000))


def arm(owner: TimedNamespaceOwner, args: argparse.Namespace,
        stage: Callable[[TimedNamespaceOwner, Mapping[str, Any]], None], *,
        series: _SeriesStep | None = None) -> int:
    """Activate only for the explicit, bounded human hearing test; never auto-run."""
    verification_only = args.verify_guarded
    if ((not verification_only and args.confirm != "EXPLICIT_TIMED_RADIO_TRIAL")
            or (not verification_only and getattr(args, "trial_radio_volume", False)
                and (args.quiet_test or args.preserve_volume is not None))
            or (args.preserve_volume is not None and args.preserve_volume not in range(1, 6))
            or not owner.cfg["provider_ports"] or owner.cfg["lifetime_seconds"] < (100 if verification_only else 360)
            or {item.name for item in args.scope.parent.iterdir()} != {"scope.json"}):
        raise ValueError("explicit guarded trial and rollback time required")
    data = _production_data(args.planner_image)
    if series is not None:
        if verification_only or series.supervisor.review().state != "AWAITING_CONFIRMATION":
            raise ValueError("series not available")
        series.check(data, args.scope)
    selected = data.checked_targets(owner, args.scope)
    pair = _joint_profile(args)
    if getattr(args, "trial_held_station", False):
        # Refuse a mismatched scope before DHCP, even if the app would later
        # reject it. A pair still needs separate, live holds for both radios.
        if (verification_only or not args.trial_radio_volume or len(selected) != (2 if pair else 1)
                or (pair and args.trial_nonrealtime)):
            raise ValueError("held station requires the matching live room profile")
    result: dict[str, object] = {"status": "TRIAL_FAILED", "audible_audio_verified": False}
    interrupted = False
    edges: tuple[ObservationPlan, ObservationSnapshot] | None = None
    observation: Observation | None = None
    teardown = ExitStack()
    stage_name = "BIND_LEASE"

    def interrupt(_signum: int, _frame: object) -> None:
        nonlocal interrupted
        interrupted = True

    previous = {sig: signal.signal(sig, interrupt) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    try:
        lease = owner.setup()
        stage_name = "STAGE_RUNTIME"
        if interrupted:
            raise RuntimeError("trial aborted")
        if series is not None:
            series.check(_production_data(args.planner_image), args.scope)
        try:
            stage(owner, lease)
        except _InitialProbeRejected as exc:
            # No receiver or radio owner was started. This still fails the
            # trial and must pass host cleanup before the caller can retry.
            if (not verification_only and args.trial_radio_volume and not interrupted
                    and str(exc) in _PROBE_REJECTIONS.values()):
                result.update(error_code=str(exc), radio_writes=0)
            raise
        sidecar = owner.launch(guarded_output=True)
        stage_name = "VERIFY_RUNTIME_READY"
        limit = time.monotonic() + 38
        digest: str | None = None
        while not interrupted and time.monotonic() < limit and sidecar.poll() is None:
            readback = owner.runtime_receipt()
            if (readback is not None and readback.get("state") == "READY"
                    and owner.activation_bundle is not None and owner.netns is not None):
                digest = _validate_runtime_receipt(readback, owner.activation_bundle, owner.netns, state="READY")
                break
            time.sleep(.2)
        if digest is None or interrupted:
            raise RuntimeError("guarded runtime not ready")
        stage_name = "VERIFY_INSTALLED_POLICY"
        bundle = owner.activation_bundle
        if (_production_data(args.planner_image) != data or bundle is None
                or {item["target"]["device_id"]: item["target"]["radio_ip"]
                    for item in bundle["receivers"]} != selected):
            raise ValueError("installed policy or guarded targets changed")
        owner.assert_lease_current()
        if args.observe_network:
            stage_name = "VERIFY_PAYLOAD_FREE_NETWORK_COUNTERS"
            edges = _start_edges(owner)
        if verification_only:
            stage_name = "VERIFY_PRIVATE_SILENT_CONTROL"
            checked = subprocess.run(_app_command(owner, args, data.directory, digest, lease["address"]),
                                     capture_output=True, timeout=16, check=True, env=data.app_env(owner))
            if json.loads(checked.stdout) != {"status": "CONTROL_VERIFIED_SILENT", "radio_writes": 0}:
                raise RuntimeError("guarded signal preflight rejected")
            stopped = owner.stop_activation()
            terminal = owner.runtime_receipt()
            if not stopped or terminal is None or owner.activation_bundle is None or owner.netns is None:
                raise RuntimeError("guarded receiver teardown not established")
            _validate_runtime_receipt(terminal, owner.activation_bundle, owner.netns,
                                      state="STOPPED", owner_digest=digest)
            result.update(status="GUARDED_CONTROL_VERIFIED", radio_writes=0)
        elif owner.deadline is None or owner.deadline - time.monotonic() < 290:
            raise RuntimeError("insufficient owner lifetime to restore safely")
        if not verification_only:
            if series is not None:
                stage_name = "BIND_FRESH_SESSION"
                series.check(data, args.scope)
                series.seal.check_bundle(bundle)
                assert readback is not None
                observation = teardown.enter_context(series.supervisor.watch(
                    owner, ready=readback, controller_nonce=series.seal.nonce, confirm=args.confirm,
                ))
            if interrupted:
                raise RuntimeError("trial aborted")
            stage_name = "WAITING_FOR_APPLE"
            if observation is None:
                result = _run_guarded_app(owner, args, data, digest, lease["address"], lambda: interrupted)
            else:
                result = _run_guarded_app(owner, args, data, digest, lease["address"], lambda: interrupted,
                                          observation=observation, trial_tag=series.seal.tag if series else None)
    except Exception as exc:
        result.update(stage=stage_name, reason="PREFLIGHT_REJECTED" if "error_code" in result else type(exc).__name__)
        if not verification_only and stage_name == "WAITING_FOR_APPLE":
            result["restore"] = "MANUAL_REQUIRED"
    finally:
        if edges is not None:
            try:
                plan, baseline = edges
                result["network_edges"] = plan.receipt(baseline, _read_edges(owner, plan))
            except Exception as exc:
                result["network_observation_error"] = type(exc).__name__
        try:
            if observation is None:
                clean = owner.cleanup()
            else:
                # Only an entered context owns teardown. Capture packet
                # counters first; the namespace disappears during close().
                teardown.close()
                clean = observation.retired
            result["cleanup"] = "VERIFIED" if clean else "MANUAL_REQUIRED"
        except Exception:
            result["cleanup"] = "MANUAL_REQUIRED"
        finally:
            for sig, old in previous.items():
                signal.signal(sig, old)
    if series is not None:
        review = series.supervisor.review()
        result["series"] = {"attempt": review.attempts, "state": review.state, "reason": review.reason}
        if interrupted or review.reason != "NATIVE_END":
            result["status"] = "SERIES_STOPPED"
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if (result["status"] in {"TRIAL_FINISHED", "GUARDED_CONTROL_VERIFIED"}
                 and result["cleanup"] == "VERIFIED") else 1


_MILESTONES = ("held", "radio_prepared", "silent_pull_verified", "radio_readback_verified", "output_released")
_STAGES = ("WAITING_FOR_PRODUCER", "HOLDING_OUTPUT", "PREPARING_RADIO", "WAITING_FOR_SILENT_PULL",
           "VERIFYING_RADIO", "RELEASING_AUDIO", "STREAMING")
_CLOSE_CODES = ("OWNER_LEASE_EXPIRED", "PRODUCER_GENERATION_ENDED", "PRODUCER_END_RECEIVED",
                "PROVIDER_FAILED", "RUNTIME_STOPPED", "APSERVER_DISCONNECTED",
                "APSERVER_BUFFER_FULL", "PRODUCER_BUFFER_FULL",
                "APSERVER_QUEUE_CHANGED_DURING_PULL", "APSERVER_SEND_TIMEOUT",
                "APSERVER_PULL_TIMEOUT", "CONTROL_RENEW_REJECTED")
_XML_PHASES = ("PREPARING_RADIO", "VERIFYING_RADIO", "STREAMING", "CLOSING")
_XML_ROUTES = ("GET_INFO", "GET_SOURCES", "GET_NOW_PLAYING", "GET_PRESETS", "GET_VOLUME",
               "GET_ZONE", "GET_STANDBY", "POST_VOLUME", "POST_KEY", "POST_SELECT")


def _xml_latency_ms(value: object) -> dict[str, dict[str, dict[str, int]]]:
    # This optional evidence never authorizes a transition or overrides the
    # cleanup result. Reconstruct only bounded counters under host-owned labels.
    result: dict[str, dict[str, dict[str, int]]] = {}
    if not isinstance(value, dict):
        return result
    for phase in _XML_PHASES:
        routes = value.get(phase)
        if not isinstance(routes, dict):
            continue
        for route in _XML_ROUTES:
            row = routes.get(route)
            if not isinstance(row, dict):
                continue
            fields = ("calls", "raised", "total", "max")
            if not all(type(row.get(field)) is int for field in fields):
                continue
            calls, raised, total, peak = (row[field] for field in fields)
            if (1 <= calls <= 10_000 and 0 <= raised <= calls and 0 <= peak <= total <= 700_000
                    and total < (peak + 1) * calls):
                result.setdefault(phase, {})[route] = {field: row[field] for field in fields}
    return result


def _level_observation(raw: object, released: bool) -> dict[str, object]:
    # Only bounded counters may leave the app. No levels, titles, IDs
    # or callbacks from the private control socket belong in host logs.
    keys: tuple[str, ...] = ("verified_level_changes", "superseded_before_write", "manual_rebases",
                             "stream_mutes", "stream_resumes")
    if type(raw) is dict:
        optional = ("expired_before_write", "expired_before_resume", "slider_floor_events",
                    "feedback_attempts", "feedback_queued", "feedback_matches", "feedback_references")
        keys += tuple(key for key in optional if key in raw)
    if (not released or type(raw) is not dict or type(raw.get("slider_observed")) is not bool
            or any(type(raw.get(k)) is not int or not 0 <= raw[k] <= 10_000 for k in keys)
            or (not raw["slider_observed"] and any(raw[k] for k in keys))):
        return {}
    return {"volume_control": {key: raw[key] for key in ("slider_observed", *keys)}}


def _room_observation(item: dict[str, Any], index: int) -> dict[str, object]:
    # This crosses from the app into the host transcript. Never copy free
    # text, addresses, identifiers, private paths or raw exception messages.
    times = item.get("since_producer_ms", {})
    if not isinstance(times, dict):
        raise ValueError("invalid trial timeline")
    ticks: dict[str, int] = {}
    previous = 0
    for key in _MILESTONES:
        if key not in times:
            break
        tick = times[key]
        if type(tick) is not int or not previous <= tick <= 600_000:
            raise ValueError("invalid trial milestone")
        previous = ticks[key] = tick
    if any(key in times and key not in ticks for key in _MILESTONES):
        raise ValueError("missing trial milestone")
    wait = item.get("producer_wait_ms")
    if wait is not None and (type(wait) is not int or not 0 <= wait <= 90_000):
        raise ValueError("invalid producer wait")
    seen = item.get("producer_seen") is True
    verified = item.get("radio_readback_verified") is True
    released = item.get("timed_output_released") is True
    if (released and not verified or verified and not seen or not seen and (ticks or wait is not None)
            or verified and item.get("restore") == "NO_RADIO_WRITE_ATTEMPTED"
            or released != ("output_released" in ticks) or verified != ("radio_readback_verified" in ticks)):
        raise ValueError("inconsistent trial outcome")
    stage = item.get("trial_stage")
    reason = item.get("terminal_cause")
    band, frames = item.get("startup_pcm_band"), item.get("startup_pcm_frames")
    if (not released or type(frames) is not int or not 1 <= frames <= 3 * 44100
            or not isinstance(band, str) or band not in {
                "SILENCE_OR_DITHER", "BELOW_M60_DBFS", "M60_TO_M36_DBFS",
                "M36_TO_M18_DBFS", "M18_TO_M6_DBFS", "AT_LEAST_M6_DBFS",
            }):
        band, frames = None, 0
    first = item.get("first_pcm_sent_ms")
    signal = item.get("first_signal_sent_ms")
    if not released or type(first) is not int or not 0 <= first <= 600_000:
        first = signal = None
    elif type(signal) is not int or not first <= signal <= 600_000:
        signal = None
    timeouts = item.get("startup_status_timeouts")
    return {"room": index, "producer_seen": seen, "producer_wait_ms": wait, "since_producer_ms": ticks,
            **({"startup_status_timeouts": timeouts} if type(timeouts) is int and timeouts in (1, 2) else {}),
            "first_pcm_sent_ms": first, "first_signal_sent_ms": signal,
            "startup_pcm_band": band, "startup_pcm_frames": frames,
            "radio_readback_verified": verified, "timed_output_released": released,
            "stage": stage if stage in _STAGES else "UNKNOWN",
            "close_reason": reason if reason in _CLOSE_CODES else None,
            "display_projected": item.get("display_projected") is True,
            "display_degraded": item.get("display_degraded") is True,
            **_level_observation(item.get("volume_control"), released),
            "physical_display_verified": False, "audible_audio_verified": False}


def _progress_report(status: Mapping[str, Any], bundle: Mapping[str, Any] | None) -> dict[str, object] | None:
    """Snapshot of the same deployment, not authority to start, renew or restore."""
    snapshot = status.get("progress")
    if status.get("status") != "WAITING_FOR_APPLE" or snapshot is None:
        return None
    if (bundle is None or not isinstance(snapshot, dict)
            or not isinstance(bundle.get("deployment_digest"), str)
            or status.get("deployment_digest") != bundle["deployment_digest"]):
        raise ValueError("unbound progress")
    planned = [receiver["target"]["device_id"] for receiver in bundle["receivers"]]
    if (not 1 <= len(planned) <= 2 or len(snapshot) != len(planned) or set(snapshot) != set(planned)):
        raise ValueError("progress target mismatch")
    rooms = []
    for i, key in enumerate(planned, 1):
        item = snapshot[key]
        if not isinstance(item, dict):
            raise ValueError("invalid room progress")
        observed = _room_observation(item, i)
        if item.get("trial_stage") in ("CLOSING", "ENDED"):
            observed["stage"] = item["trial_stage"]
        rooms.append(observed)
    return {"status": "TRIAL_PROGRESS", "rooms": rooms, "audible_audio_verified": False}


def _waiting_report(status: Mapping[str, Any], bundle: Mapping[str, Any] | None, *,
                    now_ns: int, owner_deadline: float) -> dict[str, object]:
    # Container and host share the same Linux monotonic clock. The user's
    # selection window is not the lifetime of the outer namespace.
    waiting = status.get("waiting_since_monotonic_ns")
    window = status.get("producer_window_seconds")
    lifetime = status.get("lifetime_seconds")
    if (bundle is None or status.get("deployment_digest") != bundle.get("deployment_digest")
            or not isinstance(status.get("deployment_digest"), str)
            or status.get("status") != "WAITING_FOR_APPLE"
            or type(waiting) is not int or not 0 < waiting <= now_ns
            or not isinstance(window, (int, float)) or isinstance(window, bool) or not 1 <= window <= 90
            or not isinstance(lifetime, (int, float)) or isinstance(lifetime, bool) or not window <= lifetime <= 600):
        raise ValueError("unbound selection window")
    remaining = int(min(window - (now_ns - waiting) / 1e9, owner_deadline - now_ns / 1e9 - 110))
    if remaining <= 0:
        raise ValueError("selection window expired")
    return {"status": "READY_FOR_IPHONE", "select_within_seconds": remaining,
            "configured_trial_seconds": lifetime, "audible_audio_verified": False}


def _run_guarded_app(owner: TimedNamespaceOwner, args: argparse.Namespace, data: _InstalledApp,
                     digest: str, lease_address: str, interrupted: Callable[[], bool], *,
                     observation: Observation | None = None, trial_tag: str | None = None) -> dict[str, object]:
    app: subprocess.Popen[bytes] | None = None
    result: dict[str, object] = {"status": "TRIAL_FAILED", "audible_audio_verified": False}
    try:
        if owner.activation is None or owner.deadline is None:
            raise RuntimeError("runtime never activated")
        app = subprocess.Popen(_app_command(owner, args, data.directory, digest, lease_address),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=data.app_env(owner))
        waiting_reported = False
        last_progress: dict[str, object] | None = None
        while app.poll() is None:
            sidecar_exit = owner.activation.poll()
            if sidecar_exit is not None:
                result.update(host_stop_reason="SIDECAR_EXITED", sidecar_exit_code=sidecar_exit)
                break
            if interrupted():
                result["host_stop_reason"] = "OPERATOR_STOP"
                break
            owner.assert_lease_current()
            if owner.deadline - time.monotonic() < 110:
                result["host_stop_reason"] = "ROLLBACK_WINDOW_REACHED"
                break
            status_path = args.scope.parent / "status.json"
            if status_path.exists():
                try:
                    status = json.loads(_read_material(status_path, limit=24_000))
                except (FileNotFoundError, _SnapshotReplaced):
                    # The app atomically replaces /run/status.json. An open
                    # descriptor may have lost its only link before fstat.
                    # Never display it or use it for the final verdict.
                    time.sleep(.4)
                    continue
                if not waiting_reported and status.get("status") == "WAITING_FOR_APPLE":
                    report = _waiting_report(status, owner.activation_bundle, now_ns=time.monotonic_ns(),
                                             owner_deadline=owner.deadline)
                    if trial_tag is not None:
                        report["test_label_suffix"] = "Test " + trial_tag
                    print(json.dumps(report, separators=(",", ":")), flush=True)
                    waiting_reported = True
                progress = _progress_report(status, owner.activation_bundle)
                if progress is not None and progress != last_progress:
                    print(json.dumps(progress, separators=(",", ":")), flush=True)
                    last_progress = progress
            time.sleep(.4)
        if app.poll() is None:
            app.terminate()
        return_code = app.wait(timeout=105)
        receipt = json.loads(_read_material(args.scope.parent / "receipt.json", limit=24_000))
        targets = receipt.get("targets")
        clean = {
                "NO_RADIO_WRITE_ATTEMPTED", "CAPTURED_STATE_RESTORED",
                "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"}
        bundle = owner.activation_bundle
        if (bundle is None or not isinstance(bundle.get("deployment_digest"), str)
                or not re.fullmatch("[a-f0-9]{64}", bundle["deployment_digest"])
                or receipt.get("deployment_digest") != bundle["deployment_digest"]):
            raise ValueError("unbound trial receipt")
        planned = [receiver["target"]["device_id"] for receiver in bundle["receivers"]]
        if (not isinstance(targets, list) or not 1 <= len(planned) <= 2
                or len(targets) != len(planned) or len(set(planned)) != len(planned)
                or len(planned) != len(owner.cfg["provider_ports"])
                or not all(isinstance(key, str) and key for key in planned)
                or {item["device_id"] for item in targets} != set(planned)):
            raise ValueError("trial target mismatch")
        by_device = {item["device_id"]: item for item in targets}
        rooms = [_room_observation(by_device[key], i) for i, key in enumerate(planned, 1)]
        timings = receipt.get("xml_latency_ms")
        if isinstance(timings, list) and len(timings) == len(targets):
            # The private app sends timings in receipt order. Display rooms
            # follow the plan, which need not have the same ordering.
            mapped = {item["device_id"]: value for item, value in zip(targets, timings, strict=True)}
            for room, key in zip(rooms, planned, strict=True):
                room["xml_latency_ms"] = _xml_latency_ms(mapped[key])
        released = sum(r["timed_output_released"] is True for r in rooms)
        coverage = ("ALL_RELEASED" if released == len(rooms) else "PARTIAL" if released
                    else "NO_RELEASE" if any(r["producer_seen"] for r in rooms) else "NO_PRODUCER")
        result.update(rooms=rooms, output_coverage=coverage,
                      radio_readback_count=sum(r["radio_readback_verified"] is True for r in rooms),
                      audio_release_count=released)
        if all(item.get("restore") in clean for item in targets):
            # A requested stop can finish cleanly, but an app that verifies
            # restoration after an early sidecar exit does not prove a healthy trial.
            status = receipt.get("status")
            finished = (return_code == 0 and status == "FINISHED" and not receipt.get("cleanup_timeout")
                        and all(item.get("station_cleanup") == "DELETED_EXACT_OWNED_ROW" for item in targets)
                        and result.get("host_stop_reason") != "SIDECAR_EXITED")
            outcome = ("TRIAL_FINISHED" if coverage == "ALL_RELEASED" else
                       "TRIAL_PARTIAL" if coverage == "PARTIAL" else "TRIAL_NO_AUDIO_RELEASE")
            result.update(status=outcome if finished else "TRIAL_FAILED",
                          restore="VERIFIED", application_status=status if status in
                          ("FINISHED", "FAILED", "MANUAL_REQUIRED") else "UNKNOWN")
        else:
            result["restore"] = "MANUAL_REQUIRED"
        if observation is not None:
            reason = result.get("host_stop_reason")
            observation.record(receipt, returncode=return_code,
                               host_stop_reason=reason if isinstance(reason, str) else None)
    except Exception as exc:
        result.update(stage="RUN_GUARDED_APP", reason=type(exc).__name__)
        if app is not None:
            result["restore"] = "MANUAL_REQUIRED"
    finally:
        try:
            if app is not None and app.poll() is None:
                app.terminate()
                app.wait(timeout=105)
        except (OSError, subprocess.SubprocessError):
            result["restore"] = "MANUAL_REQUIRED"
    return result


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--owner-config", type=Path, required=True)
    root.add_argument("--scope", type=Path, required=True)
    root.add_argument("--next-trial", nargs=2, action="append", type=Path, metavar=("OWNER_CONFIG", "SCOPE"),
                      help="LAB: reserve a fresh follow-up for interactive confirmation after verified END")
    root.add_argument("--candidate", type=Path, required=True)
    root.add_argument("--trial-held-station", action="store_true",
                      help="LAB: independent silent handoff; two rooms require a pair profile")
    root.add_argument("--trial-joint-start", action="store_true",
                      help="LAB: joint held pair, normal realtime buffer unless explicitly comparing short buffers")
    root.add_argument("--trial-radio-volume", action="store_true",
                      help="LAB: allow receiver slider changes after preserving each radio's live level")
    root.add_argument("--planner-image", required=True)
    buffering = root.add_mutually_exclusive_group()
    buffering.add_argument("--trial-pair-realtime", action="store_true",
                           help="LAB: joint start of two held rooms with the normal realtime buffer")
    buffering.add_argument("--trial-pair-buffer", action="store_true",
                           help="LAB: compare shorter buffers on two independent radios at their existing levels")
    buffering.add_argument("--trial-nonrealtime", action="store_true",
                      help="explicit one-radio BMX buffering comparison; not a firmware setting")
    modes = root.add_mutually_exclusive_group()
    modes.add_argument("--confirm", choices=("EXPLICIT_TIMED_RADIO_TRIAL",))
    modes.add_argument("--verify-guarded", action="store_true")
    volume = root.add_mutually_exclusive_group()
    volume.add_argument("--preserve-volume", type=int, choices=range(1, 6),
                        help="legacy mode: require a specific master test level")
    volume.add_argument("--preserve-existing-levels", action="store_true",
                        help="use each radio's current level (default)")
    volume.add_argument("--quiet-test", action="store_true", help="use the configured quiet-test level")
    root.add_argument("--observe-network", action="store_true",
                      help="collect only packet-edge counters for this trial, never payloads")
    return root


def _stage_for(args: argparse.Namespace) -> Callable[[TimedNamespaceOwner, Mapping[str, Any]], None]:
    return material_stager(
        args.candidate, args.scope, args.planner_image,
        level_probe=(lambda owner, address: _read_initial_volumes(owner, args, address))
        if args.confirm and args.trial_radio_volume else None,
    )


def _confirm_followup(index: int, supervisor: TimedRearmSupervisor) -> bool:
    review = supervisor.review()
    if review.state == "COOLDOWN":
        time.sleep(review.wait_seconds)
    review = supervisor.review()
    if (review.state != "AWAITING_CONFIRMATION" or review.reason != "NATIVE_END"
            or review.attempts != index - 1 or not sys.stdin.isatty()):
        return False
    # A keypress sent during the previous session cannot authorize this one.
    # No process, lease or background poll runs during the operator prompt.
    challenge = "START " + secrets.token_hex(3)
    print(json.dumps({"status": "CONFIRM_NEXT_TRIAL", "attempt": index,
                      "type_exactly": challenge, "expires_in_seconds": 90}), flush=True)
    readable, _, _ = select.select([sys.stdin], [], [], 90)
    return bool(readable) and sys.stdin.readline(32) == challenge + "\n"


def _series(args: argparse.Namespace) -> int:
    if (args.confirm != "EXPLICIT_TIMED_RADIO_TRIAL" or args.verify_guarded
            or args.quiet_test or args.preserve_volume is not None
            or not 1 <= len(args.next_trial) <= 3 or not sys.stdin.isatty()):
        raise ValueError("interactive trial and preserved levels required")
    inventory = SeriesInventory()
    supervisor = TimedRearmSupervisor()
    installed = _production_data(args.planner_image)
    planned = []
    for config, scope in [(args.owner_config, args.scope), *args.next_trial]:
        current = argparse.Namespace(**{**vars(args), "owner_config": config, "scope": scope, "next_trial": None})
        owner = TimedNamespaceOwner(read_root_json(config, private=True))
        stage = _stage_for(current)
        if {path.name for path in scope.parent.iterdir()} != {"scope.json"}:
            raise ValueError("used series directory")
        selected = installed.checked_targets(owner, scope)
        if ((_joint_profile(args) and len(selected) != 2)
                or (args.trial_nonrealtime and len(selected) != 1)):
            raise ValueError("buffer profile differs from series inventory")
        seal = inventory.add(owner.cfg, _read_material(scope, limit=64_000))
        planned.append((owner, current, stage, _SeriesStep(supervisor, installed, seal)))

    for index, (owner, current, stage, step) in enumerate(planned, 1):
        if index > 1 and not _confirm_followup(index, supervisor):
            print(json.dumps({"status": "SERIES_CANCELLED", "completed": index - 1}), flush=True)
            return 1
        if arm(owner, current, stage, series=step) != 0:
            return 1
    return 0


def main() -> int:
    args = parser().parse_args()
    try:
        if os.geteuid() != 0:
            raise ValueError("explicit host owner required")
        if args.next_trial:
            return _series(args)
        stage = _stage_for(args)
        if args.confirm or args.verify_guarded:
            return arm(TimedNamespaceOwner(read_root_json(args.owner_config, private=True)), args, stage)
        return owner_main(["--verify-receiver", str(args.owner_config)], stage_receiver=stage)
    except (Exception, KeyboardInterrupt) as exc:
        if args.next_trial:
            # A later preflight can fail after a fully exercised first room.
            print(json.dumps({"status": "SERIES_STOPPED", "reason": type(exc).__name__}))
            return 1
        print(json.dumps({"status": "RECEIVER_VERIFY_FAILED", "stage": "HOST_MATERIAL_PREFLIGHT",
                          "reason": type(exc).__name__, "radio_writes": 0}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
