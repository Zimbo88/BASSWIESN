"""Startup must repair curated profile data without rewriting unchanged rows."""
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from basswiesn.app import db
from basswiesn.app.db import migration_safety, migrations

pytestmark = pytest.mark.integration


def test_restart_updates_only_changed_catalog_rows() -> None:
    with db.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE device_model_definitions SET updated_at='2001-01-01', generation='field', firmware_notes='keep'")
        conn.exec_driver_sql("UPDATE telnet_device_profiles SET updated_at='2001-01-01'")
        conn.exec_driver_sql("UPDATE device_model_definitions SET product_name='outdated' WHERE model_key='soundtouch_20'")
        conn.exec_driver_sql("UPDATE telnet_device_profiles SET command_port=0 WHERE profile_key='unknown_unsupported'")
        conn.exec_driver_sql("CREATE TABLE edits(category TEXT)")
        conn.exec_driver_sql("CREATE TRIGGER edited_model AFTER UPDATE ON device_model_definitions "
                             "BEGIN INSERT INTO edits VALUES (NEW.model_key); END")
        conn.exec_driver_sql("CREATE TRIGGER edited_profile AFTER UPDATE ON telnet_device_profiles "
                             "BEGIN INSERT INTO edits VALUES (NEW.profile_key); END")
    for _ in range(2):
        assert migrations.ensure_schema_baseline(db.engine).ready
        with db.engine.connect() as conn:
            assert sorted(conn.exec_driver_sql("SELECT category FROM edits").scalars()) == ["soundtouch_20", "unknown_unsupported"]
            assert conn.exec_driver_sql("SELECT product_name, generation, firmware_notes FROM device_model_definitions "
                                        "WHERE model_key='soundtouch_20' AND updated_at!='2001-01-01'").one() == (
                                            "SoundTouch 20", "field", "keep")
            assert conn.exec_driver_sql("SELECT command_port FROM telnet_device_profiles "
                                        "WHERE profile_key='unknown_unsupported' AND updated_at!='2001-01-01'").scalar_one() == 23


def test_failed_catalog_refresh_does_not_commit_a_half_updated_pair() -> None:
    with db.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE device_model_definitions SET product_name='old' WHERE model_key='soundtouch_10'")
        conn.exec_driver_sql("UPDATE telnet_device_profiles SET command_port=0 WHERE profile_key='unknown_unsupported'")
        conn.exec_driver_sql("CREATE TRIGGER interrupt_seed BEFORE UPDATE ON telnet_device_profiles "
                             "BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
    with pytest.raises(IntegrityError, match="interrupted"):
        migrations.ensure_schema_baseline(db.engine)
    with db.engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT product_name FROM device_model_definitions "
                                    "WHERE model_key='soundtouch_10'").scalar_one() == "old"


def test_profile_catalog_change_requires_a_new_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    database = Path(str(db.engine.url.database))
    state = database.with_name(database.name + ".migration-state")
    migrate = migrations.ensure_schema_baseline
    assert migration_safety.guarded_migration(db.engine, migrate).ready
    before = json.loads((state / "current.json").read_text())
    read = Path.read_bytes

    def changed(path: Path) -> bytes:
        body = read(path)
        return body + b"# changed profile definitions" if path.name == "profile_catalog.py" else body

    monkeypatch.setattr(Path, "read_bytes", changed)
    assert migration_safety.guarded_migration(db.engine, migrate).ready
    after = json.loads((state / "current.json").read_text())
    assert before["fingerprint"] != after["fingerprint"]
    assert before["snapshot"] != after["snapshot"]
    assert all((state / record["snapshot"]).is_file() for record in (before, after))


def test_conflicting_historical_device_rows_remain_recoverable() -> None:
    """A partial old schema may contain the same radio twice. Do not silently deduplicate."""
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE metadata_state(id INTEGER PRIMARY KEY, device_id TEXT)"))
            conn.execute(text("INSERT INTO metadata_state(device_id) VALUES('double'), ('double')"))
        with pytest.raises(RuntimeError, match="duplicate partial data"):
            migrations.ensure_schema_baseline(engine)
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM metadata_state WHERE device_id='double'").scalar_one() == 2
            assert migrations.RESEARCH_DOMAIN_MIGRATION not in conn.exec_driver_sql("SELECT version FROM schema_migrations").scalars()
    finally:
        engine.dispose()


def test_legacy_journal_upgrade_preserves_unverified_action_and_removes_private_payload() -> None:
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE device_action_journal (id INTEGER PRIMARY KEY, ts TEXT, device_id TEXT, "
                "job_id TEXT, action TEXT, before_state TEXT, result TEXT, after_state TEXT, "
                "error_category TEXT, verified INTEGER)"
            )
            conn.exec_driver_sql(
                "INSERT INTO device_action_journal VALUES (41, '2001-01-01', 'device', 'job', 'preset', "
                "'<password>synthetic-canary</password>', 'readback missing', '{}', 'timeout', 0)"
            )
        for _ in range(2):
            assert migrations.ensure_schema_baseline(engine).ready
            with engine.connect() as conn:
                row = conn.exec_driver_sql("SELECT * FROM device_action_journal").mappings().one()
                assert "synthetic-canary" not in row["before_state"]
                assert row["requested_state"] == row["readback"] == "{}"
                assert row["backup_ref"] == row["rollback_ref"] == ""
                assert (row["id"], row["ts"], row["action"], row["result"], row["verified"]) == (
                    41, "2001-01-01", "preset", "readback missing", 0
                )
    finally:
        engine.dispose()
