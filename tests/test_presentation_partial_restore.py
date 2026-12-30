"""Install and restore using generated shell commands in a disposable fake filesystem."""
import asyncio
import json
import re
import subprocess
import tarfile
from pathlib import Path

import pytest

from basswiesn.app.services.setup_rebuild import presentation_model as model
from basswiesn.app.services.setup_rebuild import presentation_restore as restore
from basswiesn.app.services.setup_rebuild.presentation import SetupPresentation, baseline_digest
from basswiesn.app.services.setup_rebuild.presentation_selection import FLAGS
from test_presentation_controller import (
    ACK, BASE, LOGO, RC, STOCK, STUBS, WRITERS, digest, manifest, radio, run, utilities,  # noqa: F401
)
from test_setup_presentation import archive, rig  # noqa: F401

pytestmark = pytest.mark.integration
APP = Path("device/opt/Bose/BoseApp")
BATTERY = Path("device/opt/Bose/BatteryMonitor")
BOOT = Path("device/proc/sys/kernel/random/boot_id")
MOUNTS = Path("device/proc/mounts")


def _shell(command: str, *, fail: bool = False) -> bytes:
    # The controller fixture isolates PATH and replaces mount, standby and df.
    # Refuse to execute any generated script that still names a real path.
    command = re.sub(r"(?<!device)/(mnt|usr|opt|proc)/", r"device/\1/", command)
    command = command.replace("http://127.0.0.1:8090/", "mock:")
    script = f"set -eu\nBASE={BASE}\n" + STUBS + """
regular() { [ -f "$1" ] && [ ! -L "$1" ]; }
hash() { sha256sum "$1" | cut -d' ' -f1; }
""" + command
    assert "base=device/mnt/nv/" in script and 'PATH="$PWD/bin"' in script
    assert not re.search(r"(?<![\w$*])/[a-zA-Z]|https?://", script)
    Path("actions").write_text("")
    result = subprocess.run(
        ["bin/sh"], input=script, env={"PATH": str(Path("bin").resolve()), "FAULT": ""},
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode != 0) == fail, result
    if fail:
        assert not result.stdout
    else:
        assert result.stdout in ("RESTORE_CONFIGURED_REBOOT_REQUIRED\n", "ARCHIVED\n")
    return result.stdout.encode()


def _snapshot() -> dict[str, str]:
    def file_hash(path: Path) -> str:
        return model.digest(path.read_bytes()) if path.is_file() else "absent"

    marker = BASE / "selection"
    enabled = (BASE / "enabled").is_file()
    mounted = "BoseApp" in MOUNTS.read_text()
    return dict(
        base=restore.BASE if BASE.is_dir() else "none", boot=BOOT.read_text().strip(),
        root_ro="yes" if "ubifs ro" in MOUNTS.read_text() else "no", pending="no",
        selection="".join(marker.read_text().split()) if marker.is_file() else "none",
        enabled="yes" if enabled else "no", mounted="yes" if mounted else "no",
        bind_ro="yes" if mounted else "no", healthy=BOOT.read_text().strip() if enabled else "none",
        app=file_hash(APP), battery=file_hash(BATTERY), rc=file_hash(RC),
        rc_installed=file_hash(BASE / "rc.installed"), control=file_hash(BASE / "control.sh"),
        splash_a=file_hash(WRITERS[0]), splash_b=file_hash(WRITERS[1]),
        space="65536", root_space="65536",
    )


def _backup() -> dict[str, bytes]:
    paths = (
        APP, BATTERY, *WRITERS, RC, BASE / "control.sh", BASE / "rc.installed",
        BASE / "backup/rc.original", BASE / "backup/splash.original",
    )
    return {str(path.relative_to("device")): path.read_bytes() for path in paths if path.is_file()}


def _installed(monkeypatch, selection: str):
    monkeypatch.setattr(restore.policy, "APP_STOCK", digest("original app"))
    monkeypatch.setattr(restore.policy, "SPLASH_STOCK", digest(STOCK))
    monkeypatch.setattr(restore.policy, "SPLASH_LOGO", digest(LOGO))
    run("configure", *selection, ACK)
    display = selection[0] == "1"
    if display:
        APP.write_text("candidate app")
        MOUNTS.write_text(MOUNTS.read_text() + "ubi0:rootfs device/opt/Bose/BoseApp ubifs ro 0 0\n")
    snap = _snapshot()
    return snap, restore.restoration_plan(snap, _backup())


