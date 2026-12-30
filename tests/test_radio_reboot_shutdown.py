"""Reboot shutdown boundaries using an isolated SQLite store and a fake radio."""

import asyncio
from contextlib import AsyncExitStack

import pytest

from basswiesn.app import db as app_db, main
from basswiesn.app.models import Device, SetupRebuildCoordinatorLease
from basswiesn.app.services import radio_reboots as reboot


pytestmark = pytest.mark.integration
ROOM = "SHUTDOWN-ROOM"
OCCURRENCE = "2030-01-03@Europe/Berlin"


@pytest.fixture(autouse=True)
def _isolated_room(tmp_path, monkeypatch):
    settings = reboot.get_settings().model_copy(update={"data_dir": tmp_path})
    monkeypatch.setattr(reboot, "get_settings", lambda: settings)
    with app_db.SessionLocal() as db:
        db.add(Device(device_id=ROOM, name="Office", ip_address="192.0.2.81"))
        db.commit()


def _assert_interrupted(manager, job, *, armed):
    assert manager.job(job["id"])["status"] == "INTERRUPTED_NO_REPLAY"
    assert not manager.tasks
    with app_db.SessionLocal() as db:
        assert reboot.read_value(db, "radio_reboots.occurrence:" + OCCURRENCE) == job["id"]
        lease = db.query(SetupRebuildCoordinatorLease).one()
        active = reboot.read_value(db, reboot.ACTIVE_KEY)
        if armed:
            assert active["id"] == job["id"]
            assert lease.owner_id == "radio-reboot:" + job["id"] and lease.expires_at is not None
        else:
            assert active is None
            assert lease.owner_id == "" and lease.expires_at is None


def test_immediate_shutdown_does_not_strand_a_never_started_job():
    async def exercise():
        manager = reboot.RadioRebootManager(app_db.SessionLocal, radio_factory=lambda _: pytest.fail("no radio"))
        job = manager.start([ROOM], scheduled_occurrence=OCCURRENCE)
        # Do not let the event loop enter the task before shutdown.
        await manager.shutdown()
        _assert_interrupted(manager, job, armed=False)

    asyncio.run(exercise())


@pytest.mark.parametrize("phase", ["preflight", "identity", "sent"])
def test_lifespan_stop_reaches_reboot_before_other_workers_drain(phase, monkeypatch):
    async def exercise():
        entered, resume = asyncio.Event(), asyncio.Event()
        sends = []
        http = {"/now_playing": '<nowPlaying source="STANDBY"/>', "/getZone": "<zone/>"}

        async def pause(at):
            if phase == at:
                entered.set()
                await resume.wait()

        class Fake:
            def __init__(self, target):
                assert target.device_id == ROOM

            async def snapshot(self, root):
                await pause("preflight")
                return {"http": http, "sha256": "fixture"}

            async def read(self, path):
                return http[path]

            async def send(self):
                await pause("identity")
                sends.append(ROOM)
                await pause("sent")

            async def verify(self, backup):
                return {"status": "VERIFIED", "verified": True}

        manager = reboot.RadioRebootManager(app_db.SessionLocal, radio_factory=Fake)
        schedulers = {}

        def start(name, factory, **kwargs):
            if name == "radio_reboot_scheduler":
                schedulers[name] = asyncio.create_task(factory())

        async def drain(name):
            if name == "setup_review":
                # The last read could complete during this earlier cleanup.
                resume.set()
                await asyncio.gather(*list(manager.tasks), return_exceptions=True)
            if name in schedulers:
                await asyncio.wait_for(schedulers[name], 2)

        monkeypatch.setattr(main, "start_owned_task", start)
        monkeypatch.setattr(main, "stop_owned_task", drain)
        async with AsyncExitStack() as stack:
            stack.push_async_callback(manager.shutdown)
            main._start_workers(stack, None, manager)
            job = manager.start([ROOM], scheduled_occurrence=OCCURRENCE)
            await asyncio.wait_for(entered.wait(), 2)
        assert sends == ([ROOM] if phase == "sent" else [])
        _assert_interrupted(manager, job, armed=phase != "preflight")

    asyncio.run(exercise())


def test_passive_web_shutdown_stops_manual_reboot_before_preview_cleanup(monkeypatch, tmp_path):
    async def exercise():
        entered, resume = asyncio.Event(), asyncio.Event()
        sends = []
        http = {"/now_playing": '<nowPlaying source="STANDBY"/>', "/getZone": "<zone/>"}

        class Fake:
            def __init__(self, target):
                pass

            async def snapshot(self, root):
                entered.set()
                await resume.wait()
                return {"http": http, "sha256": "fixture"}

            async def read(self, path):
                return http[path]

            async def send(self):
                sends.append(ROOM)

            async def verify(self, backup):
                return {"status": "VERIFIED", "verified": True}

        async def drain_preview(owner):
            resume.set()
            await asyncio.gather(*list(manager.tasks), return_exceptions=True)

        monkeypatch.setattr(main.PreviewOwner, "shutdown", drain_preview)
        monkeypatch.setattr(main.get_settings(), "data_dir", tmp_path)
        monkeypatch.setattr(main.get_settings(), "update_validation_mode", False)
        app = main.create_web_app(background_tasks=False)
        app.state.database_schema_prepared = True
        async with main.lifespan(app):
            manager = app.state.radio_reboots
            manager.radio_factory = Fake
            job = manager.start([ROOM])
            await asyncio.wait_for(entered.wait(), 2)
        assert not sends
        assert manager.job(job["id"])["status"] == "INTERRUPTED_NO_REPLAY"
        assert not manager.tasks

    asyncio.run(exercise())
