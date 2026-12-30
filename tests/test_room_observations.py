"""The dashboard must not turn a recent database write into a fresh radio poll."""
from datetime import UTC, datetime, timedelta
import json

import pytest
from sqlalchemy import select

from basswiesn.app.models import Device, PlayHistory, RuntimeState, Setting
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data
from test_room_transfer_preview import (
    A, B, RADIO, STREAM, client as client, saved as saved, sql as sql,
)

pytestmark = [pytest.mark.integration, pytest.mark.release]


def poll(db, *, age=1, **change):
    at = datetime.now(UTC) - timedelta(seconds=age)
    payload = {
        "current_source": RADIO, "playback_state": "PLAY_STATE",
        "playback_keepalive": {"last_source": RADIO, "last_heartbeat_at": at.isoformat(), "playing": True},
        "selected_content_item": {"source": RADIO, "type": "stationurl", "location": STREAM},
        "now_playing": {"track": "Clouds", "artist": "Snow", "untrusted": "PRIVATE"},
    }
    payload.update(change)
    db.add(RuntimeState(key=f"device:{A}:runtime_state", value=json.dumps(payload)))
    db.commit()
    return at


def test_read_only_rooms_show_same_selection_and_never_serialize_urls(client, saved, sql):
    at = poll(saved, age=0)
    sql.clear()
    response = client.get("/api/stats/playback")
    assert sql and all(stmt.startswith("select") for stmt in sql)
    rooms = response.json()["room_observations"]
    assert STREAM not in json.dumps(rooms) and "token" not in json.dumps(rooms)
    by_id = {r["device_id"]: r for r in rooms}
    assert by_id[A] == {"device_id": A, "observed_at": at.isoformat(), "state": "PLAYING",
                        "station_name": "private station", "track": "Clouds", "artist": "Snow"}
    assert by_id[B]["state"] == "STANDBY"
    assert len(response.json()["active"]) == 1


@pytest.mark.parametrize("case", ["stale", "future", "pending", "not_object", "error", "location", "other-source"])
def test_open_history_cannot_overrule_conflicting_evidence(client, saved, case):
    if case == "not_object":
        saved.add(RuntimeState(key=f"device:{A}:runtime_state", value="[]"))
        saved.commit()
    else:
        poll(saved, **{
            "stale": {"age": 700},
            "future": {"age": -100},
            "pending": {"playback_pending": {"station_id": 1}},
            "error": {"playback_keepalive": {"last_error": "timeout"}},
            "location": {"selected_content_item": {"location": "https://example.invalid/another"}},
            "other-source": {"current_source": "AUX"},
        }[case])
    data = client.get("/api/stats/playback").json()
    assert data["active"] == []
    room = next(r for r in data["room_observations"] if r["device_id"] == A)
    assert room["state"] in {"STALE", "UNKNOWN"}
    assert not any(room.get(key) for key in ["track", "artist", "station_name"])


@pytest.mark.parametrize("reason", ["ip", "id", "address-reused"])
def test_ambiguous_or_protected_rooms_do_not_export_observations(client, saved, reason):
    poll(saved, age=0)
    if reason == "address-reused":
        saved.add(Device(device_id="OTHER", name="Another", ip_address="192.0.2.41"))
    else:
        key, value = ("protected_device_ids", A.lower()) if reason == "id" else ("protected_device_ips", "192.0.2.41")
        saved.add(Setting(key=key, value=value))
    saved.commit()
    data = client.get("/api/stats/playback").json()
    assert data["active"] == []
    assert [r["device_id"] for r in data["room_observations"]] == [B]


def test_physical_preset_can_store_the_station_descriptor_not_the_plain_stream(client, saved):
    descriptor = encode_orion_data(StationDescriptor("private station", STREAM))
    location = f"http://192.0.2.3:1516{ORION_STATION_PATH}?data={descriptor}"
    row = saved.scalars(select(PlayHistory).filter_by(device_id=A, ended_at=None)).one()
    row.stream_url = location
    poll(saved, age=0, selected_content_item={"location": location},
         now_playing={"track": "PRIVATE STATION", "artist": "https://example.invalid/x?token=hidden"})
    data = client.get("/api/stats/playback").json()
    room = next(r for r in data["room_observations"] if r["device_id"] == A)
    assert room["state"] == "PLAYING" and room["station_name"] == "private station"
    assert not room.get("track") and "hidden" not in json.dumps(room)
    assert len(data["active"]) == 1


def test_nonstation_live_session_keeps_its_own_statistics_not_a_previous_title(client, saved):
    row = saved.scalars(select(PlayHistory).filter_by(device_id=A, ended_at=None)).one()
    row.source = row.source_type = "AUX"
    row.station_id = None
    row.stream_url = ""
    row.station_name = "AUX"
    poll(saved, age=0, current_source="AUX", selected_content_item={},
         playback_keepalive={"playing": True, "last_source": "AUX", "last_heartbeat_at": datetime.now(UTC).isoformat()})
    data = client.get("/api/stats/playback").json()
    assert [i["device_id"] for i in data["active"]] == [A]
    room = next(r for r in data["room_observations"] if r["device_id"] == A)
    assert room["state"] == "PLAYING" and "Clouds" not in json.dumps(room)
