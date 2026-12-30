from types import SimpleNamespace

import pytest

from basswiesn.app.services import storage_pressure as monitor
from basswiesn.app.services import runtime_cleanup
from basswiesn.app.services.runtime_cleanup import run_runtime_cleanup


@pytest.mark.parametrize(("free", "expected"), [
    (0, "critical"), (127, "critical"), (128, "warning"), (511, "warning"), (512, "ok"),
])
def test_available_space_thresholds(monkeypatch, tmp_path, free, expected):
    usage = SimpleNamespace(total=4096 * monitor.MIB, free=free * monitor.MIB)
    monkeypatch.setattr(monitor.shutil, "disk_usage", lambda _: usage)
    assert monitor.capacity(tmp_path)["status"] == expected


def test_alternate_db_and_wal_and_growth_are_measured_without_mutation(tmp_path):
    db = tmp_path / "custom.sqlite3"
    db.write_bytes(b"fixture")
    (tmp_path / "custom.sqlite3-wal").write_bytes(b"w" * 27)
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "unrelated.dat").write_bytes(b"mine")
    url = f"sqlite+pysqlite:///{db}"
    before = monitor.storage_pressure(tmp_path, url)
    assert before["db_bytes"] == 7 and before["wal_bytes"] == 27
    assert before["areas"]["tmp"] == 4 and not before["partial"]
    assert "unrelated" not in repr(before)
    db.write_bytes(b"fixture growth")
    assert monitor.storage_pressure(tmp_path, url)["db_bytes"] == 14
    assert not run_runtime_cleanup(tmp_path, max_bytes_by_area={"tmp": 1})["planned"]
    assert (tmp_path / "tmp" / "unrelated.dat").read_bytes() == b"mine"


