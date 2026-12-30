"""Playback receipts are not station outages or proofs of audible output."""
from datetime import UTC, datetime, timedelta
import json

import pytest

from basswiesn.app.models import DiagnosticEvent
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services import lab_playback_reports
from test_lab_observations import ID, PATH, lab as lab, rig as rig


pytestmark = pytest.mark.integration


def receipt(event="STOP", reason="FINISH", position=21604):
    return {"http_status": 200, "transport": "HTTP_POST", "station_id": "private-key",
            "fields": {"eventType": event, "reason": reason, "timeIntoTrack": position}}


def test_only_known_report_pairs_with_attribution_and_bounded_positions(lab):
    now = datetime.now(UTC) - timedelta(minutes=5)
    repo = ResearchStateRepository(lab.db)
    for i, item in enumerate([
        receipt("STOP", "FINISH", 21539), receipt("STOP", "FINISH", 21540),
        receipt("STOP", "FINISH", 21660), receipt("STOP", "FINISH", 21661),
        receipt("STOP", "USER_STOP", 21600), receipt("STOP", "SYSTEM_PAUSE", 4),
        receipt("START", "BUFFER_UNDERFLOW", 5), receipt("TIMED", "FINISH", 0),
        receipt("STOP", "private-unknown", 1), receipt("STOP", "USER_STOP", True),
        receipt("STOP", "USER_STOP", -1), receipt("STOP", "USER_STOP", 2**31),
    ]):
        repo.record_reporting_success(ID, "LOCAL_INTERNET_RADIO", report_url=None, next_due_at=None,
                                      evidence=item, observed_at=now + timedelta(seconds=i))
    for options in ({"device_id": "OTHER"}, {"device_id": None}, {"code": "OTHER"},
                    {"domain": "OTHER"}, {"occurred_at": now - timedelta(hours=1)},
                    {"occurred_at": now + timedelta(hours=1)}):
        repo.record_event(**({"device_id": ID, "domain": "REPORTING", "code": "REPORT_OK",
                              "occurred_at": now, "evidence": receipt()} | options))
    lab.db.commit()
    data = lab.web.get(PATH + "/network?hours=1").json()
    report = data["reports"]
    assert report["counts"] == {"FINISH": 4, "USER_STOP": 4, "SYSTEM_PAUSE": 1, "BUFFER_UNDERFLOW": 1}
    assert report["finishes_near_six_hours"] == 2 and not report["limited"]
    assert [row["position"] for row in report["recent"][:5]] == [None, None, None, 5, 4]
    assert report["recent"][-1]["at"] == int(now.timestamp())
    assert data["diagnostics"]["watchdog"]["stream_ends"] == [] and data["sample_count"] == 0
    assert "private-" not in json.dumps(data)
    assert "reports" not in lab.web.get(PATH + "/network?summary=true").json()
    assert not lab.constructed and not lab.posts


def test_untrusted_or_ambiguous_evidence_is_never_rendered(lab):
    for i, raw in enumerate([
        "{", "null", "[null]", "[" * 1200, json.dumps([receipt()] * 2),
        json.dumps([{**receipt(), "transport": "other"}]), json.dumps([{**receipt(), "http_status": 400}]),
        json.dumps([receipt(reason=["FINISH"])]), json.dumps([receipt(event={})]),
        json.dumps([{**receipt(), "fields": None}]), json.dumps([receipt()]),
    ]):
        lab.db.add(DiagnosticEvent(device_id=ID, event_id=f"bad-{i}", domain="REPORTING", code="REPORT_OK",
                                   evidence_json=raw, redacted=i != 10))
    lab.db.commit()
    data = lab.web.get(PATH + "/network").json()["reports"]
    assert data == {"counts": {}, "recent": [], "finishes_near_six_hours": 0, "limited": False}
    assert not lab.constructed


@pytest.mark.parametrize("reason", ["ERROR", "USER_PAUSE", "SYSTEM_STOP"])
def test_stop_reason_is_only_used_for_exact_stop_pairs(lab, reason):
    repo = ResearchStateRepository(lab.db)
    for event in ("START", "PAUSE", "STOP"):
        repo.record_event(device_id=ID, domain="REPORTING", code="REPORT_OK",
                          evidence=receipt(event, reason))
    lab.db.commit()
    data = lab.web.get(PATH + "/network").json()["reports"]
    assert data["counts"] == {reason: 1} and data["finishes_near_six_hours"] == 0


def test_repeated_receipts_are_distinct_from_reconnect_attempts(lab, monkeypatch):
    stamp = datetime.now(UTC) - timedelta(minutes=1)
    for i in range(32):
        lab.db.add(DiagnosticEvent(device_id=ID, event_id=f"repeat-{i}", domain="REPORTING", code="REPORT_OK",
                                   occurred_at=stamp, evidence_json=json.dumps([receipt()])))
    lab.db.commit()
    monkeypatch.setattr(lab_playback_reports, "_SCAN", 30)
    data = lab.web.get(PATH + "/network").json()
    assert data["reports"]["counts"] == {"FINISH": 30} and data["reports"]["limited"]
    assert len(data["reports"]["recent"]) == 25
    assert data["diagnostics"]["watchdog"]["stream_ends"] == []
    assert not lab.constructed
