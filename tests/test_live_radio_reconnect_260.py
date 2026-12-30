"""All targets, DNS, media probes and writes are mocks; no hardware contacts."""
import asyncio
import json
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.models.core import Setting
from basswiesn.app.services import live_radio_reconnect as recovery
from basswiesn.app.services.orion import StationDescriptor, station_contract_key
from test_maintenance_reboot_safety import info, BUILD


@pytest.fixture
def scenario(monkeypatch):
    clock = [10000.0]
    calls = []
    values = {"source": "INVALID_SOURCE", "zone": "<zone />", "identity": "RECONNECT-A",
              "volume": 17, "written": None, "broken": None, "post_error": False,
              "probe_valid": True, "change_during_probe": None, "firmware": BUILD,
              "account": "", "muted": False, "presets": "<presets/>", "after_write": lambda: None,
              "play_after_read": 1, "after_write_reads": 0, "post_error_after_write": False,
              "pending_readback": None}
    request = SimpleNamespace(client=SimpleNamespace(host="192.0.2.42"), headers={"host": "192.0.2.10:1329"})
    descriptor = StationDescriptor("Example Live", "https://stream.example.invalid/live.mp3",
                                   stream_url_resolved="https://old.example.invalid/expired.mp3")
    monkeypatch.setattr(recovery.time, "time", lambda: clock[0])
    monkeypatch.setattr(recovery, "DELAY_SECONDS", 0)
    monkeypatch.setattr(recovery, "validate_outbound_http_url", lambda *a, **k: SimpleNamespace(ok=True))

    async def no_sleep(_):
        pass
    monkeypatch.setattr(recovery.asyncio, "sleep", no_sleep)

    with app_db.SessionLocal() as db:
        db.add(Device(device_id="RECONNECT-A", ip_address="192.0.2.42", name="Example Radio", reachable=True,
                      model="SoundTouch 30", firmware=BUILD, info_xml=info("RECONNECT-A")))
        db.commit()

    def contract():
        with app_db.SessionLocal() as db:
            device = db.query(Device).one()
            recovery.observe_contract(db, request, device, descriptor)
            db.commit()

    def report(event, reason=None, position=64):
        with app_db.SessionLocal() as db:
            device = db.query(Device).one()
            generation = recovery.observe_report(db, request, device, station_contract_key(descriptor),
                                                  {"eventType": event, "reason": reason, "timeIntoTrack": position})
            db.commit()
            return generation

    def arm():
        with app_db.SessionLocal() as db:
            recovery.save_preference(db, "RECONNECT-A", True)
        contract()
        report("START", position=0)
        clock[0] += 60
        report("TIMED", position=60)
        clock[0] += 4
        return report("STOP", "FINISH")

    class Radio:
        def __init__(self, ip, **kwargs):
            assert ip == "192.0.2.42"

        async def get_xml(self, path):
            calls.append(("GET", path))
            if path == values["broken"]:
                raise TimeoutError()
            if path == "/info":
                return info(values["identity"], values["firmware"])
            assert calls[-2] == ("GET", "/info")
            if path == "/now_playing":
                if values["written"]:
                    values["after_write_reads"] += 1
                    if values["after_write_reads"] < values["play_after_read"]:
                        if values["pending_readback"]:
                            return values["pending_readback"](values["written"])
                        return '<nowPlaying source="INVALID_SOURCE"><playStatus>STOP_STATE</playStatus></nowPlaying>'
                    content = ET.fromstring(values["written"])
                    content.set("sourceAccount", values["account"])
                    return '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus>' + ET.tostring(content, encoding="unicode") + '</nowPlaying>'
                return (f'<nowPlaying source="{values["source"]}">{values.get("restriction", "")}'
                        '<playStatus>STOP_STATE</playStatus></nowPlaying>')
            return {"/volume": f'<volume><actualvolume>{values["volume"]}</actualvolume><muteenabled>{str(values["muted"]).lower()}</muteenabled></volume>',
                    "/getZone": values["zone"], "/presets": values["presets"],
                    "/sources": '<sources><sourceItem source="LOCAL_INTERNET_RADIO" status="READY"/></sources>'}[path]

        async def post_xml(self, path, body):
            assert path == "/select"
            assert calls[-1] == ("GET", "/info")
            with app_db.SessionLocal() as db:
                assert db.query(ConfigBackup).count() == 1
                backup = json.loads(db.query(ConfigBackup).one().content)
                assert len(backup["sha256"]) == 6
                assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "ATTEMPTED"
            calls.append(("POST", path))
            if values["post_error"]:
                raise TimeoutError()
            values["written"] = body
            values["after_write"]()
            if values["post_error_after_write"]:
                raise TimeoutError()
            return "<status>OK</status>"

    async def probe(url):
        calls.append(("PROBE", "original"))
        assert url == descriptor.stream_url  # not the expired resolved URL
        if values["change_during_probe"]:
            values["change_during_probe"]()
        return {"status": "VALID" if values["probe_valid"] else "BROKEN", "reachable": values["probe_valid"],
                "resolved_url": "https://new.example.invalid/live.mp3"}

    coordinator = recovery.LiveRadioReconnect(app_db.SessionLocal, client_factory=Radio, probe=probe)
    return SimpleNamespace(clock=clock, calls=calls, values=values, request=request,
                           arm=arm, contract=contract, report=report, coordinator=coordinator)


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("marker", [
    "<inactivityTimeoutExpired/>", "<userAccountSuspended/>", "<inactivityTimeoutExpired>?</inactivityTimeoutExpired>",
])
def test_restriction_overrides_finish_even_during_stream_probe(scenario, when, marker):
    generation = scenario.arm()
    if when == "before":
        scenario.values["restriction"] = marker
    else:
        scenario.values["change_during_probe"] = lambda: scenario.values.update(restriction=marker)
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert not any(c[0] == "POST" for c in scenario.calls)
    assert (("PROBE", "original") in scenario.calls) == (when == "during")


