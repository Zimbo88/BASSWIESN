"""Only the listener that admitted a preview may interrupt its probes."""
import asyncio
import inspect

from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device
from basswiesn.app.services import legacy_setup_jobs as jobs

pytestmark = pytest.mark.integration


def test_creation_failure_closes_coroutine_and_records_a_redacted_terminal_result(monkeypatch):
    events = []
    workers = []

    def fail(work, **kwargs):
        workers.append(work)
        raise RuntimeError("private scheduler details")

    async def scenario():
        owner = jobs.PreviewOwner()
        with monkeypatch.context() as patch:
            patch.setattr(jobs.asyncio, "create_task", fail)
            with pytest.raises(jobs.PreviewUnavailable) as exc:
                jobs.start([Device(device_id="ONE"), Device(device_id="TWO")], owner=owner)
        result = jobs.load()
        assert not owner.pending and result["job_id"] not in jobs._active
        assert inspect.getcoroutinestate(workers[0]) == inspect.CORO_CLOSED
        assert str(exc.value) == "SETUP_PREVIEW_UNAVAILABLE"
        assert not result["running"] and result["finished_at"] and not result["cancel_requested"]
        assert result["summary"] == {"successful": 0, "failed": 2, "cancelled": 0}
        assert all(item["status"] == "failed" and not item["started_at"] for item in result["devices"])
        assert "private scheduler details" not in repr((result, events))
        await owner.shutdown()
        assert jobs.load() == result

    monkeypatch.setattr(jobs, "write_masterlog", lambda name, **data: events.append((name, data)))
    asyncio.run(scenario())


def test_preview_api_reports_unavailable_after_failed_admission(monkeypatch):
    schedule = asyncio.create_task

    def fail_preview(work, *args, **kwargs):
        if str(kwargs.get("name")).startswith("setup-preview:"):
            raise RuntimeError("private scheduler details")
        return schedule(work, *args, **kwargs)

    with app_db.SessionLocal() as db:
        db.add(Device(device_id="ONE", ip_address="192.0.2.1"))
        db.commit()
    with TestClient(create_web_app(background_tasks=False)) as web:
        with monkeypatch.context() as patch:
            patch.setattr(jobs.asyncio, "create_task", fail_preview)
            response = web.post("/api/setup/jobs/start", json={"device_ids": ["ONE"], "host": "192.0.2.10"})
        assert response.status_code == 503
        assert response.json() == {"detail": {"code": "SETUP_PREVIEW_UNAVAILABLE"}}
        latest = web.get("/api/setup/jobs/latest").json()
        assert not latest["running"] and latest["summary"]["failed"] == 1
        assert "private scheduler details" not in repr(latest)


def test_scheduling_cancellation_is_propagated_but_does_not_leave_a_live_job(monkeypatch):
    def cancel(*args, **kwargs):
        raise asyncio.CancelledError

    async def scenario():
        owner = jobs.PreviewOwner()
        with monkeypatch.context() as patch:
            patch.setattr(jobs.asyncio, "create_task", cancel)
            with pytest.raises(asyncio.CancelledError):
                jobs.start([Device(device_id="ONE")], owner=owner)
        result = jobs.load()
        assert not owner.pending and result["job_id"] not in jobs._active
        assert result["cancel_requested"] and not result["running"]
        assert result["summary"] == {"successful": 0, "failed": 0, "cancelled": 1}

    asyncio.run(scenario())


