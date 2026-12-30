"""Pure in-memory observations and synthetic, silent frame structure only."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_cloud_app, create_web_app
from basswiesn.app.models import Device, ProviderHealthState, RequestLog, RuntimeState, Setting
from basswiesn.app.services import provider_observation
from basswiesn.app.services.device_state import (
    _persist_provider_health,
    merge_provider_maps,
    parse_service_availability_xml,
    parse_sources_xml,
    runtime_from_now_playing,
    runtime_state_key,
)

PATH = "/api/lab/provider-observation"
HEADERS = {"Content-Type": "audio/mpeg", "X-BASSWIESN-Sample": "confirm"}
FRAME = b"\xff\xfb\x94\x00" + bytes(380)
FRAME_192 = b"\xff\xfb\xb4\x00" + bytes(572)


@pytest.fixture
def web():
    with TestClient(create_web_app(background_tasks=False)) as client:
        with app_db.SessionLocal() as db:
            row = db.query(Setting).filter_by(key="ui_mode").one_or_none()
            if row:
                row.value = "lab"
            else:
                db.add(Setting(key="ui_mode", value="lab"))
            db.commit()
        yield client


def test_lab_required_for_observations_and_local_measurements():
    with TestClient(create_web_app(background_tasks=False)) as client:
        assert client.get(PATH).status_code == 409
        assert client.post(PATH + "/sample", headers=HEADERS, content=FRAME * 20).status_code == 409


def _providers(at):
    _, sources = parse_sources_xml(
        '<sources deviceID="A"><sourceItem source="SPOTIFY" sourceAccount="private@example.invalid" status="UNAVAILABLE"/>'
        '<sourceItem source="SPOTIFY" status="UNAVAILABLE"/></sources>',
        at.isoformat(),
        expected_device_id="A",
    )
    _, services = parse_service_availability_xml(
        '<serviceAvailability><services><service type="SPOTIFY" isAvailable="true"/></services></serviceAvailability>',
        at.isoformat(),
    )
    return merge_provider_maps(sources, services)


def _player(at):
    player = runtime_from_now_playing(
        '<nowPlaying source="SPOTIFY"><ContentItem source="SPOTIFY" sourceAccount="private@example.invalid"/>'
        "<playStatus>PLAY_STATE</playStatus><track>PRIVATE_TRACK</track></nowPlaying>"
    )
    player["playback_keepalive"] = {
        "last_heartbeat_at": at.isoformat(),
        "last_keepalive_at": at.isoformat(),
        "consecutive_failures": 0,
        "last_source": "SPOTIFY",
        "playing": True,
        "last_read_endpoints": ["/now_playing", "/volume"],
    }
    return player


def test_four_distinct_readbacks_and_protected_room(web, monkeypatch):
    monkeypatch.setattr(
        provider_observation, "is_device_access_protected", lambda ip, device_id: device_id == "E"
    )
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        for i, key in enumerate("ABCDE"):
            db.add(Device(device_id=key, name=f"Room {key}", ip_address=f"192.0.2.{i + 1}"))
        # This is the evidence path of an actual provider-status read.
        _persist_provider_health(db, "A", _providers(now), observed_at=now)
        db.add(RuntimeState(key=runtime_state_key("B"), value=json.dumps(_player(now))))
        db.add(RuntimeState(key=runtime_state_key("C"), value="{"))
        db.add(
            ProviderHealthState(
                device_id="D",
                provider_id="SPOTIFY",
                source="SPOTIFY",
                state="HEALTHY",
                availability="AVAILABLE",
            )
        )
        db.commit()
    response = web.get(PATH)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    report = response.json()
    assert [r["name"] for r in report["rooms"]] == [f"Room {v}" for v in "ABCD"]
    a, b, c, d = report["rooms"]
    assert a["source_available"]["value"] is False
    assert a["service_available"]["value"] is True
    assert a["spotify_playing"]["value"] is None
    assert b["spotify_selected"]["value"] is b["spotify_playing"]["value"] is True
    assert b["service_available"]["value"] is None
    for room in (c, d):
        assert room["source_available"]["value"] is room["spotify_playing"]["value"] is None
    for key in (
        "account_verified",
        "connect_discovery_verified",
        "radio_contacted",
        "audible_output_verified",
    ):
        assert report[key] is False
    assert all(v not in response.text for v in ("private@", "192.0.2.", "PRIVATE_TRACK"))


def test_snapshot_scopes_and_separate_provider_clocks(web):
    at = datetime.now(UTC) - timedelta(seconds=2)
    providers = _providers(at)
    providers["SPOTIFY"]["source_seen_at"] = (at - timedelta(days=1)).isoformat()
    first = _player(at) | {"providers": providers}
    first["playback_keepalive"]["consecutive_failures"] = 1
    second = _player(at)
    second["playback_keepalive"]["playback_started_at"] = (at + timedelta(seconds=1)).isoformat()
    third = _player(at)
    third["selected_content_item"]["source"] = "AIRPLAY"
    fourth = _player(at + timedelta(days=1))
    with app_db.SessionLocal() as db:
        for key, state in zip("ABCD", (first, second, third, fourth), strict=True):
            db.add(Device(device_id=key, name=key))
            db.add(RuntimeState(key=runtime_state_key(key), value=json.dumps(state)))
        db.commit()
    rows = web.get(PATH).json()["rooms"]
    assert rows[0]["source_available"]["freshness"] == "STALE"
    assert rows[0]["source_available"]["value"] is None
    assert rows[0]["service_available"]["value"] is True
    assert rows[1]["spotify_selected"]["freshness"] == "STALE"
    assert all(r["spotify_playing"]["value"] is None for r in rows)


def test_service_callbacks_do_not_invent_accounts_quality_or_entitlements():
    with TestClient(create_cloud_app()) as client:
        for path in ("/serviceSettings", "/getServiceSettings"):
            for fn in (client.get, client.post):
                response = fn(path)
                assert response.status_code == 200
                assert all(response.json()[k] is None for k in ("region", "quality", "premium"))
        xml = client.get("/streaming/account/EXAMPLE/provider_settings")
        assert xml.status_code == 200 and "<providerSettings/>" in xml.text
        for path in ("/setMusicServiceAccount", "/setMusicServiceOAuthAccount"):
            for payload, expected in (
                ('<account source="Spotify"><account>private@example.invalid</account></account>', "SPOTIFY"),
                (json.dumps({"source": "private@example.invalid", "token": "PRIVATE_VALUE"}), "UNKNOWN"),
                (json.dumps({"source": "SPOTIFY", "service": "AMAZON"}), "UNKNOWN"),
                ('<opaque source="SPOTIFY">', "UNKNOWN"),
                ("x" * 17000, "UNKNOWN"),
            ):
                result = client.post(path, content=payload)
                assert result.status_code == 200
                assert "private@" not in result.text and "PRIVATE_VALUE" not in result.text
                assert result.json()["source"] == expected
                assert result.json()["status"] == "unsupported"
                assert result.json()["loggedInState"] is None
                assert result.json()["authenticationVerified"] is result.json()["accountLinked"] is False
    with app_db.SessionLocal() as db:
        assert all(
            "private@" not in log.body and "PRIVATE_VALUE" not in log.body for log in db.query(RequestLog)
        )


def test_measure_complete_vbr_sample_only(web):
    response = web.post(PATH + "/sample", headers=HEADERS, content=(FRAME + FRAME_192) * 100)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert response.json() == {
        "origin": "USER_FILE_ONLY",
        "codec": "MPEG-1 Layer III",
        "frames": 200,
        "sample_rate_hz": 48000,
        "channels": 2,
        "duration_ms": 4800,
        "mean_kbps": 160,
        "min_header_kbps": 128,
        "max_header_kbps": 192,
    }


def test_measurement_rejects_non_audio_ambiguous_or_incomplete_samples(web):
    path = PATH + "/sample"
    assert web.post(path, content=FRAME * 12).status_code == 400
    assert (
        web.post(path, headers=HEADERS | {"Content-Type": "text/plain"}, content=FRAME * 12).status_code
        == 415
    )
    for payload in (FRAME * 9, FRAME * 10 + b"X", b"ID3" + FRAME * 10, b"https://example.invalid/path"):
        assert web.post(path, headers=HEADERS, content=payload).status_code == 422
    assert web.post(path, headers=HEADERS, content=FRAME * 2800).status_code == 413
