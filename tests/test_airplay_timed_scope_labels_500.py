"""Fresh private LAB labels stay distinct at the actual advertisement boundary."""

from __future__ import annotations

from hashlib import sha256
from ipaddress import IPv4Network
from pathlib import Path
from types import SimpleNamespace
from unicodedata import normalize

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from basswiesn.app.services.airplay_bridge.planning import SHAIRPORT_NAME_MAX_BYTES, receiver_name
from tools import compose_timed_airplay_scope as scope_tool
from tools.prepare_timed_airplay_lab import parse_owned_lab


def _rendered_names(tmp_path: Path, names: list[str], device_ids: tuple[str, str]) -> tuple[str, list[str]]:
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id=identity, name=name, ip_address=f"10.77.0.{41 + index}")
            for index, (identity, name) in enumerate(zip(device_ids, names, strict=True))
        ])
        db.commit()
        scope = scope_tool.compose_scope(
            db, names=names, local_ipv4="10.77.0.10", listen_port=16522,
            protected_ips=frozenset({"10.77.0.25"}), lan=IPv4Network("10.77.0.0/24"),
            code_manifest_sha256="c" * 64, database=tmp_path / "test.db", private_dir=tmp_path,
        )
        pilot, launch, _plan = parse_owned_lab(scope, lease_address="10.77.0.72")
        rendered = [spec.shairport.receiver.name for spec in launch.spec.receivers]
        for identity in device_ids:
            row = db.query(Device).filter_by(device_id=identity).one()
            db.delete(row)
        db.commit()
    return pilot.controller_nonce, rendered


def test_trial_label_is_tied_to_scope_nonce_not_device_identity(tmp_path, monkeypatch):
    nonces = iter(["10" * 16, "20" * 16, "10" * 16])
    seeds = iter([f"{index:064x}" for index in range(1, 7)])
    monkeypatch.setattr(
        scope_tool, "secrets", SimpleNamespace(token_hex=lambda length: next(nonces if length == 16 else seeds)),
    )
    names = ["Sound Big", "Radio Sideboard"]
    first_nonce, first = _rendered_names(tmp_path, names, ("RADIO-A", "RADIO-B"))
    second_nonce, second = _rendered_names(tmp_path, names, ("RADIO-A", "RADIO-B"))
    third_nonce, third = _rendered_names(tmp_path, names, ("RADIO-C", "RADIO-D"))
    assert first_nonce == third_nonce and first_nonce != second_nonce
    suffix = sha256(b"BASSWIESN-AP2-LAB-LABEL\0" + bytes.fromhex(first_nonce)).hexdigest()[:6]
    assert first == third == [f"AP2 {name} Test {suffix}" for name in names]
    assert all(before != after for before, after in zip(first, second, strict=True))
    assert receiver_name(names[0]) == "AP2 Sound Big"


def test_long_unicode_names_keep_distinct_slots_and_trial_marker(tmp_path):
    names = ["Ä🙂" * 24 + tail for tail in (" links", " rechts")]
    _nonce, rendered = _rendered_names(tmp_path, names, ("RADIO-A", "RADIO-B"))
    assert len({normalize("NFC", item).casefold() for item in rendered}) == 2
    assert all(len(item.encode("utf-8")) <= SHAIRPORT_NAME_MAX_BYTES for item in rendered)
    assert all(item.startswith("AP2 Ä🙂") and "\ufffd" not in item for item in rendered)
    assert rendered[0].endswith(f" 1 Test {rendered[1][-6:]}")
    assert rendered[1].endswith(f" 2 Test {rendered[0][-6:]}")
