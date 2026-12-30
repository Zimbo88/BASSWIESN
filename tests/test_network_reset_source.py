"""Use the real setup coordinator and archives, never a radio transport."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal, SetupRebuildDeviceState, SetupRebuildJob
from basswiesn.app.services.setup_rebuild import backup, presentation, radio_adapter
from basswiesn.app.services.setup_rebuild.candidates import candidate_from_device
from basswiesn.app.services.setup_rebuild.coordinator import SetupCoordinator
from basswiesn.app.services.setup_rebuild.network_reset_source import source_plan
from basswiesn.app.services.setup_rebuild.rollback import RollbackReviewRequired
from test_setup_rebuild_160 import _device, example_server_target
from test_setup_rollback_evidence import AFTER, RADIO, FixtureRadio

pytestmark = pytest.mark.integration
ORIGINAL = {
    "bmxRegistryUrl": "https://content.api.bose.io/bmx/registry/v1/services",
    "margeServerUrl": "https://streaming.bose.com",
    "swUpdateUrl": "https://worldwide.bose.com/updates/soundtouch",
    "statsServerUrl": "https://events.api.bosecm.com",
}


class RoutingRadio(FixtureRadio):
    async def identify(self, row):
        return {**await super().identify(row), "firmware": self.candidate.firmware,
                "product_id": self.candidate.product_id, "write_profile": self.candidate.profile_key}

    async def _server_ports(self, target):
        assert target == self.target

    async def _apply_route_with_retry(self, row, target):
        self.routes = {k: v.replace("192.0.2.10", target.host) for k, v in AFTER.items()}
        return SimpleNamespace(responses=["ok"])

    async def pair_account(self, row, target):
        await self._verify_route_target(row, target)
        return {"account_paired": True, "routing_restored_after_pairing": True}


@pytest.fixture
def history(monkeypatch, tmp_path):
    for module in (backup, presentation):
        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path))
    with app_db.SessionLocal() as db:
        db.add(_device(RADIO))
        db.commit()
        device = db.query(Device).filter_by(device_id=RADIO).one()
        candidate = candidate_from_device(device, db)
        assert candidate and candidate.eligible

        def setup(routes=ORIGINAL, *, host="192.0.2.10", paired=False, simulation=False):
            radio = RoutingRadio()
            radio.candidate = candidate
            radio.routes = dict(routes)
            radio.target = replace(example_server_target(), host=host)
            monkeypatch.setattr(radio_adapter, "cli_reboot", radio.reboot_stub)
            coordinator = SetupCoordinator(adapter=radio, session_factory=app_db.SessionLocal)
            job = coordinator.start(
                db, device_ids=[RADIO], target=radio.target, dry_run=simulation,
                options={"pair_account": paired, "simulation": simulation},
            )
            result = asyncio.run(coordinator.execute(job["job_id"], dry_run=simulation))
            assert result["status"] == "completed", result["error"]
            db.expire_all()
            return job["job_id"]

        yield db, device, candidate, setup


@pytest.mark.parametrize("paired", [True, False])
def test_routes_only_even_if_preference_receipt_is_missing(history, paired):
    db, device, candidate, setup = history
    job = setup(paired=paired)
    row = db.query(SetupRebuildDeviceState).filter_by(job_id=job).one()
    prefs = Path(row.backup_path) / "presentation/preferences.json"
    prefs.rename(prefs.with_suffix(".missing"))
    origin, plan = source_plan(db, device, candidate)
    assert origin == job and plan.routes == ORIGINAL
    assert plan.target == example_server_target()
    assert not plan.presentation.preferences and not plan.presentation.undo
    assert plan.needs_routing(AFTER)
    assert not plan.needs_routing(ORIGINAL)
    assert not db.new and not db.dirty


def test_reinstall_keeps_first_archive_and_expects_latest_verified_destination(history):
    db, device, candidate, setup = history
    job = setup()
    setup(AFTER, host="192.0.2.11", paired=True)
    origin, plan = source_plan(db, device, candidate)
    assert origin == job and plan.routes == ORIGINAL
    assert plan.target.host == "192.0.2.11"
    with pytest.raises(RollbackReviewRequired, match="ROLLBACK_ROUTING_DIVERGED"):
        plan.needs_routing(AFTER)


@pytest.mark.parametrize("before", [
    AFTER,
    {**ORIGINAL, "margeServerUrl": AFTER["margeServerUrl"]},
    {**ORIGINAL, "margeServerUrl": "https://streaming.bose.com.example.invalid"},
    {**ORIGINAL, "swUpdateUrl": "https://worldwide.bose.com/other"},
    {**ORIGINAL, "statsServerUrl": "https://other.invalid"},
])
def test_no_guessed_original_or_later_fallback(history, before):
    db, device, candidate, setup = history
    setup(before)
    setup()
    with pytest.raises(RollbackReviewRequired, match="NETWORK_RESET_ORIGINAL_UNCONFIRMED"):
        source_plan(db, device, candidate)


def test_dry_run_never_authorizes_live_restore(history):
    db, device, candidate, setup = history
    setup(simulation=True)
    with pytest.raises(RollbackReviewRequired, match="NETWORK_RESET_NO_BASELINE"):
        source_plan(db, device, candidate)


@pytest.mark.parametrize("change", ["intent", "receipt", "selection", "target", "failed", "dry", "after",
                                    "routing", "orphan", "unknown", "paired", "contradiction"])
def test_uncertain_job_history_is_blocked(history, change):
    db, device, candidate, setup = history
    job_id = setup()
    job = db.query(SetupRebuildJob).filter_by(job_id=job_id).one()
    row = db.query(SetupRebuildDeviceState).filter_by(job_id=job_id).one()
    events = db.query(DeviceActionJournal).filter_by(job_id=job_id)
    if change == "intent":
        events.filter_by(action="setup_routing_intent").one().backup_ref = "another"
    elif change == "receipt":
        events.filter_by(action="setup_rebuild").one().verified = False
    elif change == "selection":
        job.selected_device_ids_json = "[]"
    elif change == "target":
        job.target_server_json = "{}"
    elif change == "failed":
        job.status = "failed"
    elif change == "dry":
        job.plan_json = json.dumps({**json.loads(job.plan_json), "dry_run": True})
    elif change == "routing":
        row.evidence_json = json.dumps({**json.loads(row.evidence_json), "routing_verified_after_reboot": False})
    elif change == "after":
        root = Path(row.backup_path)
        digest = backup.write_artifact(root, "route-after.txt", (root / "route-before.txt").read_bytes()).sha256
        row.evidence_json = json.dumps({**json.loads(row.evidence_json), "route_sha256": digest})
    elif change == "orphan":
        db.delete(row)
    elif change == "unknown":
        row.evidence_json = "{"
    elif change == "paired":
        events.filter_by(action="setup_rebuild").one().requested_state = "{}"
    elif change == "contradiction":
        setup({**AFTER, "statsServerUrl": "https://other.invalid"})
    db.commit()
    with pytest.raises(RollbackReviewRequired, match="NETWORK_RESET_HISTORY_UNCLEAR"):
        source_plan(db, device, candidate)


@pytest.mark.parametrize("key", ["device_id", "model", "firmware", "platform", "variant",
                                 "product_id", "profile_key", "ip_address"])
def test_no_stale_or_retargeted_candidate(history, key):
    db, device, candidate, setup = history
    setup()
    with pytest.raises(RollbackReviewRequired, match="NETWORK_RESET_PROFILE_MISMATCH"):
        source_plan(db, device, replace(candidate, **{key: "changed"}))


@pytest.mark.parametrize("name", ["backup-manifest.json", "baseline-metadata.json", "route-after.txt",
                                  "route-before.json", "route-before.txt"])
def test_changed_origin_archive_is_not_skipped_on_reinstall(history, name):
    db, device, candidate, setup = history
    job = setup()
    setup(AFTER)
    row = db.query(SetupRebuildDeviceState).filter_by(job_id=job).one()
    backup.write_artifact(Path(row.backup_path), name, b"changed")
    with pytest.raises(RollbackReviewRequired, match="NETWORK_RESET_BACKUP_INVALID"):
        source_plan(db, device, candidate)
