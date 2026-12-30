"""Offline maintenance against virtual rooms. No device action is authorized."""
import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device

pytestmark = pytest.mark.integration


@pytest.fixture
def rooms(monkeypatch):
    attempted = []

    async def no_external_reads(*args, **kwargs):
        attempted.append("transport")
        raise AssertionError("offline navigation requested external data")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_external_reads)
    with TestClient(create_web_app(background_tasks=False), raise_server_exceptions=False) as web:
        with app_db.SessionLocal() as db:
            db.add_all([
                Device(device_id="DESK", name="Room", ip_address="192.0.2.81", model="SoundTouch 20"),
                Device(device_id="WEST", name="Room", ip_address="192.0.2.82", model="SoundTouch 10"),
            ])
            db.commit()
        yield web
    assert not attempted


@pytest.mark.parametrize("operation", ["standby-clock/restore", "telnet/reboot"])
@pytest.mark.parametrize("body", [{}, {"confirmation": ""}, {"confirmation": "YES"}])
def test_server_cannot_supply_an_operator_confirmation(rooms, operation, body):
    from basswiesn.app.services.standby_clock_recovery import STANDBY_CLOCK_CONFIRMATION
    from basswiesn.app.services.telnet_device_control import REBOOT_CONFIRMATION

    phrase = STANDBY_CLOCK_CONFIRMATION if operation.startswith("standby-clock") else REBOOT_CONFIRMATION
    response = rooms.post("/api/devices/DESK/" + operation, json=body)
    assert response.status_code == 409 and phrase in response.text
    assert rooms.get("/api/devices/DESK/action-journal").json() == []


def test_capability_note_is_room_specific_and_reversible(rooms):
    room = "/api/device-capabilities/DESK"
    note = room + "/overrides/display_supported"
    assert rooms.get(room).json()["overrides"] == {}
    assert rooms.post(note, json={"value": "false", "reason": "temporary"}).raise_for_status().json()["override_value"] is False
    assert rooms.get(room).json()["overrides"] == {"display_supported": False}
    assert rooms.get("/api/device-capabilities/WEST").json()["overrides"] == {}
    assert rooms.delete(note).json() == {"changed": True}
    assert rooms.delete(note).json() == {"changed": False}
    assert rooms.get(room).json()["overrides"] == {}
    assert rooms.post(room + "/overrides/not_a_capability", json={"value": "true"}).status_code == 400
    assert rooms.get("/api/devices/WEST/standby-clock/status").json()["supported"] is False
    assert rooms.get("/api/devices/DESK/standby-clock/jobs/absent").status_code == 404
    assert rooms.get("/api/devices/WEST/telnet/jobs/absent").status_code == 404
    assert rooms.get("/api/devices/WEST/telnet/capabilities").status_code == 200


def test_pending_setup_job_is_only_a_record_and_never_resumes(rooms):
    jobs = "/api/setup-jobs"
    record = rooms.post(jobs, json={"job_type": "setup", "device_id": "DESK"}).raise_for_status().json()
    assert record["status"] == "pending" and len(record["steps"]) == 5
    status = jobs + "/" + record["job_id"] + "/status"
    assert rooms.post(status, json={"status": "not_supported"}).status_code == 400
    for new_status in ["validating", "waiting", "cancelled"]:
        result = rooms.post(status, json={"status": new_status}).raise_for_status().json()
        assert result["status"] == new_status and result["device_id"] == "DESK"
    item, = rooms.get(jobs).json()["items"]
    assert item["ended_at"] and item["status"] == "cancelled" and not item["auto_resume"]
    assert rooms.get("/api/devices/DESK/action-journal").json() == []


@pytest.mark.parametrize("policy,value", [("protected_device_ids", "WEST"), ("protected_device_ips", "192.0.2.82")])
def test_health_center_skips_protected_rooms_before_connecting(rooms, monkeypatch, policy, value):
    from basswiesn.app.models import Setting
    from basswiesn.app.services import health_center

    with app_db.SessionLocal() as db:
        db.add(Setting(key=policy, value=value))
        db.commit()
    attempted = []

    def offline(host, port, **kwargs):
        attempted.append(host)
        return False

    monkeypatch.setattr(health_center, "_port_open", offline)
    report = rooms.post("/api/health/center?include_device_http=true").raise_for_status().json()
    assert attempted == ["192.0.2.81"]
    checks = {row["device_id"]: row for row in report["results"] if row["check_id"] == "port_8090"}
    assert checks["WEST"]["status"] == "skipped" and checks["WEST"]["cause"] == "DEVICE_PROTECTED"
    assert checks["DESK"]["status"] == "warning"
    assert "nicht erreichbar" in checks["DESK"]["description"]
    assert not any(row["check_id"].startswith("http_") for row in report["results"])
    assert rooms.get("/api/health/center/latest").json()["items"][0]["run_id"] == report["run_id"]


def test_edit_of_deleted_webhook_cannot_create_a_new_subscription(rooms):
    hooks = "/api/webhooks"
    # Same numeric URL as the existing disabled-delivery fixture. No HTTP transport.
    data = {"url": "https://93.184.216.34/hook", "enabled": False, "name": "Room alerts"}
    assert not rooms.get(hooks).json()["enabled_globally"]
    assert rooms.get(hooks + "/validate", params={"url": data["url"]}).json()["ok"]
    created = rooms.post(hooks, json=data).raise_for_status().json()
    key = f"{hooks}/{created['id']}"
    updated = rooms.put(key, json={**data, "name": "Quiet hours"}).raise_for_status().json()
    assert updated["id"] == created["id"] and updated["name"] == "Quiet hours"
    assert rooms.post("/api/events/test").status_code == 200
    assert rooms.post(key + "/test").json()["skipped"]
    assert rooms.delete(key).json() == {"deleted": True}
    assert rooms.put(key, json=data).status_code == 404
    assert rooms.get(hooks).json()["items"] == []
