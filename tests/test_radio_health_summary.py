"""Health center must report stored evidence, never refresh radios while rendering."""

from datetime import UTC, datetime, timedelta
import json

from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, DiagnosticEvent, MetadataState, PlaybackHealthState, ReportingState
from basswiesn.app.services.radio_health_summary import radio_health_summaries

pytestmark = pytest.mark.integration
NOW = datetime(2030, 1, 1, tzinfo=UTC)
SOURCE = "LOCAL_INTERNET_RADIO"


def playback(device: str, **kwargs: object) -> PlaybackHealthState:
    defaults = dict(
        state="PLAYING", reason="AUTHORITATIVE_RADIO_PLAY_STATE", observed_at=NOW,
        since=NOW - timedelta(minutes=2),
        evidence_json=json.dumps([{"type": "AUTHORITATIVE_RADIO_READBACK", "source": SOURCE}]),
    )
    return PlaybackHealthState(device_id=device, **(defaults | kwargs))


def test_health_api_missing_evidence_and_private_diagnostics() -> None:
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="EMPTY", name="New"))
        db.add(Device(device_id="ACTIVE", name="Radio", ip_address="192.0.2.37", offline_reason="private-text"))
        now = datetime.now(UTC)
        db.add(playback("ACTIVE", state="FAILED", reason="AUTHORITATIVE_INVALID_SOURCE",
                        since=now, observed_at=now))
        db.add(DiagnosticEvent(
            device_id="ACTIVE", event_id="e1", domain="PLAYBACK", code="INVALID_SOURCE_OBSERVED",
            occurred_at=now, message="private-text",
            evidence_json=json.dumps([{"type": "INVALID_SOURCE_DIAGNOSIS",
                                       "cause": "PROVIDER_UNAVAILABLE", "note": "private-text"}]),
        ))
        db.commit()
    response = TestClient(create_web_app(background_tasks=False)).get("/api/health/center/latest")
    assert response.status_code == 200 and response.json()["items"] == []
    assert "private-text" not in response.text and "192.0.2.37" not in response.text
    empty, active = response.json()["radios"]
    assert (empty["status"], empty["cause"], empty["observed_at"]) == ("UNKNOWN", "NO_DATA", None)
    assert set(empty["checks"].values()) == {"UNKNOWN"}
    assert (active["status"], active["cause"]) == ("ERROR", "PROVIDER")
    assert active["checks"]["playback"] == "ERROR" and active["checks"]["stream"] == "UNKNOWN"


def test_recovery_and_different_incident_do_not_inherit_old_provider_failure() -> None:
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="A"))
        row = playback("A", state="FAILED", reason="AUTHORITATIVE_INVALID_SOURCE")
        db.add(row)
        db.add(DiagnosticEvent(
            device_id="A", event_id="e1", domain="PLAYBACK", code="INVALID_SOURCE_OBSERVED",
            occurred_at=NOW - timedelta(minutes=3),
            evidence_json='[{"type":"INVALID_SOURCE_DIAGNOSIS","cause":"PROVIDER_UNAVAILABLE"}]',
        ))
        db.commit()
        assert radio_health_summaries(db, now=NOW)[0]["cause"] == "PLAYBACK"
        row.state, row.reason = "STOPPED", "RADIO_STOPPED"
        db.commit()
        summary = radio_health_summaries(db, now=NOW)[0]
        assert summary["cause"] == "NONE" and summary["checks"]["playback"] == "OK"
        stale = radio_health_summaries(db, now=NOW + timedelta(minutes=16))[0]
        assert stale["cause"] == "STALE" and set(stale["checks"].values()) == {"UNKNOWN"}


def test_contact_loss_does_not_confirm_a_retained_provider_or_playback_failure() -> None:
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="A", reachable=False, last_failed_at=NOW))
        db.add(playback("A", state="FAILED", reason="NO_AUTHORITATIVE_RADIO_READBACK",
                        provider_health="HEALTHY"))
        db.commit()
        summary = radio_health_summaries(db, now=NOW)[0]
        assert (summary["status"], summary["cause"]) == ("ERROR", "NETWORK")
        assert summary["checks"]["playback"] == summary["checks"]["provider"] == "UNKNOWN"


def test_metadata_reporting_and_stream_are_independent_and_source_bound() -> None:
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="A"))
        row = playback("A", provider_health="HEALTHY")
        report = ReportingState(device_id="A", provider_id="OLD", updated_at=NOW, state="FAILED")
        meta = MetadataState(device_id="A", source=SOURCE, stale=True, updated_at=NOW)
        db.add_all([row, report, meta])
        db.commit()
        summary = radio_health_summaries(db, now=NOW)[0]
        assert summary["cause"] == "METADATA"
        assert summary["checks"]["reporting"] == summary["checks"]["stream"] == "UNKNOWN"
        report.provider_id, meta.stale = SOURCE, False
        db.commit()
        summary = radio_health_summaries(db, now=NOW)[0]
        assert summary["cause"] == "REPORTING" and summary["status"] == "WARN"
        assert summary["checks"]["playback"] == summary["checks"]["provider"] == "OK"
        row.stream_alive = False
        db.commit()
        assert radio_health_summaries(db, now=NOW)[0]["cause"] == "STREAM"


def test_newer_contact_failure_supersedes_last_good_readback_until_recovery() -> None:
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="A", reachable=True, last_failed_at=NOW))
        row = playback("A", observed_at=NOW - timedelta(seconds=1), provider_health="HEALTHY")
        db.add(row)
        db.commit()
        summary = radio_health_summaries(db, now=NOW)[0]
        assert (summary["status"], summary["cause"]) == ("WARN", "NETWORK")
        assert summary["checks"]["playback"] == summary["checks"]["provider"] == "UNKNOWN"
        row.observed_at = NOW + timedelta(seconds=1)
        db.commit()
        summary = radio_health_summaries(db, now=row.observed_at)[0]
        assert summary["checks"]["network"] == summary["checks"]["playback"] == "OK"