def _managed_restore(monkeypatch, fixture, before: dict[str, str]):
    service, row, transport, _ = fixture
    monkeypatch.setattr(restore.policy, "BATTERY_STOCK", digest("original battery"))
    monkeypatch.setattr(restore.policy, "ADOPTABLE_DISPLAY_IMAGES", frozenset({digest("candidate app")}))
    # Pin only the synthetic images. Use real classification, private archives,
    # phase transitions and independent per-device receipts.
    monkeypatch.setattr(model, "recipe", lambda: {
        "app": {"results": {digest("original app"): digest("candidate app")}},
        "reviewed_startups": [digest("preserved startup\n")],
    })
    parts = next(parts for parts, marker in FLAGS.items() if marker == before["selection"])
    receipt = {key: before[key] for key in ("control", "rc", "rc_installed", "app")}
    receipt.update(identity=row.device_id, verified=True, components=list(parts))
    restore.write_json_artifact(service.registry(row.device_id), "receipt.json", receipt)

    async def exchange(operation: str, **kwargs) -> bytes:
        transport.calls.append(operation)
        if operation == "inspect":
            return "".join(f"{key}={value}\n" for key, value in _snapshot().items()).encode()
        if operation == "backup":
            return archive(_backup())
        if operation == "cleanup_backup":
            # Archive removal is covered separately. Failure must not pretend
            # the cleanup succeeded or undo a verified restoration.
            raise restore.PresentationError("FIXTURE_ARCHIVE_RETAINED")
        assert operation in {"restore_original", "restore_archive"}
        return _shell(restore.restore_command(operation, kwargs["before"], kwargs["hashes"]))

    transport.exchange = exchange
    return restore.PresentationRestore(service), row, transport


@pytest.mark.parametrize("radio", [None, "preserved startup\n"], indirect=True)
@pytest.mark.parametrize("selection", ("01", "10", "11"))
def test_restore_never_replaces_unselected_files(monkeypatch, request, selection):
    previous = request.getfixturevalue("radio")
    before, plan = _installed(monkeypatch, selection)
    instance, row, transport = _managed_restore(monkeypatch, request.getfixturevalue("rig"), before)
    stable = [APP, BATTERY]
    if selection == "01" and previous:
        stable.append(RC)
    if selection == "10":
        stable.extend(WRITERS)
    originals = {path: (path.stat().st_ino, path.read_bytes()) for path in stable}
    assert asyncio.run(instance.prepare(row))["restore_prepared"]
    assert instance.state(row)["plan"] == plan
    assert not asyncio.run(instance.activate(row))["original_verified"]
    actions = Path("actions").read_text().splitlines()
    assert all((p.stat().st_ino, p.read_bytes()) == state for p, state in originals.items())
    assert ("remount,rw" in actions) == (selection[1] == "1")
    assert (f"publish {BASE}/restore-disabled" in actions) == (selection[0] == "1")
    assert not (BASE / "enabled").exists()
    assert (RC.read_text() if RC.exists() else None) == previous
    assert all(w.read_text() == STOCK for w in WRITERS)
    with pytest.raises(restore.PresentationError, match="RESTORE_READBACK_MISMATCH"):
        asyncio.run(instance.verify(row))
    assert "restore_archive" not in transport.calls

    # A reboot releases the bind. Until then the application must not change.
    BOOT.write_text("22222222-2222-2222-2222-222222222222\n")
    APP.write_text("original app")
    MOUNTS.write_text("ubi0:rootfs / ubifs ro 0 0\n")
    after = _snapshot()
    assert restore.restored(plan, after)
    for key in ("mounted", "enabled"):
        assert not restore.restored(plan, after | {key: "yes"})
    result = asyncio.run(instance.verify(row))
    assert result["original_verified"] and not result["presentation_cleanup"]["cleanup_verified"]
    assert instance.state(row)["phase"] == "VERIFIED"
    assert instance.service.managed(transport.target)["verified"] is False
    assert transport.calls.count("restore_original") == transport.calls.count("restore_archive") == 1
    assert not BASE.exists()
    assert restore.restored(plan, _snapshot())


