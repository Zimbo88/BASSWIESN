"""Provider diagnostics must not monopolize SQLite or consume a newer timer."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DiagnosticEvent, PlaybackHealthState, RestrictionState, TelemetryEvent
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.device_state import load_runtime_state, save_runtime_state
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device


pytestmark = pytest.mark.integration
ROOM = "INCIDENT-ROOM"
SOURCE = "LOCAL_INTERNET_RADIO"
NOW = datetime(2030, 1, 2, tzinfo=UTC)
START = NOW - timedelta(hours=7)
DEADLINE = START + timedelta(hours=6)


def _playing(db):
    device = Device(device_id=ROOM, name="Office", model="SoundTouch 30", ip_address="192.0.2.83")
    db.add(device)
    db.add(RestrictionState(
        device_id=ROOM, source_key=SOURCE, timer_enabled=True, inactivity_timeout_s=21600,
        received_at=START, timer_started_at=START, effective_until=DEADLINE, origin="SERVER_RESPONSE",
    ))
    save_runtime_state(db, ROOM, {"playback_keepalive": {
        "last_source": SOURCE, "playing": True, "playback_started_at": START.isoformat(),
    }})
    return device


class Incident:
    def __init__(self, _address, **context):
        assert context["device_id"] == ROOM

    async def get_xml(self, endpoint):
        return {
            "/now_playing": f'<nowPlaying source="INVALID_SOURCE" deviceID="{ROOM}"/>',
            "/volume": "<volume/>", "/sources": "<sources/>",
            "/serviceAvailability": "<serviceAvailability/>", "/info": "<info/>",
        }[endpoint]


@pytest.mark.parametrize("endpoint", ["/sources", "/serviceAvailability", "/info"])
def test_abort_during_optional_reads_keeps_an_unmodified_reusable_session(endpoint):
    async def exercise(db):
        entered = asyncio.Event()

        class Waiting(Incident):
            async def get_xml(self, path):
                if path == endpoint:
                    entered.set()
                    await asyncio.Event().wait()
                return await super().get_xml(path)

        device = _playing(db)
        task = asyncio.create_task(run_playback_keepalive_for_device(device, db, client_factory=Waiting, now=NOW))
        try:
            await asyncio.wait_for(entered.wait(), 2)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not device_lock(ROOM).locked()
        # A caller may use this session for another room and commit later.
        db.commit()
        timer = db.query(RestrictionState).one()
        assert timer.timer_started_at == START.replace(tzinfo=None)
        assert timer.effective_until == DEADLINE.replace(tzinfo=None)
        assert load_runtime_state(db, ROOM)[1]["playback_keepalive"]["playing"] is True
        assert db.query(PlaybackHealthState).count() == 0
        assert db.query(TelemetryEvent).count() == db.query(DiagnosticEvent).count() == 0

    with app_db.SessionLocal() as db:
        asyncio.run(exercise(db))


@pytest.mark.parametrize("change", ["none", "renew", "new_selection"])
def test_foreground_can_write_during_probe_and_old_timer_evidence_survives(change):
    renewed = NOW + timedelta(seconds=1)
    desired = {"playback_pending": {"station_name": "New request"}}

    async def exercise(db):
        entered, release = asyncio.Event(), asyncio.Event()

        class Waiting(Incident):
            async def get_xml(self, path):
                if path == "/serviceAvailability":
                    entered.set()
                    await release.wait()
                return await super().get_xml(path)

        device = _playing(db)
        task = asyncio.create_task(run_playback_keepalive_for_device(device, db, client_factory=Waiting, now=NOW))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            with app_db.SessionLocal() as foreground:
                conn = foreground.connection()
                conn.exec_driver_sql("PRAGMA busy_timeout=1")
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                if change == "renew":
                    row = foreground.query(RestrictionState).one()
                    row.timer_started_at = renewed
                    row.effective_until = renewed + timedelta(hours=6)
                    row.updated_at = renewed
                elif change == "new_selection":
                    save_runtime_state(foreground, ROOM, desired, commit=False)
                foreground.commit()
        finally:
            release.set()
            result = await task
        if change == "new_selection":
            assert result["superseded"] and not result["ok"]
            return
        assert result["ok"] and not result["playing"]
        assert result["invalid_source_cause"] == "INACTIVITY_TIMEOUT"
        assert result["restriction"]["effective_until"] == DEADLINE.isoformat()

    with app_db.SessionLocal() as db:
        asyncio.run(exercise(db))
    with app_db.SessionLocal() as db:
        timer = db.query(RestrictionState).one()
        if change == "new_selection":
            assert load_runtime_state(db, ROOM)[1] == desired
            assert timer.timer_started_at == START.replace(tzinfo=None)
            assert timer.effective_until == DEADLINE.replace(tzinfo=None)
            assert db.query(PlaybackHealthState).count() == 0
            assert db.query(TelemetryEvent).count() == db.query(DiagnosticEvent).count() == 0
            return
        renew = change == "renew"
        assert timer.timer_started_at == (renewed.replace(tzinfo=None) if renew else None)
        assert timer.effective_until == ((renewed + timedelta(hours=6)).replace(tzinfo=None) if renew else None)
        assert [row.event_type for row in db.query(TelemetryEvent).order_by(TelemetryEvent.id)] == [
            "restriction_expired_observed", "invalid_source_observed", "playback_stop_observed",
        ]
        assert db.query(PlaybackHealthState).one().source_valid is False
        assert not load_runtime_state(db, ROOM)[1]["playback_keepalive"]["playing"]
