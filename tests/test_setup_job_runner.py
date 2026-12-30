"""True coordinator/SQLite checkpoints, synthetic transports and in-process ASGI."""
import asyncio
import json
from uuid import UUID

import httpx
import pytest

from basswiesn.app import db, main
from basswiesn.app.config import get_settings
from basswiesn.app.core.request_context import current_context
from basswiesn.app.models import SetupRebuildCoordinatorLease, SetupRebuildJob
from basswiesn.app.services import task_registry
from basswiesn.app.services.setup_rebuild import coordinator as coordinator_module, job_runner
from basswiesn.app.services.setup_rebuild.coordinator import SetupCoordinator
from basswiesn.app.services.setup_rebuild.job_runner import SetupJobRunner, SetupRunnerUnavailable
from test_setup_rebuild_160 import RecordingAdapter, _device, example_server_target


pytestmark = pytest.mark.integration
RADIO = "SETUP160A"
ROOT = "/api/setup/rebuild"
START = ROOT + "/start"
SSH = ROOT + "/devices/" + RADIO + "/ssh/activation/start"
SELECTION = {"device_ids": [RADIO], "server_host": "192.0.2.10"}


class PausedRoute(RecordingAdapter):
    """The transport saw the write, but the caller has no read-back yet."""

    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def route(self, row, target):
        reply = await super().route(row, target)
        self.context = current_context()
        self.started.set()
        await self.release.wait()
        return reply


@pytest.fixture
def coordinator(monkeypatch):
    monkeypatch.setattr(task_registry, "_TASKS", {})
    with db.SessionLocal() as session:
        session.add(_device())
        session.commit()
    owner = SetupCoordinator(adapter=PausedRoute(), session_factory=db.SessionLocal)
    monkeypatch.setattr(coordinator_module, "_COORDINATOR", owner)
    return owner


def _start(owner, runner):
    with db.SessionLocal() as session:
        return runner.start(owner, session, device_ids=[RADIO], target=example_server_target(),
                            dry_run=False, options={})


def _only_job(owner):
    with db.SessionLocal() as session:
        job = session.query(SetupRebuildJob).one()
        assert not session.query(SetupRebuildCoordinatorLease).one().owner_id
        return owner.repository.public_job(session, job)


@pytest.mark.parametrize("drain", [True, False])
def test_shutdown_drains_or_marks_interruption_without_replaying_a_write(coordinator, drain):
    async def exercise():
        runner = SetupJobRunner()
        job = _start(coordinator, runner)
        await asyncio.wait_for(coordinator.adapter.started.wait(), 3)
        shutdown = asyncio.create_task(runner.shutdown(grace_seconds=3 if drain else 0))
        await asyncio.sleep(0)
        with pytest.raises(SetupRunnerUnavailable):
            _start(coordinator, runner)
        if drain:
            coordinator.adapter.release.set()
        await shutdown
        await runner.shutdown()
        assert not task_registry.owned_task_status()
        result = _only_job(coordinator)
        assert result["status"] == "cancelled" and result["cancel_requested"]
        row = result["devices"][0]
        assert row["state"] == "FAILED" and result["summary"]["verified"] == 0
        assert row["backup_path"] and row["evidence"]["routing_write_started"]
        assert row["recovery_status"] == ("CANCELLED_AT_CHECKPOINT" if drain else "INTERRUPTED_CANCELLED")
        # A new owner may review, but cannot replay a cancelled command.
        next_owner = SetupCoordinator(adapter=coordinator.adapter, session_factory=db.SessionLocal)
        await next_owner.resume_pending_jobs()
        assert (await next_owner.execute(job["job_id"]))["status"] == "cancelled"
        assert coordinator.adapter.calls == ["identify", "backup", "backup_routing", "route"]

    asyncio.run(exercise())


