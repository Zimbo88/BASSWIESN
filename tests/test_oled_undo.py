"""Undo and archive the optional display data in a disposable simulated radio."""
from dataclasses import replace

import pytest

from basswiesn.app.services.setup_rebuild import presentation_cleanup as cleanup
from basswiesn.app.services.setup_rebuild import presentation_oled as oled
from basswiesn.app.services.setup_rebuild import presentation_restore as restore
from basswiesn.app.services.setup_rebuild.presentation import baseline_digest
from test_presentation_controller import BASE, manifest, radio, utilities  # noqa: F401
from test_presentation_partial_restore import (
    APP, BOOT, MOUNTS, _backup, _installed, _shell, _snapshot, _undone,
)
from test_setup_presentation import SECOND_BOOT, archive, rig  # noqa: F401

pytestmark = pytest.mark.integration
DATA = b"synthetic display package"


def _package(monkeypatch):
    digest = restore.digest(DATA)
    monkeypatch.setattr(restore, "OLED_SHA", digest)
    monkeypatch.setattr(oled, "OLED_SHA", digest)
    (BASE / oled.OLED_NAME).write_bytes(DATA)
    return digest


@pytest.mark.parametrize("selection", ("10", "11"))
def test_original_requires_stock_then_absence(monkeypatch, selection):
    before, legacy = _installed(monkeypatch, selection)
    assert "oled_candidate" not in legacy
    for bad in ("invalid", "stock"):
        with pytest.raises(restore.PresentationError, match="OLED"):
            restore.restoration_plan(before | {"oled": bad}, _backup())
    digest = _package(monkeypatch)
    before["oled"] = "active"
    plan = restore.restoration_plan(before, _backup())
    assert plan == legacy | {"oled_candidate": digest}
    _shell(restore.restore_command("restore_original", before, plan))
    BOOT.write_text(SECOND_BOOT + "\n")
    APP.write_text("original app")
    MOUNTS.write_text("ubi0:rootfs / ubifs ro 0 0\n")
    rebooted = _snapshot()
    assert not restore.restored(plan, rebooted)
    for bad in ("none", "active", "invalid"):
        assert not restore.restored(plan, rebooted | {"oled": bad})
    rebooted["oled"] = "stock"
    assert restore.restored(plan, rebooted)
    command = restore.restore_command("restore_archive", rebooted, plan)
    # A new mount or changed package after the snapshot must stop the rename.
    original = MOUNTS.read_text()
    MOUNTS.write_text(original + "src device/opt/Bose/GermanStrings.txt tmpfs ro 0 0\n")
    _shell(command, fail=True)
    MOUNTS.write_text(original)
    (BASE / oled.OLED_NAME).write_bytes(b"changed")
    _shell(command, fail=True)
    (BASE / oled.OLED_NAME).write_bytes(DATA)
    _shell(command)
    final = _snapshot() | {"oled": "none"}
    assert restore.restored(plan, final)
    directory = plan["base"] + ".restored-" + plan["boot"]
    name = directory.split("/")[-1]
    for bad in ("stock", "active", "invalid"):
        leftover = final | {"oled": bad}
        assert not restore.restored(plan, leftover)
        with pytest.raises(restore.PresentationError, match="ORIGINAL_READBACK"):
            cleanup.cleanup_command("cleanup_backup", leftover, plan, directory)
    entries = {name: "dir", name + "/" + oled.OLED_NAME: digest}
    assert oled.require_unmounted() in cleanup.cleanup_command("cleanup_remove", final, plan, directory, entries)
    with pytest.raises(restore.PresentationError, match="CLEANUP_OLED"):
        cleanup.cleanup_command("cleanup_remove", final, plan, directory, {name: "dir"})


def test_undo_uses_five_member_manifest(monkeypatch, request):
    service, row, transport = _undone(monkeypatch, request)
    state = service.state(row)
    hashes = state["hashes"]
    hashes[oled.OLED_NAME] = _package(monkeypatch)
    manifest(BASE, sorted(hashes))
    raw = archive({name: (BASE / name).read_bytes() for name in [*hashes, "SHA256SUMS"]})
    state["package_sha256"] = restore.write_artifact(service.root(row), "candidate.private.tar", raw).sha256
    state["rollback_observed"]["oled"] = "stock"
    registry = service.managed(transport.target) | {"baseline_sha256": baseline_digest(state)}
    monkeypatch.setattr(service, "managed", lambda _: registry)
    current = _snapshot() | {"oled": "stock"}
    with pytest.raises(restore.PresentationError, match="OWNER_UNVERIFIED"):
        restore.archive_plan(service, row, state, transport.target, current)
    target = replace(transport.target, platform="scm", model="SoundTouch 30", variant="mojo")
    plan = restore.archive_plan(service, row, state, target, current)
    assert plan["oled_candidate"] == oled.OLED_SHA
    with pytest.raises(restore.PresentationError, match="HASH_INVALID"):
        restore.inactive_checks(current, plan | {"oled_candidate": "a" * 64})
    command = restore.restore_command("restore_archive", current, plan)
    manifest(BASE, sorted(set(hashes) - {oled.OLED_NAME}))
    _shell(command, fail=True)
    manifest(BASE, sorted(hashes))
    _shell(command)
    assert not BASE.exists()
