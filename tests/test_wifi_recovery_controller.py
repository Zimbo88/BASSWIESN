"""Exercise the real controller with a temporary radio filesystem and no network."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration
SOURCE = Path(__file__).resolve().parents[1] / "modules/radio-patches/wifi/control.sh.in"
ACK = "--ack-private-wifi-trial"
RECOVER = ("recover-once", ACK, "--attended-exclusive-channel-change-test")
PACKAGE = Path("trial")
ADDRESS = "1: eth0 inet 192.0.2.42/24 scope global eth0"
PROTECTED = "2: eth1 inet 192.0.2.25/24 scope global eth1"

# Identity and file ownership are simulated, not changed. No host curl, ip or sync in PATH.
STUBS = """
PATH="$PWD/bin"
id() { cat simulated-uid; }
stat() {
    if [ "$2" = %u ]; then echo 0; else command stat "$@"; fi
}
ip() { cat addresses; }
sync() { :; }
curl() {
    for url in "$@"; do :; done
    case "$url" in http://127.0.0.1:8090/*) :;; *) return 1;; esac
    echo "$url" >> requests
    if [ -f stop-at ] && [ "$(cat stop-at)" = "${folder##*/}/${url##*/}" ]; then
        bin/sh trial/control.sh stop >/dev/null
    fi
    cat "responses/${url##*/}.xml"
}
"""

# Test double for the foreground worker, not a radio firmware implementation.
# The real parent shell owns operation.lock; neither gate can run independently.
WORKER = """#!/bin/sh
set -eu
parent=$PPID
if [ -f stop-at-gate ]; then bin/sh trial/control.sh stop; fi
bin/sh trial/control.sh gate "$1" "$parent"
case "$1" in
    --probe)
        if [ -f setup-active ]; then echo '0 STATE_INELIGIBLE_NO_ACTION'; exit 8; fi
        echo '0 WIFI_LINK_READBACK_CONNECTED'
        if [ ! -f cleanup-failed ]; then echo '1 ASYNC_RESTORED_OFF'; fi
        if [ -f stop-after-probe ]; then bin/sh trial/control.sh stop; fi
        ;;
    --observe)
        if [ -f interrupted ]; then exit 13; fi
        if [ ! -f no-end ]; then echo '0 TRIAL_ENDED_NO_RECOVERY_WRITE'; fi
        if [ ! -f cleanup-failed ]; then echo '1 ASYNC_RESTORED_OFF'; fi
        ;;
    --recover-once)
        # A lost DHCP lease is allowed only at precommit. Protected addresses
        # and changed local settings must still abort the trial.
        cat after-loss > addresses
        if [ -f user-volume ]; then cat user-volume > responses/volume.xml; fi
        if [ -f stop-before-write ]; then bin/sh trial/control.sh stop; fi
        bin/sh trial/control.sh gate precommit "$parent"
        echo 'SIMULATED' > trial/recovery-used
        if [ -f interrupted ]; then exit 13; fi
        ;;
    *) exit 99;;
