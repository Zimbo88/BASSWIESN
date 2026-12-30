"""Stored problems only: no transports, timers, credentials or uncensored logs."""
import asyncio
from datetime import UTC, datetime, timedelta
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal, PlaybackHealthState, Setting
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_once
from test_firmware_lab_api import ADDRESS, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit
URL = "/api/radio-problems"


@pytest.mark.parametrize(("last_reply", "failure", "issue"), [
    ('<nowPlaying source="STANDBY"><playStatus>STOP_STATE</playStatus></nowPlaying>',
     httpx.ConnectError("private-data"), "unreachable"),
    ('<nowPlaying source="AUX"><playStatus>PLAY_STATE</playStatus></nowPlaying>',
     httpx.ReadTimeout("private-data"), "playback"),
    ('<nowPlaying source="AUX"><playStatus>STOP_STATE</playStatus></nowPlaying>',
     TimeoutError("private-data"), "playback"),
    (None, TimeoutError("private-data"), "playback"),
    ('<nowPlaying source="STANDBY"/>', ValueError("private-data"), "playback"),
], ids=["standby", "playing", "not-standby", "unknown", "not-transport"])
def test_scheduled_read_failure_after_standby(
    web: TestClient, radio: Radio, last_reply: str | None, failure: Exception, issue: str,
) -> None:
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        if last_reply:
            radio.responses["/now_playing"] = last_reply
            first, = asyncio.run(run_playback_keepalive_once(
                db, client_factory=radio.client, now=now - timedelta(minutes=5),
            ))
            assert first["ok"]
        radio.responses["/now_playing"] = failure
        failed, = asyncio.run(run_playback_keepalive_once(db, client_factory=radio.client, now=now))
        assert not failed["ok"] and failed["failure_count"] == 1
    before = list(radio.calls)
    result = web.get(URL)
    item, = result.json()["items"]
    assert item["issue"] == issue
    assert item["code"] == ("RADIO_UNREACHABLE" if issue == "unreachable" else "PLAYBACK_FAILED")
    assert "private-data" not in result.text and radio.calls == before