def test_disabled_by_default_no_registration_or_task(scenario):
    scenario.contract()
    assert scenario.report("STOP", "FINISH") is None
    with app_db.SessionLocal() as db:
        assert not recovery.preference(db, "RECONNECT-A")["enabled"]
        assert recovery.state(db, "RECONNECT-A")[0] is None
    assert scenario.calls == []


@pytest.mark.parametrize("change", ["firmware", "volume", "mute", "presets"])
def test_reconnect_rejects_changed_start_after_provider_probe(scenario, change):
    generation = scenario.arm()
    def mutate():
        values = {"firmware": "27.99.0", "volume": 18, "mute": True, "presets": '<presets><preset id="1"/></presets>'}
        scenario.values["muted" if change == "mute" else change] = values[change]
    scenario.values["change_during_probe"] = mutate
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert not any(c[0] == "POST" for c in scenario.calls)


@pytest.mark.parametrize("change", ["account", "muted", "presets", "zone"])
def test_reconnect_wrong_content_or_side_effect_is_not_verified(scenario, change):
    generation = scenario.arm()
    def mutate():
        scenario.values[change] = {"account": "other", "muted": True,
                                   "presets": '<presets><preset id="1"/></presets>',
                                   "zone": '<zone master="OTHER"/>'}[change]
    scenario.values["after_write"] = mutate
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert [c for c in scenario.calls if c[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] != "PLAYBACK_VERIFIED"


def test_confirmed_finish_single_select_and_readback_preserves_volume(scenario):
    generation = scenario.arm()
    assert generation
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert [c for c in scenario.calls if c[0] == "POST"] == [("POST", "/select")]
    assert ET.fromstring(scenario.values["written"]).get("sourceAccount") == ""
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == "PLAYBACK_VERIFIED"
        backup = json.loads(db.query(ConfigBackup).one().content)
        assert backup["readback_result"] == "PLAYBACK_VERIFIED"
        assert backup["operation_phase"] == "READBACK_COMPLETE"
        assert backup["write_may_have_occurred"] is True
        assert backup["manual_review_required"] is False
        assert set(backup["after_sha256"]) == {"/now_playing", "/volume", "/getZone", "/presets"}
        from hashlib import sha256
        assert all(sha256(xml.encode()).hexdigest() == backup["after_sha256"][path]
                   for path, xml in backup["after_http"].items())


def test_confirmed_finish_observes_full_source_ack_window_without_second_select(scenario):
    """A late but valid activation is observed, never forced by another POST."""

    generation = scenario.arm()
    scenario.values["play_after_read"] = recovery.READBACK_ATTEMPTS

    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))

    assert scenario.values["after_write_reads"] == recovery.READBACK_ATTEMPTS
    assert [call for call in scenario.calls if call[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == "PLAYBACK_VERIFIED"


@pytest.mark.parametrize("missing_field", ["content", "play_status"])
@pytest.mark.parametrize("settles", [True, False])
def test_partial_local_radio_readback_requires_exact_playing_state(scenario, missing_field, settles):
    generation = scenario.arm()
    scenario.values["play_after_read"] = recovery.READBACK_ATTEMPTS + int(not settles)

    def incomplete(selection):
        if missing_field == "content":
            return '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus></nowPlaying>'
        return f'<nowPlaying source="LOCAL_INTERNET_RADIO">{selection}</nowPlaying>'

    scenario.values["pending_readback"] = incomplete

    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))

    assert scenario.values["after_write_reads"] == recovery.READBACK_ATTEMPTS
    assert [call for call in scenario.calls if call[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        result = recovery.preference(db, "RECONNECT-A")["last_result"]
        backup = json.loads(db.query(ConfigBackup).one().content)
        assert (result == "PLAYBACK_VERIFIED") is settles
        assert backup["manual_review_required"] is not settles


def test_stale_worker_progress_cannot_overwrite_a_pending_claim(scenario):
    with app_db.SessionLocal() as db:
        recovery.save_preference(db, "RECONNECT-A", True)
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 60
    scenario.report("TIMED", position=60)
    with app_db.SessionLocal() as stale_db:
        stale_row, stale_value = recovery.state(stale_db, "RECONNECT-A")
        scenario.clock[0] += 4
        generation = scenario.report("STOP", "FINISH")
        assert generation
        stale_value.update(position=64, progress_at=scenario.clock[0])
        assert not recovery._compare_store(stale_db, stale_row, stale_value)
        stale_db.commit()
    with app_db.SessionLocal() as db:
        value = recovery.state(db, "RECONNECT-A")[1]
        assert value["phase"] == "PENDING"
        assert value["generation"] == generation


def test_stale_worker_result_cannot_overwrite_a_new_generation(scenario):
    old_generation = scenario.arm()
    scenario.coordinator._result("RECONNECT-A", old_generation, "PLAYBACK_VERIFIED")
    scenario.contract()
    with app_db.SessionLocal() as db:
        before = recovery.state(db, "RECONNECT-A")[1]

    scenario.coordinator._result(
        "RECONNECT-A",
        old_generation,
        "SESSION_CHANGED_OR_EXPIRED",
    )

    with app_db.SessionLocal() as db:
        after = recovery.state(db, "RECONNECT-A")[1]
    assert after == before
    assert after["generation"] != old_generation
    assert after["last_result"] == "PLAYBACK_VERIFIED"


@pytest.mark.parametrize("source", ["STANDBY", "AIRPLAY", "BLUETOOTH", "LOCAL_INTERNET_RADIO", ""])
def test_never_wake_standby_or_replace_another_state(scenario, source):
    generation = scenario.arm()
    scenario.values["source"] = source
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert not any(c[0] == "POST" for c in scenario.calls)


@pytest.mark.parametrize("case", ["identity", "zone", "backup", "volume", "probe", "expired", "disabled", "new_session"])
def test_fail_closed_before_write(scenario, case):
    generation = scenario.arm()
    if case == "identity": scenario.values["identity"] = "OTHER"
    elif case == "zone": scenario.values["zone"] = '<zone master="OTHER" />'
    elif case == "backup": scenario.values["broken"] = "/presets"
    elif case == "volume": scenario.values["volume"] = -1
    elif case == "probe": scenario.values["probe_valid"] = False
    elif case == "expired": scenario.clock[0] += 91
    elif case == "disabled":
        with app_db.SessionLocal() as db:
            recovery.save_preference(db, "RECONNECT-A", False)
    elif case == "new_session": scenario.contract()
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert not any(c[0] == "POST" for c in scenario.calls)
    if case == "identity": assert scenario.calls == [("GET", "/info")]


def test_user_stop_during_probe_wins(scenario):
    generation = scenario.arm()
    def stop():
        with app_db.SessionLocal() as db:
            recovery.cancel(db, "RECONNECT-A")
            db.commit()
    scenario.values["change_during_probe"] = stop
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert not any(c[0] == "POST" for c in scenario.calls)


def test_timeout_after_post_is_never_retried(scenario):
    generation = scenario.arm()
    scenario.values["post_error"] = True
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert [c for c in scenario.calls if c[0] == "POST"] == [("POST", "/select")]


def test_lost_post_response_is_reconciled_by_actual_playback_readback(scenario):
    generation = scenario.arm()
    scenario.values["post_error_after_write"] = True

    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))

    assert [call for call in scenario.calls if call[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == "PLAYBACK_VERIFIED"
        backup = json.loads(db.query(ConfigBackup).one().content)
        assert backup["readback_result"] == "PLAYBACK_VERIFIED"
        assert backup["write_transport_outcome"] == "RESPONSE_LOST"


def test_cancel_after_select_claim_persists_unknown_outcome(scenario):
    generation = scenario.arm()

    def cancel_after_transport_started():
        raise asyncio.CancelledError()

    scenario.values["after_write"] = cancel_after_transport_started
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))

    assert [call for call in scenario.calls if call[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == (
            "OUTCOME_UNKNOWN_AFTER_CANCELLATION"
        )
        backup = json.loads(db.query(ConfigBackup).one().content)
        assert backup["operation_phase"] == "OUTCOME_UNKNOWN_AFTER_WRITE_CLAIM"
        assert backup["readback_result"] == "OUTCOME_UNKNOWN"
        assert backup["write_transport_outcome"] == "IN_FLIGHT"
        assert backup["write_may_have_occurred"] is True
        assert backup["manual_review_required"] is True
        assert backup["failure_type"] == "CancelledError"


def test_readback_failure_after_ack_persists_unknown_without_replay(scenario):
    generation = scenario.arm()
    scenario.values["after_write"] = lambda: scenario.values.update(
        broken="/now_playing"
    )

    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))

    assert [call for call in scenario.calls if call[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == (
            "OUTCOME_UNKNOWN_AFTER_WRITE"
        )
        backup = json.loads(db.query(ConfigBackup).one().content)
        assert backup["operation_phase"] == "OUTCOME_UNKNOWN_AFTER_WRITE_CLAIM"
        assert backup["readback_result"] == "OUTCOME_UNKNOWN"
        assert backup["write_transport_outcome"] == "ACKNOWLEDGED"
        assert backup["write_may_have_occurred"] is True
        assert backup["manual_review_required"] is True
        assert backup["failure_type"] == "TimeoutError"


def test_duplicate_finish_and_frozen_timed_reports_do_not_rearm(scenario):
    assert scenario.arm()
    assert scenario.report("STOP", "FINISH") is None
    assert scenario.report("TIMED") is None
    assert scenario.report("STOP", "FINISH") is None


def test_spoofed_device_header_is_not_native_peer(scenario):
    scenario.request.client.host = "192.0.2.99"
    assert scenario.arm() is None
    assert scenario.calls == []


def test_stale_replayed_finish_after_new_selection_rejected(scenario):
    scenario.arm()
    scenario.contract()
    scenario.clock[0] += 1
    scenario.report("TIMED", position=0)
    assert scenario.report("STOP", "FINISH", position=21604) is None


def _system_pause(scenario):
    with app_db.SessionLocal() as db:
        recovery.save_preference(db, "RECONNECT-A", True)
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 5490
    scenario.report("TIMED", position=5487)
    scenario.clock[0] += 11
    assert scenario.report("STOP", "SYSTEM_PAUSE", position=5495) is None


def test_buffer_underflow_preserves_later_single_reconnect(scenario):
    # Replay the two native reports; the radio resumed without a new contract.
    _system_pause(scenario)
    scenario.clock[0] += 23
    assert scenario.report("START", "BUFFER_UNDERFLOW", position=5496) is None
    scenario.clock[0] += 6
    assert scenario.report("TIMED", position=5502) is None
    assert not scenario.calls
    scenario.clock[0] += 4
    generation = scenario.report("STOP", "FINISH", position=5506)
    assert generation
    assert scenario.report("STOP", "FINISH", position=5506) is None
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert [c for c in scenario.calls if c[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == "PLAYBACK_VERIFIED"


@pytest.mark.parametrize("event,reason,position,delay", [
    ("STOP", "USER_STOP", 5495, 1),
    ("STOP", "FINISH", 5495, 1),
    ("PAUSE", None, 5495, 1),
    ("START", "USER_SELECT_PLAYABLE", 5496, 2),
    ("START", "BUFFER_UNDERFLOW", 0, 2),
    ("START", "BUFFER_UNDERFLOW", 5550, 2),
    ("START", "BUFFER_UNDERFLOW", 5496, recovery.FRESH_SECONDS + 1),
    ("TIMED", None, 5496, 6),
])
def test_ambiguous_buffer_resume_cannot_revive_session(scenario, event, reason, position, delay):
    _system_pause(scenario)
    scenario.clock[0] += delay
    assert scenario.report(event, reason, position=position) is None
    scenario.report("START", "BUFFER_UNDERFLOW", position=5496)
    scenario.clock[0] += 6
    scenario.report("TIMED", position=5502)
    assert scenario.report("STOP", "FINISH", position=5505) is None
    with app_db.SessionLocal() as db:
        assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "CANCELLED"
    assert not scenario.calls


@pytest.mark.parametrize("interruption", [
    "no_progress", "frozen", "stale", "jump", "user_stop", "manual_cancel", "new_contract",
])
def test_buffer_start_alone_never_authorizes_reconnect(scenario, interruption):
    _system_pause(scenario)
    scenario.clock[0] += 23
    scenario.report("START", "BUFFER_UNDERFLOW", position=5496)
    if interruption == "manual_cancel":
        with app_db.SessionLocal() as db:
            recovery.cancel(db, "RECONNECT-A")
            db.commit()
    elif interruption == "user_stop":
        scenario.report("STOP", "USER_STOP", position=5496)
    elif interruption == "new_contract":
        scenario.contract()
    scenario.clock[0] += 31 if interruption == "stale" else 6
    if interruption != "no_progress":
        position = {"frozen": 5496, "jump": 5550}.get(interruption, 5502)
        scenario.report("TIMED", position=position)
    assert scenario.report("STOP", "FINISH", position=5551) is None
    assert not scenario.calls


def test_no_recovery_after_explicit_report_stop(scenario):
    scenario.arm()
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 60
    scenario.report("TIMED", position=60)
    scenario.report("STOP", "USER")
    assert scenario.report("STOP", "FINISH") is None


def test_previous_session_stop_after_new_contract_does_not_cancel_new_session(scenario):
    with app_db.SessionLocal() as db:
        recovery.save_preference(db, "RECONNECT-A", True)
    scenario.contract()
    # Native ordering observed when the same preset is selected again:
    # new contract, terminal report for the old session, then new START.
    assert scenario.report("STOP", "USER_STOP", position=392) is None
    with app_db.SessionLocal() as db:
        assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "ARMED"
    scenario.clock[0] += 2
    assert scenario.report("START", position=0) is None
    scenario.clock[0] += 6
    assert scenario.report("TIMED", position=5) is None
    with app_db.SessionLocal() as db:
        state = recovery.state(db, "RECONNECT-A")[1]
        assert state["phase"] == "ARMED"
        assert state["position"] == 5


def test_cooldown_persists_across_new_provider_session(scenario):
    generation = scenario.arm()
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 60
    scenario.report("TIMED", position=60)
    assert scenario.report("STOP", "FINISH") is None
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == "COOLDOWN"


@pytest.mark.parametrize("case", ["safe_mode", "protected_ip", "protected_id", "ip_moved"])
def test_policy_and_protection_deny_before_any_transport(scenario, case):
    generation = scenario.arm()
    with app_db.SessionLocal() as db:
        device = db.query(Device).one()
        if case == "safe_mode": device.safe_mode = "always"
        elif case == "protected_ip": device.ip_address = "192.168.50.25"
        elif case == "protected_id":
            db.add(Setting(key="protected_device_ids", value="RECONNECT-A"))
        elif case == "ip_moved": device.ip_address = "192.0.2.43"
        db.commit()
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert scenario.calls == []


def test_zone_join_during_probe_blocks_write(scenario):
    generation = scenario.arm()
    scenario.values["change_during_probe"] = lambda: scenario.values.update(zone='<zone master="OTHER" />')
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert not any(c[0] == "POST" for c in scenario.calls)


def test_bounded_attempt_budget_persists(scenario):
    scenario.arm()
    scenario.contract()
    scenario.report("START", position=0)
    with app_db.SessionLocal() as db:
        row, value = recovery.state(db, "RECONNECT-A")
        value["attempts"] = [scenario.clock[0] - 1000, scenario.clock[0] - 800, scenario.clock[0] - 600]
        row.value = json.dumps(value)
        db.commit()
    scenario.clock[0] += 60
    scenario.report("TIMED", position=60)
    assert scenario.report("STOP", "FINISH") is None


def test_backup_commit_failure_prevents_select(scenario, monkeypatch):
    generation = scenario.arm()
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    from sqlalchemy.exc import OperationalError
    def fail_backup(session, context, instances):
        if any(isinstance(item, ConfigBackup) for item in session.new):
            raise OperationalError("backup", {}, Exception("storage unavailable"))
    event.listen(Session, "before_flush", fail_backup)
    try:
        asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    finally:
        event.remove(Session, "before_flush", fail_backup)
    assert not any(c[0] == "POST" for c in scenario.calls)


def test_opt_in_api_is_db_only_strict_and_never_starts_playback(scenario):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from basswiesn.app.routers.telemetry import router
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        url = "/api/devices/RECONNECT-A/live-reconnect"
        assert client.get(url).json()["enabled"] is False
        assert client.put(url, json={"enabled": "false"}).status_code == 422
        assert client.put(url, json={"enabled": True, "volume": 30}).status_code == 422
        assert client.put(url, json={"enabled": True}).json()["enabled"] is True
        assert client.get(url).json()["state"] == "IDLE"
        assert client.put(url, json={"enabled": False}).json()["enabled"] is False
    assert scenario.calls == []


@pytest.mark.parametrize("buffer_gap", [False, True])
def test_cloud_contract_and_finish_schedule_only_after_commit(scenario, monkeypatch, buffer_gap):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from basswiesn.app.routers import cloud
    from basswiesn.app.services.orion import encode_orion_data
    app = FastAPI()
    app.include_router(cloud.router)
    scheduled = []
    def schedule(device_id, generation):
        with app_db.SessionLocal() as db:
            assert recovery.state(db, device_id)[1]["phase"] == "PENDING"
        scheduled.append(generation)
    app.state.live_radio_reconnect = SimpleNamespace(schedule=schedule)
    with app_db.SessionLocal() as db:
        recovery.save_preference(db, "RECONNECT-A", True)
    descriptor = StationDescriptor("Example Live", "https://stream.example.invalid/live.mp3")
    with TestClient(app, client=("192.0.2.42", 1234), base_url="http://192.0.2.10:1329") as client:
        assert client.get("/core02/svc-bmx-adapter-orion/prod/orion/station", params={"data": encode_orion_data(descriptor)}).status_code == 200
        url = "/bmx/orion/reporting/station/" + station_contract_key(descriptor)
        assert client.post(url, json={"eventType": "START", "timeIntoTrack": 0}).status_code == 200
        scenario.clock[0] += 60
        assert client.post(url, json={"eventType": "TIMED", "timeIntoTrack": 60}).status_code == 200
        if buffer_gap:
            scenario.clock[0] += 1
            assert client.post(url, json={"eventType": "STOP", "reason": "SYSTEM_PAUSE", "timeIntoTrack": 61}).status_code == 200
            scenario.clock[0] += 23
            assert client.post(url, json={"eventType": "START", "reason": "BUFFER_UNDERFLOW", "timeIntoTrack": 62}).status_code == 200
            scenario.clock[0] += 1
            assert client.post(url, json={"eventType": "TIMED", "timeIntoTrack": 63}).status_code == 200
        assert not scheduled
        scenario.clock[0] += 4
        assert client.post(url, json={"eventType": "STOP", "reason": "FINISH", "timeIntoTrack": 64}).status_code == 200
        assert client.post(url, json={"eventType": "STOP", "reason": "FINISH", "timeIntoTrack": 64}).status_code == 200
    assert len(scheduled) == 1
    assert scenario.calls == []


def test_explicit_transport_key_invalidates_pending_job_before_send(scenario, monkeypatch):
    import httpx
    from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
    scenario.arm()
    def transport(request):
        with app_db.SessionLocal() as db:
            assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "CANCELLED"
        return httpx.Response(200, text="<status>OK</status>")
    async def command():
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            radio = SoundTouchClient("192.0.2.42", device_id="RECONNECT-A", http_client=http, trigger="remote")
            await radio.post_xml("/key", '<key state="press" sender="Gabbo">STOP</key>')
    asyncio.run(command())


def test_key_release_completes_press_without_cancelling_fresh_contract(scenario):
    """A preset contract may arrive between key press and key release."""
    import httpx
    from basswiesn.app.adapters.soundtouch_client import SoundTouchClient

    with app_db.SessionLocal() as db:
        recovery.save_preference(db, "RECONNECT-A", True)
    scenario.contract()

    def transport(_request):
        return httpx.Response(200, text="<status>/key</status>")

    async def replay():
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            radio = SoundTouchClient(
                "192.0.2.42", device_id="RECONNECT-A", http_client=http, trigger="remote"
            )
            await radio.post_xml("/key", '<key state="press" sender="Gabbo">PRESET_3</key>')
            with app_db.SessionLocal() as db:
                assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "CANCELLED"
            scenario.contract()
            scenario.report("STOP", "USER_STOP", position=248)
            await radio.post_xml("/key", '<key state="release" sender="Gabbo">PRESET_3</key>')
            with app_db.SessionLocal() as db:
                assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "ARMED"
            scenario.report("START", position=0)
            scenario.clock[0] += 6
            scenario.report("TIMED", position=5)
            with app_db.SessionLocal() as db:
                assert recovery.state(db, "RECONNECT-A")[1]["position"] == 5
            await radio.post_xml("/key", '<key state="press" sender="Gabbo">STOP</key>')

    asyncio.run(replay())
    with app_db.SessionLocal() as db:
        assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "CANCELLED"


@pytest.mark.parametrize("key_xml", [
    "<broken", '<key state="unexpected">PLAY</key>', '<command state="release">PLAY</command>',
    '<key state="release">UNKNOWN</key>', '<key state="release"><nested/></key>',
    '<key state="release"/>',
])
def test_only_a_well_formed_known_key_release_preserves_generation(key_xml):
    from basswiesn.app.adapters.soundtouch_client import _supersedes_live_reconnect
    assert _supersedes_live_reconnect("/key", key_xml)


@pytest.mark.parametrize("case", ["moved", "reused", "duplicated", "ip_only_ambiguous"])
def test_stale_or_ambiguous_endpoint_does_not_cancel_or_send(scenario, case):
    import httpx
    from fastapi import HTTPException
    from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
    from basswiesn.app.core.errors import UnsafeActionBlocked

    generation = scenario.arm()
    with app_db.SessionLocal() as db:
        if case in {"moved", "reused"}:
            db.query(Device).one().ip_address = "192.0.2.44"
        if case != "moved":
            db.add(Device(device_id="RECONNECT-B", ip_address="192.0.2.42"))
        db.commit()
    async def command():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected write"))) as http:
            radio = SoundTouchClient("192.0.2.42", device_id="" if case == "ip_only_ambiguous" else "RECONNECT-A",
                                     http_client=http)
            await radio.post_xml("/key", '<key state="press">STOP</key>')
    # The existing protection guard detects a moved stable ID even earlier.
    with pytest.raises(HTTPException if case in {"moved", "reused"} else UnsafeActionBlocked):
        asyncio.run(command())
    with app_db.SessionLocal() as db:
        assert recovery.state(db, "RECONNECT-A")[1]["generation"] == generation
        assert recovery.state(db, "RECONNECT-B")[0] is None


@pytest.mark.parametrize("bad_zone", [
    '<zone deviceID="OTHER"/>', '<!DOCTYPE zone><zone/>', "<zone>" + " " * 131072 + "</zone>",
])
def test_invalid_backup_xml_is_rejected_before_probe_or_select(scenario, bad_zone):
    generation = scenario.arm()
    scenario.values["zone"] = bad_zone
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert {method for method, _ in scenario.calls} == {"GET"}


@pytest.mark.parametrize("key,send", [("PLAY", False), ("STOP", True)])
def test_cancellation_storage_failure_only_allows_explicit_identified_stop(scenario, monkeypatch, key, send):
    import httpx
    from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
    from basswiesn.app.core.errors import UnsafeActionBlocked

    scenario.arm()
    def unavailable(*_):
        raise RuntimeError("storage unavailable")
    monkeypatch.setattr(recovery.ledger, "cancel", unavailable)
    writes = []
    def mock_transport(request):
        writes.append(request.url.path)
        return httpx.Response(200, text="<status/>")
    async def command():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock_transport)) as http:
            await SoundTouchClient("192.0.2.42", device_id="RECONNECT-A", http_client=http).post_xml(
                "/key", f'<key state="press">{key}</key>'
            )
    if send:
        asyncio.run(command())
    else:
        with pytest.raises(UnsafeActionBlocked):
            asyncio.run(command())
    assert writes == (["/key"] if send else [])


def test_ip_only_command_resolves_protected_identity_before_write(scenario):
    import httpx
    from fastapi import HTTPException
    from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
    scenario.arm()
    with app_db.SessionLocal() as db:
        db.add(Setting(key="protected_device_ids", value="RECONNECT-A"))
        db.commit()
    async def command():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("protected write"))) as http:
            await SoundTouchClient("192.0.2.42", http_client=http).post_xml("/key", '<key state="press">STOP</key>')
    with pytest.raises(HTTPException) as exc:
        asyncio.run(command())
    assert exc.value.status_code == 403
    with app_db.SessionLocal() as db:
        assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "PENDING"


