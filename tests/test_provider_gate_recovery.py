"""Reproduce a failed safe start blocking later physical presets in Orion.

An expired row is still a hold. Only a separate, human-confirmed shutdown
with actual readback may retire that row; radio callbacks never do it.
"""
import asyncio
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, RuntimeState
from basswiesn.app.routers.cloud import router as cloud_router
from basswiesn.app.services import playback_safety_gate as gates
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data
from basswiesn.app.services.setup_rebuild import radio_adapter
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety, lock_audio_safety
from basswiesn.app.services.setup_rebuild.candidates import setup_candidates


pytestmark = pytest.mark.integration
ID = "AA11BB22CC33"
PEER = "192.0.2.42"
FIRMWARE = "27.0.6.46330.5043500 epdbuild.test"
INFO = (f'<info deviceID="{ID}"><type>SoundTouch 20</type><moduleType>sm2</moduleType>'
        f'<variant>spotty</variant><softwareVersion>{FIRMWARE}</softwareVersion></info>')
VOLUME = f'<volume deviceID="{ID}"><actualvolume>1</actualvolume><muteenabled>false</muteenabled></volume>'
STANDBY = f'<nowPlaying deviceID="{ID}" source="STANDBY"><ContentItem source="STANDBY"/></nowPlaying>'


class FixtureRadio:
    ip_address, device_id, trigger = PEER, ID, "synthetic"
    volume, playback, info, zone = VOLUME, STANDBY, INFO, "<zone/>"

    def __init__(self):
        self.writes = []
        self.standby = False

    async def get_xml(self, path):
        if path == "/standby":
            self.writes.append(path)
            self.standby = True
            return "<ok/>"
        if path == "/info":
            return self.info if self.standby else INFO
        if path == "/volume":
            return self.volume if self.standby else VOLUME
        if path == "/getZone":
            return self.zone
        assert path == "/now_playing"
        return self.playback

    async def post_xml(self, path, body):
        self.writes.append((path, body))
        assert path == "/key" and ">STOP</key>" in body
        return "<ok/>"


@pytest.fixture
def radio(monkeypatch):
    with app_db.SessionLocal() as db:
        db.add(Device(device_id=ID, name="Test", model="SoundTouch 20", ip_address=PEER,
                      firmware=FIRMWARE, info_xml=INFO, reachable=True, identity_verified=True))
        db.commit()
        gates.arm_playback_safety_gate(db, ID, safe_volume=1, station_id=12)
        gates.fail_playback_safety_gate(db, ID, "unconfirmed selection")
    client = FixtureRadio()
    monkeypatch.setattr(radio_adapter.RadioSetupAdapter, "_client", lambda self, row: client)
    return client


def verify():
    row = SimpleNamespace(device_id=ID, ip_address=PEER, expected_model="SoundTouch 20")
    return asyncio.run(radio_adapter.RadioSetupAdapter().verify_audio_safety(row))


def age_gate(db, *, state="FAILED"):
    row = db.query(RuntimeState).filter_by(key=f"device:{ID}:playback_safety_gate").one()
    gate = json.loads(row.value)
    gate["state"] = state
    gate["updated_at"] = (datetime.now(UTC) - timedelta(hours=8)).isoformat()
    row.value = json.dumps(gate)
    db.commit()


@pytest.mark.parametrize("old_state", ["FAILED", "ARMED", "VERIFIED"])
def test_stale_selection_needs_explicit_shutdown_then_a_new_preset_request(radio, old_state):
    with app_db.SessionLocal() as db:
        age_gate(db, state=old_state)
        lock_audio_safety(db, ID, "before explicit stop")
        gates.arm_playback_safety_gate(db, "OTHER", safe_volume=1, station_id=12)
    app = FastAPI()
    app.include_router(cloud_router)
    station = StationDescriptor("Manual preset", "https://example.invalid/new.mp3")
    url = f"{ORION_STATION_PATH}?data={encode_orion_data(station)}"
    with TestClient(app, client=(PEER, 45000)) as http:
        rejected = http.get(url)
        assert rejected.status_code == 503 and "audio" not in rejected.json()
        assert rejected.headers["Cache-Control"] == "no-store"
        assert station.stream_url not in rejected.text
        assert not radio.writes
        result = verify()
        assert result["standby"] and result["final_volume"] == 1
        assert result["provider_hold_retired"] is True
        assert len(radio.writes) == 3 and radio.writes[-1] == "/standby"
        fresh = http.get(url)
        assert fresh.status_code == 200 and fresh.json()["audio"]["streamUrl"] == station.stream_url
        assert fresh.headers["Cache-Control"] == "no-store"
        assert len(radio.writes) == 3
    with app_db.SessionLocal() as db:
        assert not load_audio_safety(db, ID).locked
        assert not gates.load_playback_safety_gate(db, ID)
        assert gates.load_playback_safety_gate(db, "OTHER")["state"] == "ARMED"


def test_failed_key_gate_visible_without_separate_setup_lock(radio):
    with app_db.SessionLocal() as db:
        assert setup_candidates(db)[0].audio_safety_locked
    assert not radio.writes