def test_standby_outage_is_one_incident_until_recovery(
    web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = datetime.now(UTC) - timedelta(hours=9)
    standby = '<nowPlaying source="STANDBY"/>'

    def poll(step: int, reply: str | Exception) -> None:
        at = start + timedelta(hours=step)  # advance beyond the retry backoff
        monkeypatch.setattr("basswiesn.app.services.playback_keepalive.utc_now", lambda: at)
        radio.responses["/now_playing"] = reply
        with app_db.SessionLocal() as db:
            result, = asyncio.run(run_playback_keepalive_once(db, client_factory=radio.client, now=at))
            assert not result.get("skipped") and result["ok"] == isinstance(reply, str)
            device = db.query(Device).filter_by(device_id=ROOM).one()
            assert device.reachable == (device.failure_count < 3)

    def incidents() -> list[tuple[str, datetime]]:
        return [(item["code"], datetime.fromisoformat(item["occurred_at"]))
                for item in web.get(URL).json()["items"]]

    poll(0, standby)
    first = ("RADIO_UNREACHABLE", start + timedelta(hours=1))
    for step in (1, 2, 3, 4):
        poll(step, TimeoutError("offline"))
        assert incidents() == [first]
    poll(5, standby)
    assert incidents() == [first]
    second = ("RADIO_UNREACHABLE", start + timedelta(hours=6))
    for step in (6, 7, 8):
        poll(step, TimeoutError("offline"))
        assert incidents() == [second, first]


def test_offline_fallback_survives_unrelated_history(web: TestClient) -> None:
    at = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter_by(device_id=ROOM).one()
        device.reachable = False
        device.last_seen = at - timedelta(hours=1)
        device.last_failed_at = at
        # A foreground connection may have recovered without a playback read.
        db.add(PlaybackHealthState(device_id=ROOM, state="FAILED", reason="NO_AUTHORITATIVE_RADIO_READBACK",
                                   since=at - timedelta(hours=2)))
        repo = ResearchStateRepository(db)
        repo.record_event(device_id=ROOM, domain="NETWORK", code="RADIO_UNREACHABLE",
                          occurred_at=at - timedelta(hours=2))
        repo.record_event(device_id=ROOM, domain="NETWORK", code="RADIO_UNREACHABLE",
                          occurred_at=at - timedelta(minutes=20))
        repo.record_event(device_id=ROOM, domain="OTHER", code="RADIO_UNREACHABLE",
                          occurred_at=at - timedelta(minutes=10))
        # A previous STOPPED state in an old row does not establish standby.
        repo.record_event(device_id=ROOM, domain="PLAYBACK", code="PLAYBACK_FAILED",
                          occurred_at=at - timedelta(minutes=5),
                          evidence={"previous_state": "STOPPED", "reason": "NO_AUTHORITATIVE_RADIO_READBACK"})
        db.commit()
    assert [(item["code"], datetime.fromisoformat(item["occurred_at"]))
            for item in web.get(URL).json()["items"]] == [
        ("RADIO_UNREACHABLE", at),
        ("PLAYBACK_FAILED", at - timedelta(minutes=5)),
        ("RADIO_UNREACHABLE", at - timedelta(minutes=10)),
        ("RADIO_UNREACHABLE", at - timedelta(minutes=20)),
        ("RADIO_UNREACHABLE", at - timedelta(hours=2)),
    ]


@pytest.mark.parametrize("mode", ["easy", "standard", "lab"])
def test_original_source_failed_before_reconciliation(web: TestClient, radio: Radio, mode: str) -> None:
    with app_db.SessionLocal() as db:
        db.query(Setting).filter_by(key="ui_mode").one().value = mode
        db.add(DeviceActionJournal(
            device_id=ROOM, phase="DIVERGED", action="station_playback", trigger="explicit_airplay_test",
            error_category="STATION_READBACK_MISMATCH",
        ))
        db.add(DeviceActionJournal(
            device_id=ROOM, phase="AIRPLAY_SOURCE_RECONCILIATION", action="airplay_pilot",
            readback=json.dumps({"original_failure": {"error_code": "STATION_READBACK_MISMATCH",
                                                      "changed_fields": ["source"]}, "cause": "private-data"}),
        ))
        db.commit()
    result = web.get(URL)
    assert result.status_code == 200 and result.headers["cache-control"].startswith("no-store")
    item, = result.json()["items"]
    assert item["issue"] == "source" and item["code"] == "AIRPLAY_SOURCE_MISMATCH"
    assert item["severity"] == "error" and item["device_name"] == "Test"
    assert datetime.fromisoformat(item["occurred_at"]).utcoffset() == timedelta(0)
    assert "private-data" not in result.text and ADDRESS not in result.text and not radio.calls


@pytest.mark.parametrize("phase,source,visible", [
    ("NORMALIZATION", "INVALID_SOURCE", True),
    ("SELECTION_POLL", "STANDBY", True),
    ("CORRECTION", "ITEM_CONFLICT", True),
    ("private-value", "INVALID_SOURCE", False),
    ("NORMALIZATION", "private-value", False),
    ("NORMALIZATION", ["INVALID_SOURCE"], False),
])
def test_airplay_readback_reveals_only_known_observations(web, radio, phase, source, visible):
    with app_db.SessionLocal() as db:
        db.add(DeviceActionJournal(
            device_id=ROOM, phase="AIRPLAY_SOURCE_RECONCILIATION", action="airplay_pilot",
            readback=json.dumps({"original_failure": {
                "error_code": "STATION_READBACK_MISMATCH", "changed_fields": ["source"],
                "readback_phase": phase, "source_class": source, "xml": "private-value",
            }}),
        ))
        db.commit()
    result = web.get(URL)
    item, = result.json()["items"]
    assert item["code"] == "AIRPLAY_SOURCE_MISMATCH"
    expected = {"phase": phase, "source": source} if visible else None
    assert item.get("airplay_readback") == expected
    assert "private-value" not in result.text and not radio.calls


@pytest.mark.parametrize("trigger", ["explicit_airplay_test", "station_playback"])
def test_source_check_survives_successful_restore_only_for_airplay(web, radio, trigger):
    with app_db.SessionLocal() as db:
        db.add(DeviceActionJournal(
            device_id=ROOM, phase="DIVERGED", action="station_playback", trigger=trigger,
            error_category="STATION_READBACK_MISMATCH",
            readback=json.dumps({"readback_phase": "SELECTION_POLL", "source_class": "STANDBY"}),
        ))
        db.add(DeviceActionJournal(
            device_id=ROOM, phase="AIRPLAY_SOURCE_RESTORED", action="airplay_pilot", verified=True,
        ))
        db.commit()
    item, = web.get(URL).json()["items"]
    if trigger == "explicit_airplay_test":
        assert item["code"] == "AIRPLAY_SOURCE_MISMATCH"
        assert item["airplay_readback"] == {"phase": "SELECTION_POLL", "source": "STANDBY"}
    else:
        assert item["code"] == "STATION_READBACK_MISMATCH" and "airplay_readback" not in item
    assert not radio.calls


def test_problem_boundaries_and_order(web: TestClient, radio: Radio) -> None:
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        repo = ResearchStateRepository(db)
        for code in ["PLAYBACK_FAILED", "PROVIDER_SOURCE_INVALID", "INVALID_SOURCE_OBSERVED"]:
            repo.record_event(device_id=ROOM, domain="PLAYBACK", code=code, occurred_at=now)
        repo.record_event(device_id=ROOM, domain="PLAYBACK", code="PLAYBACK_FAILED",
                          occurred_at=now - timedelta(days=8))
        repo.record_event(device_id=ROOM, domain="OTHER", code="private-data", severity="WARNING",
                          message="private-data", evidence={"name": "private-data"}, occurred_at=now - timedelta(hours=1))
        db.add(DeviceActionJournal(device_id=ROOM, phase="PENDING_READBACK", action="station_playback"))
        db.add(DeviceActionJournal(device_id=ROOM, phase="READBACK_MISMATCH", action="zone_clear"))
        db.commit()
    response = web.get(URL)
    assert [i["issue"] for i in response.json()["items"]] == ["group", "source", "generic"]
    assert "private-data" not in response.text and not radio.calls


@pytest.mark.parametrize("key,value", [("protected_device_ips", ADDRESS), ("protected_device_ids", ROOM)])
def test_no_protected_room(web: TestClient, radio: Radio, key: str, value: str) -> None:
    with app_db.SessionLocal() as db:
        db.add(Setting(key=key, value=value))
        db.add(DeviceActionJournal(device_id=ROOM, phase="DIVERGED"))
        db.commit()
    assert web.get(URL).json() == {"items": []}
    assert not radio.calls


@pytest.mark.parametrize("detail", ["bad JSON", "null", '{"original_failure":null}',
    '{"original_failure":{"error_code":"STATION_READBACK_MISMATCH","changed_fields":["volume"]}}'])
def test_unknown_readback_never_invents_source(web: TestClient, detail: str) -> None:
    with app_db.SessionLocal() as db:
        db.add(DeviceActionJournal(device_id=ROOM, phase="AIRPLAY_SOURCE_RECONCILIATION",
                                   action="airplay_pilot", readback=detail))
        db.commit()
    item, = web.get(URL).json()["items"]
    assert item["issue"] == "readback"
