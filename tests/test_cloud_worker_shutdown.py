"""Exercise shutdown ordering with synthetic listeners and no network."""

import asyncio

import pytest

from basswiesn.app import main
from basswiesn.app.config import get_settings
from basswiesn.app.services import lab_routine_runner, task_registry
from basswiesn.app.services.setup_rebuild import job_runner
from test_live_radio_reconnect_260 import scenario as scenario
from test_setup_job_runner import _only_job, _start, coordinator as coordinator


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "update_validation_mode", False)
    monkeypatch.setattr(settings, "playback_keepalive_enabled", False)
    monkeypatch.setattr(settings, "request_log_auto_prune", False)
    monkeypatch.setattr(task_registry, "_TASKS", {})


def test_no_new_selection_when_metadata_cleanup_releases_a_pending_probe(scenario, monkeypatch):
    async def exercise():
        waiting, release = asyncio.Event(), asyncio.Event()
        coordinator = scenario.coordinator
        probe = coordinator.probe

        async def delayed(url):
            waiting.set()
            await release.wait()
            return await probe(url)

        async def metadata():
            try:
                await asyncio.Event().wait()
            finally:
                release.set()

        coordinator.probe = delayed
        monkeypatch.setattr(main, "LiveRadioReconnect", lambda factory: coordinator)
        app = main.create_cloud_app()
        app.state.database_schema_prepared = True
        async with main.lifespan(app):
            collector = app.state.station_metadata_collector
            background = asyncio.create_task(metadata())
            collector.tasks["fixture"] = background
            coordinator.schedule("RECONNECT-A", scenario.arm())
            await asyncio.wait_for(waiting.wait(), 2)
        assert release.is_set() and background.done()
        assert not coordinator.tasks
        assert not [entry for entry in scenario.calls if entry[0] == "POST"]

    asyncio.run(exercise())


def test_cloud_start_failure_still_retires_metadata_collector(monkeypatch):
    retired = []

    class Collector:
        def __init__(self, factory):
            pass

        async def shutdown(self):
            retired.append("collector")

    def fail(factory):
        raise RuntimeError("reconnect did not start")

    async def exercise():
        app = main.create_cloud_app()
        app.state.database_schema_prepared = True
        monkeypatch.setattr(main, "StationMetadataCollector", Collector)
        monkeypatch.setattr(main, "LiveRadioReconnect", fail)
        with pytest.raises(RuntimeError, match="reconnect did not start"):
            async with main.lifespan(app):
                pytest.fail("listener must not start")
        assert retired == ["collector"]

    asyncio.run(exercise())


def test_late_start_failure_signals_all_started_schedulers_before_first_wait(monkeypatch):
    attempted = []
    started = []
    original = main.start_owned_task

    def fail_on_review(name, factory, **kwargs):
        if name == "setup_review":
            raise RuntimeError("synthetic startup failure")
        started.append(name)
        return original(name, factory, **kwargs)

    def loop(name):
        async def run(stop, **kwargs):
            if not stop.is_set():
                attempted.append(name)
            await stop.wait()
        return run

    async def reboot_loop(self, stop):
        await loop("reboot")(stop)

    monkeypatch.setattr(main, "start_owned_task", fail_on_review)
    monkeypatch.setattr(main.RadioRebootManager, "loop", reboot_loop)
    monkeypatch.setattr(main, "alarm_engine_loop", loop("alarm"))
    monkeypatch.setattr(lab_routine_runner, "routine_loop", loop("routine"))

    async def exercise():
        app = main.create_web_app()
        app.state.database_schema_prepared = True
        with pytest.raises(RuntimeError, match="synthetic startup failure"):
            async with main.lifespan(app):
                pytest.fail("listener must not start")
        assert started == ["radio_reboot_scheduler", "alarm_engine", "lab_routines"]
        assert not task_registry.owned_task_status()
        assert attempted == []

    asyncio.run(exercise())


def test_setup_stops_at_next_checkpoint_while_previews_drain(coordinator, monkeypatch):
    async def exercise():
        app = main.create_web_app(background_tasks=False)
        app.state.database_schema_prepared = True

        async def drain_preview(owner):
            # Finish the in-flight write during the earlier preview cleanup.
            coordinator.adapter.release.set()
            await asyncio.wait_for(task, 3)

        monkeypatch.setattr(main.PreviewOwner, "shutdown", drain_preview)
        async with main.lifespan(app):
            runner = app.state.setup_jobs
            _start(coordinator, runner)
            task = runner._active.task
            await asyncio.wait_for(coordinator.adapter.started.wait(), 3)
        result = _only_job(coordinator)
        assert coordinator.adapter.calls == ["identify", "backup", "backup_routing", "route"]
        assert result["status"] == "cancelled" and result["cancel_requested"]
        row = result["devices"][0]
        assert row["recovery_status"] == "CANCELLED_AT_CHECKPOINT"
        assert row["backup_path"] and row["evidence"]["routing_write_started"]
        assert not task_registry.owned_task_status()

    asyncio.run(exercise())


def test_failed_setup_stop_receipt_cannot_authorize_more_steps(coordinator, monkeypatch):
    def unavailable(self):
        raise RuntimeError("synthetic busy store")

    async def exercise():
        runner = job_runner.SetupJobRunner()
        _start(coordinator, runner)
        await asyncio.wait_for(coordinator.adapter.started.wait(), 3)
        monkeypatch.setattr(job_runner._Execution, "request_stop", unavailable)
        asyncio.get_running_loop().call_soon(coordinator.adapter.release.set)
        await runner.shutdown()
        assert coordinator.adapter.calls == ["identify", "backup", "backup_routing", "route"]
        row = _only_job(coordinator)["devices"][0]
        assert row["recovery_status"] == "INTERRUPTED_REVIEW_REQUIRED"
        assert row["backup_path"] and row["evidence"]["routing_write_started"]
        assert not task_registry.owned_task_status()

    asyncio.run(exercise())
