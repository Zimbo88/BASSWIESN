"""Rollback must decide what can be undone before touching radio or local settings."""
import asyncio
import json
import os

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import SetupRebuildDeviceState, SetupRebuildJob
from basswiesn.app.services.setup_rebuild import presentation as service
from basswiesn.app.services.setup_rebuild.backup import write_artifact, write_json_artifact
from basswiesn.app.services.setup_rebuild.presentation_model import FILES, PresentationError, digest
from basswiesn.app.services.setup_rebuild.presentation_preferences import configure
from basswiesn.app.services.setup_rebuild.presentation_rollback import preflight_presentation
from test_setup_presentation import archive, booted, rig  # noqa: F401 — simulated radio only


def _ledger(instance, row, **flags):
    baseline = instance.state(row)
    row.evidence_json = json.dumps({
        "presentation_prepared": True,
        "presentation_backup_sha256": baseline["backup_sha256"],
        "presentation_baseline_sha256": service.baseline_digest(baseline),
        "presentation_transaction_sha256": digest((instance.root(row) / "transaction.json").read_bytes()),
        "presentation_write_started": False,
        "preferences_write_started": False,
        **flags,
    })


@pytest.fixture
def applied(rig):
    instance, row, transport, client = rig
    _ledger(instance, row)
    prepared = json.loads(row.evidence_json)
    changes = asyncio.run(instance.activate(row))
    booted(rig)
    verified = asyncio.run(instance.verify(row))
    preferences = asyncio.run(configure(instance, row))
    row.evidence_json = json.dumps(prepared | changes | verified | preferences | {
        "presentation_write_started": True, "preferences_write_started": True,
        "presentation_preferences_verified": True,
    })
    transport.calls.clear()
    instance.adapter.identify.reset_mock()
    client.post_xml.reset_mock()
    return rig


def test_prepared_display_is_not_a_display_write(rig):
    instance, row, transport, _ = rig
    _ledger(instance, row)
    plan = preflight_presentation(instance, row)
    assert not plan.undo and not plan.preferences
    assert not transport.calls


def test_existing_presentation_is_never_uninstalled_by_setup_rollback(rig, monkeypatch):
    instance, row, transport, _ = rig
    row.backup_path += "-adopt"
    files = {path: path.encode() for path in FILES}
    transport.snap.update({key: digest(files[name]) for key, name in zip(
        ("app", "battery", "splash_a", "splash_b"), FILES
    )})
    exchange = transport.exchange

    async def simulated(operation, **kwargs):
        return archive(files) if operation == "backup" else await exchange(operation, **kwargs)

    monkeypatch.setattr(transport, "exchange", simulated)
    monkeypatch.setattr(service, "classify", lambda *args: "existing")
    prepared = asyncio.run(instance.prepare(row))
    adopted = asyncio.run(instance.activate(row))
    row.evidence_json = json.dumps(prepared | adopted | {
        "presentation_write_started": True, "preferences_write_started": False,
    })
    assert not preflight_presentation(instance, row).undo
    assert transport.calls == ["inspect", "inspect", "inspect"]


def test_approved_settings_and_undo_are_rechecked_before_use(applied):
    instance, row, transport, client = applied
    plan = preflight_presentation(instance, row)
    assert plan.preferences and plan.undo
    assert not transport.calls
    instance.adapter.identify.assert_not_awaited()
    asyncio.run(configure(instance, row, restore=True, expected_sha256=plan.preferences_sha256))
    assert asyncio.run(instance.undo(row, expected_sha256=plan.transaction_sha256))
    assert transport.calls == ["inspect", "undo"]
    assert instance.state(row)["phase"] == "ROLLBACK_REBOOT_REQUIRED"
    # A missing reboot is still pending. Neither readback nor a replay was inferred.
    assert preflight_presentation(instance, row).undo
    assert transport.calls.count("undo") == 1


@pytest.mark.parametrize("failure", ["readback", "checkpoint"])
def test_preferences_digest_is_durable_before_the_first_change(rig, failure, monkeypatch):
    instance, radio, _, client = rig
    activated = asyncio.run(instance.activate(radio))
    booted(rig)
    verified = asyncio.run(instance.verify(radio))
    client.radio["/language"] = "<sysLanguage>0</sysLanguage>"
    observed = []
    get_xml = client.get_xml.side_effect

    async def write(path, body):
        with app_db.SessionLocal() as reader:
            evidence = json.loads(reader.query(SetupRebuildDeviceState).one().evidence_json)
            observed.append(evidence.get("preferences_sha256"))
        client.radio[path] = body

    async def lose_readback(path):
        if observed:
            raise TimeoutError("readback lost")
        return await get_xml(path)

    client.post_xml.side_effect = write
    client.get_xml.side_effect = lose_readback
    with app_db.SessionLocal() as db:
        row = SetupRebuildDeviceState(job_id="prefs", device_id=radio.device_id,
                                      backup_path=radio.backup_path, state="PRESENTATION_RUNTIME_VERIFIED")
        _ledger(instance, row, **(activated | verified), device_id=radio.device_id,
                presentation_write_started=True, preferences_write_started=True)
        db.add_all([row, SetupRebuildJob(job_id=row.job_id, status="running")])
        db.commit()
        if failure == "checkpoint":
            # A commit call alone is not proof that the ledger was persisted.
            monkeypatch.setattr(db, "commit", lambda: None)
            with pytest.raises(PresentationError, match="CHECKPOINT"):
                asyncio.run(configure(instance, row))
            client.post_xml.assert_not_awaited()
            return
        with pytest.raises(TimeoutError, match="readback lost"):
            asyncio.run(configure(instance, row))
        db.refresh(row)
        plan = preflight_presentation(instance, row)
        assert plan.preferences and plan.undo
        assert observed == [plan.preferences_sha256]
        client.get_xml.side_effect = get_xml
        asyncio.run(configure(instance, row, restore=True, expected_sha256=plan.preferences_sha256))
        assert client.radio["/language"] == "<sysLanguage>0</sysLanguage>"


