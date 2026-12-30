"""Private data is an explicit addition to display setup, never a broader profile."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
import subprocess

import pytest

from basswiesn.app.services.setup_rebuild import presentation as service
from basswiesn.app.services.setup_rebuild import presentation_model as m
from basswiesn.app.services.setup_rebuild import presentation_oled as oled
from basswiesn.app.services.setup_rebuild import presentation_transport as wire
from test_setup_presentation import IDENTITY, TARGET, booted, rig as rig, snapshot

SCM = replace(TARGET, variant="mojo", platform="scm", model="SoundTouch 30")


def test_only_display_with_exact_optional_archive() -> None:
    core = {name: "1" * 64 for name in ("control.sh", "rc.installed", "BoseApp.candidate", "splash.candidate")}
    extended = core | {oled.OLED_NAME: oled.OLED_SHA}
    assert oled.valid_members(core)
    assert oled.valid_members(extended)
    for invalid in (extended | {oled.OLED_NAME: "a" * 64}, extended | {"unknown": "a" * 64}):
        with pytest.raises(m.PresentationError, match="PACKAGE_RECEIPT"):
            wire.mutation_command("stage", snapshot(), invalid, "0" * 64)
    with pytest.raises(m.PresentationError, match="PACKAGE_RECEIPT"):
        wire.mutation_command("activate", snapshot(), extended, "", components=("bootlogo",))
    with pytest.raises(m.PresentationError, match="DISPLAY_REQUIRED"):
        service.SetupPresentation(None, {IDENTITY: ["bootlogo"]}, private_oled={IDENTITY: (Path("."), "1"*64)})
    with pytest.raises(ValueError, match="UNREVIEWED"):
        oled.render_controller("", b"not the reviewed tar")


def test_new_controller_orders_cold_checks_before_launch_and_health(monkeypatch: pytest.MonkeyPatch) -> None:
    data = b"synthetic"
    monkeypatch.setattr(oled, "OLED_SHA", m.digest(data))
    template = (m.ASSETS / "control.sh.in").read_text()
    script = oled.render_controller(template, data)
    assert "OPTIONAL_OLED" not in script and "@OLED" not in script
    assert script.index("COLD_ONLY") < script.index("oled_bind ||") < script.index("nohup")
    assert script.index("oled_check active || break") < script.index('mv "$BASE/pending" "$BASE/last-healthy-boot"')
    for shell in (wire.inspect_command(), script):
        subprocess.run(["sh", "-n"], input=shell, text=True, check=True, timeout=5)
    with pytest.raises(ValueError, match="TEMPLATE"):
        oled.render_controller(template.replace("# OPTIONAL_OLED_BIND", ""), data)


@pytest.mark.parametrize("unsupported", [False, True])
def test_private_pack_not_silently_adopted_on_other_platform_or_live_display(rig, unsupported):
    svc, row, tr, _ = rig
    svc._oled = {IDENTITY: (Path("."), "1"*64)}
    if unsupported:
        with pytest.raises(m.PresentationError, match="PROFILE_UNREVIEWED"):
            asyncio.run(svc.preflight(row))
    else:
        tr.target = SCM
        svc._oled.clear()
        asyncio.run(svc.activate(row))
        booted(rig)
        asyncio.run(svc.verify(row))
        svc._oled[IDENTITY] = (Path("."), "1"*64)
        with pytest.raises(m.PresentationError, match="RESTORE_ORIGINAL_FIRST"):
            asyncio.run(svc.preflight(row))


@pytest.mark.parametrize("state", [None, "invalid", "stock", "active"])
def test_verify_requires_asset_evidence_and_off_device_receipt(rig, state):
    svc, row, tr, _ = rig
    tr.target = SCM
    asyncio.run(svc.activate(row))
    value = svc.state(row)
    value["hashes"][oled.OLED_NAME] = oled.OLED_SHA
    svc.save(row, value, value["phase"])
    booted(rig)
    if state:
        tr.snap["oled"] = state
    if state != "active":
        with pytest.raises(m.PresentationError, match="OLED_READBACK"):
            asyncio.run(svc.verify(row))
        assert not svc.managed(SCM)
        return
    assert asyncio.run(svc.verify(row))["presentation_visual_acceptance"] == "MANUAL_REQUIRED"
    receipt = svc.managed(SCM)
    assert receipt["oled_sha256"] == oled.OLED_SHA
    assert m.classify(SCM, tr.snap, receipt) == "existing"
    with pytest.raises(m.PresentationError, match="OLED_REVIEW"):
        m.classify(SCM, tr.snap | {"oled": "none"}, receipt)


def test_lost_explicit_selection_blocks_before_upload(rig):
    svc, row, tr, _ = rig
    tr.target = SCM
    value = svc.state(row)
    value["hashes"][oled.OLED_NAME] = oled.OLED_SHA
    svc.save(row, value, value["phase"])
    with pytest.raises(m.PresentationError, match="OLED_APPROVAL_CHANGED"):
        asyncio.run(svc.activate(row))
    assert tr.calls == ["inspect"]
