"""Opt-in, offline inventory for future long-lived LAB receiver identities.

Not a trial scope: no controller nonce, lease, station, session or audio grant.
One-shot trials keep their fresh identities and visible Test suffixes.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.db.database import immediate_sqlite_engine
from basswiesn.app.models import Device
from basswiesn.app.services.airplay_bridge.multi_instance_topology import (
    MAX_RECEIVERS, ReceiverRequest, build_topology,
)
from basswiesn.app.services.airplay_bridge.runtime_contract import (
    reviewed_runtime_artifact, validate_numeric_ipv4,
)
from basswiesn.app.services.device_settings_writer import verify_settings_identity
from basswiesn.app.services.protected_devices import (
    immediate_policy_reads, is_device_access_protected, is_protected_device,
)
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.write_guard import ip_rule


_NAME = "ap2-identities-v1.json"
_LIMIT = 64_000


def _read(directory: int) -> bytes:
    fd = os.open(_NAME, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or not 0 < info.st_size <= _LIMIT):
            raise ValueError("private inventory file required")
        data = stream.read(_LIMIT + 1)
        if len(data) != info.st_size:
            raise ValueError("inventory changed")
        return data


def _publish(directory: int, data: bytes) -> None:
    # Never overwrite an earlier identity. A crash or short write leaves an
    # unusable inventory requiring review, not an implicit re-pairing.
    if os.listdir(directory) or len(data) > _LIMIT:
        raise ValueError("new private inventory directory required")
    fd = os.open(_NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        if os.write(fd, data) != len(data):
            raise OSError("incomplete inventory")
        os.fsync(fd)
        os.fsync(directory)
        stored = os.stat(_NAME, dir_fd=directory, follow_symlinks=False)
        if _read(directory) != data or not os.path.samestat(os.fstat(fd), stored):
            raise OSError("inventory readback failed")
    finally:
        os.close(fd)


def _selection(db: Session, ids: list[str], address: str) -> tuple[dict[str, str], dict[str, str]]:
    require_lab(db)
    if (not 1 <= len(ids) <= MAX_RECEIVERS or len(set(ids)) != len(ids)
            or any(not re.fullmatch(r"[A-Z0-9][A-Z0-9._:-]{0,127}", key) for key in ids)):
        raise ValueError("explicit inventory required")
    validate_numeric_ipv4(address)
    if (address == get_settings().lan_host or is_device_access_protected(address)
            or db.scalar(select(Device.id).where(Device.ip_address == address)) is not None):
        raise ValueError("receiver address unavailable")
    profiles: dict[str, str] = {}
    names: dict[str, str] = {}
    for key in sorted(ids):
        row = db.scalars(select(Device).where(Device.device_id == key)).one()
        validate_numeric_ipv4(row.ip_address)
        duplicate = select(Device.id).where(Device.ip_address == row.ip_address, Device.device_id != key)
        if (is_protected_device(row) or not ip_rule(db, row).allows_address
                or db.scalar(duplicate) is not None):
            raise ValueError("protected or ambiguous inventory")
        profiles[key] = verify_settings_identity(row, row.info_xml)
        names[key] = row.name
    return profiles, names


def _inventory(db: Session, directory: int, ids: list[str], address: str, *,
               initialize: bool, check: str | None) -> dict[str, object]:
    if type(initialize) is not bool or initialize != (check is None):
        raise ValueError("explicit action required")
    profiles, names = _selection(db, ids, address)
    if initialize:
        seeds = {key: secrets.token_hex(32) for key in profiles}
    else:
        body = _read(directory)
        if sha256(body).hexdigest() != check:
            raise ValueError("inventory revision changed")
        seeds = json.loads(body)["seeds"]
        if (not isinstance(seeds, dict) or seeds.keys() != profiles.keys()
                or any(not isinstance(seed, str) or not re.fullmatch("[0-9a-f]{64}", seed)
                       for seed in seeds.values())):
            raise ValueError("receiver inventory mismatch")

    # Bind secrets to exact radio IDs and profiles, never to a DHCP lease,
    # mutable friendly name, or order in the operator's command line.
    payload = (json.dumps({"version": 1, "profiles": profiles, "seeds": seeds},
                         sort_keys=True, separators=(",", ":")) + "\n").encode()
    revision = sha256(payload).hexdigest()
    if not initialize and revision != check:
        raise ValueError("profile or inventory changed")

    topology = build_topology([
        ReceiverRequest(device_id=key, display_name=names[key], listen_address=address,
                        listen_interface="ap2", port=7000 + index, identity_seed=bytes.fromhex(seeds[key]))
        for index, key in enumerate(profiles)
    ], runtime_artifact=reviewed_runtime_artifact("linux/arm64"))
    if initialize:
        _publish(directory, payload)
    return {
        "status": "LAB_INVENTORY_ONLY", "advertised": False, "radio_transport_opened": False,
        "revision": revision, "topology_id": topology.topology_id,
        "receivers": [{"name": row.name, "port": row.port, "key_id": row.identity_key_id}
                      for row in topology.receivers],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--inventory-dir", type=Path, required=True)
    parser.add_argument("--receiver-address", required=True, help="Reserved LAN address for planning only")
    parser.add_argument("--device-id", action="append", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--initialize", action="store_true", help="Create a new private inventory once")
    action.add_argument("--check", metavar="REVISION", help="Read only; require the recorded revision")
    args = parser.parse_args(argv)
    try:
        root = args.inventory_dir
        if (os.geteuid() == 0 or root.resolve(strict=True) != root
                or root.is_relative_to(get_settings().data_dir.resolve())):
            raise ValueError("private inventory outside application data required")
        directory = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError("private directory required")
            engine = immediate_sqlite_engine(app_db.engine, readonly=True)
            with immediate_policy_reads(), Session(engine) as db:
                result = _inventory(db, directory, args.device_id, args.receiver_address,
                                    initialize=args.initialize, check=args.check)
            if not os.path.samestat(info, root.lstat()):
                raise ValueError("inventory directory changed")
        finally:
            os.close(directory)
    except Exception:
        # Exceptions can include private material, SQL, addresses or device IDs.
        print('{"status":"LAB_INVENTORY_REJECTED","advertised":false}')
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