def test_migration_state_follows_custom_database_without_becoming_cleanup_eligible(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    db = tmp_path / "archive.custom.sqlite3"
    db.write_bytes(b"database")
    db.with_name(db.name + "-wal").write_bytes(b"wal")
    url = f"sqlite+pysqlite:///{db}"
    state = db.with_name(db.name + ".migration-state")
    initial = monitor.storage_pressure(root, url)
    assert initial["migration_bytes"] == 0 and not initial["partial"]
    assert not state.exists()

    state.mkdir()
    files = {"before.sqlite": b"snapshot", "current.json": b"{}", ".journal-123": b"pending"}
    for name, payload in files.items():
        (state / name).write_bytes(payload)
    result = monitor.storage_pressure(root, url)
    assert result["migration_bytes"] == sum(map(len, files.values()))
    assert (result["db_bytes"], result["wal_bytes"]) == (8, 3)
    assert not result["partial"] and not any(result["areas"].values())
    assert all(name not in repr(result) for name in (*files, db.name))
    for preview in (True, False):
        cleanup = run_runtime_cleanup(tmp_path, max_bytes_by_area={state.name: 1, "migration": 1}, dry_run=preview)
        assert not cleanup["errors"] and not cleanup["planned"] and cleanup["deleted"] == 0
    assert {item.name: item.read_bytes() for item in state.iterdir()} == files


@pytest.mark.parametrize("kind", ["missing", "memory", "other_backend", "symlink_db"])
def test_no_trusted_sqlite_database_means_unknown_migration_size(tmp_path, kind):
    db = tmp_path / "radio.db"
    state = tmp_path / "radio.db.migration-state"
    state.mkdir()
    (state / "old.sqlite").write_bytes(b"orphaned")
    if kind == "symlink_db":
        target = tmp_path / "other.sqlite"
        target.touch()
        db.symlink_to(target)
    elif kind == "other_backend":
        db.touch()
    url = {"memory": "sqlite:///:memory:", "other_backend": f"postgresql:///{db}"}.get(kind, f"sqlite:///{db}")
    result = monitor.storage_pressure(tmp_path, url)
    assert result["migration_bytes"] is None and result["partial"]
    assert (state / "old.sqlite").read_bytes() == b"orphaned"


@pytest.mark.parametrize("kind", ["symlink_dir", "symlink_file", "hardlink", "nested", "over_budget"])
def test_incomplete_migration_walk_does_not_report_a_partial_total(tmp_path, monkeypatch, kind):
    db = tmp_path / "radio.db"
    db.write_bytes(b"db")
    state = tmp_path / "radio.db.migration-state"
    external = tmp_path / "unrelated"
    external.mkdir()
    target = external / "keep.sqlite"
    target.write_bytes(b"not owned")
    if kind == "symlink_dir":
        state.symlink_to(external, target_is_directory=True)
    else:
        state.mkdir()
        (state / "current.json").write_bytes(b"{}")
        entry = state / "other"
        if kind == "symlink_file":
            entry.symlink_to(target)
        elif kind == "hardlink":
            entry.hardlink_to(target)
        elif kind == "nested":
            entry.mkdir()
            (entry / "nested.sqlite").write_bytes(b"nested")
        else:
            monkeypatch.setattr(monitor, "ENTRY_LIMIT", 1)
            assert monitor.storage_pressure(tmp_path, f"sqlite:///{db}")["migration_bytes"] == 2
            entry.write_bytes(b"over budget")
    result = monitor.storage_pressure(tmp_path, f"sqlite:///{db}")
    assert result["migration_bytes"] is None and result["partial"]
    assert result["db_bytes"] == 2 and result["wal_bytes"] == 0
    assert target.read_bytes() == b"not owned"


def test_unreadable_or_unbounded_is_not_zero_usage(monkeypatch, tmp_path):
    assert monitor.capacity(tmp_path / "absent")["status"] == "unknown"
    monkeypatch.setattr(monitor, "ENTRY_LIMIT", 1)
    (tmp_path / "logs").mkdir()
    for i in range(3):
        (tmp_path / "logs" / str(i)).write_bytes(b"aa")
    db = tmp_path / "test.db"
    db.touch()
    pressure = monitor.storage_pressure(tmp_path, f"sqlite:///{db}")
    assert pressure["areas"]["logs"] == 2 and pressure["partial"]
    assert pressure["wal_bytes"] == 0
    assert monitor.storage_pressure(tmp_path, "sqlite:///:memory:")["db_bytes"] is None


def test_storage_scan_stays_on_opened_directory_during_rotation(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "master.log").write_bytes(b"old")
    other = tmp_path / "other"
    other.mkdir()
    (other / "master.log").write_bytes(b"unrelated")
    scan = monitor.os.scandir

    def rotate_then_scan(directory):
        logs.rename(tmp_path / "rotated")
        logs.symlink_to(other, target_is_directory=True)
        return scan(directory)

    with monkeypatch.context() as patch:
        patch.setattr(monitor.os, "scandir", rotate_then_scan)
        measured, partial = monitor._area(logs)
    assert measured == 3 and not partial
    assert monitor._area(logs) == (0, True)


def test_unknown_links_do_not_become_cleanup_candidates(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    kept = tmp_path / "user-file"
    kept.write_bytes(b"not an archive")
    (logs / "master.log.1").hardlink_to(kept)
    (logs / "master.log.2").symlink_to(kept)
    (tmp_path / "support").symlink_to(logs, target_is_directory=True)
    result = monitor.storage_pressure(tmp_path, f"sqlite:///{kept}")
    assert result["areas"]["logs"] == result["areas"]["support"] == 0
    assert result["partial"]
    assert not run_runtime_cleanup(tmp_path, max_bytes_by_area={"logs": 1}, dry_run=False)["planned"]
    assert kept.stat().st_nlink == 2 and len(list(logs.iterdir())) == 2


@pytest.mark.parametrize("preview", [True, False])
def test_incomplete_inventory_never_authorizes_file_deletion(tmp_path, monkeypatch, preview):
    logs = tmp_path / "logs"
    logs.mkdir()
    for i in range(3):
        (logs / f"master.log.{i}").write_bytes(b"fixture")
    monkeypatch.setattr(runtime_cleanup, "ENTRY_LIMIT", 2)
    result = run_runtime_cleanup(tmp_path, max_bytes_by_area={"logs": 1}, dry_run=preview)
    assert result["errors"] and not result["planned"] and not result["deleted"]
    assert len(list(logs.iterdir())) == 3
