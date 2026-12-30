"""Run the presentation transaction against synthetic files only, never on a radio."""

import hashlib
from pathlib import Path
import re
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.integration
SOURCE = Path(__file__).resolve().parents[1] / "basswiesn/app/services/setup_rebuild/presentation_assets/control.sh.in"
BASE = Path("device/mnt/nv/basswiesn-standard-presentation")
RC = BASE.parent / "rc.local"
WRITERS = (Path("device/usr/bin/splash-write"), Path("device/opt/Bose/splash-write"))
STOCK, LOGO = "original writer", "replacement writer"
ACK = "--ack-private-radio-patches"

# Only local file utilities are present in PATH. Neither the system mount table
# nor any actual mount, network, sync, process lookup or reboot is used.
STUBS = r"""
PATH="$PWD/bin"
TRACE="$PWD/actions"
sync() { :; }
pidof() { return 1; }
curl() { printf '%s\n' '<nowPlaying source="STANDBY"/>'; }
df() {
 available=65536
 if [ "$FAULT" = no-space ]; then
  printf 'no-space\n' >> "$TRACE"
  available=0
 fi
 printf 'fixture\nvolume 65536 0 %s\n' "$available"
}
stat() {
 case "$2" in
  %u:%g:%a:%h) printf '0:0:755:1\n';;
  *) command stat "$@";;
 esac
}
mount() {
 printf '%s\n' "$2" >> "$TRACE"
 if [ "$FAULT:$2" = disable-failed:bind ] || [ "$FAULT:$2" = signal:bind ]; then
  command cp "$BASE/BoseApp.candidate" "$4"
  if [ "$FAULT" = signal ]; then kill -TERM "$$"; fi
  return 0
 fi
 case "$2" in
  remount,rw|remount,ro) printf 'ubi0:rootfs / ubifs %s 0 0\n' "${2#remount,}" > device/proc/mounts;;
  *) return 71;;
 esac
}
umount() {
 printf 'undo-bind\n' >> "$TRACE"
 printf 'original app' > "$1"
}
cp() {
 for dst in "$@"; do :; done
 case "$dst" in
  */splash-write.*)
   if [ "$FAULT" = second-copy ] && [ -f first-copy ]; then
    printf 'second-copy\n' >> "$TRACE"; return 72
   fi
   printf 'copied\n' > first-copy;;
 esac
 command cp "$@"
}
mv() {
 for dst in "$@"; do :; done
 case "$FAULT:$dst" in
  selection-move:"$BASE/selection"|enable-move:"$BASE/enabled"|disable-failed:"$BASE/disabled")
   printf '%s\n' "$FAULT" >> "$TRACE"; return 73;;
 esac
 printf 'publish %s\n' "$dst" >> "$TRACE"
 command mv "$@"
}
"""


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def manifest(directory, names):
    data = "".join(f"{digest((directory / name).read_text())}  {name}\n" for name in names)
    (directory / "SHA256SUMS").write_text(data)
    return digest(data)


@pytest.fixture(params=["system", "busybox"] if shutil.which("busybox") else ["system"])
def utilities(request):
    if request.param == "busybox":
        available = subprocess.check_output(["busybox", "--list"], text=True).splitlines()
        return {name: shutil.which("busybox") for name in available}
    return {}


