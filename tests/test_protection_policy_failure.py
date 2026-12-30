"""An unavailable protection policy is not an empty protection policy."""
from __future__ import annotations

import asyncio

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.adapters import soundtouch_client
from basswiesn.app.models import Device
from basswiesn.app.services import protected_devices as protection
from basswiesn.app.services.network_security import validate_outbound_http_url

pytestmark = pytest.mark.integration


@pytest.fixture
def failed_policy_store(monkeypatch):
    def failed():
        raise OSError("simulated policy database failure")
    monkeypatch.setattr(app_db, "SessionLocal", failed)


@pytest.mark.parametrize("check", [
    lambda: protection.protected_device_ips(),
    lambda: protection.protected_device_ids(),
    lambda: protection.is_protected_ip("192.0.2.42"),
    lambda: protection.is_device_access_protected("192.0.2.42"),
    lambda: protection.is_explicit_discovery_target_protected("192.0.2.42", "AA11BB22CC33"),
    lambda: protection.first_protected_ip(["192.0.2.42"]),
    lambda: protection.is_protected_device(Device(device_id="AA11BB22CC33", ip_address="192.0.2.42")),
    lambda: validate_outbound_http_url("http://192.0.2.42/media"),
])
def test_all_policy_consumers_fail_closed(failed_policy_store, check):
    with pytest.raises(Exception) as caught:
        check()
    assert getattr(caught.value, "code", "") == "PROTECTION_POLICY_UNAVAILABLE"
    assert "simulated" not in str(caught.value)


def test_radio_transport_is_not_created_when_policy_cannot_be_read(failed_policy_store, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("HTTP transport was created without the protection policy")
    monkeypatch.setattr(soundtouch_client.httpx, "AsyncClient", forbidden)
    with pytest.raises(Exception) as caught:
        asyncio.run(soundtouch_client.SoundTouchClient("192.0.2.42").post_xml("/volume", "<volume>1</volume>"))
    assert getattr(caught.value, "code", "") == "PROTECTION_POLICY_UNAVAILABLE"


def test_missing_policy_rows_are_not_database_failure():
    # A fresh database is valid; only an unreadable policy must stop transport.
    assert not protection.is_device_access_protected("192.0.2.42", "AA11BB22CC33")


@pytest.mark.parametrize("as_row", [True, False])
def test_target_decision_reads_mapping_and_both_rules_together_without_caching(as_row):
    from sqlalchemy import event
    from basswiesn.app.models.core import Setting

    identity, ip = "AA11BB22CC33", "192.0.2.42"
    device = Device(device_id=identity, ip_address=ip)
    with app_db.SessionLocal() as db:
        engine = db.get_bind()
        queries = []

        def capture(conn, cursor, statement, params, ctx, many):
            if statement.lstrip().upper().startswith("SELECT"):
                queries.append(statement)

        def blocked():
            queries.clear()
            event.listen(engine, "before_cursor_execute", capture)
            try:
                result = (protection.is_protected_device(device) if as_row else
                          protection.is_device_access_protected(ip, identity.lower()))
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            assert len(queries) == 1
            return result

        assert not blocked()  # previously unseen device
        mapped = Device(device_id=identity, ip_address=ip, name="Test")
        db.add(mapped)
        db.commit()
        assert not blocked()
        for key, value in [("protected_device_ips", "::ffff:192.0.2.42"),
                           ("protected_device_ids", identity.lower())]:
            policy = Setting(key=key, value=value)
            db.add(policy)
            db.commit()
            assert blocked()
            db.delete(policy)
            db.commit()
            assert not blocked()
        mapped.ip_address = "192.0.2.43"
        db.commit()
        assert blocked()
        device.ip_address = ""
        db.add(Setting(key="protected_device_ips", value=mapped.ip_address))
        db.commit()
        if as_row:
            assert blocked()
        assert protection.is_device_access_protected(None, identity)


def test_stored_id_case_and_duplicate_bindings_cannot_hide_a_moved_radio():
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="aa11bb22cc33", ip_address="192.0.2.43", name="Lowercase"))
        db.commit()
        assert protection.is_device_access_protected("192.0.2.42", "AA11BB22CC33")
        assert not protection.is_device_access_protected("192.0.2.43", "AA11BB22CC33")
        assert not protection.is_explicit_discovery_target_protected("192.0.2.42", "AA11BB22CC33")
        db.add(Device(device_id="AA11BB22CC33", ip_address="192.0.2.42", name="Ambiguous"))
        db.commit()
        assert protection.is_device_access_protected("192.0.2.42", "aa11bb22cc33")
        assert protection.is_device_access_protected("192.0.2.43", "AA11BB22CC33")


@pytest.mark.parametrize("value", ["not-an-address", b"192.0.2.42"])
def test_corrupt_persisted_policy_cannot_be_read_as_an_empty_list(value):
    from basswiesn.app.models.core import Setting

    with app_db.SessionLocal() as db:
        db.add(Setting(key="protected_device_ips", value=value))
        db.commit()
    with pytest.raises(protection.ProtectionPolicyUnavailable):
        protection.protected_device_ips()
    with pytest.raises(protection.ProtectionPolicyUnavailable):
        protection.is_explicit_discovery_target_protected("192.0.2.42", "AA11BB22CC33")


def test_optional_realtime_policy_still_requires_authoritative_database(failed_policy_store):
    with protection.immediate_policy_reads(), pytest.raises(protection.ProtectionPolicyUnavailable):
        protection.is_device_access_protected("192.0.2.42", "AA11BB22CC33")


def test_nonblocking_policy_does_not_borrow_pool_or_cache_a_previous_grant(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from basswiesn.app.models.core import Setting

    engine = create_engine("sqlite:///" + str(tmp_path / "policy #1.sqlite"), pool_size=1,
                           max_overflow=0, pool_timeout=.01)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    Setting.__table__.create(engine)
    Device.__table__.create(engine)
    try:
        with factory() as db:
            db.add(Device(device_id="AA11BB22CC33", ip_address="192.0.2.42", name="Fixture"))
            db.commit()
        with engine.connect() as busy:
            with protection.immediate_policy_reads():
                assert not protection.is_device_access_protected("192.0.2.42", "AA11BB22CC33")
                assert protection.is_device_access_protected("192.0.2.43", "AA11BB22CC33")
                busy.execute(Setting.__table__.insert().values(key="protected_device_ids", value="AA11BB22CC33"))
                busy.commit()
                assert protection.is_device_access_protected("192.0.2.42", "AA11BB22CC33")
                busy.exec_driver_sql("BEGIN EXCLUSIVE")
                with pytest.raises(protection.ProtectionPolicyUnavailable):
                    protection.is_device_access_protected("192.0.2.42")
                busy.rollback()
            # Context exit must restore the ordinary database session policy.
            with pytest.raises(protection.ProtectionPolicyUnavailable):
                protection.protected_device_ids()
    finally:
        engine.dispose()
