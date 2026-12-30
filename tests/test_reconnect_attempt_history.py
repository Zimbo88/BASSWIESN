"""A fresh provider contract is not the previous recovery attempt's result."""
from __future__ import annotations

import asyncio
from datetime import datetime
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, DeviceActionJournal
from basswiesn.app.routers.telemetry import router
from basswiesn.app.services import live_radio_reconnect as reconnect
from test_live_radio_reconnect_260 import scenario as scenario

pytestmark = pytest.mark.integration
RADIO = "RECONNECT-A"


def _read() -> dict:
    with app_db.SessionLocal() as db:
        return reconnect.preference(db, RADIO)


@pytest.mark.parametrize("event,result,review", [
    ("ok", "PLAYBACK_VERIFIED", False),
    ("lost_ack", "PLAYBACK_VERIFIED", False),
    ("volume", "READBACK_DIVERGED", True),
    ("timeout", "OUTCOME_UNKNOWN_AFTER_WRITE", True),
    ("cancel", "OUTCOME_UNKNOWN_AFTER_CANCELLATION", True),
])
def test_rearm_between_select_and_readback_keeps_independent_durable_evidence(scenario, event, result, review):
    generation = scenario.arm()
    successor = {}

    def after_write():
        scenario.contract()
        scenario.report("START", position=0)
        with app_db.SessionLocal() as db:
            successor.update(reconnect.state(db, RADIO)[1])
        assert successor["phase"] == "ARMED" and successor["generation"] != generation
        if event == "lost_ack":
            scenario.values["post_error_after_write"] = True
        elif event == "volume":
            scenario.values["volume"] += 1
        elif event == "timeout":
            scenario.values["broken"] = "/now_playing"
        elif event == "cancel":
            raise asyncio.CancelledError

    scenario.values["after_write"] = after_write
    if event == "cancel":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(scenario.coordinator.run(RADIO, generation))
    else:
        asyncio.run(scenario.coordinator.run(RADIO, generation))
    posted = list(scenario.calls)
    assert [item for item in posted if item[0] == "POST"] == [("POST", "/select")]
    # A worker with a fresh process-local registry must not publish a second,
    # contradictory result (nor trigger a second selection).
    worker = reconnect.LiveRadioReconnect(app_db.SessionLocal, client_factory=scenario.coordinator.client_factory)
    asyncio.run(worker.run(RADIO, generation))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        reply = client.get(f"/api/devices/{RADIO}/live-reconnect")
    assert reply.status_code == 200
    view = reply.json()
    assert view["state"] == "ARMED" and view["last_result"] == result
    attempt = view["last_attempt"]
    assert attempt["result"] == result
    assert attempt["manual_review_required"] is review
    assert attempt["current_session"] is False
    assert datetime.fromisoformat(attempt["finished_at"]).utcoffset().total_seconds() == 0
    assert not any(secret in reply.text for secret in (
        generation, successor["generation"], "example.invalid", "192.0.2.", "http://", "<nowPlaying",
    ))
    with app_db.SessionLocal() as db:
        assert reconnect.state(db, RADIO)[1] == successor
        action = db.query(DeviceActionJournal).filter_by(device_id=RADIO, job_id=generation,
                                                        action="live_radio_reconnect").one()
        assert action.result == result
        assert action.verified is (result == "PLAYBACK_VERIFIED")
        operation = json.loads(db.query(ConfigBackup).one().content)
        assert operation["manual_review_required"] is review
    assert scenario.calls == posted


def test_newer_cooldown_does_not_replace_previous_verified_attempt(scenario):
    assert _read()["last_attempt"] is None
    generation = scenario.arm()
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    view = _read()
    assert view["state"] == "FINISHED"
    assert view["last_attempt"]["current_session"] is True
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 60
    scenario.report("TIMED", position=60)
    assert scenario.report("STOP", "FINISH") is None
    cooldown = _read()
    assert cooldown["state"] == "CANCELLED" and cooldown["last_result"] == "COOLDOWN"
    assert cooldown["current_decision"] == "COOLDOWN"
    assert cooldown["last_attempt"] == {**view["last_attempt"], "current_session": False}
    with app_db.SessionLocal() as db:
        assert reconnect.preference(db, "UNRELATED")["last_attempt"] is None
        disabled = reconnect.save_preference(db, RADIO, False)
        assert disabled["enabled"] is False
        assert disabled["current_decision"] is None
        assert disabled["last_attempt"] == cooldown["last_attempt"]


def test_precondition_failure_is_not_an_attempt_to_reconnect(scenario):
    generation = scenario.arm()
    scenario.values["source"] = "STANDBY"
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    view = _read()
    assert view["last_result"] == "USER_STATE_OR_SOURCE_CHANGED"
    assert view["current_decision"] == view["last_result"]
    assert view["last_attempt"] is None
    assert not any(method == "POST" for method, _ in scenario.calls)