@pytest.fixture(autouse=True)
def radio(tmp_path, monkeypatch, request, utilities):
    monkeypatch.chdir(tmp_path)
    Path("bin").mkdir()
    for name in "sh cat cut mkdir rmdir sha256sum stat cmp awk grep cp mv chmod".split():
        utility = utilities.get(name) or shutil.which(name)
        assert utility is not None
        Path("bin", name).symlink_to(utility)
    for directory in (BASE / "backup", Path("device/proc/sys/kernel/random"), *(w.parent for w in WRITERS)):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    Path("device/proc/mounts").write_text("ubi0:rootfs / ubifs ro 0 0\n")
    Path("device/proc/sys/kernel/random/boot_id").write_text("11111111-1111-1111-1111-111111111111\n")
    Path("device/opt/Bose/BoseApp").write_text("original app")
    Path("device/opt/Bose/BatteryMonitor").write_text("original battery")
    for writer in WRITERS:
        writer.write_text(STOCK)
    (BASE / "backup/splash.original").write_text(STOCK)
    originals = ["splash.original"]
    previous = getattr(request, "param", None)
    if previous:
        RC.write_text(previous)
        (BASE / "backup/rc.original").write_text(previous)
        originals.append("rc.original")
    (BASE / "backup.receipt").write_text(manifest(BASE / "backup", originals) + "\n")
    (BASE / "splash.candidate").write_text(LOGO)
    (BASE / "BoseApp.candidate").write_text("candidate app")
    (BASE / "rc.installed").write_text("installed startup")

    script = SOURCE.read_text()
    script = re.sub(r"(?ms)^identity\(\) \{.*?^\}", "identity() { :; }", script)
    script = re.sub(r"(?ms)^battery_known\(\) \{.*?^\}", "battery_known() { :; }", script)
    script = re.sub(r"(?m)^PATH=.*$", lambda _: STUBS, script)
    for key, value in {
        "APP": digest("original app"), "PATCH": digest("candidate app"), "BATTERY": digest("original battery"),
        "SPLASH": digest(STOCK), "LOGO": digest(LOGO), "RC_BEFORE": digest(previous) if previous else "absent",
    }.items():
        script = re.sub(rf"(?m)^{key}=.*$", f"{key}={value}", script)
    script = re.sub(r"(?<!device)/(mnt|usr|opt|proc)/", r"device/\1/", script)
    script = script.replace("/dev/null", "discard").replace("/bin/sh", "unavailable-shell")
    script = script.replace("http://127.0.0.1:8090/", "mock:")
    assert 'PATH="$PWD/bin"' in script and "BASE=device/mnt/nv/" in script
    assert not re.search(r"(?<![\w$*])/[a-zA-Z]", script)
    (BASE / "control.sh").write_text(script)
    manifest(BASE, ["control.sh", "rc.installed", "splash.candidate", "BoseApp.candidate"])
    return previous


def run(*args, fault=""):
    Path("actions").write_text("")
    result = subprocess.run(
        ["bin/sh", str(BASE / "control.sh"), *args],
        env={"PATH": str(Path("bin").resolve()), "FAULT": fault}, capture_output=True, text=True, timeout=5,
    )
    if args[0] == "configure":
        assert (result.returncode == 0) == (not fault), result
        assert ("CONFIGURED;" in result.stdout) == (not fault)
    assert Path("device/proc/mounts").read_text() == "ubi0:rootfs / ubifs ro 0 0\n"
    assert Path("device/opt/Bose/BoseApp").read_text() == "original app"
    assert Path("device/opt/Bose/BatteryMonitor").read_text() == "original battery"
    return Path("actions").read_text().splitlines()


def test_insufficient_space_refuses_before_writable_root():
    actions = run("configure", "1", "1", ACK, fault="no-space")
    assert "no-space" in actions and "remount,rw" not in actions
    assert all(w.read_text() == STOCK for w in WRITERS)
    assert not (BASE / "enabled").exists() and not RC.exists()


def test_failed_disable_does_not_skip_emergency_unbind():
    run("configure", "1", "1", ACK)
    actions = run("cold", fault="disable-failed")
    assert actions == ["bind", "remount,bind,ro", "disable-failed", "undo-bind"]
    # Even though the marker could not be renamed, pending blocks a second bind.
    assert "bind" not in run("cold")


def test_interrupted_cold_start_does_not_release_the_partial_bind():
    run("configure", "1", "1", ACK)
    actions = run("cold", fault="signal")
    assert actions[0] == "bind" and actions[-1] == "undo-bind"
    assert (BASE / "pending").exists()
    assert not (BASE / "enabled").exists()


def test_unconfirmed_boot_is_retained_and_only_older_inactive_fallback_can_be_undone():
    run("configure", "1", "1", ACK)
    assert "bind" in run("cold")
    attempted = (BASE / "pending").read_text()
    assert "remount,rw" not in run("configure", "0", "0", ACK, fault="same-boot")
    Path("device/proc/sys/kernel/random/boot_id").write_text("22222222-2222-2222-2222-222222222222\n")
    assert "remount,rw" not in run("configure", "1", "1", ACK, fault="blocked-retry")
    run("configure", "0", "0", ACK)
    assert (BASE / "previous-unconfirmed-boot").read_text() == attempted
    assert not (BASE / "pending").exists() and not RC.exists()
    assert all(w.read_text() == STOCK for w in WRITERS)


@pytest.mark.parametrize("nil_current", [False, True])
def test_fallback_refuses_nil_boot_identity_on_either_side(nil_current):
    run("configure", "1", "1", ACK)
    assert "bind" in run("cold")
    pending = BASE / "pending"
    current = Path("device/proc/sys/kernel/random/boot_id")
    invalid = current if nil_current else pending
    invalid.write_text("00000000-0000-0000-0000-000000000000\n")
    assert "remount,rw" not in run("configure", "0", "0", ACK, fault="nil-boot")
    assert pending.exists() and not (BASE / "previous-unconfirmed-boot").exists()