@pytest.mark.parametrize("selection", ("01", "10"))
def test_changed_selection_cannot_turn_partial_restore_into_full_restore(monkeypatch, selection):
    before, plan = _installed(monkeypatch, selection)
    with pytest.raises(restore.PresentationError, match="SELECTION_MISMATCH"):
        restore.restore_command("restore_original", before, plan | {"selection": "11"})
    command = restore.restore_command("restore_original", before, plan)
    (BASE / "selection").write_text("1 1\n")
    _shell(command, fail=True)
    assert Path("actions").read_text() == ""
    assert (BASE / "enabled").exists() == (selection == "10")


def test_logo_restore_refuses_unexpected_startup_after_inspection(monkeypatch):
    before, plan = _installed(monkeypatch, "01")
    command = restore.restore_command("restore_original", before, plan)
    RC.write_text("changed after inspection\n")
    _shell(command, fail=True)
    assert Path("actions").read_text() == ""
    assert all(w.read_text() == LOGO for w in WRITERS)


@pytest.mark.parametrize("selection", ("01", "10"))
def test_staged_hook_and_verified_selection_are_bound_to_restore(monkeypatch, request, selection):
    before, _ = _installed(monkeypatch, selection)
    instance, row, transport = _managed_restore(monkeypatch, request.getfixturevalue("rig"), before)
    files = _backup()
    files[restore.BASE.lstrip("/") + "/rc.installed"] = b"changed hook"
    with pytest.raises(restore.PresentationError, match="CONTROLLER_BACKUP_DIVERGED"):
        restore.restoration_plan(before, files)
    asyncio.run(instance.prepare(row))
    changed = instance.service.managed(transport.target) | {"components": ["display", "bootlogo"]}
    restore.write_json_artifact(instance.service.registry(row.device_id), "receipt.json", changed)
    with pytest.raises(restore.PresentationError, match="EXISTING_INSTALL_UNVERIFIED"):
        asyncio.run(instance.activate(row))
    assert instance.state(row)["phase"] == "PREPARED"
    assert "restore_original" not in transport.calls


@pytest.mark.parametrize(("field", "value", "error"), [
    ("components", ["bootlogo", "bootlogo"], "RECEIPT_CORRUPT"),
    ("components", None, "RECEIPT_CORRUPT"),
    ("identity", "BB11BB22CC33", "EXISTING_INSTALL_REVIEW_REQUIRED"),
    ("verified", 1, "EXISTING_INSTALL_REVIEW_REQUIRED"),
    ("rc_installed", "0" * 64, "EXISTING_INSTALL_REVIEW_REQUIRED"),
])
def test_logo_restore_rejects_bad_receipt_before_backup(monkeypatch, request, field, value, error):
    before, _ = _installed(monkeypatch, "01")
    instance, row, transport = _managed_restore(monkeypatch, request.getfixturevalue("rig"), before)
    receipt = instance.service.managed(transport.target)
    receipt[field] = value
    restore.write_json_artifact(instance.service.registry(row.device_id), "receipt.json", receipt)
    with pytest.raises(model.PresentationError, match=error):
        asyncio.run(instance.prepare(row))
    assert transport.calls == ["inspect"]
    assert _snapshot() == before


def test_old_combined_receipt_cannot_authorize_logo_only_restore(monkeypatch, request):
    before, _ = _installed(monkeypatch, "01")
    instance, row, transport = _managed_restore(monkeypatch, request.getfixturevalue("rig"), before)
    old = instance.service.managed(transport.target)
    del old["components"]
    restore.write_json_artifact(instance.service.registry(row.device_id), "receipt.json", old)
    with pytest.raises(model.PresentationError, match="UPGRADE_REVIEW_REQUIRED"):
        asyncio.run(instance.prepare(row))
    assert transport.calls == ["inspect"]


