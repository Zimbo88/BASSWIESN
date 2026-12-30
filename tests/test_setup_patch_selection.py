"""Per-device firmware choices: no device I/O, no proprietary binaries."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from basswiesn.app.routers.setup_rebuild import _safe_options, _preview_radio
from basswiesn.app.services.setup_rebuild.candidates import candidate_from_device
from basswiesn.app.services.radio_patch_policy import APP_DISPLAY, SPLASH_LOGO
from basswiesn.app.services.setup_rebuild.coordinator import SetupCoordinator
from basswiesn.app.services.setup_rebuild.presentation import SetupPresentation, baseline_digest
from basswiesn.app.services.setup_rebuild.presentation_model import BASE, PresentationError, classify
from basswiesn.app.services.setup_rebuild.presentation_selection import FLAGS, KEY
from basswiesn.app.services.setup_rebuild.presentation_transport import mutation_command
from test_setup_presentation import IDENTITY, SECOND_BOOT, TARGET, THIRD_BOOT, rig  # noqa: F401
from test_setup_rebuild_160 import RecordingAdapter, _device, example_server_target

pytestmark = pytest.mark.integration
SECOND = "CC11BB22DD33"


@pytest.mark.parametrize("selection", [
    None, [], {}, {IDENTITY: []}, {IDENTITY: ["wifi"]}, {IDENTITY: ["battery"]},
    {IDENTITY: ["display", "display"]}, {IDENTITY: ["bootlogo", None]},
    {IDENTITY: "display"}, {IDENTITY: [True]}, {SECOND: ["bootlogo"]},
    {IDENTITY: ["display"], SECOND: []}, {IDENTITY: [["display"]]},
])
def test_reject_ambiguous_or_unqualified_components(selection):
    with pytest.raises(ValueError, match="PRESENTATION"):
        _safe_options({"presentation_mode": "patched", "device_ids": [IDENTITY], KEY: selection})


@pytest.mark.parametrize("field", ["presentation_components", "presentation_by_devices", "presentation_required"])
def test_never_upgrade_unrecognized_patch_option_to_legacy_full_install(field):
    with pytest.raises(ValueError, match="PRESENTATION_UNKNOWN_OPTION"):
        _safe_options({"presentation_mode": "patched", "device_ids": [IDENTITY], field: ["bootlogo"]})


@pytest.mark.parametrize("mode", ["original", "normal"])
def test_never_infer_opt_in_from_component_list(mode):
    with pytest.raises(ValueError, match="TARGETS"):
        _safe_options({"presentation_mode": mode, "device_ids": [IDENTITY], KEY: {IDENTITY: ["display"]}})


class Rooms(RecordingAdapter):
    async def presentation_preflight(self, row):
        assert row.device_id == IDENTITY
        return await self._result("presentation_preflight", {"presentation_required": ["bootlogo"]})


def create_mixed_job(factory, adapter):
    coordinator = SetupCoordinator(adapter=adapter, session_factory=factory)
    with factory() as db:
        db.add_all([_device(IDENTITY), _device(SECOND, ip_address="192.0.2.62")])
        db.commit()
        job = coordinator.start(
            db, device_ids=[IDENTITY, SECOND], target=example_server_target(),
            options={"presentation_mode": "patched", KEY: {IDENTITY: ["bootlogo"], SECOND: []}},
        )
    return coordinator, job["job_id"]


def test_one_setup_job_keeps_independent_execution_paths(setup_sessions):
    adapter = Rooms()
    coordinator, job = create_mixed_job(setup_sessions, adapter)
    result = asyncio.run(coordinator.execute(job))
    assert result["status"] == "completed"
    assert result["plan"]["presentation_required"] == ["bootlogo"]
    steps = result["plan"]["sequence_by_device"]
    assert steps[IDENTITY] == result["plan"]["sequence"]
    assert "presentation_activate" in steps[IDENTITY]
    assert "configure_defaults" in steps[SECOND]
    assert not any("presentation" in step for step in steps[SECOND])
    first, second = [row["evidence"] for row in result["devices"]]
    assert first["presentation_required"] == ["bootlogo"] and first["presentation_verified"]
    assert second["presentation_required"] == [] and second["radio_defaults_verified"]
    assert "presentation_verified" not in second
    for action in ("presentation_activate", "presentation_verify", "configure_defaults"):
        assert adapter.calls.count(action) == 1


def test_last_radio_failure_is_not_overwritten_by_the_first_success(setup_sessions):
    adapter = Rooms()
    adapter.configure_defaults = AsyncMock(side_effect=RuntimeError("settings failed"))
    coordinator, job_id = create_mixed_job(setup_sessions, adapter)
    result = asyncio.run(coordinator.execute(job_id))
    assert result["status"] == "partial_failure"
    assert result["summary"]["verified_device_ids"] == [IDENTITY]
    assert result["current_device_id"] == SECOND
    assert result["current_state"] == result["devices"][-1]["state"] == "FAILED"


@pytest.mark.parametrize("damage", ["missing", "extra", "reordered", "selection", "completed"])
def test_setup_requires_exact_target_rows_even_without_a_component_map(setup_sessions, damage):
    adapter = RecordingAdapter()
    coordinator = SetupCoordinator(adapter=adapter, session_factory=setup_sessions)
    with setup_sessions() as db:
        db.add_all([_device(IDENTITY), _device(SECOND, ip_address="192.0.2.62")])
        db.commit()
        job = coordinator.start(db, device_ids=[IDENTITY, SECOND], target=example_server_target())["job_id"]
    if damage == "completed":
        assert asyncio.run(coordinator.execute(job))["status"] == "completed"
        adapter.calls.clear()
    with setup_sessions() as db:
        record = coordinator.repository.job(db, job)
        if damage in {"missing", "completed"}:
            db.delete(coordinator.repository.state(db, job, SECOND))
        elif damage == "selection":
            record.selected_device_ids_json = json.dumps([IDENTITY])
        else:
            plan = json.loads(record.plan_json)
            plan["device_ids"] = [IDENTITY] if damage == "extra" else [SECOND, IDENTITY]
            record.plan_json = json.dumps(plan)
        db.commit()
        if damage == "completed":
            stale = coordinator.repository.public_job(db, record)
            assert stale["status"] == "failed" and not stale["result"]
            assert stale["summary"]["verified"] == 1 and stale["summary"]["total"] == 2
    action = coordinator.rollback if damage == "completed" else coordinator.execute
    result = asyncio.run(action(job))
    assert result["status"] == ("rollback_failed" if damage == "completed" else "failed")
    assert result["error"] == "SETUP_TARGETS_MISMATCH"
    assert not result["result"]
    assert not adapter.calls


def test_preview_describes_transport_per_room_not_per_job(setup_sessions):
    a = candidate_from_device(_device(IDENTITY))
    b = candidate_from_device(_device(SECOND, ip_address="192.0.2.62"))
    options = {"presentation_mode":"patched", KEY:{IDENTITY:["bootlogo"], SECOND:[]}}
    for radio, mode, needs_ssh in ((a, options, True), (b, options, False), (a, {"presentation_mode":"original"}, True)):
        preview = _preview_radio(mode, radio)
        assert preview["ssh_required"] is needs_ssh
        assert ("pinned SSH (presentation)" in preview["transport_path"]) is needs_ssh


def test_unconfirmed_partial_selection_does_not_proceed_to_backup_or_write(setup_sessions):
    adapter = RecordingAdapter()
    coordinator, job_id = create_mixed_job(setup_sessions, adapter)
    result = asyncio.run(coordinator.execute(job_id))
    first, second = result["devices"]
    assert result["status"] == "partial_failure"
    assert first["last_error"] == "PRESENTATION_PREFLIGHT_SELECTION_MISMATCH"
    assert not first["evidence"]["routing_write_started"]
    assert "presentation_activate" not in adapter.calls
    assert second["state"] == "VERIFIED"
    assert adapter.calls.count("route") == 1


@pytest.mark.parametrize("change", ["swap", "widen", "drop"])
def test_invalid_persisted_selection_aborts_before_any_radio_operation(setup_sessions, change):
    adapter = Rooms()
    coordinator, job = create_mixed_job(setup_sessions, adapter)
    with setup_sessions() as db:
        record = coordinator.repository.job(db, job)
        plan = json.loads(record.plan_json)
        if change == "swap":
            plan["options"][KEY] = {IDENTITY: [], SECOND: ["bootlogo"]}
        elif change == "widen":
            plan["options"][KEY][IDENTITY] = ["display", "bootlogo"]
        else:
            del plan["options"][KEY]
        record.plan_json = json.dumps(plan)
        db.commit()
    result = asyncio.run(coordinator.execute(job))
    assert result["status"] == "failed"
    assert "PRESENTATION_SELECTION" in result["error"]
    assert adapter.calls == []


@pytest.mark.parametrize("mode", ["original", "patched"])
def test_dry_run_never_claims_verified_hardware_or_uses_injected_adapter(setup_sessions, mode):
    adapter = Rooms()
    coordinator = SetupCoordinator(adapter=adapter, session_factory=setup_sessions)
    options = {"presentation_mode": mode, "pair_account": False}
    if mode == "patched":
        options[KEY] = {IDENTITY: ["bootlogo"]}
    with setup_sessions() as db:
        db.add(_device(IDENTITY))
        db.commit()
        job = coordinator.start(db, device_ids=[IDENTITY], target=example_server_target(),
                                dry_run=True, options=options)
    result = asyncio.run(coordinator.execute(job["job_id"], dry_run=True))
    assert result["status"] == "completed" and not adapter.calls
    evidence = result["devices"][0]["evidence"]
    assert evidence["dry_run"] is True
    if mode == "patched":
        assert evidence["presentation_required"] == ["bootlogo"]
        assert evidence["presentation_evidence"] == "SIMULATED_NOT_HARDWARE"
    else:
        assert evidence["evidence"] == "SIMULATED_NOT_HARDWARE"


def staged(rig, parts):
    base, row, wire, _ = rig
    service = SetupPresentation(base.adapter, {IDENTITY: list(parts)})
    service.transport = base.transport
    value = service.state(row)
    original_digest = baseline_digest(value)
    value.update(components=list(parts))
    assert baseline_digest(value) != original_digest
    service.save(row, value, "PREPARED")
    wire.exchange = AsyncMock(wraps=wire.exchange)
    return service, row, wire, value


def runtime(wire, parts):
    display = "display" in parts
    binding = "yes" if display else "no"
    wire.snap.update(boot=SECOND_BOOT, base=BASE, control="a"*64, rc_installed="b"*64,
                     selection=FLAGS[parts], mounted=binding, enabled=binding, bind_ro=binding)
    if display:
        wire.snap.update(app=APP_DISPLAY, rc="b"*64, healthy=SECOND_BOOT)
    if "bootlogo" in parts:
        wire.snap.update(splash_a=SPLASH_LOGO, splash_b=SPLASH_LOGO)


@pytest.mark.parametrize("parts", FLAGS)
def test_activation_readback_adoption_and_undo(rig, parts):
    service, row, wire, value = staged(rig, parts)
    asyncio.run(service.activate(row))
    call = next(c for c in wire.exchange.await_args_list if c.args == ("activate",))
    expected = " ".join(FLAGS[parts])
    assert f"configure {expected} --ack-" in mutation_command("activate", archive_sha="", **call.kwargs)
    runtime(wire, parts)
    result = asyncio.run(service.verify(row))
    assert result["presentation_verified"] and result["presentation_visual_acceptance"] == "MANUAL_REQUIRED"
    assert classify(TARGET, wire.snap, service.managed(TARGET)) == "existing"
    assert asyncio.run(service.preflight(row))["presentation_required"] == list(parts)
    restore = SetupPresentation(service.adapter)
    restore.transport = service.transport
    assert asyncio.run(restore.preflight(row))["presentation_installed_before"] == list(parts)
    other = next(choice for choice in FLAGS if choice != parts)
    change = SetupPresentation(service.adapter, {IDENTITY: list(other)})
    change.transport = service.transport
    with pytest.raises(PresentationError, match="RESTORE_ORIGINAL_FIRST"):
        asyncio.run(change.preflight(row))
    assert wire.calls.count("activate") == 1
    assert asyncio.run(service.undo(row))
    wire.snap.update(value["before"])
    wire.snap.update(base=BASE, control="a"*64, rc_installed="b"*64, boot=THIRD_BOOT,
                     mounted="no", enabled="no", selection="00")
    asyncio.run(service.verify_undo(row))
    assert not service.managed(TARGET)["verified"]


@pytest.mark.parametrize("parts", FLAGS)
@pytest.mark.parametrize("field,bad", [("selection", "none"), ("enabled", "unknown"),
                                      ("rc_installed", "absent"), ("mounted", "unknown")])
def test_missing_marker_or_staged_file_is_not_proof(rig, parts, field, bad):
    service, row, wire, _ = staged(rig, parts)
    asyncio.run(service.activate(row))
    runtime(wire, parts)
    wire.snap[field] = bad
    with pytest.raises(PresentationError, match="READBACK_MISMATCH"):
        asyncio.run(service.verify(row))
    assert not service.managed(TARGET)


@pytest.mark.parametrize("parts,field,bad", [
    (("display",), "splash_a", SPLASH_LOGO),
    (("display",), "splash_b", SPLASH_LOGO),
    (("bootlogo",), "enabled", "yes"),
    (("bootlogo",), "mounted", "yes"),
    (("bootlogo",), "rc", "b"*64),
    (("bootlogo",), "app", APP_DISPLAY),
])
def test_undo_never_replaces_unselected_component_changed_since_setup(rig, parts, field, bad):
    service, row, wire, _ = staged(rig, parts)
    asyncio.run(service.activate(row))
    runtime(wire, parts)
    asyncio.run(service.verify(row))
    wire.snap[field] = bad
    with pytest.raises(PresentationError, match="UNSELECTED_COMPONENT_CHANGED"):
        asyncio.run(service.undo(row))
    assert "undo" not in wire.calls
