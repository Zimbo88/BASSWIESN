"""The remote can describe a cached patch; only an explicit check reads a radio."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.models import Device, SetupRebuildDeviceState, SetupRebuildJob
from basswiesn.app.services import device_ownership, display_evidence as service, radio_patch_policy as policy
from basswiesn.app.services.setup_rebuild import presentation
from basswiesn.app.services.setup_rebuild.backup import write_json_artifact
from basswiesn.app.services.setup_rebuild.presentation_model import BASE
from basswiesn.app.services.setup_rebuild.presentation_transport import PresentationTransport
from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter
from basswiesn.app.services.setup_rebuild.rollback import no_routing_write

ID = "AA11BB22CC33"
BOOT = "11111111-1111-1111-1111-111111111111"
FACTS = dict(device_id=ID, model="SoundTouch 20", variant="spotty", firmware=policy.FIRMWARE, platform="sm2")
RECORD = dict(identity=ID, verified=True, components=["display", "bootlogo"], app=policy.APP_DISPLAY,
              control="a" * 64, rc="b" * 64, rc_installed="b" * 64)
VERIFIED = dict(**FACTS, presentation_write_started=True, presentation_prepared=True,
                presentation_verified=True, presentation_transaction_sha256="e" * 64,
                presentation_required=["display", "bootlogo"], presentation_boot=BOOT)


@pytest.fixture
def radio(tmp_path, monkeypatch):
    settings = get_settings().model_copy(update={"data_dir": tmp_path})
    for module in (presentation, device_ownership):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    return Device(device_id=ID, model="SoundTouch 20", firmware=policy.FIRMWARE,
                  ip_address="192.0.2.42", reachable=True, identity_verified=True,
                  info_xml=f'<info deviceID="{ID}"><type>SoundTouch 20</type>'
                           '<variant>spotty</variant><moduleType>sm2</moduleType></info>')


def save(record):
    root = presentation.SetupPresentation(None).registry(ID)
    write_json_artifact(root, "receipt.json", record)
    return root / "receipt.json"


def add_history(db, job, evidence, *, simulated=False, **state):
    db.add(SetupRebuildJob(job_id=job, plan_json=json.dumps({"dry_run": simulated})))
    db.add(SetupRebuildDeviceState(job_id=job, device_id=ID, evidence_json=json.dumps(evidence), **state))
    db.commit()


def test_no_automatic_probe_or_claim_from_model_or_preferences(radio, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Unexpected transport")

    monkeypatch.setattr(RadioSetupAdapter, "__init__", forbidden)
    with app_db.SessionLocal() as db:
        assert service.display_evidence(radio, db) == service.DisplayEvidence("unknown", "none")
        save(RECORD)
        assert service.display_evidence(radio, db).as_dict() == {
            "state": "patched", "source": "receipt", "live_verified": False, "zone_labels": True,
        }
        radio.discovery_method = "live_identity_conflict"
        assert service.display_evidence(radio, db).source == "invalid"


@pytest.mark.parametrize(("changes", "state", "labels"), [
    (dict(components=["display"], app=policy.APP_COMBINED), "patched", True),
    (dict(app=policy.APP_DISPLAY_ACCEPTED), "patched", False),
    (dict(components=["bootlogo"], app=policy.APP_STOCK, rc="absent"), "bootlogo", False),
    (dict(components=["bootlogo"], app=policy.APP_COMBINED), "unknown", False),
    (dict(components=["display"], app=policy.APP_LEGACY), "unknown", False),
    (dict(components=["display", "display"]), "unknown", False),
    (dict(pending=True), "unknown", False),
    (dict(control="invalid"), "unknown", False),
    (dict(rc_installed="c" * 64), "unknown", False),
    (dict(verified=1), "unknown", False),
    (dict(identity="BB11BB22CC33"), "unknown", False),
])
def test_identity_selection_and_actual_image_must_agree(radio, changes, state, labels):
    save(RECORD | changes)
    evidence = service.display_evidence(radio)
    assert evidence == service.DisplayEvidence(state, "invalid" if state == "unknown" else "receipt", labels)


def test_legacy_record_and_replaced_or_damaged_file(radio):
    path = save({k: v for k, v in RECORD.items() if k not in ("components", "rc_installed")})
    assert service.display_evidence(radio).state == "patched"
    path.write_text('{"verified":false,' + json.dumps(RECORD)[1:])
    assert service.display_evidence(radio).source == "invalid"
    path.rename(path.with_suffix(".old"))
    path.symlink_to(path.with_suffix(".old"))
    assert service.display_evidence(radio).source == "invalid"


def test_legacy_adoption_not_inferred_from_simulation_or_a_plan(radio):
    event = VERIFIED | dict(presentation_preflight="existing", presentation_activation="existing_preserved",
                            presentation_changed=False,
                            presentation_installed_before=["display", "bootlogo"])
    with app_db.SessionLocal() as db:
        add_history(db, "preview", event, simulated=True)
        assert service.display_evidence(radio, db).source == "none"
        add_history(db, "adopt", event)
        add_history(db, "normal", {"verified": True, "presentation_mode": "normal"})
        assert service.display_evidence(radio, db) == service.DisplayEvidence("patched", "receipt")
        add_history(db, "pending", {**FACTS, "presentation_prepared": True, "presentation_write_started": True})
        assert service.display_evidence(radio, db).source == "invalid"


def test_unconfirmed_restore_never_exposes_legacy_controls(radio):
    save(RECORD)
    with app_db.SessionLocal() as db:
        add_history(db, "patch", VERIFIED)
        assert service.display_evidence(radio, db).state == "patched"
        add_history(db, "restore", {**FACTS, "restore_prepared": True, "original_verified": False})
        assert service.display_evidence(radio, db).source == "invalid"
        add_history(db, "recovery", {**FACTS, "restore_prepared": True, "original_verified": True})
        assert service.display_evidence(radio, db).source == "invalid"
        save(dict(identity=ID, verified=False, state="ORIGINAL_PRESENTATION_RESTORED"))
        assert service.display_evidence(radio, db) == service.DisplayEvidence("stock", "receipt")


def test_rollback_requires_new_boot_and_verified_history(radio):
    record = dict(identity=ID, verified=False, state="REMOVED_BY_SETUP_RECOVERY", baseline_sha256="a" * 64,
                  rollback_boot=BOOT, observed_boot=BOOT)
    with app_db.SessionLocal() as db:
        add_history(db, "rollback", VERIFIED | {"rollback": {"rolled_back": True, "presentation_restored": True}})
        save(record)
        assert service.display_evidence(radio, db).source == "invalid"
        save(record | {"observed_boot": "22222222-2222-2222-2222-222222222222"})
        assert service.display_evidence(radio, db).state == "stock"


@pytest.mark.parametrize(("changes", "state_changes", "expected"), [
    ({}, {}, "patched"),
    ({"routing_write_started": True}, {}, "unknown"),
    ({"presentation_write_started": True}, {}, "unknown"),
    ({"presentation_activation": "cold_boot_pending"}, {}, "unknown"),
    ({"restore_prepared": True}, {}, "unknown"),
    ({"rollback": {"rolled_back": False}}, {}, "unknown"),
    ({}, {"recovery_status": "ROLLBACK_FAILED"}, "unknown"),
    ({}, {"state": "FAILED"}, "unknown"),
    ({}, {"routing_status": "active"}, "unknown"),
])
def test_cancelled_preparation_is_transparent_only_with_verified_no_write(radio, changes, state_changes, expected):
    save(RECORD)
    before_writes = dict(**FACTS, presentation_prepared=True, presentation_write_started=False,
                         routing_write_started=False, preferences_write_started=False, rollback=no_routing_write())
    state = {"state": "ROLLBACK_NOT_REQUIRED", "recovery_status": "NO_ROUTING_WRITE"}
    with app_db.SessionLocal() as db:
        add_history(db, "patch", VERIFIED)
        add_history(db, "cancel", before_writes | changes, **(state | state_changes))
        observed = service.display_evidence(radio, db)
        assert observed.state == expected
        assert observed.source == ("receipt" if expected == "patched" else "invalid")


@pytest.mark.parametrize("changes", [
    {"model": "SoundTouch 10"}, {"device_id": "CCDDEEFF0011"}, {"ip_address": "192.168.50.25"},
    {"device_id": "../folder"}, {"firmware": "27.0.7"}, {"discovery_method": "live_identity_conflict"},
])
def test_ineligible_targets_rejected_before_transport(radio, monkeypatch, changes):
    for key, value in changes.items():
        setattr(radio, key, value)
    monkeypatch.setattr(RadioSetupAdapter, "__init__", lambda *_: pytest.fail("No adapter allowed"))
    result = asyncio.run(service.inspect_display(radio))
    assert result.state == ("unavailable" if radio.model == "SoundTouch 10" else "unknown")
    assert not result.live_verified
    if radio.model == "SoundTouch 10":
        assert service.display_evidence(radio) == result


def snapshot(**changes):
    values = dict(boot=BOOT, app=policy.APP_DISPLAY, battery=policy.BATTERY_STOCK, splash_a=policy.SPLASH_LOGO,
                  splash_b=policy.SPLASH_LOGO, rc=RECORD["rc"], root_ro="yes", base=BASE, control=RECORD["control"],
                  rc_installed=RECORD["rc_installed"], healthy=BOOT, pending="no", bind_ro="yes", space="100000",
                  root_space="20000", mounted="yes", enabled="yes", selection="11", interrupted="no") | changes
    return "".join(f"{key}={value}\n" for key, value in values.items()).encode()


@pytest.mark.parametrize(("changes", "expected"), [
    ({}, "patched"), (dict(healthy="none"), "unknown"), (dict(pending="yes"), "unknown"),
    (dict(mounted="no"), "unknown"), (dict(bind_ro="no"), "unknown"),
    (dict(app=policy.APP_STOCK), "unknown"), (dict(selection="01"), "unknown"),
    (dict(splash_b=policy.SPLASH_STOCK), "unknown"), (dict(interrupted="yes"), "unknown"),
])
def test_explicit_check_uses_only_inspection_and_does_not_replace_receipts(radio, monkeypatch, changes, expected):
    path = save(RECORD)
    original = path.read_bytes()
    exchange = AsyncMock(return_value=snapshot(**changes))
    monkeypatch.setattr(RadioSetupAdapter, "identify", AsyncMock(return_value=FACTS))
    monkeypatch.setattr(PresentationTransport, "exchange", exchange)
    result = asyncio.run(service.inspect_display(radio))
    exchange.assert_awaited_once_with("inspect")
    assert result.state == expected
    assert result.live_verified == (expected == "patched")
    assert path.read_bytes() == original


def test_explicit_stock_and_logo_only_do_not_enable_display_patch(radio, monkeypatch):
    common = dict(app=policy.APP_STOCK, mounted="no", enabled="no", healthy="none", bind_ro="no", rc="absent")
    exchange = AsyncMock(side_effect=[
        snapshot(**common, selection="none", base="none", control="absent", rc_installed="absent",
                 splash_a=policy.SPLASH_STOCK, splash_b=policy.SPLASH_STOCK),
        snapshot(**common, selection="01"),
        TimeoutError(),
    ])
    monkeypatch.setattr(RadioSetupAdapter, "identify", AsyncMock(return_value=FACTS))
    monkeypatch.setattr(PresentationTransport, "exchange", exchange)
    assert asyncio.run(service.inspect_display(radio)) == service.DisplayEvidence("stock", "live")
    save(RECORD | dict(components=["bootlogo"], app=policy.APP_STOCK, rc="absent"))
    assert asyncio.run(service.inspect_display(radio)) == service.DisplayEvidence("bootlogo", "live")
    assert asyncio.run(service.inspect_display(radio)) == service.DisplayEvidence("unknown", "invalid")


def test_untrusted_receipt_and_changed_profile_cannot_trigger_ssh(radio, monkeypatch):
    exchange = AsyncMock()
    identify = AsyncMock(return_value=FACTS | {"model": "SoundTouch 30", "variant": "mojo", "platform": "scm"})
    monkeypatch.setattr(RadioSetupAdapter, "identify", identify)
    monkeypatch.setattr(PresentationTransport, "exchange", exchange)
    save({"verified": True, "identity": ID})
    assert asyncio.run(service.inspect_display(radio)).source == "invalid"
    identify.assert_not_awaited()
    save(RECORD)
    assert asyncio.run(service.inspect_display(radio)).source == "invalid"
    identify.assert_awaited_once()
    exchange.assert_not_awaited()
