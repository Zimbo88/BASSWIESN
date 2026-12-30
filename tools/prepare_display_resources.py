"""Prepare private 27.0.6 OLED data and matching originals; never install or contact a radio."""
from __future__ import annotations

import argparse
from hashlib import sha256
import os
from pathlib import Path
import stat
import subprocess

from basswiesn.app.services.setup_rebuild.display_package import archive as archive, build_package
from basswiesn.app.services.setup_rebuild.display_resources import ORIGINALS


def _read(source: Path, name: str) -> bytes:
    fd = os.open(source / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
            raise ValueError("OLED_INPUT_NOT_REGULAR")
        return stream.read(65537)


def _save(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    if path.read_bytes() != data:
        raise OSError("OLED_ARTIFACT_READBACK_FAILED")


def prepare(source: Path, destination: Path) -> str:
    project = Path(__file__).resolve().parents[1]
    if (destination.resolve().is_relative_to(project) or source.is_symlink()
            or destination.parent.resolve().stat().st_mode & 0o077):
        raise ValueError("OLED_PRIVATE_DIRECTORY_REQUIRED")
    stock = {name: _read(source, name) for name in ORIGINALS}
    screen = subprocess.check_output(
        ["node", str(project / "tools/display_emulator_assets/setup-screen.mjs")], timeout=10,
    )
    backup, candidate, manifest = build_package(stock, screen)
    # An interrupted build must leave no valid final receipt or overwrite a backup.
    destination.mkdir(mode=0o700, exist_ok=False)
    _save(destination / "original.private.tar", backup)
    _save(destination / "candidate.private.tar", candidate)
    _save(destination / "manifest.json", manifest)
    return sha256(manifest).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local copy of /opt/Bose")
    parser.add_argument("destination", type=Path, help="New folder inside a private directory outside the project")
    args = parser.parse_args()
    print("OFFLINE_ONLY: manifest SHA256", prepare(args.source, args.destination))