@pytest.mark.parametrize("name", ["preferences.json", "transaction.json", "firmware.private.tar"])
@pytest.mark.parametrize("damage", ["missing", "truncated", "symlink", "fifo"])
def test_unusable_auxiliary_archive_prevents_any_work(applied, name, damage):
    instance, row, transport, client = applied
    path = instance.root(row) / name
    original = path.with_suffix(".saved")
    path.rename(original)
    if damage == "truncated":
        write_artifact(path.parent, name, original.read_bytes()[:3])
    elif damage == "symlink":
        path.symlink_to(original)
    elif damage == "fifo":
        os.mkfifo(path, mode=0o600)
    with pytest.raises(PresentationError):
        preflight_presentation(instance, row)
    assert not transport.calls
    client.post_xml.assert_not_awaited()
    instance.adapter.identify.assert_not_awaited()


@pytest.mark.parametrize("change", ["identity", "database_key", "language", "clock", "sha256", "no_hash"])
def test_settings_are_bound_to_device_and_to_the_recorded_bytes(applied, change):
    instance, row, transport, _ = applied
    root = instance.root(row)
    saved = json.loads((root / "preferences.json").read_bytes())
    if change == "identity":
        saved["identity"] = "BB22CC33DD44"
    elif change == "database_key":
        saved["before"]["radio_display:BB22CC33DD44"] = "{}"
    elif change == "language":
        saved["language_before"] = False
    elif change == "clock":
        saved["clock_desired"]["userEnable"] = "false"
    elif change == "sha256":
        saved["language_before"] = 5
    record = write_json_artifact(root, "preferences.json", saved)
    ledger = json.loads(row.evidence_json)
    if change == "no_hash":
        ledger.pop("preferences_sha256")
    elif change != "sha256":
        ledger["preferences_sha256"] = record.sha256  # even a matching hash cannot excuse an invalid schema
    row.evidence_json = json.dumps(ledger)
    with pytest.raises(PresentationError):
        preflight_presentation(instance, row)
    assert not transport.calls


@pytest.mark.parametrize("change", ["receipt_and_tar", "original_state", "final_state", "stale_phase", "wrong_device",
                                    "staging", "history", "missing_receipt_hash"])
def test_ledger_not_a_replacement_receipt_authorizes_the_undo(applied, change):
    instance, row, transport, _ = applied
    value = instance.state(row)
    ledger = json.loads(row.evidence_json)
    if change == "receipt_and_tar":
        value["backup_sha256"] = write_artifact(instance.root(row), "firmware.private.tar", b"other").sha256
    elif change == "original_state":
        value["before"]["app"] = "c" * 64
    elif change == "final_state":
        value["after"]["app"] = "c" * 64
    elif change == "wrong_device":
        value["identity"] = "BB22CC33DD44"
    elif change == "stale_phase":
        value["phase"] = "PREPARED"
    elif change == "staging":
        value["phase"] = "STAGE_INTENT"
    elif change == "history":
        ledger["presentation_write_started"] = False
    else:
        ledger.pop("presentation_baseline_sha256")
    row.evidence_json = json.dumps(ledger)
    instance.save(row, value, value["phase"])
    with pytest.raises(PresentationError):
        preflight_presentation(instance, row)
    assert not transport.calls


@pytest.mark.parametrize("name", ["preferences.json", "transaction.json"])
def test_archive_replaced_after_preflight_is_not_replayed(applied, name):
    instance, row, transport, client = applied
    plan = preflight_presentation(instance, row)
    root = instance.root(row)
    replacement = json.loads((root / name).read_bytes())
    write_json_artifact(root, name, replacement | {"unexpected": True})
    with pytest.raises(PresentationError):
        if name == "preferences.json":
            asyncio.run(configure(instance, row, restore=True, expected_sha256=plan.preferences_sha256))
        else:
            asyncio.run(instance.undo(row, expected_sha256=plan.transaction_sha256))
    assert not transport.calls
    client.post_xml.assert_not_awaited()


def test_normal_mode_preferences_without_display_or_clock(rig):
    instance, row, _, client = rig
    row.backup_path += "-normal"
    instance.adapter.identify.return_value = {"model": "SoundTouch 10"}
    del client.radio["/clockDisplay"]
    settings = asyncio.run(configure(instance, row, patched=False))
    row.evidence_json = json.dumps(settings | {
        "preferences_write_started": True, "presentation_write_started": False, "radio_defaults_verified": True,
    })
    plan = preflight_presentation(instance, row)
    assert plan.preferences and not plan.undo
    asyncio.run(configure(instance, row, restore=True, expected_sha256=plan.preferences_sha256))


@pytest.mark.parametrize("missing", ["preferences_write_started", "presentation_write_started"])
def test_missing_history_and_missing_archives_do_not_prove_a_noop(rig, missing):
    instance, row, transport, _ = rig
    row.backup_path += "-missing"
    evidence = {"preferences_write_started": False, "presentation_write_started": False}
    row.evidence_json = json.dumps(evidence)
    plan = preflight_presentation(instance, row)
    assert not plan.preferences and not plan.undo
    evidence.pop(missing)
    row.evidence_json = json.dumps(evidence)
    with pytest.raises(PresentationError, match="HISTORY_UNCLEAR"):
        preflight_presentation(instance, row)
    assert not transport.calls