@pytest.mark.parametrize("markers", [
    {"selection": "00"}, {"selection": "10"}, {"mounted": "yes"}, {"enabled": "yes"},
])
def test_stock_hashes_with_leftover_patch_state_do_not_authorize_install(request, markers):
    service, row, transport, _ = request.getfixturevalue("rig")
    transport.snap.update({"selection": "none", "enabled": "no", "mounted": "no"} | markers)
    with pytest.raises(model.PresentationError, match="INCONSISTENT_BASELINE"):
        asyncio.run(service.preflight(row))
    assert transport.calls == ["inspect"]


@pytest.mark.parametrize(("part", "startup"), [("display", None), ("bootlogo", b"existing startup\n")])
def test_prepare_binds_single_choice_to_verified_package(monkeypatch, request, part, startup):
    base, row, transport, _ = request.getfixturevalue("rig")
    row.backup_path += "-fresh"
    setup = SetupPresentation(base.adapter, {row.device_id: [part]})
    monkeypatch.setattr(setup, "transport", base.transport)

    def spec(original: bytes) -> dict:
        return {
            "results": {model.digest(original): model.digest(original + b"+")},
            "original_size": len(original), "payload_hex": "2b", "payload_sha256": model.digest(b"+"),
            "padding": 0, "changes": [],
        }

    # Only the synthetic originals match this recipe; no manufacturer bytes.
    files = {path: data for path, data in _backup().items() if path in model.FILES}
    for path, field, key in zip(model.FILES, ("app", "battery", "splash_a", "splash_b"),
                                ("APP_STOCK", "BATTERY_STOCK", "SPLASH_STOCK", "SPLASH_STOCK")):
        transport.snap[field] = model.digest(files[path])
        monkeypatch.setattr(model.policy, key, transport.snap[field])
    if startup is not None:
        transport.snap["rc"] = model.digest(startup)
        files["mnt/nv/rc.local"] = startup
    monkeypatch.setattr(model, "recipe", lambda: {
        "app": spec(files[model.FILES[0]]), "splash": spec(files[model.FILES[2]]),
        "reviewed_startups": [model.digest(b"existing startup\n")],
    })
    read = transport.exchange

    async def exchange(operation: str) -> bytes:
        if operation != "backup":
            return await read(operation)
        transport.calls.append(operation)
        return archive(files)

    transport.exchange = exchange
    asyncio.run(setup.prepare(row))
    state = setup.state(row)
    assert state["components"] == [part] and state["phase"] == "PREPARED"
    assert transport.calls == ["inspect", "backup", "inspect"]
    # Both candidates are staged privately. Only the recorded component is authorized.
    with tarfile.open(setup.root(row) / "candidate.private.tar", mode="r:") as package:
        members = {member.name: package.extractfile(member).read() for member in package}
    assert members["BoseApp.candidate"] == files[model.FILES[0]] + b"+"
    assert members["splash.candidate"] == files[model.FILES[2]] + b"+"
    assert {name: model.digest(data) for name, data in members.items()
            if name != "SHA256SUMS"} == state["hashes"]
    assert row.device_id.encode() in members["control.sh"]
    hook = members["rc.installed"]
    assert (b"backup/rc.original" in hook) == (startup is not None)
    if startup is not None:
        assert model.digest(startup).encode() in hook
    else:
        # A zero-byte file is still a file. It cannot prove a previously
        # absent startup script remained absent throughout the backup.
        with pytest.raises(model.PresentationError, match="STARTUP_BACKUP_DIVERGED"):
            model.package(transport.target, transport.snap, files | {"mnt/nv/rc.local": b""})
    with pytest.raises(model.PresentationError, match="STARTUP_BACKUP_DIVERGED"):
        model.package(transport.target, transport.snap, files | {"mnt/nv/rc.local": b"unexpected"})
    with pytest.raises(model.PresentationError, match="BACKUP_DIVERGED"):
        model.package(transport.target, transport.snap, files | {model.FILES[-1]: b"unexpected"})


