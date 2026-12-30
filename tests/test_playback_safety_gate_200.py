import asyncio
from datetime import UTC, datetime, timedelta
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, RuntimeState, Station
from basswiesn.app.routers.cloud import router as cloud_router
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data
from basswiesn.app.services.playback_safety_gate import (
    TIMED_AIRPLAY_REFERENCE_PREFIX,
    PlaybackSafetyGateError,
    arm_playback_safety_gate,
    clear_playback_safety_gate,
    fail_playback_safety_gate,
    load_playback_safety_gate,
    provider_gate_result,
    verify_playback_safety_gate,
    wait_for_provider_release,
)


def _timed_station(db, nonce="a"):
    key = f"airplay-timed-test-receiver-{nonce * 32}"
    reference = "http://192.0.2.3:1517" + TIMED_AIRPLAY_REFERENCE_PREFIX + key
    station = Station(name="AP2 Timed LAB", provider_station_id=key, stream_url=reference,
                      stream_url_original=reference, stream_url_resolved=reference,
                      internal=True, purpose="airplay_bridge", lab_only=True)
    db.add(station)
    db.flush()
    return station


@pytest.mark.parametrize("safe_volume", [0, 1, 5])
def test_provider_release_requires_post_select_volume_and_mute_readback(safe_volume):
    writer = app_db.SessionLocal()
    reader = app_db.SessionLocal()
    try:
        arm_playback_safety_gate(writer, "SAFE-GATE", safe_volume=safe_volume, station_id=7)
        verify_playback_safety_gate(writer, "SAFE-GATE", volume=safe_volume, muted=True)

        result = asyncio.run(wait_for_provider_release(reader, "SAFE-GATE"))

        assert result == {"required": True, "state": "VERIFIED", "volume_readback": safe_volume}
        assert load_playback_safety_gate(reader, "SAFE-GATE")["expired"] is False
    finally:
        reader.close()
        writer.close()


def test_failed_gate_withholds_provider_audio_url():
    writer = app_db.SessionLocal()
    reader = app_db.SessionLocal()
    try:
        arm_playback_safety_gate(writer, "FAILED-GATE", safe_volume=1, station_id=8)
        fail_playback_safety_gate(writer, "FAILED-GATE", "mute readback failed")

        with pytest.raises(PlaybackSafetyGateError, match="mute readback failed"):
            asyncio.run(wait_for_provider_release(reader, "FAILED-GATE"))
    finally:
        reader.close()
        writer.close()


def test_gate_rejects_unmuted_verification():
    db = app_db.SessionLocal()
    try:
        arm_playback_safety_gate(db, "UNMUTED-GATE", safe_volume=1, station_id=9)
        with pytest.raises(PlaybackSafetyGateError, match="safe volume and mute"):
            verify_playback_safety_gate(db, "UNMUTED-GATE", volume=1, muted=False)
    finally:
        db.close()


@pytest.mark.parametrize("armed,observed", [(0, 1), (1, 5), (5, 1)])
def test_readback_cannot_verify_a_different_requested_volume(armed, observed):
    db = app_db.SessionLocal()
    try:
        arm_playback_safety_gate(db, "MISMATCH-GATE", safe_volume=armed, station_id=9)
        with pytest.raises(PlaybackSafetyGateError):
            verify_playback_safety_gate(db, "MISMATCH-GATE", volume=observed, muted=True)
        assert load_playback_safety_gate(db, "MISMATCH-GATE")["state"] == "ARMED"
    finally:
        db.close()


def test_unsolicited_and_failed_gate_cannot_be_verified():
    db = app_db.SessionLocal()
    try:
        with pytest.raises(PlaybackSafetyGateError):
            verify_playback_safety_gate(db, "ABSENT-GATE", volume=1, muted=True)
        arm_playback_safety_gate(db, "FAILED-GATE", safe_volume=1, station_id=9)
        fail_playback_safety_gate(db, "FAILED-GATE", "stopped")
        with pytest.raises(PlaybackSafetyGateError):
            verify_playback_safety_gate(db, "FAILED-GATE", volume=1, muted=True)
    finally:
        db.close()


