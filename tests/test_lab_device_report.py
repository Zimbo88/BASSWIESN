"""Use only synthetic records in the test session; never invoke a transport."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json

import pytest
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal, RuntimeState, TelemetryEvent
from basswiesn.app.services.lab_device_report import device_report

pytestmark = pytest.mark.integration
KEY = "SAMPLE"
NOW = datetime(2026, 1, 1, tzinfo=UTC)
AT = int(NOW.timestamp())


def _sample(db: Session, kind: str, endpoint: str, payload: str, key: str = KEY) -> None:
    db.add(TelemetryEvent(device_id=key, event_type=f"radio_log_{kind}:manual", ts=NOW,
                          endpoint=endpoint, payload=payload))


def test_watchdog_failed_poll_does_not_replace_last_success_or_imply_recovery() -> None:
    with app_db.SessionLocal() as db:
        db.add(RuntimeState(key=f"device:{KEY}:runtime_state", value=json.dumps({"playback_keepalive": {
            "last_keepalive_at": NOW.isoformat(), "last_failed_at": NOW.isoformat(),
            "last_heartbeat_at": (NOW - timedelta(seconds=45)).isoformat(),
            "consecutive_failures": 2, "backoff_seconds": 30, "longest_playback_seconds": 21604,
            "last_error": "private-secret", "last_safe_recovery": {
                "status": "RECOVERED", "automatic": True, "radio_write": False, "operation_id": "private-secret",
            },
        }})))
        db.commit()
        watchdog = device_report(db, Device(device_id=KEY))["watchdog"]
        assert watchdog["last_failure_at"] == watchdog["last_poll_at"] == AT
        assert watchdog["last_success_at"] == AT - 45
        assert watchdog["failures"] == 2 and watchdog["backoff_seconds"] == 30
        assert watchdog["longest_playback_seconds"] == 21604 and watchdog["stream_ends"] == []
        assert watchdog["last_check_status"] == "RECOVERED"
        assert "private-secret" not in json.dumps(watchdog)


def test_stream_end_readback_required_and_later_decision_preserved() -> None:
    with app_db.SessionLocal() as db:
        for key, phase, result, verified in (
            (KEY, "READBACK_COMPLETE", "PLAYBACK_VERIFIED", True),
            (KEY, "READBACK_COMPLETE", "PLAYBACK_VERIFIED", False),
            (KEY, "OUTCOME_UNKNOWN_AFTER_WRITE_CLAIM", "private-secret", True),
            (KEY, "READBACK_COMPLETE", "READBACK_DIVERGED", False),
            (KEY, "NO_WRITE_ATTEMPT", "COOLDOWN", False),
            ("OTHER", "READBACK_COMPLETE", "PLAYBACK_VERIFIED", True),
        ):
            db.add(DeviceActionJournal(action="live_radio_reconnect", device_id=key, ts=NOW,
                                       phase=phase, trigger="confirmed_live_eos", result=result, verified=verified))
        db.add(RuntimeState(key=f"device:{KEY}:runtime_state", value=json.dumps({"playback_keepalive": {
            "last_keepalive_at": NOW.isoformat(), "last_heartbeat_at": "not a date",
            "consecutive_failures": True, "longest_playback_seconds": -1,
            "last_safe_recovery": {"status": "private-secret", "automatic": True, "radio_write": False},
        }})))
        db.commit()
        watchdog = device_report(db, Device(device_id=KEY))["watchdog"]
        assert [x["outcome"] for x in watchdog["stream_ends"]] == [
            "SKIPPED", "READBACK_DIVERGED", "UNCONFIRMED", "UNCONFIRMED", "PLAYBACK_VERIFIED",
        ]
        assert watchdog["last_success_at"] is watchdog["failures"] is watchdog["longest_playback_seconds"] is None
        assert watchdog["last_check_status"] is None and "private-secret" not in json.dumps(watchdog)


def test_missing_wrong_targets_failed_and_unverified_stay_unknown() -> None:
    with app_db.SessionLocal() as db:
        _sample(db, "cli17000", "cli17000", "Battery voltage: 12.345 V", "OTHER")
        _sample(db, "http", "/powerManagement",
                '<powerManagement deviceID="OTHER"><battery present="true" percentCharge="50"/></powerManagement>')
        _sample(db, "ssh", "ssh-readonly", json.dumps({
            "command": "date; hostname; uptime", "returncode": 1,
            "stdout": "11:24:18 up 6:20, load average: 0.1, 0.2, 0.3"}))
        db.add(RuntimeState(key="server:last_boot", value=NOW.isoformat()))
        db.add(DeviceActionJournal(action="maintenance_reboot", device_id=KEY, phase="completed",
                                   verified=False, result="VERIFIED"))
        db.commit()
        report = device_report(db, Device(device_id=KEY, last_seen=NOW))
        assert report["status"] == "UNKNOWN" and report["radio_contacted"] is False
        assert report["last_verified_reboot_at"] is report["uptime_seconds"] is None
        assert report["temperature_c"] is report["battery_pct"] is report["voltage_v"] is None
        assert not report["fault_codes"]


def test_nested_conflicting_battery_identity_is_not_the_selected_radio() -> None:
    with app_db.SessionLocal() as db:
        _sample(db, "http", "/powerManagement",
                f'<powerManagement deviceID="{KEY}"><battery deviceID="OTHER" present="true" '
                'percentCharge="49"><faults><fault>TempOutOfRange</fault></faults></battery></powerManagement>')
        db.commit()
        report = device_report(db, Device(device_id=KEY))
        assert report["status"] == "UNKNOWN" and not report["fault_codes"]
        assert report["battery_pct"] is report["sensor_observed_at"] is None


def test_uptime_is_the_stored_snapshot_and_never_server_runtime() -> None:
    with app_db.SessionLocal() as db:
        _sample(db, "ssh", "ssh-readonly", json.dumps({
            "command": "date; hostname; uptime", "returncode": 0,
            "stdout": "private-host\n 07:10:33 up 2 days,  1:15,  1 user,  load average: 0.01, 0.05, 0.10\n"}))
        db.add(DeviceActionJournal(action="maintenance_reboot", device_id=KEY, phase="completed",
                                   verified=True, result="VERIFIED", ts=NOW-timedelta(days=3)))
        db.commit()
        report = device_report(db, Device(device_id=KEY))
        assert report["last_verified_reboot_at"] == AT - 3 * 86400
        assert report["uptime_observed_at"] == AT and report["uptime_seconds"] == 49 * 3600 + 900
        assert report["estimated_boot_at"] == AT - report["uptime_seconds"]
        assert report["status"] == "OBSERVED" and "private-host" not in json.dumps(report)


def test_fault_markers_and_cli_values_are_projected_not_passed_through() -> None:
    with app_db.SessionLocal() as db:
        _sample(db, "cli17000", "cli17000", """->Battery serial number: private-secret
