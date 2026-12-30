"""In-process listener lifetimes with disposable storage; no radio or cloud traffic."""
import asyncio
import json
from pathlib import Path

from fastapi import FastAPI
import pytest

from basswiesn.app import db, main
from basswiesn.app.config import get_settings
from basswiesn.app.services import runtime_health, task_registry
from basswiesn.app.services.research_runtime import ResearchRuntime

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolate_workers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "playback_keepalive_enabled", True)
    monkeypatch.setattr(settings, "update_validation_mode", False)
    monkeypatch.setattr(task_registry, "_TASKS", {})
    monkeypatch.setattr(runtime_health, "filesystem_status", lambda _: {"ok": True})


def _workers() -> dict[str, dict[str, object]]:
    return {str(row["name"]): row for row in task_registry.owned_task_status()}


def test_readiness_distinguishes_worker_exit_without_exposing_exceptions() -> None:
    async def exercise() -> None:
        async def fail() -> None:
            raise RuntimeError("do-not-publish-this-URL")

        with db.SessionLocal() as session:
            await task_registry.start_owned_task("one-shot", lambda: asyncio.sleep(0))
            assert _workers()["one-shot"]["status"] == "completed"
            assert runtime_health.readiness(session)["status"] == "ready"
            await task_registry.start_owned_task("failed", fail)
            health = runtime_health.readiness(session)
            assert health["ok"] and health["ready"] and health["status"] == "degraded"
            assert "do-not-publish" not in json.dumps(health)
            assert _workers()["failed"]["status"] == "failed"
            assert _workers()["failed"]["error_code"] == "BACKGROUND_TASK_FAILED"
            await task_registry.stop_owned_task("failed")
            assert runtime_health.readiness(session)["status"] == "ready"
            # A continuous loop that silently exits is also not a healthy worker.
            stop = asyncio.Event()
            await task_registry.start_owned_task("loop", lambda: asyncio.sleep(0), stop_event=stop)
            assert _workers()["loop"]["error_code"] == "BACKGROUND_TASK_EXITED"
            assert runtime_health.readiness(session)["status"] == "degraded"
            await task_registry.stop_owned_task("loop")
            waiting = task_registry.start_owned_task("loop", stop.wait, stop_event=stop)
            assert _workers()["loop"]["status"] == "running"
            assert runtime_health.readiness(session)["status"] == "ready"
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            assert _workers()["loop"]["status"] == "cancelled"
            assert runtime_health.readiness(session)["status"] == "degraded"
            await task_registry.stop_all_owned_tasks()
            assert not _workers()

    asyncio.run(exercise())


@pytest.mark.parametrize("role", ["web", "https", "passive", "cloud", "debug", "unassigned"])
@pytest.mark.parametrize("validation", [False, True])
def test_roles_not_titles_own_workers(monkeypatch: pytest.MonkeyPatch, role: str, validation: bool) -> None:
    monkeypatch.setattr(get_settings(), "update_validation_mode", validation)
    monkeypatch.setattr(get_settings(), "request_log_auto_prune", True)
    if role == "cloud":
        app = main.create_cloud_app()
    elif role == "debug":
        app = main.create_debug_app()
    elif role == "https":
        app = main.https_app
    elif role == "unassigned":
        app = FastAPI(lifespan=main.lifespan)
    else:
        app = main.create_web_app(background_tasks=role != "passive")
    # Neither a renamed primary nor a title copied by another listener may
    # accidentally change the device-work boundary.
    monkeypatch.setattr(app, "title", "renamed" if role == "web" else "basswiesn WebGUI")
    monkeypatch.setattr(app.state, "database_schema_prepared", True, raising=False)
    repaired = []
    monkeypatch.setattr(main, "reconcile_open_play_history", lambda _db: repaired.append(role) or 0)

    async def exercise() -> None:
        async with main.lifespan(app):
            expected = role == "web" and not validation
            assert repaired == ([role] if role in {"web", "passive"} and not validation else [])
            assert app.state.research_runtime.started is expected
            assert app.state.research_runtime._event_tasks_enabled is (role in {"web", "cloud"} and not validation)
            assert (app.state.live_radio_reconnect is not None) is (role == "cloud" and not validation)
            assert (app.state.station_metadata_collector is not None) is (role == "cloud" and not validation)
            assert (app.state.radio_reboots is not None) is (role in {"web", "passive", "https"} and not validation)
            if expected:
                assert "request_log_retention" in _workers()
                assert {"alarm_engine", "playback_keepalive", "lab_routines", "radio_reboot_scheduler"} <= _workers().keys()
            else:
                assert not _workers()
        assert not _workers()
        assert not app.state.research_runtime._event_tasks_enabled

    asyncio.run(exercise())


def test_failed_start_releases_all_workers_and_allows_clean_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    app = main.create_web_app()
    app.state.database_schema_prepared = True
    starts: list[str] = []
    real_start = main.start_owned_task

    def fail_late(name, factory, *, stop_event=None):
        starts.append(name)
        if name == "lab_routines":
            raise RuntimeError("late startup failure")
        return real_start(name, factory, stop_event=stop_event)

    async def exercise() -> None:
        with monkeypatch.context() as patch:
            patch.setattr(main, "start_owned_task", fail_late)
            with pytest.raises(RuntimeError, match="late startup failure"):
                async with main.lifespan(app):
                    pytest.fail("partial startup cannot become ready")
        assert "alarm_engine" in starts
        assert not _workers()
        assert not app.state.research_runtime.started
        async with main.lifespan(app):
            initial = _workers()
            assert initial["alarm_engine"]["status"] == "running"
            other = main.create_web_app()
            other.state.database_schema_prepared = True
            with pytest.raises(RuntimeError, match="primary"):
                async with main.lifespan(other):
                    pytest.fail("duplicate schedulers")
            assert _workers() == initial
        assert not _workers()

    asyncio.run(exercise())


def test_shutdown_failure_does_not_skip_other_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    from basswiesn.app.services.radio_reboots import RadioRebootManager

    async def failing_shutdown(_self: RadioRebootManager) -> None:
        raise RuntimeError("reboot cleanup failed")

    async def exercise() -> None:
        app = main.create_web_app()
        app.state.database_schema_prepared = True
        monkeypatch.setattr(RadioRebootManager, "shutdown", failing_shutdown)
        with pytest.raises(RuntimeError, match="reboot cleanup failed"):
            async with main.lifespan(app):
                assert isinstance(app.state.research_runtime, ResearchRuntime)
                assert app.state.research_runtime.started
        assert not _workers()
        assert not app.state.research_runtime.started

    asyncio.run(exercise())
