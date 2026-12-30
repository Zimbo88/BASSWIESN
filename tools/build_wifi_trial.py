"""Build a target-bound, offline SCM trial or verify its off-device snapshot.

Run as python -m tools.build_wifi_trial from the repository root.
This tool has no deployment path. Never commit the policy or generated tar.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import ipaddress
import json
import os
import re
import subprocess
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from basswiesn.app.services.radio_patch_policy import (
    ADOPTABLE_DISPLAY_IMAGES,
    APP_STOCK,
    FIRMWARE,
)

PROJECT = Path(__file__).resolve().parents[1]
SRC = PROJECT / "modules/radio-patches/wifi"
ROOTS = {
    "info": "info", "sources": "sources", "presets": "presets",
    "volume": "volume", "getZone": "zone", "now_playing": "nowPlaying",
}


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def ident(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{12}", value):
        raise ValueError("Invalid stable identifier")
    return value.upper()


def ipv4(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid IPv4 address")
    return str(ipaddress.IPv4Address(value))


@dataclass(frozen=True)
class Trial:
    device_id: str
    address: str
    denied_ids: tuple[str, ...]
    denied_ips: tuple[str, ...]
    app_hash: str

    @classmethod
    def load(cls, policy: Path) -> Trial:
        # A local snapshot for the private hardware bench, not a substitute
        # for the installation-time BASSWIESN protected-device check.
        row = json.loads(policy.read_bytes())
        if not isinstance(row, dict) or set(row) != {
            "device_id", "ip", "model", "platform", "variant", "firmware", "app_sha256",
            "protected_device_ids", "protected_device_ips",
        }:
            raise ValueError("Incomplete or unexpected policy")
        if (row["model"], row["variant"], row["platform"], row["firmware"]) != (
            "SoundTouch 30", "mojo", "scm", FIRMWARE,
        ):
            raise ValueError("Unqualified profile")
        image = row["app_sha256"]
        if image not in (APP_STOCK, *ADOPTABLE_DISPLAY_IMAGES):
            raise ValueError("Unknown application")
        ids, ips = row["protected_device_ids"], row["protected_device_ips"]
        if not isinstance(ids, list) or not isinstance(ips, list) or not ids or not ips:
            raise ValueError("Missing bench exclusion list")
        target, addr = ident(row["device_id"]), ipv4(row["ip"])
        exclusions = tuple(sorted({ident(v) for v in ids}))
        blocked = tuple(sorted({ipv4(v) for v in ips}))
        if target in exclusions or addr in blocked:
            raise ValueError("Protected target")
        return cls(target, addr, exclusions, blocked, image)

    def controller(self, binary: bytes) -> bytes:
        template = (SRC / "control.sh.in").read_text(encoding="utf-8")
        for key, value in {
            "IDENTITY": self.device_id, "EXPECTED_IP": self.address,
            "DENIED_IDS": " ".join(self.denied_ids), "DENIED_IPS": " ".join(self.denied_ips),
            "APP": self.app_hash, "AGENT": digest(binary),
        }.items():
            template = template.replace(f"@{key}@", value)
        if re.search(r"@[A-Z_]+@", template):
            raise ValueError("Incomplete binding")
        return template.encode()

    def build(self, output: Path) -> None:
        if output.resolve().is_relative_to(PROJECT):
            raise ValueError("Keep the bound package outside the project")
        with tempfile.TemporaryDirectory(prefix="wifi-arm-") as tmp:
            executable = Path(tmp) / "wifi-agent"
            subprocess.run([
                "arm-linux-gnueabihf-gcc", "-std=c11", "-Os", "-static", "-s",
                "-Wl,--build-id=none", "-Wall", "-Wextra", "-Werror",
                str(SRC / "wifi_agent.c"), "-o", str(executable),
            ], check=True, timeout=60)
            subprocess.run(["qemu-arm", str(executable), "--selftest"], check=True, timeout=15)
            agent = executable.read_bytes()
        files = {"wifi-agent": agent, "control.sh": self.controller(agent)}
        subprocess.run(["sh", "-n"], input=files["control.sh"], check=True, timeout=5)
        files["SHA256SUMS"] = "".join(
            f"{digest(body)}  {name}\n" for name, body in files.items()
        ).encode()
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name, body in files.items():
                entry = tarfile.TarInfo(name)
                entry.mode = 0o600 if name == "SHA256SUMS" else 0o700
                entry.size = len(body)
                tar.addfile(entry, io.BytesIO(body))
        raw = buf.getvalue()
        with os.fdopen(os.open(output, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(raw)
        if digest(output.read_bytes()) != digest(raw):
            raise ValueError("Package readback failed")
        print(f"{digest(raw)}  {output.name}")


def private_read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 262144:
        raise ValueError("Invalid snapshot entry")
    return path.read_bytes()


def verify(trial: Trial, folder: Path) -> str:
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("Invalid snapshot directory")
    manifest = private_read(folder / "SHA256SUMS")
    lines = manifest.decode("ascii").splitlines()
    expected = []
    for route, root in ROOTS.items():
        name = f"{route}.xml"
        data = private_read(folder / name)
        expected.append(f"{digest(data)}  {name}")
        text = data.decode("utf-8")
        if "<!" in text or "\x00" in text:
            raise ValueError("Invalid XML")
        node = ET.fromstring(text)
        if node.tag != root or node.get("deviceID", trial.device_id) != trial.device_id:
            raise ValueError("Unexpected device or root")
        if route == "info" and (
            node.get("deviceID") != trial.device_id or node.findtext("type") != "SoundTouch 30"
        ):
            raise ValueError("Device mismatch")
        if route == "now_playing" and node.get("source") != "STANDBY":
            raise ValueError("Not in standby")
        if route == "getZone" and (len(node) or node.attrib or (node.text or "").strip()):
            raise ValueError("Nonempty zone")
    if sorted(lines) != sorted(expected):
        raise ValueError("Invalid snapshot manifest")
    return digest(manifest)

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--build", type=Path)
    task.add_argument("--verify-start", type=Path)
    args = parser.parse_args()
    try:
        trial = Trial.load(args.policy)
        if args.build:
            trial.build(args.build)
        else:
            print(verify(trial, args.verify_start))
    except (ValueError, KeyError, TypeError, ET.ParseError, OSError, subprocess.SubprocessError):
        parser.error("Trial refused: check target, hashes, exclusions, tools and private paths.")


if __name__ == "__main__":
    main()
