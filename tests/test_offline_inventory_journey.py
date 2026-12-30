"""An offline visit to inventory, logs and maintenance must not poll rooms."""
import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, Station

pytestmark = pytest.mark.integration


def test_opening_saved_status_and_cleanup_preview_never_invents_live_evidence(monkeypatch):
    attempted = []

    async def no_external_reads(*args, **kwargs):
        attempted.append("transport")
        raise AssertionError("offline navigation requested external data")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_external_reads)
    with TestClient(create_web_app(background_tasks=False)) as web:
        with app_db.SessionLocal() as db:
            db.add_all([
                Device(device_id="TESTDESK", name="Desk", ip_address="192.0.2.9", reachable=True),
                Device(device_id="OFFLINE", name="Desk", ip_address="192.168.50.115", reachable=False,
                       offline_reason="unreachable"),
                Station(name="Local FM", stream_url="http://example.invalid/a.mp3"),
            ])
            db.commit()
            station_id = db.query(Station).filter_by(name="Local FM").one().id

        web.post("/api/system/settings", json={"offline_mode": "strict"}).raise_for_status()
        offline = web.get("/api/offline/status").raise_for_status().json()
        assert offline["mode"] == "strict" and offline["local_core_available"]
        logo = web.get(f"/api/stations/{station_id}/logo-status").raise_for_status().json()
        assert not logo["image_configured"]
        health = {row["device_id"]: row for row in web.get("/api/devices/health").raise_for_status().json()}
        assert health["TESTDESK"]["reachable"] and not health["OFFLINE"]["reachable"]
        assert health["OFFLINE"]["offline_reason"] == "unreachable"
        assert not health["OFFLINE"]["runtime_playback_state"]
        assert web.get("/api/devices/OFFLINE/action-journal").json() == []
        assert web.get("/api/device-interactions?device_id=OFFLINE").json()["items"] == []
        for _ in range(2):
            cleanup = web.get("/api/maintenance/cleanup-preview").raise_for_status().json()
            assert [row["device_id"] for row in cleanup["test_devices"]] == ["TESTDESK"]
        assert web.get("/api/battery/latest").status_code == 410
        assert web.get("/api/devices/health").json() == list(health.values())
        assert not attempted