->Battery voltage: 12.365 V
->Battery temperature: 29.8 deg. C; 302.9 deg. K
->Battery relative state of charge: 100% (calc'ed: 99.72 %)
->DC present; true""")
        _sample(db, "ssh", "ssh-readonly", json.dumps({
            "command": "logread | tail -300", "returncode": 0,
            "stdout": "private-secret\nDec  9 10:11:12 local local0.info BoseApp[5]: [(1):HSM:INFO]"
                      "SysCtlr: HandleMessage(EVT_SYSTEM_AMP_FAULT) >> On > StdOpOn > StdOp > Top"}))
        db.commit()
        report = device_report(db, Device(device_id=KEY))
        assert report["fault_codes"] == ["AMPLIFIER_FAULT"] and report["status"] == "FAULT_RECORDED"
        assert report["temperature_c"] == 29.8 and report["voltage_v"] == 12.365
        assert report["power"] == "AC" and report["battery_pct"] == 100
        assert report["temperature_limit_c"] is report["voltage_limit_v"] is None
        assert report["sensor_observed_at"] == report["faults_observed_at"] == AT
        assert "private-secret" not in json.dumps(report)


@pytest.mark.parametrize("delay_us", [0, 100000, -100000])
def test_newer_sensor_snapshot_wins_even_in_same_second(delay_us: int) -> None:
    with app_db.SessionLocal() as db:
        db.add(TelemetryEvent(device_id=KEY, event_type="radio_log_cli17000:manual",
                              ts=NOW + timedelta(microseconds=200000), endpoint="cli17000",
                              payload="Battery voltage: 12.35 V\nDC present; true"))
        db.flush()
        db.add(TelemetryEvent(device_id=KEY, event_type="radio_log_http:manual",
                              ts=NOW + timedelta(microseconds=200000 + delay_us), endpoint="/powerManagement",
                              payload="<powerManagementResponse><battery><present>true</present>"
                                      "<percentCharge>67</percentCharge><runningOnBattery>true</runningOnBattery>"
                                      "</battery></powerManagementResponse>"))
        db.commit()
        report = device_report(db, Device(device_id=KEY))
        if delay_us < 0:
            assert report["power"] == "AC" and report["voltage_v"] == 12.35
            assert report["battery_pct"] is None
        else:
            assert report["power"] == "BATTERY" and report["battery_pct"] == 67
            assert report["voltage_v"] is None


def test_impossible_and_ambiguous_measurements_are_not_displayed() -> None:
    with app_db.SessionLocal() as db:
        _sample(db, "cli17000", "cli17000", """->Battery voltage: 12.365 V
->Battery voltage: 12 V
->Battery temperature: -999 deg. C
->Battery relative state of charge: 101%""")
        _sample(db, "http", "/powerManagement", """<powerManagementResponse><battery>
          <present>true</present><percentCharge>0</percentCharge><runningOnBattery>true</runningOnBattery>
          <faults><fault>TemperatureFault</fault><fault>TempOutOfRange</fault></faults>
          </battery></powerManagementResponse>""")
        db.commit()
        report = device_report(db, Device(device_id=KEY))
        assert report["temperature_c"] is report["voltage_v"] is None
        assert report["battery_pct"] == 0 and report["power"] == "BATTERY"
        assert report["fault_codes"] == ["TempOutOfRange"]


@pytest.mark.parametrize("observed", [True, False])
def test_only_verified_reboot_for_the_selected_device_counts(observed: bool) -> None:
    with app_db.SessionLocal() as db:
        job = {"id": "job", "results": [
            {"device_id": KEY, "status": "VERIFIED", "verified": True, "endpoint_restart_observed": observed},
            {"device_id": "OTHER", "status": "VERIFIED", "verified": True, "endpoint_restart_observed": True},
        ]}
        db.add(RuntimeState(key="radio_reboots.job:job", value=json.dumps(job), updated_at=NOW))
        db.commit()
        report = device_report(db, Device(device_id=KEY))
        assert report["last_verified_reboot_at"] == (AT if observed else None)
        assert report["uptime_seconds"] is None