def test_second_copy_failure_keeps_both_original_writers():
    actions = run("configure", "1", "1", ACK, fault="second-copy")
    assert "second-copy" in actions and "remount,ro" in actions
    for writer in WRITERS:
        assert writer.read_text() == STOCK and f"publish {writer}" not in actions
    assert not (BASE / "enabled").exists()


@pytest.mark.parametrize("fault", ["selection-move", "enable-move"])
def test_failed_commit_never_arms_display(fault):
    actions = run("configure", "1", "1", ACK, fault=fault)
    assert fault in actions
    assert not (BASE / "enabled").exists()
    assert "bind" not in run("cold")


@pytest.mark.parametrize("radio", [None, "preserved startup\n"], indirect=True)
def test_configure_then_undo_restores_both_writers_and_previous_startup(radio):
    actions = run("configure", "1", "1", ACK)
    assert all(w.read_text() == LOGO for w in WRITERS)
    assert RC.read_text() == (BASE / "rc.installed").read_text()
    assert (BASE / "selection").read_text() == "1 1\n"
    assert (BASE / "enabled").read_text().strip()
    run("configure", "0", "0", ACK)
    assert all(w.read_text() == STOCK for w in WRITERS)
    assert (BASE / "selection").read_text() == "0 0\n"
    assert not (BASE / "enabled").exists()
    assert (RC.read_text() if RC.exists() else None) == radio
    assert actions.index(f"publish {BASE}/selection") < actions.index(f"publish {BASE}/enabled")


@pytest.mark.parametrize(("display", "logo"), [("1", "0"), ("0", "1")])
def test_independent_display_and_logo_selections(display, logo):
    run("configure", display, logo, ACK)
    assert (BASE / "selection").read_text() == f"{display} {logo}\n"
    assert (BASE / "enabled").exists() == RC.exists() == (display == "1")
    assert all(w.read_text() == (LOGO if logo == "1" else STOCK) for w in WRITERS)
    assert run("cold").count("bind") == int(display)


@pytest.mark.parametrize("radio", [None, "preserved startup\n"], indirect=True)
@pytest.mark.parametrize(("display", "logo"), [("1", "0"), ("0", "1")])
def test_install_and_undo_do_not_republish_unselected_component(radio, display, logo):
    untouched = WRITERS if logo == "0" else (RC,)
    inodes = {path: path.stat().st_ino if path.exists() else None for path in untouched}
    for flags in [(display, logo), ("0", "0")]:
        actions = run("configure", *flags, ACK)
        if logo == "0":
            assert "remount,rw" not in actions
        for path, inode in inodes.items():
            assert f"publish {path}" not in actions
            assert (path.stat().st_ino if path.exists() else None) == inode
    assert (RC.read_text() if RC.exists() else None) == radio
    assert all(w.read_text() == STOCK for w in WRITERS)


@pytest.mark.parametrize(("display", "logo"), [("1", "0"), ("0", "1")])
def test_single_selection_never_removes_an_existing_component(display, logo):
    run("configure", "1", "1", ACK)
    assert run("configure", display, logo, ACK, fault="already-active") == []
    assert (BASE / "enabled").is_file() and (BASE / "selection").read_text() == "1 1\n"
    assert RC.read_text() == (BASE / "rc.installed").read_text()
    assert all(w.read_text() == LOGO for w in WRITERS)


@pytest.mark.parametrize("fault", [None, "selection", "lock", "empty-enabled", "mixed-writers"])
def test_cold_bind_requires_committed_display_selection(fault):
    run("configure", "1", "1", ACK)
    if fault == "selection":
        (BASE / "selection").write_text("1 invalid\n")
    elif fault == "lock":
        (BASE / "lock").mkdir()
    elif fault == "empty-enabled":
        (BASE / "enabled").write_text("")
    elif fault == "mixed-writers":
        WRITERS[1].write_text(STOCK)
    actions = run("cold")
    # A complete configuration reaches the simulated (always refused) bind.
    # A partial commit must not even create a pending boot attempt.
    assert actions.count("bind") == int(fault is None), actions
    if fault:
        assert not (BASE / "pending").exists()


@pytest.mark.parametrize("interrupted", [
    BASE / "selection.next", BASE / "enabled.next", BASE / "rc.restore",
    RC.with_suffix(".local.basswiesn-new"), *(w.with_suffix(".basswiesn-new") for w in WRITERS),
], ids=lambda path: str(path.relative_to("device")))
def test_cold_does_not_consume_or_replay_interrupted_files(interrupted):
    run("configure", "1", "1", ACK)
    interrupted.write_text("partial")
    assert "bind" not in run("cold")
    assert not (BASE / "pending").exists()
    assert interrupted.read_text() == "partial"