@pytest.mark.parametrize("legacy", [False, True])
def test_unbound_timed_reports_cannot_establish_a_generation(scenario, legacy):
    scenario.arm()
    scenario.contract()
    if legacy:
        with app_db.SessionLocal() as db:
            row, value = recovery.state(db, "RECONNECT-A")
            value.update(position=3, progress_at=scenario.clock[0])
            row.value = json.dumps(value)
            db.commit()
    scenario.clock[0] += 60
    scenario.report("TIMED", position=60)
    scenario.clock[0] += 4
    assert scenario.report("STOP", "FINISH", position=64) is None
    with app_db.SessionLocal() as db:
        assert not recovery.state(db, "RECONNECT-A")[1].get("advanced")


def test_six_hours_alone_is_not_a_timer_and_one_natural_finish_selects_once(scenario):
    """Replay only the decisive native counters, not a six-hour wall-clock sleep."""
    with app_db.SessionLocal() as db:
        recovery.save_preference(db, "RECONNECT-A", True)
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 21_603
    assert scenario.report("TIMED", position=21_603) is None
    assert not scenario.calls
    scenario.clock[0] += 1
    generation = scenario.report("STOP", "FINISH", position=21_604)
    assert generation and scenario.report("STOP", "FINISH", position=21_604) is None
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert [call for call in scenario.calls if call[0] == "POST"] == [("POST", "/select")]
    with app_db.SessionLocal() as db:
        assert recovery.preference(db, "RECONNECT-A")["last_result"] == "PLAYBACK_VERIFIED"


