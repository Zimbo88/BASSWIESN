"""Event-driven virtual time; no radio, DNS lookup, stream or wall-clock wait."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device, DiagnosticEvent, RestrictionState
from basswiesn.app.services import live_radio_reconnect as reconnect
from basswiesn.app.services.device_state import load_runtime_state
from basswiesn.app.services.orion import StationDescriptor, station_contract_key
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device
from test_maintenance_reboot_safety import BUILD, info, volume

pytestmark = [pytest.mark.integration, pytest.mark.release]
START = datetime(2030, 1, 1, tzinfo=UTC)
SIX_HOURS = 21600
SOURCE = "LOCAL_INTERNET_RADIO"
STATION = StationDescriptor("Offline Station", "https://stream.example.invalid/live.mp3")


@dataclass
class Radio:
    identity: str
    address: str
    source: str = SOURCE
    selection: str = ""
    fault: str = ""
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    clear_fault_after_read: bool = False

    def register(self) -> None:
        with app_db.SessionLocal() as db:
            db.add(Device(device_id=self.identity, ip_address=self.address, name=self.identity,
                          model="SoundTouch 30", firmware=BUILD, info_xml=info(self.identity), reachable=True))
            db.commit()

    def client(self, address: str, **kwargs: object) -> "Radio":
        assert address == self.address and kwargs["device_id"] == self.identity
        return self

    async def get_xml(self, endpoint: str) -> str:
        self.reads.append(endpoint)
        if endpoint == "/now_playing":
            if self.clear_fault_after_read:
                self.clear_fault_after_read = False
                raise TimeoutError("readback unavailable")
            status = "PLAY_STATE" if self.source == SOURCE else "STOP_STATE"
            item = self.selection if self.source == SOURCE else ""
            return (f'<nowPlaying deviceID="{self.identity}" source="{self.source}">'
                    f'<playStatus>{status}</playStatus>{item}</nowPlaying>')
        return {
            "/info": info(self.identity),
            "/volume": volume(7),
            "/getZone": "<zone/>",
            "/presets": "<presets/>",
            "/sources": f'<sources><sourceItem source="{SOURCE}" status="READY"/></sources>',
            "/serviceAvailability": f'<serviceAvailability><service source="{SOURCE}" available="false"/></serviceAvailability>',
        }[endpoint]

    async def post_xml(self, endpoint: str, body: str) -> str:
        self.writes.append(endpoint)
        assert endpoint == "/select" and self.source == "INVALID_SOURCE"
        self.selection = body
        self.source = SOURCE
        if self.fault == "lost_ack":
            raise TimeoutError("response lost after selection")
        self.clear_fault_after_read = self.fault == "lost_readback"
        return "<status>OK</status>"

    def native_event(self, event: str, position: int = 0, reason: str | None = None) -> str | None:
        request = SimpleNamespace(client=SimpleNamespace(host=self.address), headers={"host": "192.0.2.10:1329"})
        with app_db.SessionLocal() as db:
            device = db.query(Device).filter_by(device_id=self.identity).one()
            if event == "START":
                reconnect.observe_contract(db, request, device, STATION)
            generation = reconnect.observe_report(
                db, request, device, station_contract_key(STATION),
                {"eventType": event, "timeIntoTrack": position, "reason": reason},
            )
            db.commit()
            return generation

    async def poll(self, at: datetime) -> dict:
        with app_db.SessionLocal() as db:
            device = db.query(Device).filter_by(device_id=self.identity).one()
            result = await run_playback_keepalive_for_device(device, db, now=at, client_factory=self.client)
            assert result["ok"] and result["invalid_source_action"] == "NONE"
            state = load_runtime_state(db, self.identity)[1]["playback_keepalive"]
            # The poll response and the durable diagnostic must describe the
            # same episode, even though no second provider probe was made.
            assert result["invalid_source_cause"] == (state["invalid_source_cause"] or None)
            assert result["invalid_source_confidence"] == (
                state["invalid_source_confidence"] if state["invalid_source_cause"] else None
            )
            return state


def test_reloading_a_nested_session_repairs_missing_legacy_ids_without_a_new_play():
    from basswiesn.app.services.device_state import save_runtime_state

    radio = Radio("LONG-MIGRATION", "192.0.2.111")
    radio.register()
    initial = asyncio.run(radio.poll(START))
    with app_db.SessionLocal() as db:
        state = load_runtime_state(db, radio.identity)[1]
        for field in ("playback_session_id", "content_session_id", "source_binding_id"):
            state["playback_keepalive"].pop(field)
        save_runtime_state(db, radio.identity, state)
    recovered = asyncio.run(radio.poll(START + timedelta(minutes=5)))
    for field in ("playback_session_id", "content_session_id", "source_binding_id"):
        assert recovered[field] == initial[field]
    assert recovered["playback_session"] == initial["playback_session"]
    assert not radio.writes


def test_repeated_invalid_source_keeps_the_episode_without_reprobing():
    radio = Radio("LONG-A", "192.0.2.50")
    radio.register()

    async def run():
        initial = await radio.poll(START)
        radio.source = "INVALID_SOURCE"
        failed = await radio.poll(START + timedelta(hours=6))
        assert failed["invalid_source_cause"] == "PROVIDER_UNAVAILABLE"
        assert failed["invalid_source_confidence"] > 0
        for hour in (7, 12, 24, 48, 72):
            later = await radio.poll(START + timedelta(hours=hour))
            assert later["invalid_source_cause"] == failed["invalid_source_cause"]
            assert later["invalid_source_confidence"] == failed["invalid_source_confidence"]
            assert later["playback_session"]["session_id"] == initial["playback_session_id"]
        assert radio.reads.count("/serviceAvailability") == 1
        radio.source = SOURCE
        resumed = await radio.poll(START + timedelta(hours=73))
        assert not resumed["invalid_source_cause"] and resumed["invalid_source_confidence"] == 0
        assert resumed["playback_session_id"] != initial["playback_session_id"]

    asyncio.run(run())


def test_three_days_of_natural_ends_are_not_a_periodic_write_timer(monkeypatch):
    """Two radios, twelve six-hour boundaries and a fresh worker per finish."""
    continuous = Radio("LONG-A", "192.0.2.50")
    episodic = Radio("LONG-B", "192.0.2.51")
    continuous.register()
    episodic.register()
    with app_db.SessionLocal() as db:
        db.add(RestrictionState(
            device_id=continuous.identity, source_key=SOURCE, inactivity_timeout_s=SIX_HOURS,
            timer_enabled=True, received_at=START, origin="SERVER_RESPONSE",
        ))
        db.commit()
        reconnect.save_preference(db, episodic.identity, True)

    now = START
    monkeypatch.setattr(reconnect, "time", SimpleNamespace(time=lambda: now.timestamp()))
    monkeypatch.setattr(reconnect, "DELAY_SECONDS", 0)
    monkeypatch.setattr(reconnect, "READBACK_POLL_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(reconnect, "validate_outbound_http_url", lambda *a, **k: SimpleNamespace(ok=True))

    async def probe(url: str) -> dict:
        assert url == STATION.stream_url
        return {"status": "VALID", "reachable": True, "resolved_url": url}

    async def worker(generation: str) -> None:
        # Do not let an in-memory task registry mask duplicate deliveries.
        instance = reconnect.LiveRadioReconnect(app_db.SessionLocal, client_factory=episodic.client, probe=probe)
        await instance.run(episodic.identity, generation)

    async def simulate() -> None:
        nonlocal now
        initial = await continuous.poll(now)
        for boundary in range(1, 13):
            elapsed = boundary * SIX_HOURS
            assert episodic.native_event("START") is None
            assert (await episodic.poll(now))["playing"]
            now = START + timedelta(seconds=elapsed - 5)
            assert episodic.native_event("TIMED", SIX_HOURS - 5) is None
            assert (await episodic.poll(now))["playing"]
            now = START + timedelta(seconds=elapsed)
            uninterrupted = await continuous.poll(now)
            assert uninterrupted["restriction"]["state"] == "EXPIRED"
            assert uninterrupted["playback_session_id"] == initial["playback_session_id"]
            assert uninterrupted["current_playback_seconds"] == elapsed
            assert not continuous.writes and len(episodic.writes) == boundary - 1

            episodic.source = "INVALID_SOURCE"
            assert not (await episodic.poll(now))["playing"]
            generation = episodic.native_event("STOP", SIX_HOURS, "FINISH")
            assert generation and episodic.native_event("STOP", SIX_HOURS, "FINISH") is None
            if boundary == 12:
                # The listener switched the speaker off while the job was queued.
                episodic.native_event("STOP", SIX_HOURS, "USER_STOP")
                episodic.source = "STANDBY"
                reads = len(episodic.reads)
                await worker(generation)
                assert len(episodic.reads) == reads
                assert (await episodic.poll(now))["manual_stop"]
                break

            episodic.fault = {3: "lost_ack", 7: "lost_readback"}.get(boundary, "")
            await worker(generation)
            await worker(generation)
            assert episodic.writes == ["/select"] * boundary
            with app_db.SessionLocal() as db:
                backup = db.query(ConfigBackup).filter_by(path="live_radio_reconnect/" + generation).one()
                record = json.loads(backup.content)
                assert record["write_transport_outcome"] == ("RESPONSE_LOST" if boundary == 3 else "ACKNOWLEDGED")
                assert record["readback_result"] == ("OUTCOME_UNKNOWN" if boundary == 7 else "PLAYBACK_VERIFIED")
                assert record["manual_review_required"] == (boundary == 7)
                assert db.query(ConfigBackup).count() == boundary
        assert now == START + timedelta(days=3)
        assert not continuous.writes and episodic.writes == ["/select"] * 11
        with app_db.SessionLocal() as db:
            assert db.query(DiagnosticEvent).filter_by(
                device_id=continuous.identity, code="INACTIVITY_RESTRICTION_EXPIRED"
            ).count() == 1

    asyncio.run(simulate())