def test_late_previous_attempt_does_not_explain_a_new_sessions_cooldown(scenario):
    generation = scenario.arm()

    def new_session_stops():
        scenario.contract()
        scenario.report("START", position=0)
        scenario.clock[0] += 60
        scenario.report("TIMED", position=60)
        assert scenario.report("STOP", "FINISH") is None

    scenario.values["after_write"] = new_session_stops
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    view = _read()
    assert view["state"] == "CANCELLED" and view["current_decision"] == "COOLDOWN"
    assert view["last_attempt"]["current_session"] is False
    assert view["last_attempt"]["result"] == "PLAYBACK_VERIFIED"
    assert [item for item in scenario.calls if item[0] == "POST"] == [("POST", "/select")]


def test_duplicate_worker_cannot_close_a_claim_it_did_not_make(scenario):
    generation = scenario.arm()

    def competing_result():
        scenario.coordinator._result(RADIO, generation, "SESSION_CHANGED_OR_EXPIRED")
        observed = _read()
        assert observed["state"] == "ATTEMPTED" and observed["last_attempt"] is None

    scenario.values["after_write"] = competing_result
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    view = _read()
    assert view["state"] == "FINISHED" and view["last_result"] == "PLAYBACK_VERIFIED"
    assert view["last_attempt"]["current_session"]
    with app_db.SessionLocal() as db:
        assert db.query(DeviceActionJournal).filter_by(job_id=generation).count() == 1


def test_changed_backup_after_claim_does_not_hide_unconfirmed_attempt(scenario):
    generation = scenario.arm()

    def replace_before_readback():
        scenario.contract()
        with app_db.SessionLocal() as db:
            db.query(ConfigBackup).one().content = "replaced"
            db.commit()

    scenario.values["after_write"] = replace_before_readback
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    view = _read()
    assert view["state"] == "ARMED" and view["last_result"] == "OUTCOME_UNKNOWN_AFTER_WRITE"
    assert view["last_attempt"]["manual_review_required"] is True
    assert view["last_attempt"]["current_session"] is False
    with app_db.SessionLocal() as db:
        assert db.query(ConfigBackup).one().content == "replaced"
        assert not db.query(DeviceActionJournal).filter_by(job_id=generation).one().verified
    assert [item for item in scenario.calls if item[0] == "POST"] == [("POST", "/select")]


def test_shutdown_while_select_is_in_flight_preserves_unknown_and_blocks_replay(scenario, monkeypatch):
    generation = scenario.arm()
    worker = scenario.coordinator
    dispatched = asyncio.Event()

    async def hold_reply(self, path, body):
        scenario.calls.append(("POST", path))
        if dispatched.is_set():
            raise AssertionError("an uncertain dispatch was replayed")
        dispatched.set()
        await asyncio.Future()

    async def shutdown_during_write():
        worker.schedule(RADIO, generation)
        try:
            await asyncio.wait_for(dispatched.wait(), timeout=5)
        finally:
            await worker.shutdown()
        assert not worker.tasks

    monkeypatch.setattr(worker.client_factory, "post_xml", hold_reply)
    asyncio.run(shutdown_during_write())
    restarted = reconnect.LiveRadioReconnect(
        app_db.SessionLocal, client_factory=worker.client_factory, probe=worker.probe,
    )
    asyncio.run(restarted.run(RADIO, generation))
    assert [item for item in scenario.calls if item[0] == "POST"] == [("POST", "/select")]
    assert _read()["last_attempt"]["result"] == "OUTCOME_UNKNOWN_AFTER_CANCELLATION"
    with app_db.SessionLocal() as db:
        evidence = json.loads(db.query(ConfigBackup).one().content)
        assert evidence["write_transport_outcome"] == "IN_FLIGHT"
        assert evidence["manual_review_required"] is True
        assert not db.query(DeviceActionJournal).filter_by(job_id=generation).one().verified


def test_physical_standby_during_readback_stops_polling_and_never_resumes_again(scenario):
    generation = scenario.arm()
    scenario.values["play_after_read"] = 2
    scenario.values["pending_readback"] = lambda _: (
        '<nowPlaying source="STANDBY"><playStatus>STOP_STATE</playStatus></nowPlaying>'
    )
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    assert scenario.values["after_write_reads"] == 1
    assert [item for item in scenario.calls if item[0] == "POST"] == [("POST", "/select")]
    attempt = _read()["last_attempt"]
    assert attempt["result"] == "USER_STANDBY"
    assert attempt["manual_review_required"] is False
    with app_db.SessionLocal() as db:
        assert not db.query(DeviceActionJournal).filter_by(job_id=generation).one().verified