esac
"""


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(name: str, data: str) -> None:
    path = Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)


@pytest.fixture(autouse=True)
def radio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    monkeypatch.chdir(tmp_path)
    shell = getattr(request, "param", "bash")
    runner = shutil.which(shell)
    if runner is None:
        pytest.skip(f"{shell} is not installed")
    Path("bin").mkdir()
    Path("bin/sh").symlink_to(runner)
    for name in "cat cut tr mkdir rmdir sha256sum stat cmp awk grep".split():
        utility = runner if shell == "busybox" else shutil.which(name)
        assert utility is not None
        Path("bin", name).symlink_to(utility)
    PACKAGE.mkdir(mode=0o700)
    worker = PACKAGE / "wifi-agent"
    worker.write_text(WORKER)
    worker.chmod(0o700)
    for name, value in {
        "addresses": ADDRESS,
        "simulated-uid": "0",
        "after-loss": "",
        "sys/class/net/eth0/address": "02:00:00:00:00:42",
        "proc/module_type": "scm",
        "proc/variant": "mojo",
        "proc/sys/kernel/random/boot_id": "boot-one",
        "etc/FS_VERSION": "Example 27.0.6.46330.5043500",
        "opt/Bose/BoseApp": "synthetic image",
        "responses/info.xml": '<info deviceID="020000000042"><type>SoundTouch 30</type></info>',
        "responses/getZone.xml": "<zone />",
        "responses/now_playing.xml": '<nowPlaying source="STANDBY" />',
        "responses/sources.xml": "<sources />",
        "responses/presets.xml": "<presets />",
        "responses/volume.xml": "<volume>5</volume>",
    }.items():
        put(name, value)
    script = SOURCE.read_text()
    for token, value in {
        "DENIED_IPS": "192.0.2.25",
        "DENIED_IDS": "020000000025",
        "EXPECTED_IP": "192.0.2.42",
        "IDENTITY": "020000000042",
        "APP": digest(Path("opt/Bose/BoseApp")),
        "AGENT": digest(worker),
    }.items():
        script = script.replace(f"@{token}@", value)
    assert not re.search(r"@[A-Z_]+@", script)
    script = re.sub(r"(?m)^PATH=.*$", STUBS, script)
    script = script.replace("BASE=/mnt/nv/basswiesn-wifi-v2", 'BASE="$PWD/trial"')
    script = re.sub(r"(?<!\.)/(sys|proc|etc|opt)/", r"./\1/", script)
    assert 'BASE="$PWD/trial"' in script and 'PATH="$PWD/bin"' in script
    (PACKAGE / "control.sh").write_text(script)
    (PACKAGE / "SHA256SUMS").write_text(
        "".join(f"{digest(PACKAGE / name)}  {name}\n" for name in ("control.sh", "wifi-agent"))
    )


def run(*args: str, refusal: str | None = None) -> str:
    result = subprocess.run(
        ["bin/sh", "trial/control.sh", *args],
        env={"PATH": str(Path("bin").resolve())},
        capture_output=True,
        text=True,
        timeout=8,
    )
    if refusal is None:
        assert result.returncode == 0, result
    else:
        assert result.returncode != 0 and refusal in result.stdout + result.stderr, result
    return result.stdout


def prepare() -> None:
    run("prepare", ACK)
    backup = Path("offdevice-copy")
    shutil.copytree(PACKAGE / "START", backup)
    (PACKAGE / "offdevice-backup.receipt").write_text(digest(backup / "SHA256SUMS"))


@pytest.mark.parametrize("radio", ["bash", "busybox"], indirect=True)
def test_gated_worker_and_cleanup(radio: None) -> None:
    prepare()
    run("probe", ACK)
    assert "HARDWARE_ACCEPTANCE_NOT_IMPLIED" in run(*RECOVER)
    assert (PACKAGE / "recovery-used").read_text().strip() == "SIMULATED"
    assert "NOT_RUNNING" in run("status")
    put("addresses", ADDRESS)
    run(*RECOVER, refusal="RECOVERY_ALREADY_USED")
    assert "LINK_AND_AUDIO_REQUIRE_MANUAL_ACCEPTANCE" in run("verify-end")


@pytest.mark.parametrize(
    ("name", "value", "reason"),
    [
        ("addresses", ADDRESS + "\n" + PROTECTED, "PROTECTED_ADDRESS"),
        ("addresses", "", "ADDRESS_CHANGED"),
        ("simulated-uid", "1234", "ROOT_REQUIRED"),
        ("sys/class/net/eth1/address", "02:00:00:00:00:25", "PROTECTED_DEVICE"),
        ("sys/class/net/eth0/address", "02:00:00:00:00:99", "IDENTITY_MISMATCH"),
        ("proc/variant", "unknown", "VARIANT_MISMATCH"),
        ("proc/module_type", "sm2", "PLATFORM_MISMATCH"),
        ("etc/FS_VERSION", "27.0.6", "FIRMWARE_MISMATCH"),
        ("opt/Bose/BoseApp", "different image", "BOSEAPP_CHANGED"),
        ("trial/wifi-agent", "changed", "PACKAGE_INTEGRITY"),
    ],
)
def test_protection_precedes_transport(name: str, value: str, reason: str) -> None:
    put(name, value)
    run("prepare", ACK, refusal=reason)
    assert not Path("requests").exists()


@pytest.mark.parametrize(
    ("name", "value", "reason"),
    [
        ("now_playing", '<nowPlaying source="AUX" />', "STANDBY_REQUIRED"),
        ("getZone", '<zone master="other" />', "EMPTY_ZONE_REQUIRED"),
        ("info", '<info deviceID="other" />', "API_IDENTITY_MISMATCH"),
    ],
)
def test_snapshot_must_match(name: str, value: str, reason: str) -> None:
    put(f"responses/{name}.xml", value)
    run("prepare", ACK, refusal=reason)
    assert not (PACKAGE / "operation.lock").exists()


def test_off_device_backup_receipt_is_mandatory() -> None:
    run("prepare", ACK)
    run("probe", ACK, refusal="OFFDEVICE_RECEIPT_MISSING")
    put("trial/offdevice-backup.receipt", "different hash")
    run("probe", ACK, refusal="OFFDEVICE_RECEIPT_MISMATCH")
    assert not (PACKAGE / "PRE-probe").exists()


def test_acknowledgements_and_matching_boot_are_required() -> None:
    run("prepare", refusal="EXPLICIT_ACK_REQUIRED")
    prepare()
    run("probe", ACK)
    run("recover-once", ACK, refusal="CHANNEL_TEST_ACK_REQUIRED")
    put("proc/sys/kernel/random/boot_id", "boot-two")
    run(*RECOVER, refusal="BOOT_CHANGED")
    assert not (PACKAGE / "PRE-recover-once").exists()


@pytest.mark.parametrize(
    ("flag", "reason"),
    [
        ("setup-active", "WORKER_EXIT=8"),
        ("cleanup-failed", "CLEANUP_INCOMPLETE"),
    ],
)
def test_failed_probe_does_not_arm(flag: str, reason: str) -> None:
    prepare()
    Path(flag).touch()
    run("probe", ACK, refusal=reason)
    run(*RECOVER, refusal="SUCCESSFUL_PROBE_REQUIRED")


def test_stale_or_missing_controller_cannot_prepare_a_write() -> None:
    (PACKAGE / "operation.lock/recover-once.1234").mkdir(parents=True)
    run("gate", "precommit", "4321", refusal="CONTROLLER_REQUIRED")
    run("prepare", ACK, refusal="BUSY_OR_INTERRUPTED_OPERATION")
    assert not Path("requests").exists()


def test_stop_is_offline_and_blocks_new_operations() -> None:
    prepare()
    before = Path("requests").read_bytes()
    assert "STOP_REQUESTED" in run("stop")
    run("probe", ACK, refusal="STOP_REQUEST_PRESENT")
    assert Path("requests").read_bytes() == before


def test_stop_before_prepare_does_not_start_a_snapshot() -> None:
    run("stop")
    run("prepare", ACK, refusal="STOP_REQUEST_PRESENT")
    assert not Path("requests").exists() and not (PACKAGE / "START").exists()
    assert "NOT_RUNNING" in run("status")


def test_stop_never_follows_existing_symlink() -> None:
    (PACKAGE / "stop-request").symlink_to("../simulated-uid")
    run("stop", refusal="STOP_ALREADY_REQUESTED")
    assert Path("simulated-uid").read_text() == "0"
    assert not Path("requests").exists()


@pytest.mark.parametrize(
    ("file", "value", "reason"),
    [
        ("after-loss", PROTECTED, "PROTECTED_ADDRESS"),
        ("after-loss", ADDRESS.replace(".42/", ".43/"), "ADDRESS_CHANGED"),
        ("user-volume", "<volume>8</volume>", "STATE_CHANGED"),
    ],
)
def test_worker_rechecks_immediately_before_action(file: str, value: str, reason: str) -> None:
    prepare()
    run("probe", ACK)
    put(file, value)
    run(*RECOVER, refusal="WORKER_EXIT=1")
    assert reason in (PACKAGE / "recover-once.events").read_text()
    assert not (PACKAGE / "recovery-used").exists()


@pytest.mark.parametrize("radio", ["bash", "busybox"], indirect=True)
@pytest.mark.parametrize("stage", ["PRE-probe/volume", "PRE-probe/now_playing", "stop-at-gate", "stop-after-probe"])
def test_stopped_probe_never_arms_and_leaves_final_readback_available(radio: None, stage: str) -> None:
    prepare()
    if "/" in stage:
        put("stop-at", stage)
    else:
        Path(stage).touch()
    run("probe", ACK, refusal="WORKER_EXIT=1" if stage == "stop-at-gate" else "STOP_REQUEST_PRESENT")
    if "/" in stage:
        assert not (PACKAGE / "probe.events").exists()
        assert Path("requests").read_text().splitlines()[-1].endswith("/" + stage.split("/")[1])
    elif stage == "stop-at-gate":
        assert "STOP_REQUEST_PRESENT" in (PACKAGE / "probe.events").read_text()
    assert not (PACKAGE / "probe.pass").exists()
    assert "NOT_RUNNING" in run("status")
    before = Path("requests").read_bytes()
    run("stop", refusal="STOP_ALREADY_REQUESTED")
    run(*RECOVER, refusal="STOP_REQUEST_PRESENT")
    assert Path("requests").read_bytes() == before
    assert "PERSISTENT_STATE_READBACK_MATCH" in run("verify-end")


@pytest.mark.parametrize("stage", ["stop-before-write", "PRE-WRITE/now_playing"])
def test_stop_cancels_the_precommit_gate(stage: str) -> None:
    prepare()
    run("probe", ACK)
    if stage == "stop-before-write":
        Path(stage).touch()
    else:
        put("stop-at", stage)
    run(*RECOVER, refusal="WORKER_EXIT=1")
    assert "STOP_REQUEST_PRESENT" in (PACKAGE / "recover-once.events").read_text()
    assert (PACKAGE / "PRE-WRITE").exists() == (stage != "stop-before-write")
    assert not (PACKAGE / "recovery-used").exists()
    assert "NOT_RUNNING" in run("status")


@pytest.mark.parametrize(("flag", "reason"), [
    ("interrupted", "WORKER_EXIT=13"),
    ("no-end", "OBSERVATION_INCOMPLETE"),
    ("cleanup-failed", "CLEANUP_INCOMPLETE"),
])
def test_uncertain_observation_fences_an_earlier_probe(flag: str, reason: str) -> None:
    prepare()
    run("probe", ACK)
    Path(flag).touch()
    run("observe", ACK, refusal=reason)
    before = Path("requests").read_bytes()
    run("observe", ACK, refusal="SNAPSHOT_EXISTS")
    run(*RECOVER, refusal="OBSERVATION_INCOMPLETE")
    assert Path("requests").read_bytes() == before
    assert not (PACKAGE / "recovery-used").exists()
    assert "NOT_RUNNING" in run("status")


def test_partial_pre_observation_cannot_reuse_the_probes_successful_exit() -> None:
    prepare()
    run("probe", ACK)
    put("responses/volume.xml", "")
    run("observe", ACK, refusal="EMPTY_READBACK")
    assert not (PACKAGE / "observe.events").exists()
    # The last worker was the successful probe. Its exit code says nothing
    # about the interrupted attempt, even if the readback recovers later.
    assert (PACKAGE / "worker.exit").read_text().strip() == "0"
    put("responses/volume.xml", "<volume>5</volume>")
    before = Path("requests").read_bytes()
    run(*RECOVER, refusal="OBSERVATION_INCOMPLETE")
    assert Path("requests").read_bytes() == before
    assert not (PACKAGE / "PRE-recover-once").exists()


@pytest.mark.parametrize("radio", ["bash", "busybox"], indirect=True)
def test_interrupted_recovery_after_completed_observation_stays_consumed(radio: None) -> None:
    prepare()
    run("probe", ACK)
    run("observe", ACK)
    Path("interrupted").touch()
    run(*RECOVER, refusal="WORKER_EXIT=13")
    assert (PACKAGE / "recovery-used").read_text().strip() == "SIMULATED"
    assert run("status").splitlines() == ["NOT_RUNNING", "WORKER_EXIT=13"]
    before = Path("requests").read_bytes()
    put("addresses", ADDRESS)
    run(*RECOVER, refusal="RECOVERY_ALREADY_USED")
    assert Path("requests").read_bytes() == before
    put("responses/volume.xml", "<volume>9</volume>")
    run("verify-end", refusal="FINAL_STATE_DIVERGED")
    assert (PACKAGE / "START/volume.xml").read_text() == "<volume>5</volume>"
    assert "NOT_RUNNING" in run("status")
