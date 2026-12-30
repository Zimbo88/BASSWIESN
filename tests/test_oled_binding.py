"""Cold OLED binding using synthetic files and inode aliases, never real mounts."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

import pytest

from basswiesn.app.services.setup_rebuild import presentation_oled as oled

pytestmark = pytest.mark.integration
MOUNTS = "tmpfs device/run tmpfs rw,nosuid 0 0\n"
NAMES = sorted(oled.ORIGINALS)

# Only whitelisted file utilities are on PATH. Hard links model the inode
# identity of a bind; the private table independently models its mount flags.
STUBS = r"""
set -eu
BASE=package
regular() { [ -f "$1" ] && [ ! -L "$1" ]; }
hash() { sha256sum "$1" | cut -d' ' -f1; }
pidof() { if [ "$FAULT" = running ]; then printf '421\n'; else return 1; fi; }
df() { printf 'fixture\nvolume 65536 0 65536\n'; }
stat() {
 if [ "$2" = %u:%a ]; then printf '0:%s\n' "$(command stat -c %a "$3")"
 else command stat "$@"; fi
}
mount() {
 case "$2" in
  bind)
   leaf=${4##*/}
   printf 'bind %s\n' "$leaf" >> actions
   if [ "$FAULT:$leaf" = "foreign:$SECOND" ]; then
    # A different owner raced the bind. Even matching bytes are not ours.
    cp "$3" "$4"
    printf 'foreign %s tmpfs ro 0 0\n' "$4" >> device/proc/mounts
    return 1
   fi
   ln -f "$3" "$4"
   printf 'local %s tmpfs rw 0 0\n' "$4" >> device/proc/mounts;;
  remount,bind,ro)
   leaf=${3##*/}
   if [ "$FAULT:$leaf" = "partial:$SECOND" ]; then return 1; fi
   if [ "$FAULT:$leaf" = "still-rw:$SECOND" ]; then return 0; fi
   awk -v p="$3" '$2==p {$4="ro"} {print}' device/proc/mounts > next
   mv next device/proc/mounts;;
  *) exit 70;;
 esac
}
umount() {
 leaf=${1##*/}
 printf 'undo %s\n' "$leaf" >> actions
 if [ "$FAULT:$leaf" = "stuck:$SECOND" ]; then return 1; fi
 ln -f "stock/$leaf" "$1"
 awk -v p="$1" '$2!=p' device/proc/mounts > next
 mv next device/proc/mounts
}
"""

EXERCISE = r"""
if oled_bind; then
 oled_check active || exit 71
 echo active
 if [ "$FAULT" = changed ]; then
  printf 'wrong data' > "$oled_tmp/$SECOND"
  if oled_check active; then exit 72; fi
 fi
else
 echo blocked
fi
if oled_release; then
 oled_check stock || exit 73
 echo restored
else
 echo incomplete
fi
"""


@pytest.fixture(params=["sh", "busybox"] if shutil.which("busybox") else ["sh"])
def radio(tmp_path, monkeypatch, request):
    monkeypatch.chdir(tmp_path)
    for folder in ("bin", "stock", "package", "device/opt/Bose", "device/proc", "device/run"):
        Path(folder).mkdir(parents=True)
    for name in "sh cat sha256sum cut stat awk mkdir tar ln mv cp".split():
        utility = shutil.which("busybox" if request.param == "busybox" else name)
        assert utility is not None
        Path("bin", name).symlink_to(utility)
    Path("device/proc/mounts").write_text(MOUNTS)
    Path("actions").touch()
    before, after = {}, {}
    package = Path("package", oled.OLED_NAME)
    with tarfile.open(package, "w") as archive:
        for name in NAMES:
            old, new = f"original:{name}".encode(), f"candidate:{name}".encode()
            before[name], after[name] = hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()
            Path("stock", name).write_bytes(old)
            Path("device/opt/Bose", name).write_bytes(old)
            item = tarfile.TarInfo(name)
            item.size = len(new)
            archive.addfile(item, io.BytesIO(new))
    monkeypatch.setattr(oled, "ORIGINALS", before)
    monkeypatch.setattr(oled, "_AFTER", after)
    monkeypatch.setattr(oled, "OLED_SHA", hashlib.sha256(package.read_bytes()).hexdigest())
    checks = re.sub(r"/(run|opt|proc)\b", r"device/\1", oled._checks())
    assert not re.search(r"(?<![\w$*])/[a-zA-Z]", checks)
    Path("test.sh").write_text(STUBS + checks + "\n" + EXERCISE)


def simulate(fault: str, expected: str) -> list[str]:
    result = subprocess.run(
        ["bin/sh", "test.sh"], env={"PATH": str(Path("bin").resolve()), "FAULT": fault, "SECOND": NAMES[1]},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0 and result.stdout.split() == expected.split(), result
    if "restored" in expected:
        assert Path("device/proc/mounts").read_text() == MOUNTS
        for name in NAMES:
            assert Path("device/opt/Bose", name).read_bytes() == f"original:{name}".encode()
    return Path("actions").read_text().splitlines()


@pytest.mark.parametrize("fault", ["", "changed"])
def test_complete_binding_checks_each_resource_then_restores_in_reverse(radio, fault):
    actions = simulate(fault, "active restored")
    assert actions == [f"bind {n}" for n in NAMES] + [f"undo {n}" for n in reversed(NAMES)]


def test_partial_second_bind_is_released_before_first(radio):
    assert simulate("partial", "blocked restored") == [
        f"bind {NAMES[0]}", f"bind {NAMES[1]}", f"undo {NAMES[1]}", f"undo {NAMES[0]}",
    ]


def test_foreign_mount_with_identical_data_never_touched(radio):
    assert simulate("foreign", "blocked incomplete") == [
        f"bind {NAMES[0]}", f"bind {NAMES[1]}", f"undo {NAMES[0]}",
    ]
    assert Path("device/proc/mounts").read_text() == MOUNTS + f"foreign device/opt/Bose/{NAMES[1]} tmpfs ro 0 0\n"


def test_running_app_blocks_even_staging(radio):
    assert simulate("running", "blocked restored") == []
    assert not Path("device/run/basswiesn-oled").exists()


def test_successful_command_without_read_only_mount_is_rejected(radio):
    assert simulate("still-rw", "blocked restored")[-1] == f"undo {NAMES[0]}"


def test_incomplete_release_not_reported_as_stock(radio):
    assert simulate("stuck", "active incomplete")[-1] == f"undo {NAMES[0]}"
    assert Path("device/proc/mounts").read_text() == MOUNTS + f"local device/opt/Bose/{NAMES[1]} tmpfs ro 0 0\n"