@pytest.mark.parametrize("when", ["before_first_turn", "during_preview"])
def test_direct_cancellation_settles_exactly_once_and_cannot_replace_latest(monkeypatch, when):
    finished = []
    finish = jobs._finish

    def count(job):
        finished.append(job["job_id"])
        finish(job)

    async def scenario():
        started = asyncio.Event()

        async def hold(job, item):
            if item["device_id"] == "ONE":
                started.set()
                await asyncio.Event().wait()

        monkeypatch.setattr(jobs, "_check_ports", hold)
        owner = jobs.PreviewOwner()
        first = jobs.start([Device(device_id="ONE")], owner=owner)
        task = next(iter(owner.pending))
        if when == "during_preview":
            await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        latest = jobs.start([Device(device_id="TWO")], owner=owner)
        # A task may be done with its callback still queued when shutdown begins.
        await asyncio.sleep(0)
        await owner.shutdown()
        await owner.shutdown()
        await asyncio.sleep(0)
        result = jobs.load(first["job_id"])
        assert started.is_set() == (when == "during_preview")
        assert result["cancel_requested"] and not result["running"] and result["finished_at"]
        assert result["summary"] == {"successful": 0, "failed": 0, "cancelled": 1}
        assert result["job_id"] not in jobs._active and not owner.pending
        assert jobs.load()["job_id"] == latest["job_id"]
        assert finished.count(first["job_id"]) == finished.count(latest["job_id"]) == 1

    monkeypatch.setattr(jobs, "_finish", count)
    asyncio.run(scenario())


def test_worker_failure_is_reported_without_raw_probe_error(monkeypatch):
    events = []

    async def broken(*_):
        raise RuntimeError("private probe details")

    async def scenario():
        owner = jobs.PreviewOwner()
        submitted = jobs.start([Device(device_id="ONE")], owner=owner)
        await next(iter(owner.pending))
        await owner.shutdown()
        result = jobs.load(submitted["job_id"])
        assert result["summary"] == {"successful": 0, "failed": 1, "cancelled": 0}
        assert "private probe details" not in repr((result, events))

    monkeypatch.setattr(jobs, "_check_ports", broken)
    monkeypatch.setattr(jobs, "write_masterlog", lambda name, **data: events.append((name, data)))
    asyncio.run(scenario())


def test_listener_shutdown_before_first_turn_closes_preview(monkeypatch):
    async def blocked(*_):
        pytest.fail("no port probe is necessary once shutdown has started")

    async def scenario():
        owner = jobs.PreviewOwner()
        devices = [Device(device_id="ONE", ip_address="192.0.2.1")]
        submitted = jobs.start(devices, owner=owner)
        await owner.shutdown()
        await owner.shutdown()
        result = jobs.load(submitted["job_id"])
        assert result["summary"] == {"successful": 0, "failed": 0, "cancelled": 1}
        assert not result["running"] and submitted["job_id"] not in jobs._active
        with pytest.raises(RuntimeError, match="PREVIEW_CLOSED"):
            jobs.start(devices, owner=owner)
        assert jobs.load()["job_id"] == submitted["job_id"]

    monkeypatch.setattr(jobs, "_check_ports", blocked)
    asyncio.run(scenario())


def test_shutdown_of_web_does_not_cancel_https(monkeypatch):
    async def scenario():
        arrived = asyncio.Event()
        release = asyncio.Event()

        async def probe(*_):
            arrived.set()
            await release.wait()

        monkeypatch.setattr(jobs, "_check_ports", probe)
        web, https = jobs.PreviewOwner(), jobs.PreviewOwner()
        one = jobs.start([Device(device_id="ONE")], owner=web)
        two = jobs.start([Device(device_id="TWO")], owner=https)
        await arrived.wait()
        drain = asyncio.create_task(web.shutdown())
        await asyncio.sleep(0)
        assert jobs.load(one["job_id"])["cancel_requested"]
        assert not jobs.load(two["job_id"])["cancel_requested"]
        release.set()
        await drain
        async with asyncio.timeout(2):
            while jobs.load(two["job_id"])["running"]:
                await asyncio.sleep(0)
        await https.shutdown()
        assert jobs.load(one["job_id"])["summary"]["cancelled"] == 1
        assert jobs.load(two["job_id"])["summary"]["successful"] == 1

    asyncio.run(scenario())
