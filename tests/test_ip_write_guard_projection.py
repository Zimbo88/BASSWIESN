"""Exercise the existing write policy without loading the complete catalog."""
from time import perf_counter

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Setting
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.write_guard import ip_rule

pytestmark = pytest.mark.integration
ADDRESS = "192.0.2.41"
OTHER = "192.0.2.42"


@pytest.fixture
def policy():
    with app_db.SessionLocal() as db:
        device = Device(device_id="LOCAL-GUARD", ip_address=ADDRESS)
        db.add_all((device, Setting(key="ip_write_guard", value="true"),
                    Setting(key="ip_write_allowed_ips", value=ADDRESS)))
        db.commit()
        yield db, device


def _row(db, key):
    return db.scalars(select(Setting).where(Setting.key == key)).one()


def _blocked(db, device):
    with pytest.raises(HTTPException) as exc:
        enforce_ip_write_guard(db, device)
    assert exc.value.status_code == 403


def test_guard_cost_does_not_scale_with_unrelated_setting_payloads(policy):
    db, device = policy
    db.add_all(Setting(key=f"fixture-{i}", value="z" * 1024) for i in range(256))
    db.commit()
    enforce_ip_write_guard(db, device)
    loaded = 0

    def observe(setting, context):
        nonlocal loaded
        if setting.key.startswith("fixture-"):
            loaded += 1

    event.listen(Setting, "load", observe)
    try:
        started = perf_counter()
        for _ in range(30):
            enforce_ip_write_guard(db, device)
        seconds = perf_counter() - started
    finally:
        event.remove(Setting, "load", observe)
    print(f"30 guards: {seconds * 1000:.1f} ms, unrelated ORM rows: {loaded}")
    assert loaded == 0  # No machine-specific timing threshold.


@pytest.mark.parametrize("flush", (False, True))
def test_narrower_pending_policy_blocks_and_rollback_restores(policy, flush):
    db, device = policy
    allowed = _row(db, "ip_write_allowed_ips")
    allowed.value = OTHER
    if flush:
        db.flush()
    _blocked(db, device)
    assert allowed.value == OTHER
    db.rollback()
    enforce_ip_write_guard(db, device)


def test_tightening_existing_guard_with_autoflush_disabled(policy):
    db, device = policy
    guard = _row(db, "ip_write_guard")
    guard.value = "false"
    _row(db, "ip_write_allowed_ips").value = OTHER
    db.commit()
    enforce_ip_write_guard(db, device)
    guard.value = "true"
    _blocked(db, device)
    assert guard in db.dirty


@pytest.mark.parametrize("separator", [" ", "\n", ",", ";", "\t"])
def test_preview_and_write_share_the_same_ip_rule(policy, separator):
    db, device = policy
    allowed = _row(db, "ip_write_allowed_ips")
    allowed.value = separator.join((OTHER, ADDRESS))
    assert ip_rule(db, device).allows_address
    enforce_ip_write_guard(db, device)
    allowed.value = OTHER
    assert not ip_rule(db, device).allows_address
    _blocked(db, device)


def test_next_guard_sees_changed_settings_after_commit(policy):
    db, device = policy
    enforce_ip_write_guard(db, device)
    _row(db, "ip_write_allowed_ips").value = OTHER
    db.commit()
    _blocked(db, device)
    _row(db, "ip_write_allowed_ips").value = f"{OTHER}; {ADDRESS}"
    db.commit()
    enforce_ip_write_guard(db, device)
