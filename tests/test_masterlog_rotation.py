"""Exercise the actual shared log of independent web/cloud/debug listeners."""

import fcntl
import json
import multiprocessing
import os
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from basswiesn.app.core import masterlog
from basswiesn.app.services import runtime_cleanup


pytestmark = pytest.mark.integration


def _listener(directory: Path, listener: str, barrier) -> None:
    settings = SimpleNamespace(
        data_dir=directory, masterlog_enabled=True, masterlog_max_mb=1, masterlog_backup_count=4,
    )
    replace = os.replace

    def slow_rename(source, target):
        # Widen the existing check/rename window like a busy SD card. The
        # operations themselves run on the filesystem, not in a mocked sink.
        if Path(source).name == "master.log.3":
            time.sleep(0.06)
        return replace(source, target)

    with (
        patch.object(masterlog, "get_settings", return_value=settings),
        patch.object(os, "replace", slow_rename),
        patch.object(masterlog.logger, "warning") as warning,
    ):
        barrier.wait(timeout=15)
        for sequence in range(16):
            masterlog.write_masterlog("probe", listener=listener, sequence=sequence, token="hidden-canary")
        warning.assert_not_called()


def test_concurrent_listeners_rotate_once_and_keep_all_records(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    path = logs / "master.log"
    path.write_text(json.dumps({"generation": 0, "padding": "x" * 1048576}) + "\n")
    for index in range(1, 5):
        (logs / f"master.log.{index}").write_text(json.dumps({"generation": index}) + "\n")

    listeners = ("web", "cloud", "debug")
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(len(listeners))
    children = [context.Process(target=_listener, args=(tmp_path, name, barrier)) for name in listeners]
    try:
        for child in children:
            child.start()
        for child in children:
            child.join(timeout=25)
        assert [p.exitcode for p in children] == [0, 0, 0]
    finally:
        for child in children:
            if child.is_alive():
                child.terminate()
                child.join(timeout=5)

    assert len(list(logs.glob("master.log.*"))) == 4
    for index in range(1, 5):
        assert json.loads((logs / f"master.log.{index}").read_text())["generation"] == index - 1
    contents = path.read_text()
    assert "hidden-canary" not in contents
    records = [json.loads(line) for line in contents.splitlines()]
    assert len(records) == 48
    for name in listeners:
        assert [r["sequence"] for r in records if r["listener"] == name] == list(range(16))


def test_failed_rotation_never_interpolates_error_payload(tmp_path, monkeypatch, caplog):
    log = tmp_path / "master.log"
    log.write_text("unchanged")

    def failed(*args):
        raise OSError("private-canary")

    monkeypatch.setattr(os, "replace", failed)
    assert masterlog.rotate_masterlog(log, max_bytes=1, backup_count=2) is False
    assert "private-canary" not in caplog.text
    assert log.read_text() == "unchanged"


def test_log_owner_covers_sync_and_contended_maintenance_skips_deletion(tmp_path, monkeypatch, caplog):
    logs = tmp_path / "logs"
    logs.mkdir()
    archive = logs / "master.log.1"
    archive.write_text("archive")
    log = logs / "master.log"
    log.write_text("original")
    monkeypatch.setattr(masterlog, "_LOCK_TIMEOUT_SECONDS", 0)
    with masterlog.masterlog_lock(logs):
        assert not masterlog.rotate_masterlog(log, max_bytes=1, backup_count=1)
        masterlog.write_masterlog("blocked", password="no-log-canary")
        result = runtime_cleanup.run_runtime_cleanup(tmp_path, max_bytes_by_area={"logs": 1}, dry_run=False)
    assert result["deleted"] == 0
    assert result["errors"] == [{"path": str(logs), "error": "TimeoutError"}]
    assert "no-log-canary" not in caplog.text
    assert log.read_text() == "original"
    assert archive.read_text() == "archive"

    assert masterlog.rotate_masterlog(log, max_bytes=1, backup_count=1)
    assert archive.read_text() == "original"
    real_sync = os.fsync
    observed = []

    def check_ownership(fd):
        observer = os.open(logs, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(observer, fcntl.LOCK_EX | fcntl.LOCK_NB)
            observed.append(json.loads(log.read_text())["event"])
        finally:
            os.close(observer)
        real_sync(fd)

    monkeypatch.setattr(os, "fsync", check_ownership)
    masterlog.write_masterlog("resumed")
    assert observed == ["resumed"]


def test_cleanup_refuses_replaced_archive_of_same_size(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    archive = logs / "master.log.1"
    archive.write_text("old")
    active = logs / "master.log"
    active.write_text("new")
    plan = runtime_cleanup.plan_runtime_cleanup

    def rotate_after_plan(*args, **kwargs):
        candidates = plan(*args, **kwargs)
        assert masterlog.rotate_masterlog(active, max_bytes=1, backup_count=2)
        return candidates

    monkeypatch.setattr(runtime_cleanup, "plan_runtime_cleanup", rotate_after_plan)
    result = runtime_cleanup.run_runtime_cleanup(tmp_path, max_bytes_by_area={"logs": 1}, dry_run=False)
    assert result["deleted"] == 0
    assert result["errors"] == [{"path": str(archive), "error": "CandidateChanged"}]
    assert archive.read_text() == "new"
    assert (logs / "master.log.2").read_text() == "old"


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_unexpected_log_alias_never_receives_private_records(tmp_path, kind):
    logs = tmp_path / "logs"
    logs.mkdir()
    target = tmp_path / "unrelated"
    target.write_text("private")
    active = logs / "master.log"
    if kind == "symlink":
        active.symlink_to(target)
    else:
        active.hardlink_to(target)
    assert not masterlog.rotate_masterlog(active, max_bytes=1, backup_count=1)
    masterlog.write_masterlog("probe")
    assert target.read_text() == "private"
    assert active.samefile(target)
