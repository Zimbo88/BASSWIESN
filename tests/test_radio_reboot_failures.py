"""Exercise reboot ownership with a real SQLite lease and no radio transports."""
import asyncio

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, SetupRebuildCoordinatorLease
from basswiesn.app.services import radio_reboots as reboot


pytestmark = pytest.mark.integration
ROOMS = ["FAILURE-ONE", "FAILURE-TWO"]
DAY = "2030-01-03@Europe/Berlin"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    settings = reboot.get_settings().model_copy(update={"data_dir": tmp_path})
    monkeypatch.setattr(reboot, "get_settings", lambda: settings)
    with app_db.SessionLocal() as db:
        for i, name in enumerate(ROOMS):
            db.add(Device(device_id=name, name=name, ip_address=f"192.0.2.{91 + i}"))
        db.commit()
    return reboot.RadioRebootManager(app_db.SessionLocal, radio_factory=FakeRadio)


class FakeRadio:
    http = {"/now_playing": '<nowPlaying source="STANDBY"/>', "/getZone": "<zone/>"}

    def __init__(self, target):
        self.room = target.device_id

    async def snapshot(self, root):
        return {"sha256": "fixture", "http": self.http}

    async def read(self, path):
        return self.http[path]

    async def verify(self, backup):
        return {"status": "VERIFIED", "verified": True}


def claims(job):
    with app_db.SessionLocal() as db:
        assert reboot.read_value(db, "radio_reboots.occurrence:" + DAY) == job["id"]
        lease = db.query(SetupRebuildCoordinatorLease).one()
        return reboot.read_value(db, reboot.ACTIVE_KEY), lease.owner_id, lease.job_id, lease.expires_at


@pytest.mark.parametrize("phase", ["preflight", "send", "verify"])
def test_batch_deadline_retains_original_leases_only_after_handoff(manager, monkeypatch, phase):
    async def exercise():
        # Expire the real batch timeout at a chosen await, without racing a clock.
        timeout = asyncio.timeout
        deadline = timeout(None)
        monkeypatch.setattr(reboot.asyncio, "timeout", lambda delay: deadline if delay == 600 else timeout(delay))
        sends = []

        async def expire(at):
            if phase == at:
                deadline.reschedule(asyncio.get_running_loop().time())
                await asyncio.Event().wait()

        class Radio(FakeRadio):
            async def snapshot(self, root):
                await expire("preflight")
                return await super().snapshot(root)

            async def send(self):
                sends.append(self.room)
                await expire("send")

            async def verify(self, backup):
                await expire("verify")
                return await super().verify(backup)

        manager.radio_factory = Radio
        job = manager.start(ROOMS[:1], scheduled_occurrence=DAY)
        original = claims(job)
        await asyncio.wait_for(asyncio.gather(*manager.tasks), 3)
        result = manager.job(job["id"])
        assert result["error_type"] == "TimeoutError"
        assert not reboot.device_lock(ROOMS[0]).locked()
        if phase == "preflight":
            assert not sends
            assert result["status"] == "BLOCKED_NO_REBOOT"
            assert claims(job) == (None, "", "", None)
        else:
            assert sends == ROOMS[:1]
            assert result["status"] == "PARTIAL_OR_UNCONFIRMED"
            assert claims(job) == original
            with pytest.raises(ValueError, match="awaiting review"):
                manager.start(ROOMS[:1])

    asyncio.run(exercise())


def test_failed_result_write_drains_other_radio_under_ownership(manager, monkeypatch):
    async def exercise():
        second_started = asyncio.Event()
        failed = asyncio.Event()
        finish = asyncio.Event()
        sends = []
        persist = manager.persist

        class Radio(FakeRadio):
            async def send(self):
                sends.append(self.room)
                if self.room == ROOMS[0]:
                    await second_started.wait()
                else:
                    second_started.set()
                    await finish.wait()

        def fail_result(job):
            if (job["status"] == "DISPATCHING" and second_started.is_set() and not finish.is_set()
                    and job["results"][0]["status"] in {"WAITING_FOR_RESTART", "COMMAND_UNCONFIRMED_NO_RETRY"}):
                failed.set()
                raise OSError("fixture: cannot save command outcome")
            persist(job)

        manager.radio_factory = Radio
        monkeypatch.setattr(manager, "persist", fail_result)
        job = manager.start(ROOMS, scheduled_occurrence=DAY)
        task, = manager.tasks
        original = claims(job)
        try:
            await asyncio.wait_for(failed.wait(), 3)
            # Let a fail-fast gather propagate its error before checking ownership.
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not task.done()
            assert all(reboot.device_lock(name).locked() for name in ROOMS)
            assert claims(job) == original
        finally:
            finish.set()
            await asyncio.wait_for(task, 3)
        assert sends == ROOMS
        result = manager.job(job["id"])
        assert result["status"] == "PARTIAL_OR_UNCONFIRMED"
        assert result["results"][0]["status"] == "COMMAND_UNCONFIRMED_NO_RETRY"
        assert result["results"][1]["verified"] is True
        assert claims(job) == original
        assert not any(reboot.device_lock(name).locked() for name in ROOMS)

    asyncio.run(exercise())


def test_failed_intent_write_never_dispatches_and_releases_leases(manager, monkeypatch):
    async def exercise():
        persist = manager.persist
        errors = []

        def fail_first_intent(job):
            if not errors and job["results"] and job["results"][0]["status"] == "COMMAND_ATTEMPTED":
                errors.append("intent")
                raise OSError("fixture: cannot save intent")
            persist(job)

        class NoDispatch(FakeRadio):
            async def send(self):
                pytest.fail("A failed intent write must stop new handoffs")

        manager.radio_factory = NoDispatch
        monkeypatch.setattr(manager, "persist", fail_first_intent)
        job = manager.start(ROOMS, scheduled_occurrence=DAY)
        await asyncio.gather(*manager.tasks)
        assert errors == ["intent"]
        result = manager.job(job["id"])
        assert result["status"] == "BLOCKED_NO_REBOOT"
        assert result["results"][0]["status"] == "BLOCKED_NO_REBOOT"
        assert claims(job) == (None, "", "", None)
        assert not any(reboot.device_lock(name).locked() for name in ROOMS)

    asyncio.run(exercise())


@pytest.mark.parametrize("outcome", ["lost_reply", "missing_readback", "confirmed_difference"])
def test_unconfirmed_dispatch_is_not_a_confirmed_state_difference(manager, outcome):
    async def exercise():
        sends = []

        class Radio(FakeRadio):
            async def send(self):
                sends.append(self.room)
                if outcome == "lost_reply":
                    raise ConnectionResetError()

            async def verify(self, backup):
                if outcome == "missing_readback":
                    return {"status": "VERIFICATION_FAILED", "verified": False}
                return {"status": "STATE_DIFFERENCE", "verified": False, "endpoint_restart_observed": True}

        manager.radio_factory = Radio
        job = manager.start(ROOMS[:1], scheduled_occurrence=DAY)
        original = claims(job)
        await asyncio.gather(*manager.tasks)
        assert manager.job(job["id"])["status"] == "PARTIAL_OR_UNCONFIRMED"
        assert sends == ROOMS[:1]
        assert claims(job) == ((None, "", "", None) if outcome == "confirmed_difference" else original)

    asyncio.run(exercise())