@pytest.mark.parametrize("when", ["before_start", "after_start", "pending", "pause_before_start"])
def test_ambiguous_stop_cancels_recovery(scenario, when):
    generation = scenario.arm()
    if when != "pending":
        scenario.contract()
        if when == "after_start":
            scenario.report("START", position=0)
    scenario.report("PAUSE" if when == "pause_before_start" else "STOP",
                    "USER_STOP", position=0 if when == "before_start" else 64)
    with app_db.SessionLocal() as db:
        assert recovery.state(db, "RECONNECT-A")[1]["phase"] == "CANCELLED"
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert not scenario.calls


def test_duplicate_jobs_keep_the_identity_bound_read_sequence_and_a_single_post(scenario):
    generation = scenario.arm()
    worker = scenario.coordinator

    async def deliver_twice():
        worker.schedule("RECONNECT-A", generation)
        worker.schedule("RECONNECT-A", generation)
        assert len(worker.tasks) == 1
        await asyncio.gather(*worker.tasks.values())
        assert not worker.tasks

    asyncio.run(deliver_twice())
    info_read = ("GET", "/info")

    def guarded(*paths):
        return [call for path in paths for call in (info_read, ("GET", path))]

    assert scenario.calls == [
        info_read, *guarded("/now_playing", "/getZone", "/volume", "/presets", "/sources"),
        ("PROBE", "original"),
        info_read, *guarded("/now_playing", "/volume", "/getZone", "/presets", "/sources"),
        info_read, ("POST", "/select"),
        *guarded("/now_playing", "/volume", "/getZone", "/presets"),
    ]