@pytest.mark.parametrize("failure", ["schedule", "cancel-before-first-tick", "worker"])
def test_failure_after_reservation_closes_only_its_own_job(coordinator, monkeypatch, failure):
    def fail(*args, **kwargs):
        raise RuntimeError("secret-in-exception")

    async def exercise():
        runner = SetupJobRunner()
        if failure == "schedule":
            monkeypatch.setattr(job_runner, "start_owned_task", fail)
            with pytest.raises(SetupRunnerUnavailable, match="SETUP_RUNNER_UNAVAILABLE"):
                _start(coordinator, runner)
        else:
            if failure == "worker":
                monkeypatch.setattr(coordinator, "execute", fail)
            _start(coordinator, runner)
            if failure == "cancel-before-first-tick":
                await task_registry.stop_all_owned_tasks()
            else:
                await asyncio.sleep(0)
        await runner.shutdown()
        assert not task_registry.owned_task_status()
        job = _only_job(coordinator)
        assert job["status"] == "failed"
        assert job["devices"][0]["recovery_status"] == "INTERRUPTED_REVIEW_REQUIRED"
        assert "secret-in-exception" not in json.dumps(job)
        assert not coordinator.adapter.calls

    asyncio.run(exercise())


@pytest.mark.parametrize(("role", "path"), [(main.RuntimeRole.WEB, START), (main.RuntimeRole.HTTPS, SSH)])
def test_both_start_paths_are_owned_correlated_and_exclusive(coordinator, role, path):
    async def exercise():
        app = main.create_web_app(background_tasks=False, role=role)
        async with main.lifespan(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        ) as client:
            payload = SELECTION if path == START else {**SELECTION, "device_ids": ["UNRELATED"]}
            invalid = await client.post(path, json={**payload, "dry_run": "false"})
            assert invalid.status_code == 400
            start = await client.post(path, json=payload)
            assert start.status_code == 200, start.text
            job = start.json()
            assert job["selected_device_ids"] == [RADIO]
            assert job["plan"]["options"]["ssh_required"] is (path == SSH)
            await asyncio.wait_for(coordinator.adapter.started.wait(), 3)
            expected = {"request_id": start.headers["X-Request-ID"], "job_id": UUID(job["job_id"]).hex}
            assert coordinator.adapter.context == expected
            running, = task_registry.owned_task_status()
            assert running["status"] == "running" and expected.items() <= running.items()
            duplicate = await client.post(SSH if path == START else START, json=SELECTION)
            assert duplicate.status_code == 409
            current = await client.get(ROOT + "/jobs/" + job["job_id"])
            assert current.json()["status"] == "running"
            for _ in range(2):
                cancelled = await client.post(ROOT + "/jobs/" + job["job_id"] + "/cancel")
                assert cancelled.json()["cancel_requested"]
            coordinator.adapter.release.set()
        assert not task_registry.owned_task_status()
        assert _only_job(coordinator)["status"] == "cancelled"
        assert coordinator.adapter.calls.count("route") == 1
        assert "reboot" not in coordinator.adapter.calls

    asyncio.run(exercise())


def test_validation_listener_never_accepts_setup_jobs(coordinator, monkeypatch):
    monkeypatch.setattr(get_settings(), "update_validation_mode", True)

    async def exercise():
        app = main.create_web_app()
        async with main.lifespan(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        ) as client:
            for path in (START, SSH):
                result = await client.post(path, json=SELECTION)
                assert result.status_code == 503
                assert result.json()["detail"]["code"] == "SETUP_RUNNER_UNAVAILABLE"
        with db.SessionLocal() as session:
            assert not session.query(SetupRebuildJob).count()
        assert not coordinator.adapter.calls

    asyncio.run(exercise())


def test_ssh_start_never_promotes_a_simulation_to_live(coordinator, monkeypatch):
    monkeypatch.setattr(get_settings(), "test_mode", True)

    async def exercise():
        app = main.create_web_app(background_tasks=False)
        async with main.lifespan(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        ) as client:
            devices = (await client.get(ROOT + "/devices")).json()
            simulated = next(d for d in devices if d["simulated"])
            response = await client.post(SSH.replace(RADIO, simulated["device_id"]),
                                         json={**SELECTION, "dry_run": False})
            assert response.status_code == 200, response.text
            plan = response.json()["plan"]
            assert plan["dry_run"] is True and plan["options"]["simulation"] is True
        assert not coordinator.adapter.calls

    asyncio.run(exercise())
