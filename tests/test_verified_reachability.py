"""Foreground observations may end a network backoff, not certify playback."""
import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, PlayHistory
from basswiesn.app.routers import api, telemetry
from basswiesn.app.services.device_state import load_runtime_state, save_runtime_state
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device
from test_firmware_lab_api import ROOM, Radio, radio as radio, web as web
from test_maintenance_reboot_safety import now
from test_station_playback_safety import LOCATION, rig as rig, run

pytestmark = pytest.mark.integration
REMOTE = f"/api/devices/{ROOM}/remote-state"


def disconnect(db: Session, device: Device) -> None:
    failed = datetime.now(UTC) - timedelta(minutes=5)
    device.reachable = False
    device.failure_count = 5
    device.last_failed_at = failed
    device.offline_reason = "timeout"
    save_runtime_state(db, device.device_id, {
        "current_source": "STANDBY",
        "playback_keepalive": {
            "last_failed_at": failed.isoformat(), "last_keepalive_at": failed.isoformat(),
            "last_heartbeat_at": (failed - timedelta(minutes=5)).isoformat(), "manual_stop": True,
            "consecutive_failures": 5, "backoff_seconds": 1800, "paused": True,
            "next_retry_at": (failed + timedelta(minutes=30)).isoformat(), "circuit_state": "open",
        },
    })


@pytest.fixture
def offline(web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(telemetry, "SoundTouchClient", radio.client)
    with app_db.SessionLocal() as db:
        disconnect(db, db.query(Device).filter_by(device_id=ROOM).one())
    return web


def test_complete_remote_read_reconciles_saved_list_without_extra_probes(
    offline: TestClient, radio: Radio,
) -> None:
    assert offline.get("/api/devices").json()[0]["policy"]["circuit_state"] == "open"
    assert offline.get(REMOTE).json()["verified"]
    row = offline.get("/api/devices").json()[0]
    assert row["reachable"] and row["ready"] and row["failure_count"] == 0
    assert row["offline_reason"] == row["last_failed_at"] == ""
    assert row["policy"]["circuit_state"] == "closed"
    assert row["policy"]["current_backoff_seconds"] == 0
    assert row["policy"]["last_successful_lifesign"] == row["last_seen_at"]
    assert row["policy"]["last_successful_keepalive"] == row["policy"]["last_heartbeat_at"]
    assert radio.calls == ["client", "/info", "/now_playing", "/info", "/volume"]
    with app_db.SessionLocal() as db:
        _, state = load_runtime_state(db, ROOM)
        assert state["current_source"] == "STANDBY"
        assert state["playback_keepalive"]["manual_stop"]
        assert state["playback_keepalive"]["last_failed_at"]
        assert not state["playback_keepalive"]["next_retry_at"]
    assert offline.get(REMOTE).status_code == 200
    assert offline.get("/api/devices").json()[0]["last_seen_at"] == row["last_seen_at"]


@pytest.mark.parametrize(("path", "reply", "code"), [
    ("/info", '<info deviceID="OTHER"/>', 409),
    ("/now_playing", TimeoutError(), 502),
    ("/volume", '<volume deviceID="OTHER"/>', 409),
    ("/volume", '<volume/>', 502),
])
def test_failed_read_does_not_clear_backoff(
    offline: TestClient, radio: Radio, path: str, reply: str | Exception, code: int,
) -> None:
    radio.responses[path] = reply
    assert offline.get(REMOTE).status_code == code
    row = offline.get("/api/devices").json()[0]
    assert not row["reachable"] and row["policy"]["circuit_state"] == "open"


def test_remote_clears_runtime_only_backoff_after_partial_persistence(offline: TestClient) -> None:
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id=ROOM).update({
            Device.reachable: True, Device.failure_count: 0, Device.offline_reason: "", Device.last_failed_at: None,
        })
        db.commit()
    assert offline.get("/api/devices").json()[0]["policy"]["circuit_state"] == "open"
    assert offline.get(REMOTE).json()["verified"]
    assert offline.get("/api/devices").json()[0]["policy"]["circuit_state"] == "closed"


