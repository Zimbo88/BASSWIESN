"""Use real setup archives, transaction journal and rollback, but no network."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import DeviceActionJournal, SetupRebuildDeviceState, SetupRebuildJob
from basswiesn.app.services.setup_rebuild import backup, presentation, radio_adapter
from basswiesn.app.services.setup_rebuild.coordinator import SetupCoordinator
from test_setup_rebuild_160 import LimitedRollbackAdapter, _device, example_server_target

pytestmark = pytest.mark.integration
RADIO = "AA11BB22CC33"
AFTER = {
    "bmxRegistryUrl": "http://192.0.2.10:1516/bmx/registry/v1/services",
    "margeServerUrl": "http://192.0.2.10:1516",
    "swUpdateUrl": "http://192.0.2.10:1516/updates/soundtouch",
    "statsServerUrl": "http://192.0.2.10:1516",
}
BEFORE = {tag: f"https://original.invalid/{tag}" for tag in AFTER}


class FixtureRadio(radio_adapter.RadioSetupAdapter):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.routes = dict(BEFORE)
        self.language = 0
        self.clock = "false"
        self.profile = "fixture"
        self.fail_at = ""

    def _client(self, row):
        return self

    async def identify(self, row):
        self.calls.append("identify")
        return {"verified": True, "device_id": RADIO, "model": "SoundTouch 20",
                "write_profile": self.profile, "firmware": "27.0.6.46330.5043500",
                "product_id": "test", "variant": "spotty", "platform": "sm2"}

    async def get_xml(self, endpoint):
        self.calls.append(endpoint)
        if endpoint == "/clockDisplay":
            return f'<clockDisplay><clockConfig userEnable="{self.clock}"/></clockDisplay>'
        if endpoint == "/language":
            return f"<sysLanguage>{self.language}</sysLanguage>"
        tag = "nowPlaying" if endpoint == "/now_playing" else endpoint[1:]
        return f'<{tag} deviceID="{RADIO}"/>'

    async def post_xml(self, endpoint, payload):
        self.calls.append("write:" + endpoint)
        if endpoint == "/language":
            self.language = int(radio_adapter.SafeET.fromstring(payload).text)
        elif endpoint == "/clockDisplay":
            self.clock = radio_adapter.SafeET.fromstring(payload)[0].attrib["userEnable"]
        else:
            pytest.fail("unexpected write")

    async def _read_current_route_with_retry(self, row):
        self.calls.append("read_route")
        return SimpleNamespace(output="".join(f"<{k}>{v}</{k}>" for k, v in self.routes.items()))

    async def _server_ports(self, target):
        assert target == example_server_target()

    async def _apply_route_with_retry(self, row, target):
        self.routes = dict(AFTER)
        if self.fail_at == "lost_reply":
            raise TimeoutError("simulated lost route response")
        return SimpleNamespace(responses=["ok"])

    async def apply(self, ip, identity, values):
        assert identity == RADIO and values == BEFORE
        self.calls.append("restore_route")
        if self.fail_at != "ignored":
            self.routes = dict(values)

    async def reboot_stub(self, ip, identity):
        self.calls.append("reboot")

    async def _wait_for_reboot_identity(self, row):
        self.calls.append("reconnected")
        if self.fail_at == "reconnect":
            raise TimeoutError("simulated reboot timeout")
        return await self.identify(row)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    for module in (backup, presentation):
        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path))
    radio = FixtureRadio()
    monkeypatch.setattr(radio_adapter, "apply_route_values", radio.apply)
    monkeypatch.setattr(radio_adapter, "cli_reboot", radio.reboot_stub)
    coordinator = SetupCoordinator(adapter=radio, session_factory=app_db.SessionLocal)
    with app_db.SessionLocal() as db:
        db.add(_device(RADIO))
        db.commit()
        job = coordinator.start(db, device_ids=[RADIO], target=example_server_target(),
                                options={"pair_account": False, "presentation_mode": "normal"})
    return coordinator, radio, job["job_id"]


def _setup(rig):
    coordinator, radio, job = rig
    result = asyncio.run(coordinator.execute(job))
    row = result["devices"][0]
    assert result["status"] == "completed", row["last_error"]
    assert row["evidence"]["routing_verified_after_reboot"] is True
    assert radio.clock == "true" and radio.routes == AFTER
    radio.calls.clear()
    return Path(row["backup_path"])


def test_real_archive_restores_only_verified_scope_and_does_not_repeat(rig):
    coordinator, radio, job = rig
    _setup(rig)
    result = asyncio.run(coordinator.rollback(job))
    row = result["devices"][0]
    assert result["status"] == "rollback_limited", row["last_error"]
    assert result["summary"]["pending"] == 0
    assert result["result"]["verified_count"] == 0
    assert result["result"]["setup"]["verified_count"] == 1
    assert radio.routes == BEFORE and radio.clock == "false" and radio.language == 0
    assert radio.calls[-4:] == ["reboot", "reconnected", "identify", "read_route"]
    undo = row["evidence"]["rollback"]
    assert undo["preflight_verified"] and undo["routing_readback"]
    assert not undo["fully_restored"] and undo["persistence_validation"] == "OPEN_AFTER_LATER_REBOOT"
    radio.calls.clear()
    assert asyncio.run(coordinator.rollback(job))["status"] == "rollback_limited"
    assert radio.calls == []


@pytest.mark.parametrize("filename", [
    "route-before.json", "route-before.txt", "backup-manifest.json", "baseline-metadata.json",
    "presentation/preferences.json",
])
@pytest.mark.parametrize("reason", ["missing", "changed", "unreadable", "link"])
def test_missing_or_replaced_backup_stops_before_any_radio_access(rig, filename, reason):
    coordinator, radio, job = rig
    root = _setup(rig)
    original = root / filename
    saved = original.with_suffix(".saved")
    original.rename(saved)
    if reason == "changed":
        backup.write_artifact(original.parent, original.name, saved.read_bytes() + b" ")
    if reason == "unreadable":
        original.mkdir()
    if reason == "link":
        original.symlink_to(saved)
    result = asyncio.run(coordinator.rollback(job))
    row = result["devices"][0]
    assert result["status"] == "rollback_failed"
    assert row["state"] == "FAILED" and row["recovery_status"] == "ROLLBACK_REVIEW_REQUIRED"
    assert row["evidence"]["rollback"]["preflight_verified"] is False
    assert radio.calls == []
    with app_db.SessionLocal() as db:
        entry = db.query(DeviceActionJournal).filter_by(job_id=job, action="setup_rebuild_rollback").one()
        assert entry.result == "rollback_review_required" and not entry.verified
    if reason == "missing":
        saved.rename(original)
        assert asyncio.run(coordinator.rollback(job))["status"] == "rollback_limited"


@pytest.mark.parametrize("reason", [
    "no_path", "other_path", "no_ledger", "absent_intent", "false_intent", "other_id",
    "missing_hash", "wrong_hash", "other_values", "no_history", "unknown_target",
    "missing_prefs_marker", "missing_presentation_marker", "foreign_receipt",
])
def test_inconsistent_ledger_or_device_binding_cannot_trigger_restore(rig, reason):
    coordinator, radio, job = rig
    _setup(rig)
    with app_db.SessionLocal() as db:
        row = db.query(SetupRebuildDeviceState).filter_by(job_id=job).one()
        e = json.loads(row.evidence_json)
        if reason == "no_path":
            row.backup_path = ""
        if reason == "other_path":
            row.backup_path = str(Path(row.backup_path).parent / "alternate")
        if reason == "no_ledger":
            journal = db.query(DeviceActionJournal).filter_by(job_id=job, action="setup_routing_intent").one()
            journal.job_id = "another-job"
        if reason == "absent_intent":
            del e["routing_write_started"]
        if reason == "false_intent":
            e.update(routing_write_started=False, preferences_write_started=False)
        if reason == "other_id":
            e["device_id"] = "FOREIGN"
        if reason == "missing_hash":
            row.backup_sha256_json = "{}"
        if reason == "wrong_hash":
            e["routing_backup_sha256"]["route-before.json"] = "0" * 64
        if reason == "other_values":
            e["routing_values"] = AFTER
        if reason == "unknown_target":
            e["routing_target"] = {}
        if reason == "missing_prefs_marker":
            del e["preferences_write_started"]
        if reason == "missing_presentation_marker":
            del e["presentation_write_started"]
        if reason == "foreign_receipt":
            e["backup_path"] += "/other"
        row.evidence_json = json.dumps(e) if reason != "no_history" else "{"
        db.commit()
    result = asyncio.run(coordinator.rollback(job))
    assert result["status"] == "rollback_failed"
    assert result["devices"][0]["recovery_status"] == "ROLLBACK_REVIEW_REQUIRED"
    assert not radio.calls
    if reason == "no_history":
        with app_db.SessionLocal() as db:
            row = db.query(SetupRebuildDeviceState).filter_by(job_id=job).one()
            assert row.evidence_json == "{"


@pytest.mark.parametrize("change", ["profile", "url", "missing_tag", "reconnect", "ignored"])
def test_restore_needs_the_expected_profile_route_and_readback(rig, change):
    coordinator, radio, job = rig
    _setup(rig)
    if change == "profile":
        radio.profile = "different"
    if change == "url":
        radio.routes["statsServerUrl"] = "https://later.invalid/"
    if change == "missing_tag":
        del radio.routes["statsServerUrl"]
    radio.fail_at = change
    result = asyncio.run(coordinator.rollback(job))
    assert result["status"] == "rollback_failed"
    assert result["devices"][0]["evidence"]["rollback"]["routing_readback"] is False
    if change in {"profile", "url", "missing_tag"}:
        assert not set(radio.calls) - {"identify", "read_route"}
    else:
        assert radio.calls.count("restore_route") == 1
        assert radio.calls.count("reboot") == 1


@pytest.mark.parametrize("state", ["unchanged", "changed", "partial", "backup_lost"])
def test_lost_route_response_uses_journal_then_actual_state(rig, state):
    coordinator, radio, job = rig
    radio.fail_at = "lost_reply"
    failed = asyncio.run(coordinator.execute(job))
    assert failed["status"] == "failed"
    assert failed["devices"][0]["evidence"]["routing_write_started"]
    radio.calls.clear()
    if state == "unchanged":
        radio.routes = dict(BEFORE)
    if state == "partial":
        radio.routes["margeServerUrl"] = BEFORE["margeServerUrl"]
    if state == "backup_lost":
        path = Path(failed["devices"][0]["backup_path"]) / "route-before.json"
        path.rename(path.with_suffix(".missing"))
    result = asyncio.run(coordinator.rollback(job))
    if state == "backup_lost":
        assert result["status"] == "rollback_failed" and not radio.calls
    else:
        assert result["status"] == "rollback_limited"
        assert radio.routes == BEFORE
        assert radio.calls.count("restore_route") == int(state != "unchanged")
        assert radio.calls.count("reboot") == int(state != "unchanged")
        assert result["devices"][0]["evidence"]["rollback"]["routing_readback"] is True


def test_cancel_before_route_intent_needs_no_write_or_restore(rig, monkeypatch):
    coordinator, radio, job = rig
    before = radio.backup_routing

    async def cancel_after_capture(row):
        result = await before(row)
        with app_db.SessionLocal() as db:
            db.query(SetupRebuildJob).filter_by(job_id=job).update({"cancel_requested": True})
            db.commit()
        return result

    monkeypatch.setattr(radio, "backup_routing", cancel_after_capture)
    result = asyncio.run(coordinator.execute(job))
    assert result["status"] == "cancelled"
    assert result["devices"][0]["evidence"]["routing_backup"] is True
    assert radio.routes == BEFORE
    radio.calls.clear()
    skipped = asyncio.run(coordinator.rollback(job))
    assert skipped["current_state"] == "ROLLBACK_NOT_REQUIRED"
    assert skipped["summary"]["pending"] == 0
    assert not radio.calls


def test_explicit_follow_up_does_not_repeat_another_radios_restore(setup_sessions):
    class MixedAdapter(LimitedRollbackAdapter):
        def __init__(self):
            super().__init__()
            self.restores = []

        async def rollback(self, row):
            self.restores.append(row.device_id)
            if len(self.restores) == 2:
                raise TimeoutError("no response from second radio")
            return await super().rollback(row)

    adapter = MixedAdapter()
    coordinator = SetupCoordinator(adapter=adapter, session_factory=setup_sessions)
    other = "AA11BB22CC44"
    with setup_sessions() as db:
        db.add_all([_device(RADIO), _device(other, ip_address="192.0.2.62")])
        db.commit()
        job = coordinator.start(db, device_ids=[RADIO, other], target=example_server_target())["job_id"]
    assert asyncio.run(coordinator.execute(job))["status"] == "completed"
    first = asyncio.run(coordinator.rollback(job))
    assert first["status"] == "rollback_failed"
    assert first["result"]["failed_devices"] == [other]
    assert [row["state"] for row in first["devices"]] == ["ROLLED_BACK", "FAILED"]
    second = asyncio.run(coordinator.rollback(job))
    assert second["status"] == "rollback_limited"
    assert second["result"]["setup"]["verified_count"] == 2
    assert second["result"]["failed_count"] == second["summary"]["pending"] == 0
    assert second["error"] == ""
    assert adapter.restores == [RADIO, other, other]
