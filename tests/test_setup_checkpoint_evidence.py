"""A successful adapter call is not a verified setup checkpoint."""
from __future__ import annotations

import asyncio
import json

import pytest

from basswiesn.app.models import DeviceActionJournal
from basswiesn.app.services.setup_rebuild.coordinator import SetupCoordinator
from test_setup_rebuild_160 import RecordingAdapter, _device, example_server_target

pytestmark = pytest.mark.integration
RADIO = "AA11BB22CC33"
BASELINE = {"baseline-metadata.json": "1" * 64, "backup-manifest.json": "2" * 64}
ROUTING = {"route-before.txt": "3" * 64, "route-before.json": "4" * 64}
MISSING = object()
WRONG_HOST = object()


@pytest.mark.parametrize("planned", [True, False])
def test_mismatched_execution_mode_cannot_turn_a_preview_into_radio_io(setup_sessions, planned):
    adapter = RecordingAdapter()
    coordinator = SetupCoordinator(adapter=adapter, session_factory=setup_sessions)
    with setup_sessions() as db:
        db.add(_device(RADIO))
        db.commit()
        job = coordinator.start(db, device_ids=[RADIO], target=example_server_target(), dry_run=planned)
    response = asyncio.run(coordinator.execute(job["job_id"], dry_run=not planned))
    assert response["status"] == "failed"
    assert response["error"] == "SETUP_EXECUTION_MODE_MISMATCH"
    assert not adapter.calls


class ObservationAdapter(RecordingAdapter):
    """Keep earlier successes intact; vary the response from just one step."""

    def __init__(self, step, changes):
        super().__init__()
        self.step = step
        self.changes = changes

    async def _result(self, name, value):
        if self.step == name:
            for key, update in self.changes.items():
                if update is MISSING:
                    value.pop(key, None)
                elif update is WRONG_HOST:
                    value[key] = {**value[key], "host": "192.0.2.11"}
                else:
                    value[key] = update
        return await super()._result(name, value)


def _run(sessions, adapter, *, pair=True, audio=True, mode="normal"):
    coordinator = SetupCoordinator(adapter=adapter, session_factory=sessions)
    with sessions() as db:
        db.add(_device(device_id=RADIO))
        db.commit()
        job = coordinator.start(
            db, device_ids=[RADIO], target=example_server_target(),
            options={"presentation_mode": mode, "ssh_required": False,
                     "pair_account": pair, "playback_test": audio},
        )
    result = asyncio.run(coordinator.execute(job["job_id"]))
    with sessions() as db:
        ledger = db.query(DeviceActionJournal).filter_by(
            job_id=job["job_id"], action="setup_rebuild", device_id=RADIO,
        ).one()
        assert ledger.verified is (result["status"] == "completed")
        assert json.loads(ledger.readback)["verified"] is ledger.verified
    return result


def _failure_id(value):
    if not isinstance(value, dict):
        return None
    labels = []
    for key, item in value.items():
        if item is MISSING:
            item = "missing"
        elif item is WRONG_HOST:
            item = "changed-host"
        elif isinstance(item, dict):
            item = "changed"
        labels.append(f"{key}={item}")
    return "_".join(labels)


@pytest.mark.parametrize(("step", "changes"), [
    ("identify", {"verified": 1}),
    ("identify", {"device_id": MISSING}),
    ("identify", {"device_id": "DIFFERENT"}),
    ("backup", {"verified": False}),
    ("backup", {"backup_path": ""}),
    ("backup", {"backup_path": "   "}),
    ("backup", {"backup_path": True}),
    ("backup", {"sha256": MISSING}),
    ("backup", {"sha256": {"backup-manifest.json": "2" * 64}}),
    ("backup", {"sha256": {**BASELINE, "backup-manifest.json": "Z" * 64}}),
    ("backup", {"sha256": {**BASELINE, "route-before.txt": "6" * 64}}),
    ("backup", {"sha256": {**BASELINE, "route-before.json": "6" * 64}}),
    ("backup_routing", {"routing_backup": MISSING}),
    ("backup_routing", {"sha256": MISSING}),
    ("backup_routing", {"sha256": {"route-before.json": "4" * 64}}),
    ("backup_routing", {"sha256": {**ROUTING, "route-before.json": "4" * 63}}),
    ("backup_routing", {"sha256": {**ROUTING, "backup-manifest.json": "6" * 64}}),
    ("route", {"route_verified": MISSING}),
    ("route", {"routing_status": "unknown"}),
    ("route", {"target": WRONG_HOST}),
    ("reboot", {"reboot_requested": False}),
    ("reconnect", {"reachable": False}),
    ("reconnect", {"listener_identity_verified": MISSING}),
    ("reconnect", {"listener_identity_verified": False}),
    ("reconnect", {"control_plane_ready": MISSING}),
    ("reconnect", {"control_plane_ready": False}),
    ("reconnect", {"device_id": "OTHER"}),
    ("verify_route", {"routing_verified_after_reboot": MISSING}),
    ("verify_route", {"routing_verified_after_reboot": 1}),
    ("configure_defaults", {"radio_defaults_verified": MISSING}),
    ("configure_defaults", {"preferences_sha256": MISSING}),
    ("pair_account", {"account_paired": False}),
    ("pair_account", {"routing_restored_after_pairing": MISSING}),
    ("pair_account", {"routing_restored_after_pairing": False}),
    ("read_presets", {"presets_readable": False}),
    ("read_presets", {"presets_validated": MISSING}),
    ("read_presets", {"count": MISSING}),
    ("read_presets", {"count": False}),
    ("read_presets", {"count": -1}),
    ("read_presets", {"count": 7}),
    ("read_presets", {"sha256": MISSING}),
    ("read_presets", {"sha256": ROUTING}),
    ("playback_test", {"playback_ready": MISSING}),
    ("playback_test", {"volume_verified": True}),
    ("playback_test", {"volume_verified": 2}),
    ("playback_test", {"station": " "}),
    ("playback_test", {"muted_before": MISSING}),
    ("playback_test", {"muted_during_select": False}),
    ("playback_test", {"muted_before": True, "unmuted_at_volume_one": True}),
    ("playback_test", {"muted_before": False, "unmuted_at_volume_one": False}),
    ("playback_test", {"source_volume_changed_while_muted": True}),
    ("playback_test", {"audible_at_volume_one": True}),
    ("playback_test", {"audible_at_volume_one": MISSING}),
    ("playback_test", {"stopped": MISSING}),
    ("playback_test", {"standby": False}),
], ids=_failure_id)
def test_incomplete_checkpoint_stops_the_job_and_fails_the_audit(setup_sessions, step, changes):
    adapter = ObservationAdapter(step, changes)
    result = _run(setup_sessions, adapter, pair=step != "verify_route")
    assert result["status"] == "failed"
    assert result["summary"]["verified"] == 0
    assert result["result"]["failed_devices"] == [RADIO]
    device = result["devices"][0]
    assert device["state"] == "FAILED" and device["last_error"]
    assert device["evidence"]["verified"] is False
    assert adapter.calls[-1] == step
    assert adapter.calls.count(step) == 1
    if step in {"identify", "backup", "backup_routing"}:
        assert "route" not in adapter.calls
        assert device["evidence"]["routing_write_started"] is False
    if step == "read_presets":
        assert device["last_error"] == "SETUP_PRESETS_READBACK_UNVERIFIED"
        assert "presets_validated" not in device["evidence"]
    if step == "playback_test":
        assert device["last_error"] == "SETUP_PLAYBACK_READBACK_UNVERIFIED"
        assert "playback_ready" not in device["evidence"]