@pytest.mark.parametrize("phase,change", [
    ("PENDING", "path"), ("PENDING", "content"),
    ("ATTEMPTED", "path"), ("ATTEMPTED", "content"), ("ATTEMPTED", "cancel"),
])
def test_changed_backup_or_intent_during_last_identity_read_never_dispatches(
    scenario, monkeypatch, phase, change,
):
    generation = scenario.arm()
    radio = scenario.coordinator.client_factory
    get_xml = radio.get_xml
    dispatches = []
    changed = []

    async def record_dispatch(self, path, body):
        # Record invocation before any mocked backup assertions: production
        # treats exceptions after dispatch as lost replies, never as no write.
        dispatches.append(path)
        raise TimeoutError

    async def intercept(self, path):
        xml = await get_xml(self, path)
        if path == "/info" and not changed:
            with app_db.SessionLocal() as db:
                backup = db.query(ConfigBackup).one_or_none()
                if backup is not None and recovery.state(db, "RECONNECT-A")[1]["phase"] == phase:
                    if change == "path":
                        backup.path = "live_radio_reconnect/another-generation"
                    elif change == "content":
                        backup.content = "{}"
                    else:
                        recovery.cancel(db, "RECONNECT-A")
                    db.commit()
                    changed.append(backup.id)
        return xml

    monkeypatch.setattr(radio, "get_xml", intercept)
    monkeypatch.setattr(radio, "post_xml", record_dispatch)
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert len(changed) == 1
    assert dispatches == []
    with app_db.SessionLocal() as db:
        state = recovery.preference(db, "RECONNECT-A")
        assert state["last_result"] != "PLAYBACK_VERIFIED"
        backup = db.query(ConfigBackup).one()
        if change == "path":
            assert backup.path == "live_radio_reconnect/another-generation"
        elif change == "content":
            assert backup.content == "{}"
        else:
            assert state["state"] == "CANCELLED"
            assert json.loads(backup.content)["write_may_have_occurred"] is False


