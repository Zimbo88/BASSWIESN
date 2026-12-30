"""Local planning only: a database plan is not a request for playback."""
import json

from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import AnnouncementJob, Device, Event, Setting
from basswiesn.app.services import announcements
from basswiesn.app.services.setup_rebuild.audio_safety import lock_audio_safety

pytestmark = pytest.mark.integration
DEVICE = "ANNOUNCE-FIXTURE"
TEXT = "Private message: meet me at the gate."
BODY = {"device_id": DEVICE, "text": TEXT, "language": "en", "volume": 0, "max_volume": 0}
PLAN = {**BODY, "confirmation": "BASSWIESN ANNOUNCEMENT"}
PREVIEW = "/api/announcements/preview"
JOBS = "/api/announcements/jobs"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "experimental_announcements", True)
    with app_db.SessionLocal() as db:
        db.add_all([
            Setting(key="ui_mode", value="lab"),
            Device(device_id=DEVICE, ip_address="192.0.2.42", model="SoundTouch 20",
                   identity_verified=True, reachable=True),
        ])
        db.commit()
    with TestClient(create_web_app(background_tasks=False)) as web:
        yield web


def no_plan():
    with app_db.SessionLocal() as db:
        assert db.query(AnnouncementJob).count() == 0
        assert db.query(Event).count() == 0


def test_preview_is_ephemeral_plan_and_event_are_private_not_playback(client):
    status = client.get("/api/announcements/status").json()
    assert status["execution_available"] is False
    preview = client.post(PREVIEW, json=BODY)
    assert preview.status_code == 200 and preview.json()["status"] == "preview"
    assert preview.json()["volume"] == preview.json()["max_volume"] == 0
    assert preview.json()["text_length"] == len(TEXT)
    assert not preview.json()["radio_contacted"] and not preview.json()["playback_started"]
    no_plan()
    reply = client.post(JOBS, json=PLAN)
    assert reply.status_code == 200
    result = reply.json()
    assert result["status"] == "planned" and result["manual_only"] and not result["playback_started"]
    assert not result["radio_contacted"] and result["text_stored"] is False
    with app_db.SessionLocal() as db:
        job = db.query(AnnouncementJob).one()
        event = db.query(Event).one()
        assert job.status == "planned" and job.job_id == result["job_id"]
        assert job.device_id == DEVICE and job.volume == job.max_volume == 0
        assert job.text_preview == "" and not json.loads(job.result_json)["playback_started"]
        assert event.event_type == "announcement_planned" and event.severity == "info"
        assert json.loads(event.payload_json) == {
            "job_id": job.job_id, "planned_only": True, "playback_started": False,
        }
        rendered = preview.text + reply.text + event.payload_json + event.device_id + job.result_json
        assert all(fragment not in rendered for fragment in (TEXT, "192.0.2.", DEVICE))


def test_planning_requires_lab_flag_and_confirmation(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "experimental_announcements", False)
    assert client.post(PREVIEW, json=BODY).json()["enabled"] is False
    assert client.post(JOBS, json=PLAN).status_code == 409
    monkeypatch.setattr(get_settings(), "experimental_announcements", True)
    assert client.post(JOBS, json=BODY).status_code == 409
    with app_db.SessionLocal() as db:
        db.query(Setting).filter_by(key="ui_mode").one().value = "standard"
        db.commit()
    for path in (PREVIEW, JOBS):
        assert client.post(path, json=PLAN).status_code == 409
    no_plan()


@pytest.mark.parametrize("change", [
    {"text": ""}, {"text": "  "}, {"text": TEXT * 10}, {"text": TEXT+"\x00"},
    {"speaker": TEXT}, {"language": TEXT}, {"volume": True}, {"max_volume": False},
    {"volume": "0"}, {"volume": 2, "max_volume": 1}, {"volume": 31, "max_volume": 100},
    {"volume": -1}, {"confirmation": [TEXT]},
])
def test_invalid_requests_never_echo_text_or_silently_change_volume(client, change):
    for path in (PREVIEW, JOBS):
        response = client.post(path, json={**PLAN, **change})
        assert response.status_code == 422
        assert "Private message" not in response.text
    no_plan()


@pytest.mark.parametrize("case", ["missing", "unverified", "unknown", "bad_address", "safe", "retry", "offline",
                                   "audio_lock", "protected_ip", "protected_id", "invalid_policy", "duplicate_ip"])
def test_plan_rechecks_target_even_after_valid_preview(client, case):
    assert client.post(PREVIEW, json=BODY).status_code == 200
    with app_db.SessionLocal() as db:
        device = db.query(Device).one()
        if case == "missing":
            db.delete(device)
        elif case == "unverified":
            device.identity_verified = False
        elif case == "unknown":
            device.model = "Unknown"
        elif case == "bad_address":
            device.ip_address = "example.invalid"
        elif case == "safe":
            device.safe_mode = "always"
        elif case == "retry":
            device.failure_count = 1
        elif case == "offline":
            device.reachable = False
        elif case == "audio_lock":
            lock_audio_safety(db, DEVICE, TEXT)
        elif case == "protected_ip":
            db.add(Setting(key="protected_device_ips", value=device.ip_address))
        elif case == "protected_id":
            db.add(Setting(key="protected_device_ids", value=DEVICE.lower()))
        elif case == "invalid_policy":
            db.add(Setting(key="protected_device_ips", value="not-an-ip"))
        else:
            db.add(Device(device_id="SECOND", ip_address=device.ip_address))
        db.commit()
    for path in (JOBS, PREVIEW):
        response = client.post(path, json=PLAN)
        assert response.status_code == (503 if case == "invalid_policy" else
                                        403 if case.startswith("protected") else
                                        404 if case == "missing" else 409)
        assert all(fragment not in response.text for fragment in (TEXT, "192.0.2.", DEVICE))
    no_plan()


def test_stricter_start_volume_is_rechecked_and_zero_is_not_a_default(client):
    proposal = {**PLAN, "volume": 3, "max_volume": 5}
    assert client.post(PREVIEW, json=proposal).status_code == 200
    with app_db.SessionLocal() as db:
        db.add(Setting(key="safe_startup_volume", value="0"))
        db.commit()
    assert client.post(JOBS, json=proposal).status_code == 409
    assert client.post(PREVIEW, json={**proposal, "volume": 0}).json()["max_volume"] == 0
    no_plan()


def test_event_failure_does_not_store_a_plan(client, monkeypatch):
    def failed(*args, **kwargs):
        raise RuntimeError("local event storage failed")
    monkeypatch.setattr(announcements, "create_event", failed)
    with pytest.raises(RuntimeError, match="local event storage failed"):
        client.post(JOBS, json=PLAN)
    no_plan()
