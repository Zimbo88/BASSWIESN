from __future__ import annotations

import asyncio
import json

from fastapi import HTTPException
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, TelemetryEvent
from basswiesn.app.routers import telemetry
from basswiesn.app.services.catalogs import (
    RADIO_LOG_SSH_CLASSIFICATION_COMMANDS,
    RADIO_LOG_SSH_PLAN,
)
from basswiesn.app.services.native_log_analysis import (
    MAX_NATIVE_LOG_CHARACTERS,
    MAX_NATIVE_LOG_LINES,
)


def test_all_bounded_classifier_commands_fit_the_authoritative_analysis_limit(monkeypatch):
    """A noisy but plan-bounded capture must not fail at the former 2k split."""

    known_line = (
        "TPDA[17]: [(23):Network:ERROR]Failed connect call for "
        "127.0.0.1:30034 (fd 9): Connection refused"
    )

    async def fake_capture(_ip_address, _username, command, timeout=20):
        del timeout
        if command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS:
            # The command results at 300 lines each exceed the former router
            # limit while remaining below every command's declared tail bound.
            return {"returncode": 0, "stdout": "\n".join([known_line] * 300), "stderr": ""}
        return {"returncode": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(telemetry, "run_ssh_readonly_command", fake_capture)

    with app_db.SessionLocal() as db:
        device = Device(
            device_id="NATIVE-CAPTURE-LIMIT",
            name="Offline fixture",
            ip_address="192.0.2.42",
            model="SoundTouch",
        )
        db.add(device)
        db.flush()
        result = asyncio.run(
            telemetry.capture_ssh_readonly_logs(device, db, reason="manual")
        )
        db.flush()
        event = (
            db.query(TelemetryEvent)
            .filter_by(
                device_id=device.device_id,
                event_type="radio_log_analysis:manual",
            )
            .one()
        )

    expected_lines = len(RADIO_LOG_SSH_CLASSIFICATION_COMMANDS) * 300
    assert 2_000 < expected_lines < MAX_NATIVE_LOG_LINES
    assert len(RADIO_LOG_SSH_CLASSIFICATION_COMMANDS) * 524_288 < MAX_NATIVE_LOG_CHARACTERS
    assert set(RADIO_LOG_SSH_CLASSIFICATION_COMMANDS).issubset(RADIO_LOG_SSH_PLAN)
    assert result["native_log_analysis"]["input"]["lines"] == expected_lines
    assert result["native_log_analysis"]["automatic_action"] == "NONE"
    stored = json.loads(event.payload)
    assert stored["input"]["lines"] == expected_lines
    assert stored["input"]["raw_evidence_included"] is False
    assert "192.0.2.42" not in event.payload


@pytest.mark.parametrize("via_ssh", [False, True])
def test_log_capture_blocks_stable_protected_identity_at_a_new_ip(monkeypatch, via_ssh):
    def forbid_transport(*args, **kwargs):
        pytest.fail("protected radio reached a diagnostic transport")

    monkeypatch.setattr(telemetry, "SoundTouchClient", forbid_transport)
    monkeypatch.setattr(telemetry, "run_ssh_readonly_command", forbid_transport)
    monkeypatch.setattr(telemetry, "send_cli17000", forbid_transport)
    with app_db.SessionLocal() as db:
        device = Device(device_id="CCDDEEFF0011", name="Protected fixture", ip_address="192.0.2.42")
        db.add(device)
        db.flush()
        capture = telemetry.capture_ssh_readonly_logs if via_ssh else telemetry.capture_radio_logs_for_device
        with pytest.raises(HTTPException) as blocked:
            asyncio.run(capture(device, db))
        assert blocked.value.status_code == 403
        assert db.query(TelemetryEvent).count() == 0


def test_mixed_log_capture_batch_is_blocked_before_first_transport(monkeypatch):
    async def forbid_capture(*args, **kwargs):
        pytest.fail("batch opened a diagnostic transport before validating all targets")

    monkeypatch.setattr(telemetry, "capture_radio_logs_for_device", forbid_capture)
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="SAFE-FIXTURE", name="Safe fixture", ip_address="192.0.2.43"),
            Device(device_id="CCDDEEFF0011", name="Protected fixture", ip_address="192.0.2.42"),
        ])
        db.flush()
        with pytest.raises(HTTPException) as blocked:
            asyncio.run(telemetry.capture_radio_logs_batch({
                "dry_run": False,
                "device_ids": ["SAFE-FIXTURE", "CCDDEEFF0011"],
            }, db))
        assert blocked.value.status_code == 403