def test_remote_preserves_a_safe_mode_pause_without_network_failure(
    web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(telemetry, "SoundTouchClient", radio.client)
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter_by(device_id=ROOM).one()
        device.safe_mode = "always"
        db.commit()
        poll = asyncio.run(run_playback_keepalive_for_device(device, db, client_factory=radio.client))
        assert poll["paused"] and poll["reason"] == "safe mode active"
        assert not device.failure_count and not radio.calls
    assert web.get(REMOTE).json()["verified"]
    with app_db.SessionLocal() as db:
        saved = load_runtime_state(db, ROOM)[1]["playback_keepalive"]
        assert saved["paused"] and saved["skip_reason"] == "safe mode active"
        assert saved["backoff_seconds"] == 0 and not saved.get("consecutive_failures")


def test_failed_manual_probe_does_not_advance_last_lifesign(
    offline: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "SoundTouchClient", lambda *args, **kwargs: radio)
    paths = ["/info", "/capabilities", "/networkInfo", "/supportedURLs"]
    radio.responses.update({path: TimeoutError() for path in paths})
    before = offline.get("/api/devices").json()[0]
    response = offline.post(f"/api/devices/{ROOM}/probe-info", json={"dry_run": False})
    assert response.status_code == 200 and radio.calls == paths
    after = offline.get("/api/devices").json()[0]
    assert after["last_seen_at"] == before["last_seen_at"]
    assert after["policy"]["last_successful_lifesign"] == before["policy"]["last_successful_lifesign"]


@pytest.mark.parametrize("reason", ["setup_ssdp_info_failed", "live_identity_conflict"])
def test_remote_never_lifts_an_identity_hold(offline: TestClient, reason: str) -> None:
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter_by(device_id=ROOM).one()
        device.discovery_method = reason
        device.identity_verified = False
        db.commit()
    assert offline.get(REMOTE).json()["verified"]
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter_by(device_id=ROOM).one()
        assert not device.reachable and not device.identity_verified
        assert device.discovery_method == reason and device.failure_count == 5


@pytest.mark.parametrize("change", ["new_failure", "ip_changed"])
def test_delayed_response_does_not_reopen_changed_endpoint(
    offline: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    initial_get = radio.get_xml

    async def delayed(path: str) -> str:
        xml = await initial_get(path)
        if path == "/volume":
            with app_db.SessionLocal() as db:
                device = db.query(Device).filter_by(device_id=ROOM).one()
                if change == "new_failure":
                    device.last_failed_at = datetime.now(UTC)
                    device.offline_reason = "newer timeout"
                else:
                    device.ip_address = "192.0.2.77"
                db.commit()
        return xml

    monkeypatch.setattr(radio, "get_xml", delayed)
    assert offline.get(REMOTE).status_code == 200
    row = offline.get("/api/devices").json()[0]
    assert not row["reachable"] and row["failure_count"] == 5
    assert row["policy"]["current_backoff_seconds"] == 1800
    if change == "new_failure":
        assert row["offline_reason"] == "newer timeout"
    else:
        assert row["ip_address"] == "192.0.2.77"


@pytest.mark.parametrize("play_status", ["BUFFERING_STATE", "PLAY_STATE"])
def test_station_selection_recovers_endpoint_but_preserves_playback_contract(
    rig: Any, play_status: str,
) -> None:
    disconnect(rig.db, rig.device)
    rig.respond_with = now("LOCAL_INTERNET_RADIO", play_status, LOCATION)
    result = run(rig)
    assert result["selection_verified"]
    assert result["verified"] == (play_status == "PLAY_STATE")
    rig.db.refresh(rig.device)
    assert rig.device.reachable and not rig.device.failure_count
    _, state = load_runtime_state(rig.db, rig.device.device_id)
    assert state["playback_keepalive"]["circuit_state"] == "closed"
    assert state["playback_pending"]["station_id"] == rig.station.id
    assert [path for path, _ in rig.posts] == ["/select"]


def test_station_recovery_does_not_extend_previous_timer_history(rig: Any) -> None:
    last_seen = datetime.now(UTC) - timedelta(minutes=10)
    rig.device.last_seen = last_seen
    timer = PlayHistory(device_id=rig.device.device_id, trigger_type="timer",
                        started_at=last_seen - timedelta(minutes=1))
    rig.db.add(timer)
    disconnect(rig.db, rig.device)
    assert run(rig)["verified"]
    rig.db.refresh(rig.device)
    rig.db.refresh(timer)
    assert rig.device.reachable and rig.device.last_seen.replace(tzinfo=UTC) > last_seen
    assert timer.ended_at is not None and timer.ended_at.replace(tzinfo=UTC) == last_seen


def test_station_refresh_during_readback_does_not_hide_new_failure(rig: Any) -> None:
    disconnect(rig.db, rig.device)
    identity = rig.device.device_id

    def failed_elsewhere() -> None:
        with app_db.SessionLocal() as db:
            device = db.query(Device).filter_by(device_id=identity).one()
            device.last_failed_at = datetime.now(UTC)
            device.offline_reason = "newer timeout"
            db.commit()

    rig.after_write = failed_elsewhere
    assert run(rig)["verified"]
    rig.db.refresh(rig.device)
    assert rig.device.offline_reason == "newer timeout"
    assert not rig.device.reachable
    assert load_runtime_state(rig.db, identity)[1]["playback_keepalive"]["paused"]
