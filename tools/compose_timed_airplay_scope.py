#!/usr/bin/env python3
"""Create a private AirPlay trial scope from exact cached devices; no network."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from contextlib import ExitStack, suppress
from dataclasses import replace
from hashlib import sha256
from ipaddress import IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import stat
from unicodedata import normalize
from urllib.parse import quote

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from basswiesn.app.models import Device
from basswiesn.app.services.airplay_bridge.pilot_runner import PilotConfig, preflight, safe_error
from basswiesn.app.services.airplay_bridge.planning import SHAIRPORT_NAME_MAX_BYTES, receiver_name
from basswiesn.app.services.airplay_bridge.runtime_contract import reviewed_runtime_artifact, validate_numeric_ipv4
from basswiesn.app.services.device_transactions import device_fingerprint
from tools.prepare_timed_airplay_lab import parse_owned_lab


_SERVICE_UID = 10001
_SERVICE_GID = 10001
_SERIES_ROOT = Path("/run")
_APP_TRIAL_DIR = Path("/run/trial")


def _trial_receiver_labels(names: Sequence[str], controller_nonce: str) -> list[str]:
    # Give a fresh LAB scope visibly fresh labels so that an old Bonjour menu
    # entry is recognizable. The label is public; do not reveal nonce bytes.
    trial_tag = sha256(b"BASSWIESN-AP2-LAB-LABEL\0" + bytes.fromhex(controller_nonce)).hexdigest()[:6]

    def label(name: str, slot: str = "") -> str:
        tail = f"{slot} Test {trial_tag}"
        budget = SHAIRPORT_NAME_MAX_BYTES - len(b"AP2 ") - len(tail.encode("utf-8"))
        clean = receiver_name(name).removeprefix("AP2 ")
        head = clean.encode("utf-8")[:budget].decode("utf-8", "ignore").rstrip()
        return (head or "Radio") + tail

    labels = [label(name) for name in names]
    if len({normalize("NFC", item).casefold() for item in labels}) != len(labels):
        # Exact cached device names may collapse when cleaned and shortened.
        # Reserve a display slot only in this case, not a radio identifier.
        labels = [label(name, f" {index}") for index, name in enumerate(names, 1)]
    return labels


def compose_scope(
    db: Session, *, names: Sequence[str], local_ipv4: str, listen_port: int,
    protected_ips: frozenset[str], lan: IPv4Network, code_manifest_sha256: str,
    database: Path, private_dir: Path,
) -> dict[str, object]:
    if (not 1 <= len(names) <= 2 or len(set(names)) != len(names)
            or not protected_ips or not re.fullmatch(r"[a-f0-9]{64}", code_manifest_sha256)
            or type(listen_port) is not int or not 1024 <= listen_port <= 65535
            or not database.is_absolute() or database.resolve() != database
            or not private_dir.is_absolute() or private_dir.resolve() != private_dir):
        raise ValueError("AIRPLAY_TIMED_SCOPE_INVALID")
    app_address = validate_numeric_ipv4(local_ipv4)
    if app_address not in lan or local_ipv4 in protected_ips:
        raise ValueError("AIRPLAY_TIMED_SCOPE_INVALID")
    rows = db.scalars(select(Device).where(Device.name.in_(names))).all()
    if len(rows) != len(names) or {row.name for row in rows} != set(names):
        raise ValueError("AIRPLAY_TIMED_SCOPE_EXACT_NAMES_REQUIRED")
    indexed = {row.name: row for row in rows}
    devices: list[dict[str, object]] = []
    receivers: dict[str, dict[str, object]] = {}
    controller_nonce = secrets.token_hex(16)
    for index, (name, label) in enumerate(zip(names, _trial_receiver_labels(names, controller_nonce), strict=True)):
        row = indexed[name]
        address = validate_numeric_ipv4(row.ip_address)
        if address not in lan or str(address) in protected_ips or address == app_address:
            raise ValueError("AIRPLAY_TIMED_SCOPE_PROTECTED_OR_OUT_OF_SCOPE")
        devices.append({
            "device_id": row.device_id, "ip_address": row.ip_address,
            "fingerprint": list(device_fingerprint(row)),
            "receiver_socket": str(private_dir / f"unused-legacy-{index}.sock"),
        })
        receivers[row.device_id] = {"display_name": label, "identity_seed": secrets.token_hex(32),
                                    "rtsp_port": 7000 + index, "pcm_port": 16200 + index}
    base = f"http://{local_ipv4}:{listen_port}"
    return {
        "pilot": {
            "version": 1, "data_dir": str(database.parent), "database_path": str(database),
            "devices": devices, "master": indexed[names[0]].device_id,
            "receiver_binary_sha256": reviewed_runtime_artifact("linux/arm64").shairport_binary_sha256,
            "controller_nonce": controller_nonce, "relay_url": base + "/unused-legacy-relay",
            "base_url": base, "listen_host": local_ipv4, "listen_port": listen_port,
            "lifetime_seconds": 180, "wait_seconds": 75, "test_volume": 1, "ipc_peer_uid": 10001,
            "status_path": str(private_dir / "status.json"), "receipt_path": str(private_dir / "receipt.json"),
            "stop_path": str(private_dir / "stop"), "radio_volume_forwarding": False,
        },
        "receivers": receivers, "protected_ips": sorted(protected_ips), "lan": str(lan),
        "code_manifest_sha256": code_manifest_sha256,
    }


def _output_dirs(outputs: list[Path], stack: ExitStack) -> list[int]:
    if os.geteuid() != _SERVICE_UID or not 1 <= len(outputs) <= 4:
        raise ValueError("AIRPLAY_TIMED_SCOPE_PRIVATE_OUTPUT_REQUIRED")
    series = len(outputs) > 1
    dirs: list[int] = []
    seen: set[tuple[int, int]] = set()
    for path in outputs:
        if (path.parent.resolve(strict=True) != path.parent or
                (series and (not path.is_relative_to(_SERIES_ROOT)
                             or not re.fullmatch(r"[a-zA-Z0-9/_-]+/scope\.json",
                                                 str(path.relative_to(_SERIES_ROOT)))))):
            raise ValueError("AIRPLAY_TIMED_SCOPE_PATH_INVALID")
        fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        identity = (info.st_dev, info.st_ino)
        if (identity in seen or info.st_uid != _SERVICE_UID or info.st_mode & 0o077
                or (series and (info.st_gid != _SERVICE_GID or stat.S_IMODE(info.st_mode) != 0o700
                                or os.listdir(fd)))):
            raise ValueError("AIRPLAY_TIMED_SCOPE_FRESH_OUTPUT_REQUIRED")
        seen.add(identity)
        dirs.append(fd)
    return dirs


def _materials(db: Session, args: argparse.Namespace, outputs: list[Path]) -> list[bytes]:
    baseline: PilotConfig | None = None
    seen: set[str] = set()
    documents: list[bytes] = []
    for path in outputs:
        # A series has independent host mounts. The application sees exactly
        # one of them at /run/trial, never the other attempts' private files.
        raw = compose_scope(
            db, names=args.device, local_ipv4=args.local_ipv4, listen_port=args.listen_port,
            protected_ips=frozenset(args.protected_ip), lan=args.lan,
            code_manifest_sha256=args.manifest_sha256, database=args.database,
            private_dir=_APP_TRIAL_DIR if len(outputs) > 1 else path.parent,
        )
        contents = (json.dumps(raw, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        if len(contents) > 64_000:
            raise ValueError("AIRPLAY_TIMED_SCOPE_EXCESSIVE")
        pilot, launch, _ = parse_owned_lab(json.loads(contents), lease_address=args.lease_address)
        preflight(db, pilot)
        if baseline is None:
            baseline = pilot
        elif replace(pilot, controller_nonce=baseline.controller_nonce) != baseline:
            raise ValueError("AIRPLAY_TIMED_SCOPE_TARGET_CHANGED")
        # Compare actual rendered identities, not just random inputs. The
        # short visible suffix can collide even when both nonces are fresh.
        keys = [pilot.controller_nonce, launch.spec.deployment_digest]
        for receiver in launch.spec.receivers:
            keys.extend((receiver.instance_id, normalize("NFC", receiver.shairport.receiver.name).casefold()))
        if len(set(keys)) != len(keys) or seen.intersection(keys):
            raise ValueError("AIRPLAY_TIMED_SCOPE_REUSED")
        seen.update(keys)
        documents.append(contents)
    return documents


def _publish(outputs: list[Path], dirs: list[int], documents: list[bytes]) -> None:
    # The host requires 0600. Create every file unreadable and make the
    # entry scope usable last, only once all planned scopes were verified.
    with ExitStack() as stack:
        owned: list[int] = []
        try:
            for path, directory, body in zip(outputs, dirs, documents, strict=True):
                fd = os.open(path.name, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                             0, dir_fd=directory)
                owned.append(fd)
                stack.callback(os.close, fd)
                if os.write(fd, body) != len(body):
                    raise OSError("AIRPLAY_TIMED_SCOPE_SHORT_WRITE")
                os.fsync(fd)
                if os.pread(fd, len(body) + 1, 0) != body:
                    raise ValueError("AIRPLAY_TIMED_SCOPE_READBACK_FAILED")
            for path, directory, fd in reversed(list(zip(outputs, dirs, owned, strict=True))):
                info = os.fstat(fd)
                if (info.st_nlink != 1 or info.st_uid != _SERVICE_UID or stat.S_IMODE(info.st_mode)
                        or not os.path.samestat(info, path.lstat())
                        or not os.path.samestat(os.fstat(directory), path.parent.lstat())
                        or (len(outputs) > 1 and (info.st_gid != _SERVICE_GID
                                                  or os.listdir(directory) != [path.name]))):
                    raise ValueError("AIRPLAY_TIMED_SCOPE_OUTPUT_CHANGED")
                os.fchmod(fd, 0o600)
                os.fsync(fd)
                os.fsync(directory)
        except BaseException:
            # Never unlink a path that might now refer to someone else's
            # material. An interrupted attempt requires fresh directories.
            for fd in owned:
                with suppress(OSError):
                    os.fchmod(fd, 0)
                with suppress(OSError):
                    os.ftruncate(fd, 0)
            raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope-out", type=Path, required=True)
    parser.add_argument("--followup-out", action="append", type=Path, default=[],
                        help="up to three fresh /run/.../scope.json paths; separate trial approval required")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--device", action="append", required=True)
    parser.add_argument("--local-ipv4", required=True)
    parser.add_argument("--listen-port", type=int, required=True)
    parser.add_argument("--protected-ip", action="append", required=True)
    parser.add_argument("--lan", type=IPv4Network, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--lease-address", required=True)
    args = parser.parse_args()
    db_engine = create_engine(f"sqlite+pysqlite:///file:{quote(str(args.database))}?mode=ro&uri=true")
    try:
        outputs = [args.scope_out, *args.followup_out]
        with ExitStack() as stack:
            directories = _output_dirs(outputs, stack)
            with Session(db_engine) as db:
                documents = _materials(db, args, outputs)
            _publish(outputs, directories, documents)
        print('{"status":"PRIVATE_SCOPE_READY","radio_transport_opened":false}')
        return 0
    except Exception as exc:
        print(json.dumps({"status": "REJECTED", **safe_error(exc)}, sort_keys=True))
        return 1
    finally:
        db_engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
