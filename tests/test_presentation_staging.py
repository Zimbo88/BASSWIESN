"""Exercise the actual staging commands against synthetic files, never an SSH target."""
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from basswiesn.app.services.setup_rebuild import presentation_model as m
from basswiesn.app.services.setup_rebuild import presentation_transport as wire
from test_setup_presentation import FIRST_BOOT, SECOND_BOOT, archive, snapshot

pytestmark = pytest.mark.integration
BASE = Path(m.BASE.lstrip("/"))
BOOT = Path("proc/sys/kernel/random/boot_id")
STUBS = r"""
set -eu
hash() { sha256sum "$1" | cut -d' ' -f1; }
regular() { [ -f "$1" ] && [ ! -L "$1" ]; }
df() {
 available=$NV
 if [ "$2" = / ]; then available=$ROOT_SPACE; fi
 printf 'fixture\nvolume 65536 0 %s\n' "$available"
}
sync() { [ "$FAULT" != sync ]; }
"""


@pytest.fixture
def stage(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("bin").mkdir()
    for tool in "mkdir cat stat cut sha256sum awk head tar cp mv rm rmdir cmp".split():
        binary = shutil.which(tool)
        assert binary
        Path("bin", tool).symlink_to(binary)
    Path("mnt/nv").mkdir(parents=True)
    BOOT.parent.mkdir(parents=True)
    BOOT.write_text(FIRST_BOOT + "\n")
    Path("proc/mounts").write_text("ubi0:rootfs / ubifs ro 0 0\n")
    for name in m.FILES:
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    original = m.digest(b"fixture")
    before = snapshot(app=original, battery=original, splash_a=original, splash_b=original)
    names = ("control.sh", "rc.installed", "BoseApp.candidate", "splash.candidate")
    payload = {name: name.encode() for name in names}
    hashes = {name: m.digest(value) for name, value in payload.items()}
    payload["SHA256SUMS"] = "".join(f"{h}  {n}\n" for n, h in hashes.items()).encode()
    data = archive(payload)
    receipt = f"{original}  splash.original\n".encode()

    def run(operation="stage", *, nv="24000", root="1024", fault=""):
        assert operation in {"stage", "receipt"}
        sha = m.digest(data if operation == "stage" else receipt)
        command = wire.mutation_command(operation, before, hashes, sha, archive_size=len(data))
        # Fail before execution if a new device path or command needs modelling.
        command = re.sub(r"/(mnt|usr|opt|proc)/", r"$PWD_FIXTURE/\1/", command)
        assert not re.search(r"(?<![\w$*])/[a-zA-Z]", command.replace("/dev/null", ""))
        result = subprocess.run(
            ["/bin/sh", "-c", STUBS + command], timeout=5, capture_output=True,
            input=data[:512] if fault == "short" else data if operation == "stage" else b"",
            env={"PATH": str(tmp_path / "bin"), "NV": nv, "ROOT_SPACE": root,
                 "PWD_FIXTURE": str(tmp_path), "FAULT": fault},
        )
        if result.returncode == 0:
            assert result.stdout == (receipt if operation == "stage" else f"{sha}\n".encode())
        return result
    return run


@pytest.mark.parametrize("nv,root", [("23999", "1024"), ("24000", "1023"), ("?", "1024")])
def test_storage_changed_before_upload(stage, nv, root):
    assert stage(nv=nv, root=root).returncode != 0
    assert not list(BASE.parent.iterdir())


@pytest.mark.parametrize("fault", ["short", "sync"])
def test_failed_staging_is_neither_published_nor_replaced(stage, fault):
    assert stage(fault=fault).returncode != 0
    upload = BASE.with_name(BASE.name + "-upload") / "incoming.tar"
    retained = upload.read_bytes()
    assert not BASE.exists()
    assert stage().returncode != 0
    assert upload.read_bytes() == retained


@pytest.mark.parametrize("fault", ["sync", "reboot", ""])
def test_only_durable_same_boot_receipt_is_published(stage, fault):
    result = stage()
    assert result.returncode == 0, result.stderr
    assert not BASE.with_name(BASE.name + "-upload").exists()
    if fault == "reboot":
        BOOT.write_text(SECOND_BOOT + "\n")
    written = stage("receipt", fault=fault)
    receipt = BASE / "backup.receipt"
    if fault:
        assert written.returncode and not receipt.exists()
    else:
        assert written.returncode == 0, written.stderr
        assert receipt.read_text() == m.digest(result.stdout) + "\n"
    assert stage("receipt").returncode != 0
    assert not (BASE / "enabled").exists()
