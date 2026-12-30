"""Verify untrusted private packages without storing firmware or requiring a radio."""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

import pytest

from basswiesn.app.services.setup_rebuild import display_package as package
from basswiesn.app.services.setup_rebuild import display_resources as oled

pytestmark = pytest.mark.unit


@pytest.fixture
def bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    # Keep unit tests independent of the Node-based renderer and proprietary inputs.
    originals = {name: name.encode() for name in oled.ORIGINALS}
    monkeypatch.setattr(oled, "ORIGINALS", {k: sha256(v).hexdigest() for k, v in originals.items()})

    def synthetic(stock: Mapping[str, bytes], screen: bytes) -> dict[str, bytes]:
        if stock != originals or screen != b"approved":
            raise ValueError("OLED_UNKNOWN_INPUT")
        return {k: screen if k.endswith(".png") else b"new " + v for k, v in stock.items()}

    monkeypatch.setattr(oled, "candidates", synthetic)
    backup, candidate, receipt = package.build_package(originals, b"approved")
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    for name, data in (("original.private.tar", backup), ("candidate.private.tar", candidate),
                       ("manifest.json", receipt)):
        file = root / name
        file.write_bytes(data)
        file.chmod(0o600)
    return root, sha256(receipt).hexdigest()


def test_exact_bytes_and_independent_digest(bundle: tuple[Path, str]) -> None:
    root, digest = bundle
    before = set(root.iterdir())
    assert package.verified_bundle(root, digest) == (root / "candidate.private.tar").read_bytes()
    assert set(root.iterdir()) == before
    with pytest.raises(ValueError, match="RECEIPT_MISMATCH"):
        package.verified_bundle(root, "0" * 64)


@pytest.mark.parametrize("change", ["header", "link", "short", "tail", "large", "changed",
                                    "backup", "manifest", "checksum", "png", "scope"])
def test_even_rehashed_changes_are_rejected(bundle: tuple[Path, str], change: str) -> None:
    root, _ = bundle
    manifest = root / "manifest.json"
    report = json.loads(manifest.read_bytes())
    kind = "original" if change == "backup" else "candidate"
    path = root / (kind + ".private.tar")
    data = bytearray(path.read_bytes())
    if change == "header":
        data[0] = ord("/")
    elif change == "link":
        data[156] = ord("2")
    elif change == "short":
        data = data[:1024]
    elif change == "tail":
        data += bytes(512)
    elif change == "large":
        data[124:135] = b"77777777777"
    elif change in {"changed", "backup", "png"}:
        files = package._members(bytes(data))
        name = "Download-Screen-English.png" if change == "png" else "CzechStrings.txt"
        files[name] = b"substituted"
        report["files"][name]["before" if kind == "original" else "after"] = sha256(files[name]).hexdigest()
        data = bytearray(package.archive(files))
    elif change == "manifest":
        report["status"] = "DEPLOYED"
    elif change == "checksum":
        report["files"]["CzechStrings.txt"]["after"] = "f" * 64
    elif change == "scope":
        del report["files"]["CzechStrings.txt"]
    path.write_bytes(data)
    report[kind + "_sha256"] = sha256(data).hexdigest()
    receipt = json.dumps(report, sort_keys=True, indent=2).encode() + b"\n"
    manifest.write_bytes(receipt)
    with pytest.raises(ValueError, match="OLED_"):
        package.verified_bundle(root, sha256(receipt).hexdigest())


@pytest.mark.parametrize("change", ["symlink", "parent", "hardlink", "world", "public", "extra",
                                    "missing", "fifo", "size"])
def test_private_regular_files_only(bundle: tuple[Path, str], change: str) -> None:
    root, digest = bundle
    path = root / "candidate.private.tar"
    other = root.parent / "other"
    if change == "symlink":
        path.rename(other)
        path.symlink_to(other)
    elif change == "parent":
        other.symlink_to(root.parent, target_is_directory=True)
        root = other / root.name
    elif change == "hardlink":
        other.hardlink_to(path)
    elif change == "world":
        path.chmod(0o644)
    elif change == "public":
        root.chmod(0o750)
    elif change == "extra":
        (root / "unexpected").touch()
    elif change == "missing":
        path.rename(other)
    elif change == "fifo":
        path.rename(other)
        os.mkfifo(path, 0o600)
    elif change == "size":
        with path.open("wb") as stream:
            stream.truncate(3 * 1024 * 1024)
    with pytest.raises(ValueError, match="OLED_"):
        package.verified_bundle(root, digest)
