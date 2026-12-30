"""In-process Orion callbacks and simulated recovery; no listener or device."""
import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import MetadataState, RequestLog
from basswiesn.app.routers import cloud
from basswiesn.app.services import live_radio_reconnect as recovery
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data
from test_live_radio_reconnect_260 import scenario  # noqa: F401

pytestmark = pytest.mark.integration
DEVICE = "RECONNECT-A"
TICKET = "abcd" * 12


@pytest.fixture
def orion():
    app = FastAPI()
    app.include_router(cloud.router)
    with TestClient(app, client=("192.0.2.42", 1234), base_url="http://192.0.2.10:1516") as client:
        yield client


@pytest.mark.parametrize("path", ["lab-stereo", "lab-notice"])
@pytest.mark.parametrize("resolved", [False, True])
def test_temporary_audio_does_not_arm_recovery_or_persist_tickets(scenario, orion, monkeypatch, path, resolved):
    generation = scenario.arm()
    logs = []
    monkeypatch.setattr(cloud, "write_masterlog", lambda event, **fields: logs.append((event, fields)))
    link = f"http://192.0.2.10:1516/{path}/{TICKET}.mp3"
    station = StationDescriptor("Ordinary name", "https://example.invalid/live.mp3" if resolved else link,
                                stream_url_resolved=link if resolved else "")
    data = encode_orion_data(station)
    response = orion.get(ORION_STATION_PATH, params={"data": data})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert [s["streamUrl"] for s in response.json()["audio"]["streams"]] == [link]
    with app_db.SessionLocal() as db:
        row, state = recovery.state(db, DEVICE)
        assert state["phase"] == "CANCELLED" and state["generation"] != generation
        assert "descriptor" not in state and "station_id" not in state
        assert not db.query(MetadataState).count()
        record = db.query(RequestLog).one()
        diagnostics = repr((logs, record.body, record.path, record.host, row.value))
        assert TICKET not in diagnostics and data not in diagnostics
    asyncio.run(scenario.coordinator.run(DEVICE, generation))
    assert not scenario.calls
    # A fresh ordinary station selection still participates in opt-in recovery.
    scenario.contract()
    with app_db.SessionLocal() as db:
        assert recovery.state(db, DEVICE)[1]["phase"] == "ARMED"


@pytest.mark.parametrize("path", ["lab-stereo", "lab-notice", "dlna"])
@pytest.mark.parametrize("late_report", [True, False])
def test_legacy_ticket_never_creates_a_radio_transport(scenario, path, late_report):
    generation = scenario.arm()
    with app_db.SessionLocal() as db:
        row, state = recovery.state(db, DEVICE)
        state["descriptor"]["stream_url"] = (
            "http://192.0.2.10:1516/dlna/audio/2a796643-e25d-4612-9423-eab684846def/" + TICKET + "a" * 16
            if path == "dlna" else f"http://192.0.2.10:1516/{path}/{TICKET}.mp3"
        )
        state["attempts"] = [scenario.clock[0] - 15]
        if late_report:
            state["phase"] = "ARMED"
        row.value = json.dumps(state)
        db.commit()
    if late_report:
        assert scenario.report("STOP", "FINISH") is None
    else:
        asyncio.run(scenario.coordinator.run(DEVICE, generation))
    assert not scenario.calls
    with app_db.SessionLocal() as db:
        row, state = recovery.state(db, DEVICE)
        assert state["phase"] == "CANCELLED" and TICKET not in row.value
        assert state["attempts"] == [scenario.clock[0] - 15]


def test_finished_dlna_file_is_not_a_dropped_live_station(scenario):
    from basswiesn.app.models import Device
    from basswiesn.app.services.orion import station_contract_key

    generation = scenario.arm()
    callback = "http://192.0.2.10:18516/dlna/audio/2a796643-e25d-4612-9423-eab684846def/" + "f" * 64
    scenario.clock[0] = 11000
    selection = StationDescriptor("Normal title", callback, stream_url_resolved=callback)
    assert not recovery.is_lab_audio(callback)  # Normal metadata callbacks must remain available.
    with app_db.SessionLocal() as db:
        device = db.query(Device).one()
        recovery.observe_contract(db, scenario.request, device, selection)
        db.commit()
        for elapsed, event in [(0, "START"), (60, "TIMED"), (120, "TIMED"), (134, "STOP")]:
            scenario.clock[0] = 11000 + elapsed
            action = recovery.observe_report(db, scenario.request, device, station_contract_key(selection),
                {"eventType": event, "timeIntoTrack": elapsed, "reason": "FINISH" if event == "STOP" else ""})
            db.commit()
            assert action is None
        assert recovery.state(db, DEVICE)[1]["phase"] == "CANCELLED"
    asyncio.run(scenario.coordinator.run(DEVICE, generation))
    assert not scenario.calls


def test_lab_clip_cannot_skip_provider_hold(scenario, orion, monkeypatch):
    async def hold(*args):
        raise cloud.PlaybackSafetyGateError("volume not verified")

    monkeypatch.setattr(cloud, "wait_for_provider_release", hold)
    link = f"http://192.0.2.10:1516/lab-notice/{TICKET}.mp3"
    data = encode_orion_data(StationDescriptor("Notice", link))
    response = orion.get(ORION_STATION_PATH, params={"data": data})
    assert response.status_code == 503 and TICKET not in response.text
    assert not scenario.calls


def test_no_opt_in_no_recovery_state(scenario, orion):
    link = f"http://192.0.2.10:1516/lab-stereo/{TICKET}.mp3"
    data = encode_orion_data(StationDescriptor("Stereo", link))
    assert orion.get(ORION_STATION_PATH, params={"data": data}).status_code == 200
    with app_db.SessionLocal() as db:
        assert recovery.state(db, DEVICE)[0] is None
    assert not scenario.calls


def test_changed_recovery_session_blocks_ticket_without_replacing_new_owner(scenario, orion, monkeypatch):
    generation = scenario.arm()
    monkeypatch.setattr(recovery, "_compare_store", lambda *_: False)
    link = f"http://192.0.2.10:1516/lab-notice/{TICKET}.mp3"
    data = encode_orion_data(StationDescriptor("Notice", link))
    response = orion.get(ORION_STATION_PATH, params={"data": data})
    assert response.status_code == 503 and TICKET not in response.text
    with app_db.SessionLocal() as db:
        assert recovery.state(db, DEVICE)[1]["generation"] == generation
    assert not scenario.calls


def test_clip_cannot_be_combined_with_station_fallback(scenario, orion):
    link = f"http://192.0.2.10:1516/lab-stereo/{TICKET}.mp3"
    data = encode_orion_data(StationDescriptor("Stereo", link, stream_offer="another-station"))
    response = orion.get(ORION_STATION_PATH, params={"data": data})
    assert response.status_code == 403 and TICKET not in response.text
    assert not scenario.calls
