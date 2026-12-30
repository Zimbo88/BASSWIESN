"""A receiver inventory is neither an Apple trial nor an audio authorization."""
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Setting
from basswiesn.app.services.airplay_bridge.runtime_contract import derive_receiver_runtime_identity
from tools import airplay_lab_inventory as tool

pytestmark = pytest.mark.integration
_IDS = ("AA11BB22CC33", "AB11BB22CC33")
_BUILD = "27.0.6.46330.5043500"
_ADDRESS = "10.77.0.72"


@pytest.fixture
def inventory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BASSWIESN_LAN_HOST", "10.77.0.10")
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    with app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value="lab"))
        for i, key in enumerate(_IDS):
            xml = (f'<info deviceID="{key}"><type>SoundTouch 30</type><variant>mojo</variant>'
                   '<moduleType>SCM</moduleType><productID>0x0924</productID>'
                   f'<components><component><softwareVersion>{_BUILD}</softwareVersion>'
                   '</component></components></info>')
            db.add(Device(device_id=key, name=("One", "Two")[i], ip_address=f"10.77.0.{41+i}",
                          model="SoundTouch 30", firmware=_BUILD, info_xml=xml))
        db.commit()
    return directory


def _args(folder: Path, *action: str, ids: tuple[str, ...] = _IDS, address: str = _ADDRESS) -> list[str]:
    return ["--inventory-dir", str(folder), "--receiver-address", address,
            *(arg for key in ids for arg in ("--device-id", key)), *action]


def test_stable_identity_without_start_or_shared_trial_material(inventory, capsys, monkeypatch):
    database = inventory.parent / "test.db"
    before = sha256(database.read_bytes()).digest()
    assert tool.main(_args(inventory, "--initialize")) == 0
    raw = capsys.readouterr().out
    first = json.loads(raw)
    assert first["status"] == "LAB_INVENTORY_ONLY"
    assert first["advertised"] is first["radio_transport_opened"] is False
    assert [r["name"] for r in first["receivers"]] == ["AP2 One", "AP2 Two"]
    assert [r["port"] for r in first["receivers"]] == [7000, 7001]
    file, = inventory.iterdir()
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    data = file.read_bytes()
    original_timestamp = file.stat().st_mtime_ns
    assert sha256(data).hexdigest() == first["revision"]
    identities = json.loads(data)
    assert set(identities) == {"profiles", "seeds", "version"}
    for row, key in zip(first["receivers"], _IDS, strict=True):
        seed = identities["seeds"][key]
        assert seed not in raw and key not in raw
        assert derive_receiver_runtime_identity(bytes.fromhex(seed)).identity_key_id == row["key_id"]
    assert sha256(database.read_bytes()).digest() == before
    monkeypatch.setattr(tool.secrets, "token_hex", lambda _: pytest.fail("rotation during read"))
    assert tool.main(_args(inventory, "--check", first["revision"], ids=_IDS[::-1])) == 0
    assert first == json.loads(capsys.readouterr().out)

    with app_db.SessionLocal() as db:
        one = db.query(Device).filter_by(device_id=_IDS[0]).one()
        one.name, one.ip_address = "Küche", "10.77.0.50"
        db.commit()
    assert tool.main(_args(inventory, "--check", first["revision"], address="10.77.0.73")) == 0
    updated = json.loads(capsys.readouterr().out)
    assert updated["revision"] == first["revision"] and updated["topology_id"] != first["topology_id"]
    assert updated["receivers"][0] == {**first["receivers"][0], "name": "AP2 Küche"}
    assert file.read_bytes() == data and file.stat().st_mtime_ns == original_timestamp


@pytest.mark.parametrize("reason", [
    "protected-ip", "protected-id", "ip-guard", "duplicates", "name-collision", "unsupported",
    "not-lab", "bad-directory", "symlink", "address-is-target", "address-protected", "seed-collision",
    "address-is-host", "duplicate-binding",
])
def test_rejects_before_persisting(inventory, monkeypatch, capsys, reason):
    args = _args(inventory, "--initialize")
    with app_db.SessionLocal() as db:
        radio = db.query(Device).filter_by(device_id=_IDS[0]).one()
        if reason == "protected-id":
            db.add(Setting(key="protected_device_ids", value=_IDS[0]))
        elif reason == "protected-ip":
            db.add(Setting(key="protected_device_ips", value=radio.ip_address))
        elif reason == "ip-guard":
            db.add(Setting(key="ip_write_guard", value="true"))
        elif reason == "duplicates":
            args = _args(inventory, "--initialize", ids=(_IDS[1], _IDS[1]))
        elif reason == "name-collision":
            radio.name = "t%Wo"
        elif reason == "unsupported":
            radio.firmware = "unknown"
        elif reason == "not-lab":
            db.query(Setting).filter_by(key="ui_mode").one().value = "easy"
        elif reason == "bad-directory":
            inventory.chmod(0o750)
        elif reason == "symlink":
            alias = inventory.with_name("alias")
            alias.symlink_to(inventory)
            args = _args(alias, "--initialize")
        elif reason == "address-is-target":
            args = _args(inventory, "--initialize", address=radio.ip_address)
        elif reason == "address-is-host":
            args = _args(inventory, "--initialize", address="10.77.0.10")
        elif reason == "duplicate-binding":
            db.query(Device).filter_by(device_id=_IDS[1]).one().ip_address = radio.ip_address
        elif reason == "address-protected":
            db.add(Setting(key="protected_device_ips", value=_ADDRESS))
        elif reason == "seed-collision":
            monkeypatch.setattr(tool.secrets, "token_hex", lambda _: "c" * 64)
        db.commit()
    assert tool.main(args) == 1
    assert not list(inventory.iterdir())
    assert json.loads(capsys.readouterr().out) == {"status": "LAB_INVENTORY_REJECTED", "advertised": False}


@pytest.mark.parametrize("problem", [
    "wrong-revision", "wrong-selection", "reinitialize", "truncated", "alias", "hardlink",
    "world-readable", "missing", "new-protection",
])
def test_never_replace_or_silently_adopt_a_changed_inventory(inventory, capsys, problem):
    assert tool.main(_args(inventory, "--initialize")) == 0
    first = json.loads(capsys.readouterr().out)
    path, = inventory.iterdir()
    revision = first["revision"]
    ids = _IDS
    if problem == "wrong-revision":
        revision = "0" * 64
    elif problem == "wrong-selection":
        ids = _IDS[:1]
    elif problem == "truncated":
        os.truncate(path, 50)
    elif problem == "alias":
        original = path.rename(inventory.parent / "elsewhere")
        path.symlink_to(original)
    elif problem == "hardlink":
        os.link(path, inventory.parent / "linked")
    elif problem == "world-readable":
        path.chmod(0o644)
    elif problem == "missing":
        path.rename(inventory.parent / "displaced")
    elif problem == "new-protection":
        with app_db.SessionLocal() as db:
            db.add(Setting(key="protected_device_ids", value=_IDS[1]))
            db.commit()
    before = path.read_bytes() if path.exists() else None
    mode = ["--initialize"] if problem == "reinitialize" else ["--check", revision]
    assert tool.main(_args(inventory, *mode, ids=ids)) == 1
    assert (path.read_bytes() if path.exists() else None) == before
    assert json.loads(capsys.readouterr().out)["status"] == "LAB_INVENTORY_REJECTED"