def test_replaced_start_between_backup_check_and_claim_is_never_overwritten(scenario, monkeypatch):
    from basswiesn.app.services.live_radio_ledger import RecoveryBackup

    generation = scenario.arm()
    checked = RecoveryBackup.require
    switched = []
    dispatches = []

    def competing_writer(self, db):
        observed = checked(self, db)
        if not switched:
            with app_db.SessionLocal() as competing:
                backup = competing.get(ConfigBackup, self.backup_id)
                backup.content = '{"owner":"different"}'
                competing.commit()
                switched.append(self.backup_id)
        return observed

    async def record_dispatch(self, path, body):
        dispatches.append(path)
        raise TimeoutError

    monkeypatch.setattr(RecoveryBackup, "require", competing_writer)
    monkeypatch.setattr(scenario.coordinator.client_factory, "post_xml", record_dispatch)
    asyncio.run(scenario.coordinator.run("RECONNECT-A", generation))
    assert len(switched) == 1
    assert dispatches == []
    with app_db.SessionLocal() as db:
        assert db.query(ConfigBackup).one().content == '{"owner":"different"}'
        assert recovery.preference(db, "RECONNECT-A")["current_decision"] == "BACKUP_CHANGED"


pytestmark = [pytest.mark.integration, pytest.mark.release]