def test_expired_timed_gate_does_not_suspend_an_ordinary_station():
    with app_db.SessionLocal() as db:
        station = _timed_station(db)
        scoped = {"timed_station_key": station.provider_station_id}
        arm_playback_safety_gate(db, "RADIO", safe_volume=1, station_id=station.id, **scoped)
        fail_playback_safety_gate(db, "RADIO", "unconfirmed AirPlay startup", **scoped)
        row = db.query(RuntimeState).filter_by(key="device:RADIO:timed_airplay_playback_safety_gate").one()
        data = json.loads(row.value)
        data["updated_at"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        row.value = json.dumps(data)
        db.commit()

        with pytest.raises(PlaybackSafetyGateError, match="expired"):
            provider_gate_result(load_playback_safety_gate(db, "RADIO", **scoped))
        assert asyncio.run(wait_for_provider_release(db, "RADIO")) == {"required": False, "state": "NOT_ARMED"}


def test_timed_owner_does_not_override_or_erase_normal_safety_gate():
    with app_db.SessionLocal() as db:
        station = _timed_station(db)
        scoped = {"timed_station_key": station.provider_station_id}
        arm_playback_safety_gate(db, "RADIO", safe_volume=1, station_id=42)
        fail_playback_safety_gate(db, "RADIO", "normal safety failure")
        arm_playback_safety_gate(db, "RADIO", safe_volume=3, station_id=station.id, **scoped)
        verify_playback_safety_gate(db, "RADIO", volume=3, muted=True, **scoped)

        with pytest.raises(PlaybackSafetyGateError, match="normal safety failure"):
            asyncio.run(wait_for_provider_release(db, "RADIO"))
        clear_playback_safety_gate(db, "RADIO", **scoped)
        assert not load_playback_safety_gate(db, "RADIO", **scoped)
        assert load_playback_safety_gate(db, "RADIO")["state"] == "FAILED"


def test_timed_gate_is_bound_to_established_internal_station_and_active_owner():
    with app_db.SessionLocal() as db:
        first = _timed_station(db)
        other = _timed_station(db, "b")
        old_scoped = {"timed_station_key": first.provider_station_id}
        new_scoped = {"timed_station_key": other.provider_station_id}
        with pytest.raises(PlaybackSafetyGateError, match="exact private LAB station"):
            arm_playback_safety_gate(db, "RADIO", safe_volume=1, station_id=first.id, **new_scoped)

        arm_playback_safety_gate(db, "RADIO", safe_volume=1, station_id=first.id, **old_scoped)
        with pytest.raises(PlaybackSafetyGateError, match="already owned"):
            arm_playback_safety_gate(db, "RADIO", safe_volume=1, station_id=other.id, **new_scoped)
        fail_playback_safety_gate(db, "RADIO", "old session stopped", **old_scoped)
        arm_playback_safety_gate(db, "RADIO", safe_volume=1, station_id=other.id, **new_scoped)

        clear_playback_safety_gate(db, "RADIO", **old_scoped)
        with pytest.raises(PlaybackSafetyGateError, match="scope changed"):
            fail_playback_safety_gate(db, "RADIO", "late failure from old session", **old_scoped)
        assert load_playback_safety_gate(db, "RADIO", **new_scoped)["station_id"] == other.id


def test_ordinary_orion_keeps_presets_available_without_serving_private_timed_pcm():
    device_id, peer = "RADIO-NORMAL", "192.0.2.11"
    with app_db.SessionLocal() as db:
        db.add(Device(device_id=device_id, ip_address=peer))
        lab_station = _timed_station(db)
        scoped = {"timed_station_key": lab_station.provider_station_id}
        reference = lab_station.stream_url
        arm_playback_safety_gate(db, device_id, safe_volume=1, station_id=lab_station.id, **scoped)
        fail_playback_safety_gate(db, device_id, "unconfirmed AirPlay startup", **scoped)

    app = FastAPI()
    app.include_router(cloud_router)
    regular_url = "https://example.invalid/audio.mp3"

    def request(http, descriptor):
        return http.get(f"{ORION_STATION_PATH}?data={encode_orion_data(descriptor)}")

    with TestClient(app, client=(peer, 45000)) as http:
        ordinary = request(http, StationDescriptor("Ordinary preset", regular_url))
        assert ordinary.status_code == 200 and ordinary.json()["audio"]["streamUrl"] == regular_url

        private_inputs = (
            StationDescriptor("Timed AirPlay reference", reference),
            StationDescriptor("Timed AirPlay effective URL", regular_url, stream_url_resolved=reference),
            StationDescriptor("Raw PCM", "stream://192.0.2.25:18091?id=airplay2audio"),
        )
        for descriptor in private_inputs:
            response = request(http, descriptor)
            assert response.status_code == 403 and "audio" not in response.json()

        with app_db.SessionLocal() as db:
            arm_playback_safety_gate(db, device_id, safe_volume=1, station_id=42)
            fail_playback_safety_gate(db, device_id, "ordinary playback not confirmed")
        assert request(http, StationDescriptor("Ordinary preset", regular_url)).status_code == 503
        assert request(http, StationDescriptor("Ordinary preset", regular_url)).status_code == 503
        from basswiesn.app.models import DiagnosticEvent
        with app_db.SessionLocal() as db:
            event = db.query(DiagnosticEvent).filter_by(device_id=device_id, code="PROVIDER_AUDIO_WITHHELD").one()
            assert regular_url not in event.evidence_json and "503" in event.evidence_json
