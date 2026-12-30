"""Exercise the real poll boundary with an isolated DB and read-only synthetic radio."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.models import Device, PlaybackHealthState, TelemetryEvent
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.device_state import load_runtime_state, save_runtime_state
from basswiesn.app.services.playback_heartbeat import confirms_recovery, recovery_sample
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device as poll
from basswiesn.app.services.recovery import RecoveryPlan, RecoveryRun, RecoveryStage
from basswiesn.app.services.research_runtime import ResearchRuntime

pytestmark = pytest.mark.integration
WHEN = datetime(2030, 3, 5, tzinfo=UTC)
IDENTITY = "HEARTBEAT"
ACTIVE = '<nowPlaying deviceID="HEARTBEAT" source="AUX"><playStatus>PLAY_STATE</playStatus></nowPlaying>'


def _device(db: Session) -> Device:
    device = Device(device_id=IDENTITY, name="Office", model="SoundTouch 30", ip_address="192.0.2.83")
    db.add(device)
    db.commit()
    save_runtime_state(db, IDENTITY, {"playback_keepalive": {
        "last_source": "AUX", "playing": True, "playback_started_at": (WHEN - timedelta(hours=6)).isoformat(),
    }})
    return device


class ReadOnly(SoundTouchClient):
    def __init__(self, _address: str, **context: Any) -> None:
        assert context["device_id"] == IDENTITY
        assert device_lock(IDENTITY).locked()

    async def get_xml(self, endpoint: str) -> str:
        return {"/now_playing": ACTIVE, "/volume": '<volume deviceID="HEARTBEAT"/>'}[endpoint]

    async def post_xml(self, path: str, body: str, headers: dict[str, str] | None = None) -> str:
        pytest.fail("the heartbeat and its automatic recovery must not send a command")


def test_cancelled_volume_read_releases_device_without_partial_projection() -> None:
    async def exercise(db: Session) -> None:
        entered = asyncio.Event()
        device = _device(db)

        class Waiting(ReadOnly):
            async def get_xml(self, endpoint: str) -> str:
                if endpoint == "/volume":
                    entered.set()
                    await asyncio.Event().wait()
                return await super().get_xml(endpoint)

        first = asyncio.create_task(poll(device, db, client_factory=Waiting, now=WHEN))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            busy = await poll(device, db, client_factory=ReadOnly, now=WHEN)
            assert busy["skipped"] and busy["reads"] == []
        finally:
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
        assert not device_lock(IDENTITY).locked()
        assert db.query(PlaybackHealthState).count() == db.query(TelemetryEvent).count() == 0
        result = await poll(device, db, client_factory=ReadOnly, now=WHEN)
        assert result["ok"] and result["duration_seconds"] == 21600

    with app_db.SessionLocal() as db:
        asyncio.run(exercise(db))


@pytest.mark.parametrize("marker", ["", "<inactivityTimeoutExpired/>", "<userAccountSuspended>false</userAccountSuspended>"])
def test_safe_recovery_only_on_entry_and_never_for_possible_radio_stop(
    marker: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[str] = []
    attempts: list[str] = []

    class InvalidSource(ReadOnly):
        async def get_xml(self, endpoint: str) -> str:
            observed.append(endpoint)
            if endpoint == "/now_playing":
                return f'<nowPlaying source="INVALID_SOURCE" deviceID="{IDENTITY}">{marker}</nowPlaying>'
            if endpoint == "/volume":
                return await super().get_xml(endpoint)
            return {"/info": "<info/>", "/sources": "<sources/>",
                    "/serviceAvailability": "<serviceAvailability/>"}[endpoint]

    async def fail_recovery(identity: str, plan: RecoveryPlan, **options: Any) -> RecoveryRun:
        attempts.append(identity)
        assert device_lock(identity).locked()
        assert plan.automatic and plan.effective_max_stage <= RecoveryStage.STREAM_RERESOLVE
        assert all(stage <= RecoveryStage.STREAM_RERESOLVE for stage in options["actions"])
        raise TimeoutError("local action failure")

    runtime = ResearchRuntime(lambda: app_db.SessionLocal())
    monkeypatch.setattr(runtime, "execute_recovery", fail_recovery)
    with app_db.SessionLocal() as db:
        device = _device(db)
        first, second = [
            asyncio.run(poll(device, db, client_factory=InvalidSource, research_runtime=runtime,
                             now=WHEN + timedelta(minutes=delta))) for delta in (0, 10)
        ]
        assert attempts == ([] if marker else [IDENTITY])
        assert first["ok"] and second["ok"] and device.failure_count == 0
        assert second["recovery"] is None
        assert first["recovery"] == (None if marker else {
            "status": "FAILED", "error_type": "TimeoutError", "automatic": True, "radio_write": False,
        })
        assert observed == ["/now_playing", "/volume", "/sources", "/serviceAvailability", "/info",
                            "/now_playing", "/volume"]
        state = load_runtime_state(db, IDENTITY)[1]["playback_keepalive"]
        assert state["playback_session"]["source"] == "INVALID_SOURCE"
        assert state["radio_stop_signals"] == (["RADIO_INACTIVITY_EXPIRED"] if marker.startswith("<inactivity") else [])


@pytest.mark.parametrize("reply", [
    ACTIVE, ACTIVE.replace(IDENTITY, "FOREIGN"), "<volume/>",
    ACTIVE.replace("AUX", "BLUETOOTH"), ACTIVE.replace("PLAY_STATE", "STOP_STATE"),
    ACTIVE.replace("AUX", "STANDBY").replace("PLAY_STATE", "STOP_STATE"),
    ACTIVE.replace("</nowPlaying>", "<inactivityTimeoutExpired/></nowPlaying>"),
], ids=["matching", "foreign", "bad-envelope", "other-source", "stopped", "standby", "expired"])
def test_recovery_requires_an_authoritative_follow_up_from_the_same_radio(reply: str) -> None:
    observed: list[str] = []

    class Changed(ReadOnly):
        async def get_xml(self, endpoint: str) -> str:
            observed.append(endpoint)
            if endpoint == "/now_playing":
                if observed.count(endpoint) <= 2:
                    return f'<nowPlaying source="INVALID_SOURCE" deviceID="{IDENTITY}"/>'
                return reply
            if endpoint == "/volume":
                return await super().get_xml(endpoint)
            return {"/info": "<info/>", "/sources": "<sources/>",
                    "/serviceAvailability": "<serviceAvailability/>"}[endpoint]

    runtime = ResearchRuntime(lambda: app_db.SessionLocal())
    with app_db.SessionLocal() as db:
        device = _device(db)
        result = asyncio.run(poll(device, db, client_factory=Changed, research_runtime=runtime, now=WHEN))
        assert result["ok"] and result["recovery"]["radio_write"] is False
        assert result["recovery"]["status"] == ("RECOVERED" if reply == ACTIVE else "FAILED")
        assert observed.count("/now_playing") == 3
        if "FOREIGN" in reply:
            assert device.discovery_method == "live_identity_conflict"


@pytest.mark.parametrize("failing_stage", ["provider", "commit"])
def test_local_persistence_error_cannot_mark_radio_offline_or_launch_rediscovery(
    monkeypatch: pytest.MonkeyPatch, failing_stage: str,
) -> None:
    searches: list[str] = []

    async def rediscover(db: Session, identity: str) -> dict[str, Any]:
        searches.append(identity)
        return {"verified": False}

    def failed_projection(*args: object, **kwargs: object) -> None:
        raise OSError("private database path")

    with app_db.SessionLocal() as db:
        device = _device(db)
        before = load_runtime_state(db, IDENTITY)[1]
        if failing_stage == "provider":
            monkeypatch.setattr(ResearchStateRepository, "upsert_provider_health", failed_projection)
        else:
            monkeypatch.setattr(db, "commit", failed_projection)
        result = asyncio.run(poll(device, db, client_factory=ReadOnly, now=WHEN, rediscovery_handler=rediscover))
        assert not searches
        assert not result["ok"] and result["error"] == "PLAYBACK_PROJECTION_FAILED"
        assert result["reads"] == ["/now_playing", "/volume"]
        assert device.failure_count == 0
        assert load_runtime_state(db, IDENTITY)[1] == before
        assert db.query(PlaybackHealthState).count() == db.query(TelemetryEvent).count() == 0


@pytest.mark.parametrize("advances", [False, True])
def test_stalled_source_recovery_needs_real_progress_and_is_not_replayed(advances: bool) -> None:
    reads = []

    class Frozen(ReadOnly):
        async def get_xml(self, endpoint: str) -> str:
            reads.append(endpoint)
            if endpoint == "/now_playing":
                position = 11 if advances and reads.count(endpoint) >= 4 else 10
                return ACTIVE.replace("</nowPlaying>", f"<position>{position}</position></nowPlaying>")
            if endpoint == "/volume":
                return await super().get_xml(endpoint)
            return {"/sources": "<sources/>", "/serviceAvailability": "<serviceAvailability/>"}[endpoint]

    runtime = ResearchRuntime(lambda: app_db.SessionLocal())
    with app_db.SessionLocal() as db:
        device = _device(db)
        first, stalled, subsequent = [
            asyncio.run(poll(device, db, client_factory=Frozen, research_runtime=runtime,
                             now=WHEN + timedelta(minutes=delta))) for delta in (0, 10, 20)
        ]
        assert first["playback_health"] == "PLAYING" and first["recovery"] is None
        assert stalled["playback_health"] == "STALLED"
        assert stalled["recovery"]["status"] == ("RECOVERED" if advances else "FAILED")
        assert subsequent["playback_health"] == ("PLAYING" if advances else "STALLED")
        assert subsequent["recovery"] is None


def _station(
    position: int, *, location: str = "A", account: str = "local", source: str = "LOCAL_INTERNET_RADIO",
    title: str = "First",
) -> str:
    return (
        f'<nowPlaying deviceID="{IDENTITY}" source="{source}">'
        f'<ContentItem location="{location}" sourceAccount="{account}"/>'
        f"<playStatus>PLAY_STATE</playStatus><track>{title}</track>"
        f"<position>{position}</position></nowPlaying>"
    )


@pytest.mark.parametrize(("reply", "confirmed"), [
    (_station(0), False), (_station(99), False), (_station(100), False),
    (_station(101, location="B"), False), (_station(101, account="other"), False),
    (_station(101, account=""), False), (_station(101, title="Next"), True),
], ids=["restart", "rewind", "frozen", "station", "account", "lost-binding", "forward"])
def test_recovery_requires_forward_progress_on_same_selection(reply: str, confirmed: bool) -> None:
    previous = recovery_sample(_station(100), IDENTITY, "LOCAL_INTERNET_RADIO")
    current = recovery_sample(reply, IDENTITY, "LOCAL_INTERNET_RADIO")
    assert confirms_recovery(previous, current, require_progress=True) is confirmed


def test_recovery_aborts_even_if_a_different_station_advances_on_the_first_probe() -> None:
    initial = recovery_sample(_station(100), IDENTITY, "LOCAL_INTERNET_RADIO")
    with pytest.raises(ValueError, match="selection changed"):
        recovery_sample(_station(101, location="B"), IDENTITY, "LOCAL_INTERNET_RADIO", initial=initial)


@pytest.mark.parametrize(("reply", "changed"), [
    (_station(100, location="B"), True), (_station(100, account="other"), True),
    (_station(100, source="AUX"), True), (_station(100, title="Next"), False),
], ids=["station", "account", "source", "track-only"])
def test_progress_window_is_bound_to_polled_selection(reply: str, changed: bool) -> None:
    samples = iter((_station(100), reply, reply))

    class Station(ReadOnly):
        async def get_xml(self, endpoint: str) -> str:
            if endpoint == "/now_playing":
                return next(samples)
            return await super().get_xml(endpoint)

    with app_db.SessionLocal() as db:
        device = _device(db)
        first, second, third = [
            asyncio.run(poll(device, db, client_factory=Station, now=WHEN + timedelta(minutes=delta)))
            for delta in (0, 5, 10)
        ]
        assert first["playback_health"] == "PLAYING"
        assert second["playback_health"] == ("PLAYING" if changed else "STALLED")
        assert second["position_advancing"] is (None if changed else False)
        assert second["progress_observed_for_s"] == (0 if changed else 300)
        assert third["playback_health"] == "STALLED"
        assert third["progress_observed_for_s"] == (300 if changed else 600)


def test_foreign_info_during_incident_invalidates_binding_before_recovery() -> None:
    observed: list[str] = []

    class Changed(ReadOnly):
        async def get_xml(self, endpoint: str) -> str:
            observed.append(endpoint)
            if endpoint == "/volume":
                return await super().get_xml(endpoint)
            return {
                "/now_playing": f'<nowPlaying deviceID="{IDENTITY}" source="INVALID_SOURCE"/>',
                "/sources": "<sources/>", "/serviceAvailability": "<serviceAvailability/>",
                "/info": '<info deviceID="FOREIGN"><margeAccountUUID>abc</margeAccountUUID></info>',
            }[endpoint]

    runtime = ResearchRuntime(lambda: app_db.SessionLocal())
    with app_db.SessionLocal() as db:
        device = _device(db)
        result = asyncio.run(poll(device, db, client_factory=Changed, research_runtime=runtime, now=WHEN))
        assert not result["ok"] and not device.reachable
        assert device.discovery_method == "live_identity_conflict"
        assert observed == result["reads"] == ["/now_playing", "/volume", "/sources", "/serviceAvailability", "/info"]
        state = load_runtime_state(db, IDENTITY)[1]["playback_keepalive"]
        assert state["last_source"] == "AUX" and not state["playing"]
        assert "last_safe_recovery" not in state and "invalid_source_cause" not in state