def _undone(monkeypatch, request, selection="10"):
    # This is the setup job rollback path, distinct from a later "Original"
    # action. Preserve separate copies of the unmodified files and candidates.
    before = _snapshot() | dict(base="none", control="absent", rc_installed="absent")
    firmware = archive({k: v for k, v in _backup().items() if k in (*model.FILES, "mnt/nv/rc.local")})
    names = sorted(["BoseApp.candidate", "splash.candidate", "rc.installed", "control.sh"])
    manifest(BASE, names)
    hashes = {name: model.digest((BASE / name).read_bytes()) for name in names}
    candidate = archive({name: (BASE / name).read_bytes() for name in [*names, "SHA256SUMS"]})
    current, _ = _installed(monkeypatch, selection)
    instance, row, transport = _managed_restore(monkeypatch, request.getfixturevalue("rig"), current)
    service = instance.service
    parts = service.managed(transport.target)["components"]
    root = service.root(row)
    value = {
        "identity": row.device_id, "before": before, "mode": "install", "components": parts,
        "hashes": hashes, "activation_boot": before["boot"],
        "backup_sha256": restore.write_artifact(root, "firmware.private.tar", firmware).sha256,
        "package_sha256": restore.write_artifact(root, "candidate.private.tar", candidate).sha256,
    }
    service.save(row, value, "VERIFIED")
    row.state = "ROLLBACK_PENDING"
    row.evidence_json = json.dumps({
        "presentation_prepared": True, "presentation_write_started": True, "presentation_changed": True,
        "presentation_backup_sha256": value["backup_sha256"], "requested_patches": parts,
        "presentation_baseline_sha256": baseline_digest(value),
    })
    exchange = transport.exchange

    async def simulate(operation: str, **kwargs) -> bytes:
        if operation != "undo":
            return await exchange(operation, **kwargs)
        assert list(kwargs["components"]) == parts
        # An active display bind is released only by the simulated reboot.
        return subprocess.check_output(
            ["bin/sh", str(BASE / "control.sh"), "configure", "0", "0", ACK],
            env={"PATH": str(Path("bin").resolve()), "FAULT": ""}, timeout=5,
        )

    transport.exchange = simulate
    assert asyncio.run(service.undo(row))
    BOOT.write_text("22222222-2222-2222-2222-222222222222\n")
    APP.write_text("original app")
    MOUNTS.write_text("ubi0:rootfs / ubifs ro 0 0\n")
    asyncio.run(service.verify_undo(row))
    assert service.state(row)["phase"] == "ROLLED_BACK"
    return service, row, transport


@pytest.mark.parametrize("radio", [None, "preserved startup\n"], indirect=True)
@pytest.mark.parametrize("selection", ("01", "10", "11"))
def test_job_undo_releases_slot_without_deleting_archive(monkeypatch, request, selection):
    service, row, transport = _undone(monkeypatch, request, selection)
    directory = BASE.with_name(BASE.name + ".restored-" + service.state(row)["rollback_boot"])
    old_inode = BASE.stat().st_ino
    result = asyncio.run(restore.archive_undone(service, row))
    assert result == {"archive_verified": True, "status": "ARCHIVED"}
    assert not BASE.exists() and directory.stat().st_ino == old_inode
    assert (directory / "selection").read_text() == "0 0\n"
    assert (directory / "backup/splash.original").read_text() == STOCK
    assert model.classify(transport.target, _snapshot(), service.managed(transport.target)) == "install"
    assert "cleanup_remove" not in transport.calls


@pytest.mark.parametrize("fault", [
    "old", "new_boot", "stale_registry", "staged_hook", "selection", "activated", "backup", "candidate",
])
def test_undo_archive_requires_exact_inactive_package(monkeypatch, request, fault):
    service, row, transport = _undone(monkeypatch, request)
    if fault == "old":
        value = service.state(row)
        del value["components"]
        service.save(row, value, "ROLLED_BACK")
    elif fault == "new_boot":
        BOOT.write_text("33333333-3333-3333-3333-333333333333\n")
    elif fault == "stale_registry":
        service_receipt = service.managed(transport.target) | {"baseline_sha256": "a" * 64}
        restore.write_json_artifact(service.registry(row.device_id), "receipt.json", service_receipt)
    elif fault == "staged_hook":
        (BASE / "rc.installed").write_text("replaced")
    elif fault == "selection":
        (BASE / "selection").write_text("1 0\n")
    elif fault == "activated":
        (BASE / "enabled").write_text("PERSISTENT_USER_OPT_IN\n")
    elif fault == "backup":
        (service.root(row) / "firmware.private.tar").write_bytes(b"corrupt")
    else:
        (service.root(row) / "candidate.private.tar").write_bytes(b"corrupt")
    result = asyncio.run(restore.archive_undone(service, row))
    assert result == {"archive_verified": False, "status": "MANUAL_REVIEW_REQUIRED"}
    assert BASE.is_dir() and "restore_archive" not in transport.calls


