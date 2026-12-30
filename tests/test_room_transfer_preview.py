"""Offline LAB preview; exercising the API must not enqueue or contact a radio."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import json
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, PlaybackHealthState, PlaybackState, PlayHistory, RuntimeState, Setting, Station
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data
from basswiesn.app.services.room_transfer_preview import MAX_AGE, RoomTransferPreview, room_transfer_preview

pytestmark = pytest.mark.unit
PATH = "/api/lab/workbench/room-transfer-preview"
A, B = "SOURCE-PRIVATE", "TARGET-PRIVATE"
BODY = {"source_device_id": A, "target_device_id": B}
STREAM = "https://example.invalid/live.mp3?private=token"
RADIO = "LOCAL_INTERNET_RADIO"


@pytest.fixture
def saved() -> Iterator[Session]:
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id=A, name="private room A", ip_address="192.0.2.41", last_seen=now),
            Device(device_id=B, name="private room B", ip_address="192.0.2.42", last_seen=now),
            Setting(key="ui_mode", value="lab"),
            Station(id=1, name="private station", stream_url=STREAM),
            PlaybackState(device_id=A, source=RADIO, status="PLAYING", volume=92, updated_at=now),
            PlaybackState(device_id=B, source="STANDBY", status="STOPPED", volume=6, mute=True, updated_at=now),
            PlayHistory(device_id=A, station_id=1, station_name="private station", stream_url=STREAM,
                        started_at=now - timedelta(hours=4), last_confirmed_playing_at=now),
        ])
        db.commit()
        yield db


def _device(db: Session, key: str) -> Device:
    return db.scalars(select(Device).filter_by(device_id=key)).one()


def _state(db: Session, key: str) -> PlaybackState:
    return db.scalars(select(PlaybackState).filter_by(device_id=key)).one()


def _preview(db: Session, now: datetime | None = None) -> RoomTransferPreview:
    db.flush()
    return room_transfer_preview(db, _device(db, A), _device(db, B), now=now)


@pytest.fixture
def client(saved: Session) -> Iterator[TestClient]:
    with TestClient(create_web_app(background_tasks=False)) as app:
        # Startup reconciliation closes every pre-boot session. Model a new
        # confirmed observation after startup, not the closed history row.
        now = datetime.now(UTC)
        _state(saved, A).updated_at = now
        saved.add(PlayHistory(device_id=A, station_id=1, stream_url=STREAM,
                              started_at=now, last_confirmed_playing_at=now))
        saved.commit()
        yield app


@pytest.fixture
def sql() -> Iterator[list[str]]:
    statements: list[str] = []

    def track(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement.strip().lower())

    event.listen(app_db.engine, "before_cursor_execute", track)
    try:
        yield statements
    finally:
        event.remove(app_db.engine, "before_cursor_execute", track)


def test_preview_is_read_only_even_for_a_plausible_pair(client: TestClient, sql: list[str]) -> None:
    response = client.post(PATH, json=BODY)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "status": "LIVE_CHECK_REQUIRED", "source": "LOCAL_RADIO", "target": "IDLE", "group": "UNKNOWN",
        "volume_policy": "KEEP_TARGET", "live_check_required": True, "executable": False, "radio_contacted": False,
    }
    assert sql and all(query.startswith("select") for query in sql)
    reverse = client.post(PATH, json={"source_device_id": B, "target_device_id": A}).json()
    assert reverse["status"] == "BLOCKED"
    assert (reverse["source"], reverse["target"]) == ("NOT_PLAYING", "IN_USE")


@pytest.mark.parametrize("role", ["source_device_id", "target_device_id"])
@pytest.mark.parametrize("key", ["protected_device_ips", "protected_device_ids"])
def test_protection_precedes_observation_reads(
    client: TestClient, saved: Session, sql: list[str], role: str, key: str,
) -> None:
    device = _device(saved, BODY[role])
    value = device.ip_address if key.endswith("_ips") else device.device_id.lower()
    saved.add(Setting(key=key, value=value))
    saved.commit()
    sql.clear()
    response = client.post(PATH, json=BODY)
    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "ROOM_PROTECTED"}}
    assert not any(token in statement for token in ("play_history", "runtime_state", "playback_state", "stations")
                   for statement in sql)


def test_exact_lab_required_and_ambiguous_pairs_are_not_accepted(client: TestClient, saved: Session) -> None:
    for body, status in (
        ({**BODY, "source_device_id": A.lower()}, 404),
        ({**BODY, "target_device_id": A}, 422),
        ({**BODY, "target_device_id": " " + B}, 422),
        ({**BODY, "target_device_id": [B]}, 422),
        ({**BODY, "approve": STREAM}, 422),
        ({"source_device_id": A}, 422),
        (STREAM, 422),
    ):
        response = client.post(PATH, json=body)
        assert response.status_code == status
        assert all(raw not in response.text for raw in (A, B, A.lower(), STREAM, "approve"))
    _device(saved, B).ip_address = "::ffff:192.0.2.41"
    saved.commit()
    assert client.post(PATH, json=BODY).status_code == 422
    saved.scalars(select(Setting).filter_by(key="ui_mode")).one().value = "LAB"
    saved.commit()
    response = client.post(PATH, json=BODY)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "LAB_MODE_REQUIRED"


@pytest.mark.parametrize("room", [A, B])
def test_observation_windows_are_independent(saved: Session, room: str) -> None:
    now = datetime.now(UTC)
    device, state = _device(saved, room), _state(saved, room)
    state.updated_at = now - MAX_AGE
    assert _preview(saved, now).status == "LIVE_CHECK_REQUIRED"
    state.updated_at -= timedelta(microseconds=1)
    result = _preview(saved, now)
    assert result.status == "INCOMPLETE"
    assert (result.source, result.target) == (("STALE", "IDLE") if room == A else ("LOCAL_RADIO", "STALE"))
    state.updated_at = now + timedelta(microseconds=1)
    assert _preview(saved, now).status == "INCOMPLETE"
    state.updated_at = now
    device.last_seen = now - MAX_AGE - timedelta(seconds=1)
    assert _preview(saved, now).status == "INCOMPLETE"
    device.reachable, device.last_failed_at = False, now
    assert _preview(saved, now).status == "BLOCKED"
    device.reachable, device.last_seen, device.last_failed_at = True, now, None
    saved.delete(state)
    assert _preview(saved, now).status == "INCOMPLETE"


@pytest.mark.parametrize("change", [
    "closed", "stale", "future", "unconfirmed", "failed", "internal", "missing", "ambiguous",
    "other_source", "other_stream", "other_selection", "catalog_changed", "lab_only", "not_local",
])
def test_station_requires_unique_current_matching_evidence(saved: Session, change: str) -> None:
    now = datetime.now(UTC)
    row = saved.scalars(select(PlayHistory)).one()
    station = saved.scalars(select(Station)).one()
    if change == "closed":
        row.ended_at = now
    elif change == "stale":
        row.last_confirmed_playing_at = now - MAX_AGE - timedelta(seconds=1)
    elif change == "future":
        row.last_confirmed_playing_at = now + timedelta(microseconds=1)
    elif change == "unconfirmed":
        row.is_confirmed = False
    elif change == "failed":
        row.success = 0
    elif change == "internal":
        row.internal_event = True
    elif change == "missing":
        row.station_id = None
    elif change == "ambiguous":
        saved.add(PlayHistory(device_id=A))
    elif change == "other_source":
        row.source = "AIRPLAY"
    elif change == "other_stream":
        row.stream_url = "https://example.invalid/another"
    elif change == "other_selection":
        _state(saved, A).content_item_json = '{"location":"https://example.invalid/another"}'
    elif change == "catalog_changed":
        station.stream_url = "https://example.invalid/new"
    elif change == "lab_only":
        station.lab_only = True
    elif change == "not_local":
        station.provider = "TUNEIN"
    result = _preview(saved, now)
    assert (result.status, result.source, result.target) == ("INCOMPLETE", "STATION_UNCONFIRMED", "IDLE")


def test_busy_and_unknown_targets_not_mistaken_for_standby(saved: Session) -> None:
    source, target = _state(saved, A), _state(saved, B)
    source.source = "AIRPLAY"
    target.source = "BLUETOOTH"
    for status in ("PLAY_STATE", "PAUSE_STATE", "BUFFERING_STATE"):
        target.status = status
        result = _preview(saved)
        assert (result.status, result.source, result.target) == ("BLOCKED", "UNSUPPORTED", "IN_USE")
    source.source = RADIO
    target.status = "unknown-private-state"
    assert _preview(saved).target == "UNKNOWN"
    target.status, target.source = "STOPPED", "STANDBY"
    saved.add(PlayHistory(device_id=B, last_confirmed_playing_at=datetime.now(UTC)))
    assert _preview(saved).status == "INCOMPLETE"


def test_open_zone_hints_block_but_closed_groups_are_not_current(saved: Session) -> None:
    row = saved.scalars(select(PlayHistory)).one()
    row.zone_member_ids = "other-private-id"
    result = _preview(saved)
    assert (result.status, result.group) == ("BLOCKED", "SOURCE_HINT")
    other = PlayHistory(device_id=B, zone_master_id="private-master")
    saved.add(other)
    assert _preview(saved).group == "BOTH_HINT"
    row.zone_member_ids = ""
    assert _preview(saved).group == "TARGET_HINT"
    other.ended_at = datetime.now(UTC)
    assert _preview(saved).group == "UNKNOWN"


def test_unreadable_history_is_not_proof_of_a_station_or_an_idle_room(saved: Session) -> None:
    saved.add(PlayHistory(device_id=B, started_at=datetime.now(UTC)))
    saved.flush()
    saved.connection().exec_driver_sql("UPDATE play_history SET started_at=CAST(X'FF' AS TEXT)")
    saved.commit()
    result = _preview(saved)
    assert (result.source, result.target, result.status) == ("STATION_UNCONFIRMED", "UNKNOWN", "INCOMPLETE")


def test_newer_runtime_must_not_rejuvenate_old_playback_or_hide_a_switch(saved: Session) -> None:
    now = datetime.now(UTC)
    heartbeat = {"last_heartbeat_at": now.isoformat()}
    data = {"current_source": "AIRPLAY", "playback_state": "PLAY_STATE", "playback_keepalive": heartbeat}
    runtime = RuntimeState(key=f"device:{B}:runtime_state", updated_at=now, value=json.dumps(data))
    saved.add(runtime)
    assert _preview(saved, now).target == "IN_USE"
    heartbeat["last_heartbeat_at"] = (now - timedelta(hours=2)).isoformat()
    runtime.value = json.dumps(data)
    assert _preview(saved, now).target == "STALE"
    for invalid in ("{", "[]", "{}", '{"current_source":"STANDBY","playback_state":"STOP_STATE"}'):
        runtime.value = invalid
        assert _preview(saved, now).target == "UNKNOWN"
    runtime.key = f"device:{A}:runtime_state"
    heartbeat["last_heartbeat_at"] = now.isoformat()
    data["current_source"] = RADIO
    runtime.value = json.dumps({**data, "playback_pending": {"station_id": 1}})
    assert _preview(saved, now).source == "UNKNOWN"
    runtime.value = json.dumps(data)
    assert _preview(saved, now).source == "LOCAL_RADIO"
    runtime.value = json.dumps({**data, "selected_content_item": {"type": "track"}})
    assert _preview(saved, now).source == "UNKNOWN"
    runtime.value = json.dumps({**data, "playback_keepalive": {**heartbeat, "playing": False}})
    assert _preview(saved, now).source == "UNKNOWN"
    runtime.value = json.dumps({**data, "playback_keepalive": {**heartbeat, "last_source": "AIRPLAY"}})
    assert _preview(saved, now).source == "UNKNOWN"


def test_stored_orion_readback_matches_media_not_just_station_title(saved: Session) -> None:
    now = datetime.now(UTC)
    prefix = f"http://192.0.2.3:8000{ORION_STATION_PATH}?data="
    exact = encode_orion_data(StationDescriptor("private station", STREAM))
    changed = encode_orion_data(StationDescriptor("private station", STREAM + "x"))
    changed_resolved = encode_orion_data(StationDescriptor("private station", STREAM, stream_url_resolved=STREAM + "x"))
    state = RuntimeState(key=f"device:{A}:runtime_state", updated_at=now)
    saved.add(state)
    for data in (exact, changed, changed_resolved, "", "invalid", exact + "&data=" + changed):
        state.value = json.dumps({
            "current_source": RADIO, "playback_state": "PLAY_STATE",
            "playback_keepalive": {"last_heartbeat_at": now.isoformat()},
            "selected_content_item": {"source": RADIO, "location": prefix + data},
        })
        result = _preview(saved, now)
        assert result.source == ("LOCAL_RADIO" if data == exact else "STATION_UNCONFIRMED")
        assert "private" not in result.model_dump_json()


def test_newer_conflicting_health_cannot_confirm_source_or_idle_target(saved: Session) -> None:
    now = datetime.now(UTC)
    a = PlaybackHealthState(device_id=A, state="PLAYING", stream_alive=False, observed_at=now)
    b = PlaybackHealthState(device_id=B, state="PLAYING", observed_at=now)
    saved.add_all([a, b])
    result = _preview(saved, now)
    assert (result.status, result.source, result.target) == ("INCOMPLETE", "UNKNOWN", "UNKNOWN")
    a.observed_at = b.observed_at = now - timedelta(hours=1)
    assert _preview(saved, now).status == "LIVE_CHECK_REQUIRED"