@pytest.mark.parametrize("step,key", [
    ("presentation_prepare", "presentation_backup_sha256"),
    ("presentation_prepare", "presentation_baseline_sha256"),
    ("presentation_prepare", "presentation_transaction_sha256"),
    ("presentation_activate", "presentation_transaction_sha256"),
    ("presentation_verify", "presentation_transaction_sha256"),
    ("configure_presentation", "preferences_sha256"),
])
def test_missing_display_receipt_stops_before_next_operation(setup_sessions, step, key):
    adapter = ObservationAdapter(step, {key: MISSING})
    result = _run(setup_sessions, adapter, mode="patched")
    assert result["status"] == "failed"
    assert result["summary"]["verified"] == 0
    assert adapter.calls[-1] == step
    if step == "presentation_prepare":
        assert "route" not in adapter.calls
    if step == "presentation_verify":
        assert result["devices"][0]["evidence"]["preferences_write_started"] is False
        assert "configure_presentation" not in adapter.calls
    if step == "configure_presentation":
        evidence = result["devices"][0]["evidence"]
        assert evidence["preferences_write_started"] is True
        assert evidence["presentation_verified"] is True
        assert evidence["presentation_transaction_sha256"] == "b" * 64


@pytest.mark.parametrize("pair", [False, True])
def test_normal_setup_without_audio_preserves_all_three_digest_scopes(setup_sessions, pair):
    adapter = RecordingAdapter()
    result = _run(setup_sessions, adapter, pair=pair, audio=False)
    assert result["status"] == "completed"
    device = result["devices"][0]
    assert device["state"] == "VERIFIED"
    evidence = device["evidence"]
    assert device["backup_sha256"] == {**BASELINE, **ROUTING}
    assert evidence["sha256"] == BASELINE
    assert evidence["routing_backup_sha256"] == ROUTING
    assert evidence["presets_sha256"] == "5" * 64
    assert evidence["presets_validated"] is True and evidence["count"] == 0
    assert evidence["playback_test"] == "not_requested"
    assert "playback_ready" not in evidence and "audible_at_volume_one" not in evidence
    assert "playback_test" not in adapter.calls
    route_check = "pair_account" if pair else "verify_route"
    assert adapter.calls.index("reconnect") < adapter.calls.index(route_check) < adapter.calls.index("read_presets")
    assert ("verify_route" in adapter.calls) is not pair
    assert ("pair_account" in adapter.calls) is pair
    assert evidence["routing_restored_after_pairing" if pair else "routing_verified_after_reboot"] is True


@pytest.mark.parametrize("muted", [True, False])
def test_audio_confirms_readbacks_but_not_human_hearing(setup_sessions, muted):
    adapter = ObservationAdapter("playback_test", {
        "muted_before": muted, "unmuted_at_volume_one": not muted,
    })
    result = _run(setup_sessions, adapter)
    assert result["status"] == "completed"
    evidence = result["devices"][0]["evidence"]
    assert evidence["playback_test"] == "passed" and evidence["playback_ready"] is True
    assert evidence["unmuted_at_volume_one"] is not muted
    assert evidence["audible_at_volume_one"] is None
    assert evidence["stopped"] is True and evidence["standby"] is True