@pytest.mark.parametrize("change", ["backup", "selection", "boot"])
def test_undo_rechecks_local_proof_after_inactive_radio_readback(monkeypatch, request, change):
    service, row, transport = _undone(monkeypatch, request, "10")
    exchange = transport.exchange
    root = service.root(row)
    original = (root / "firmware.private.tar").read_bytes()
    changed = False

    async def lose_proof(operation: str, **kwargs) -> bytes:
        nonlocal changed
        result = await exchange(operation, **kwargs)
        if operation == "inspect":
            changed = True
            if change == "backup":
                (root / "firmware.private.tar").write_bytes(original[:-1])
            elif change == "selection":
                proof = json.loads(row.evidence_json)
                proof["requested_patches"] = ["bootlogo"]
                row.evidence_json = json.dumps(proof)
            else:
                state = service.state(row)
                state["activation_boot"] = state["rollback_observed"]["boot"]
                service.save(row, state, "ROLLED_BACK")
        return result

    transport.exchange = lose_proof
    assert asyncio.run(restore.archive_undone(service, row)) == {
        "archive_verified": False, "status": "MANUAL_REVIEW_REQUIRED",
    }
    assert changed and BASE.is_dir()
    assert "restore_archive" not in transport.calls
    assert not (root / "undo-archive.json").exists()
    assert (BASE / "backup/splash.original").read_text() == STOCK


def test_uncertain_archive_reply_never_replays_move(monkeypatch, request):
    service, row, transport = _undone(monkeypatch, request, "01")
    exchange = transport.exchange

    async def lose_reply(operation: str, **kwargs) -> bytes:
        reply = await exchange(operation, **kwargs)
        if operation == "restore_archive":
            raise TimeoutError("response lost after move")
        return reply

    transport.exchange = lose_reply
    for _ in range(2):
        assert asyncio.run(restore.archive_undone(service, row))["status"] == "MANUAL_REVIEW_REQUIRED"
    assert not BASE.exists() and transport.calls.count("restore_archive") == 1
    assert service.state(row)["phase"] == "ROLLED_BACK"
    intent = json.loads((service.root(row) / "undo-archive.json").read_text())
    assert intent["phase"] == "ARCHIVE_INTENT" and intent["archive_verified"] is False


@pytest.mark.parametrize("name", ["rc.installed", "selection", "backup.receipt", "BoseApp.candidate"])
def test_undo_archive_rechecks_inactive_files_at_rename(monkeypatch, request, name):
    service, row, transport = _undone(monkeypatch, request)
    exchange = transport.exchange

    async def race(operation: str, **kwargs) -> bytes:
        if operation != "restore_archive":
            return await exchange(operation, **kwargs)
        command = restore.restore_command(operation, kwargs["before"], kwargs["hashes"])
        (BASE / name).write_bytes(b"changed after inspection")
        _shell(command, fail=True)
        raise restore.PresentationError("FIXTURE_PRECONDITION_CHANGED")

    transport.exchange = race
    result = asyncio.run(restore.archive_undone(service, row))
    assert result["status"] == "MANUAL_REVIEW_REQUIRED"
    assert BASE.is_dir() and (BASE / name).read_bytes() == b"changed after inspection"
    assert Path("actions").read_text() == ""


def test_move_reply_without_filesystem_readback_is_not_success(monkeypatch, request):
    service, row, transport = _undone(monkeypatch, request, "01")
    exchange = transport.exchange

    async def acknowledge_only(operation: str, **kwargs) -> bytes:
        if operation == "restore_archive":
            return b"ARCHIVED\n"
        return await exchange(operation, **kwargs)

    transport.exchange = acknowledge_only
    result = asyncio.run(restore.archive_undone(service, row))
    assert result == {"archive_verified": False, "status": "MANUAL_REVIEW_REQUIRED"}
    assert BASE.is_dir() and service.state(row)["phase"] == "ROLLED_BACK"