@pytest.mark.parametrize("field,value", [
    ("playback", '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus></nowPlaying>'),
    ("playback", STANDBY.replace(ID, "WRONG")),
    ("info", INFO.replace(ID, "WRONG")),
    ("volume", VOLUME.replace("actualvolume", "targetvolume")),
    ("volume", VOLUME.replace("<muteenabled>false</muteenabled>", "")),
    ("volume", VOLUME.replace(ID, "WRONG")),
    ("zone", '<zone master="OTHER"><member>OTHER</member></zone>'),
])
def test_unconfirmed_shutdown_never_clears_safety_locks(radio, field, value):
    with app_db.SessionLocal() as db:
        lock_audio_safety(db, ID, "hold")
    setattr(radio, field, value)
    with pytest.raises((ValueError, RuntimeError)):
        verify()
    with app_db.SessionLocal() as db:
        assert load_audio_safety(db, ID).locked
        assert gates.load_playback_safety_gate(db, ID)["state"] == "FAILED"
    if field == "zone":
        assert not radio.writes


def test_a_live_owner_is_never_reconciled(radio):
    with app_db.SessionLocal() as db:
        gates.arm_playback_safety_gate(db, ID, safe_volume=1, station_id=9)
    with pytest.raises(gates.PlaybackSafetyGateError):
        verify()
    assert not radio.writes


def test_replacement_during_recovery_preserves_new_gate_and_lock(radio, monkeypatch):
    with app_db.SessionLocal() as db:
        lock_audio_safety(db, ID, "hold")
    get_xml = radio.get_xml

    async def replace_after_standby(path):
        if path == "/standby":
            with app_db.SessionLocal() as db:
                gates.arm_playback_safety_gate(db, ID, safe_volume=1, station_id=77)
        return await get_xml(path)

    monkeypatch.setattr(radio, "get_xml", replace_after_standby)
    with pytest.raises(gates.PlaybackSafetyGateError):
        verify()
    with app_db.SessionLocal() as db:
        assert gates.load_playback_safety_gate(db, ID)["station_id"] == 77
        assert load_audio_safety(db, ID).locked


@pytest.mark.parametrize("replace", [False, True])
def test_waiter_cannot_inherit_a_later_manual_or_verified_selection(monkeypatch, replace):
    with app_db.SessionLocal() as db:
        gates.arm_playback_safety_gate(db, ID, safe_volume=1, station_id=7)

        async def change_owner(_delay):
            with app_db.SessionLocal() as other:
                gates.clear_playback_safety_gate(other, ID)
                if replace:
                    gates.arm_playback_safety_gate(other, ID, safe_volume=1, station_id=7)
                    gates.verify_playback_safety_gate(other, ID, volume=1, muted=True)

        monkeypatch.setattr(gates.asyncio, "sleep", change_owner)
        with pytest.raises(gates.PlaybackSafetyGateError):
            asyncio.run(gates.wait_for_provider_release(db, ID))


@pytest.mark.parametrize("retire", [False, True])
def test_same_waiter_releases_even_if_success_completes_between_polls(monkeypatch, retire):
    with app_db.SessionLocal() as db:
        gates.arm_playback_safety_gate(db, ID, safe_volume=3, station_id=7)

        async def verify_between_polls(_delay):
            with app_db.SessionLocal() as other:
                gates.verify_playback_safety_gate(other, ID, volume=3, muted=True)
                if retire:
                    gates.clear_playback_safety_gate(other, ID)

        monkeypatch.setattr(gates.asyncio, "sleep", verify_between_polls)
        assert asyncio.run(gates.wait_for_provider_release(db, ID)) == {
            "required": True, "state": "VERIFIED", "volume_readback": 3,
        }
        if retire:
            assert asyncio.run(gates.wait_for_provider_release(db, ID))["state"] == "NOT_ARMED"


@pytest.mark.parametrize("stale", ["expired", "superseded"])
def test_waiter_rejects_stale_success_between_polls(monkeypatch, stale):
    with app_db.SessionLocal() as db:
        gates.arm_playback_safety_gate(db, ID, safe_volume=3, station_id=7)

        async def complete(_delay):
            with app_db.SessionLocal() as other:
                gates.verify_playback_safety_gate(other, ID, volume=3, muted=True)
                gates.clear_playback_safety_gate(other, ID)
                if stale == "expired":
                    monkeypatch.setattr(gates, "GATE_TTL_SECONDS", -1)
                else:
                    gates.arm_playback_safety_gate(other, ID, safe_volume=3, station_id=7)
                    gates.clear_playback_safety_gate(other, ID)

        monkeypatch.setattr(gates.asyncio, "sleep", complete)
        with pytest.raises(gates.PlaybackSafetyGateError):
            asyncio.run(gates.wait_for_provider_release(db, ID))


def test_uncommitted_unlock_cannot_retire_a_hold(radio, monkeypatch):
    with app_db.SessionLocal() as db:
        lock_audio_safety(db, ID, "failed transaction")

    def abort(session, *_args):
        assert not gates.load_playback_safety_gate(session, ID)
        raise RuntimeError("simulated failure before commit")

    monkeypatch.setattr(radio_adapter, "clear_audio_safety", abort)
    with pytest.raises(RuntimeError, match="before commit"):
        verify()
    with app_db.SessionLocal() as db:
        assert load_audio_safety(db, ID).locked
        assert gates.load_playback_safety_gate(db, ID)["state"] == "FAILED"
