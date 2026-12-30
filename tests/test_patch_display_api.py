"""Provider/display integration using synthetic radio evidence, never LAN traffic."""
from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, MetadataState, RuntimeState, Setting, Station
from basswiesn.app.routers import cloud, research_state
from basswiesn.app.services import display_options, station_metadata
from basswiesn.app.services.clock_metadata import CLOCK_METADATA_KEY_PREFIX, save_clock_metadata_preference
from basswiesn.app.services.display_evidence import DisplayEvidence

pytestmark = pytest.mark.integration
RADIO = "AA11BB22CC33"
SECOND = "AA11BB22CC44"
DISPLAY = f"/api/devices/{RADIO}/metadata/display"
CLOCK = f"/api/devices/{RADIO}/metadata/clock"
STATION = "display-fixture"
STREAM = "https://example.invalid/radio"
PATCHED = DisplayEvidence("patched", "receipt", True)
UNMANAGED = DisplayEvidence("unknown", "none")
INVALID = DisplayEvidence("unknown", "invalid")


@pytest.fixture
def api(monkeypatch):
    states = {RADIO: PATCHED}
    inspector = AsyncMock(return_value=DisplayEvidence("patched", "live", True))
    monkeypatch.setattr(display_options, "display_evidence", lambda device, db: states.get(device.device_id, UNMANAGED))
    monkeypatch.setattr(research_state, "inspect_display", inspector)
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id=RADIO, model="SoundTouch 30", firmware="example-build", ip_address="192.0.2.42"),
            Device(device_id=SECOND, model="SoundTouch 20", firmware="other-build", ip_address="192.0.2.43"),
            Station(name="Radio", stream_url=STREAM, provider_station_id=STATION),
            RuntimeState(key=station_metadata.cache_key(STREAM), value=json.dumps({
                "observed_timestamp": time.time(), "track": "Song", "artist": "Artist",
            })),
            MetadataState(device_id=RADIO, station_id=STATION, track="Old echo 11:30",
                          artist="Old artist", album="Old album"),
        ])
        db.commit()
        station_metadata.save_display_preference(db, RADIO, station_metadata.DisplayPreference("TRACK_ARTIST"))
        save_clock_metadata_preference(db, RADIO, enabled=False, mode="OFF")
    app = FastAPI()
    app.include_router(research_state.router)
    app.include_router(cloud.router)
    with TestClient(app) as client:
        yield client, states, inspector


def original_settings():
    # Restore compares both setup values byte for byte, not as parsed JSON.
    keys = [station_metadata.PREF_PREFIX + RADIO, CLOCK_METADATA_KEY_PREFIX + RADIO]
    with app_db.SessionLocal() as db:
        return {row.key: row.value for row in db.query(Setting).filter(Setting.key.in_(keys))}


def choose(client, profile, revision=None):
    if revision is None:
        revision = client.get(DISPLAY).json()["display_evidence"]["revision"]
    return client.put(DISPLAY + "/profile", json={"profile": profile, "expected_revision": revision})


def provider_fields(client):
    headers = {"x-basswiesn-device-id": RADIO}
    initial = client.get(f"/bmx/orion/now-playing/station/{STATION}", headers=headers)
    timed = client.post(f"/bmx/orion/reporting/station/{STATION}", headers=headers,
                        json={"eventType": "TIMED", "timeIntoTrack": 120})
    assert initial.status_code == timed.status_code == 200
    data = initial.json()
    assert timed.json()["_embedded"]["bmx_nowplaying"] == data
    return data["track"], data["artist"], data["album"]


def test_default_and_restore_keep_original_setup_keys_and_target(api):
    client, states, inspector = api
    before = original_settings()
    assert len(before) == 2
    layout = client.get(DISPLAY).json()
    assert layout["standard_text"] and layout["display_evidence"]["profile"] is None
    assert provider_fields(client) == ("Song", "Artist", "")
    assert choose(client, "title").is_success
    assert provider_fields(client) == ("Song", "", "")
    assert client.get(DISPLAY.replace(RADIO, SECOND)).json()["display_evidence"]["profile"] is None
    assert choose(client, "song").is_success
    assert provider_fields(client) == ("Song", "Artist", "")
    assert original_settings() == before
    assert choose(client, "artist").is_success
    states[RADIO] = DisplayEvidence("stock", "receipt")
    restored = client.get(DISPLAY).json()
    assert restored["mode"] == "TRACK_ARTIST" and restored["display_evidence"]["profile"] is None
    assert provider_fields(client) == ("Song", "Artist", "")
    assert original_settings() == before
    inspector.assert_not_awaited()


@pytest.mark.parametrize("profile,fields,output", [
    ("song", {"artist", "title"}, ("Song", "Artist", "")),
    ("title", {"title"}, ("Song", "", "")),
    ("artist", {"artist"}, ("", "Artist", "")),
    ("station", set(), ("Radio", "", "")),
])
def test_each_profile_suppresses_legacy_clock_and_stale_echo(api, profile, fields, output):
    client, _, inspector = api
    with app_db.SessionLocal() as db:
        save_clock_metadata_preference(db, RADIO, enabled=True, mode="APPEND")
    before = original_settings()
    response = choose(client, profile)
    assert response.status_code == 200
    saved = client.get(DISPLAY).json()
    assert response.json()["display_evidence"] == saved["display_evidence"]
    assert saved["display_evidence"]["profile"] == profile
    assert saved["mode"] == "PATCH" and set(saved["fields"]) == fields
    assert saved["presentation"] == "SEPARATE_FIELDS" and saved["radio_write"] is False
    assert saved["observation"]["radio_contacted"] is False
    clock = client.get(CLOCK).json()
    assert clock["managed_by_display_layout"] and not clock["enabled"] and clock["mode"] == "OFF"
    assert client.put(CLOCK, json={"enabled": True}).status_code == 409
    assert client.put(DISPLAY, json={"mode": "STATION"}).status_code == 409
    assert provider_fields(client) == output
    with app_db.SessionLocal() as db:
        db.query(RuntimeState).filter_by(key=station_metadata.cache_key(STREAM)).delete()
        db.commit()
    assert provider_fields(client) == ("Radio", "", "")
    assert original_settings() == before
    inspector.assert_not_awaited()


def test_unmanaged_radio_requires_inspection_and_no_legacy_key_for_station_only(api):
    client, states, inspector = api
    states[RADIO] = UNMANAGED
    with app_db.SessionLocal() as db:
        db.query(Setting).filter(Setting.key.in_([
            station_metadata.PREF_PREFIX + RADIO, CLOCK_METADATA_KEY_PREFIX + RADIO,
        ])).delete()
        db.commit()
    assert choose(client, "station").status_code == 409
    inspector.assert_not_awaited()
    result = client.post(DISPLAY + "/inspect")
    assert result.status_code == 200
    assert result.json()["inspection"]["live_verified"] is True
    saved = client.get(DISPLAY).json()
    assert "inspection" not in saved
    assert saved["display_evidence"]["previous_inspection"] is True
    assert saved["display_evidence"]["live_verified"] is False
    assert saved["display_evidence"]["profile"] is None
    assert choose(client, "station").is_success
    assert provider_fields(client) == ("Radio", "", "")
    assert original_settings() == {}
    inspector.assert_awaited_once()


@pytest.mark.parametrize("field,new_value", [("firmware", "other-build"), ("model", "SoundTouch 20")])
def test_stale_tab_and_changed_hardware_invalidate_saved_choice(api, field, new_value):
    client, _, _ = api
    first = client.get(DISPLAY).json()["display_evidence"]["revision"]
    second = choose(client, "title", first).json()["display_evidence"]["revision"]
    assert first != second
    assert choose(client, "artist", first).status_code == 409
    assert client.get(DISPLAY).json()["display_evidence"]["profile"] == "title"
    with app_db.SessionLocal() as db:
        setattr(db.query(Device).filter_by(device_id=RADIO).one(), field, new_value)
        db.commit()
    assert choose(client, "station", second).status_code == 409
    assert client.get(DISPLAY).json()["display_evidence"]["profile"] is None
    assert provider_fields(client) == ("Song", "Artist", "")


def test_concurrent_profile_update_survives_stale_save(api, monkeypatch):
    client, _, _ = api
    revision = choose(client, "title").json()["display_evidence"]["revision"]

    def competing_save(db, device, current, profile):
        # A competing selection commits after the endpoint revision check but
        # before this request's compare-and-swap. Never retry over that choice.
        display_options.save_choice(db, device, current, "artist")
        display_options.save_choice(db, device, current, profile)

    monkeypatch.setattr(research_state, "save_choice", competing_save)
    result = choose(client, "station", revision)
    assert result.status_code == 409 and result.json()["detail"]["error"] == "display_profile_unconfirmed"
    assert client.get(DISPLAY).json()["display_evidence"]["profile"] == "artist"
    assert provider_fields(client) == ("", "Artist", "")


@pytest.mark.parametrize("changes", [
    {"profile": "CUSTOM"}, {"expected_revision": "invalid"}, {"live_verified": True},
])
def test_profile_contract_rejects_bad_choices_without_changing_provider(api, changes):
    client, _, _ = api
    before = client.get(DISPLAY).json()["display_evidence"]
    body = {"profile": "station", "expected_revision": before["revision"], **changes}
    assert client.put(DISPLAY + "/profile", json=body).status_code == 422
    assert client.get(DISPLAY).json()["display_evidence"] == before
    assert provider_fields(client) == ("Song", "Artist", "")


@pytest.mark.parametrize("evidence", [INVALID, DisplayEvidence("unavailable", "model")])
def test_unconfirmed_or_missing_panel_disallows_both_layout_editors(api, evidence):
    client, states, inspector = api
    states[RADIO] = evidence
    before = original_settings()
    assert choose(client, "artist").status_code == 409
    assert client.put(DISPLAY, json={"mode": "STATION"}).status_code == 409
    assert client.put(CLOCK, json={"enabled": True}).status_code == 409
    assert client.post(DISPLAY + "/inspect").status_code == 409
    if evidence.state == "unavailable":
        inspector.assert_not_awaited()
    assert original_settings() == before


@pytest.mark.parametrize("evidence", [UNMANAGED, DisplayEvidence("bootlogo", "receipt"),
                                      DisplayEvidence("stock", "receipt")])
def test_classic_display_still_works_and_cannot_assert_patch(api, evidence):
    client, states, inspector = api
    states[RADIO] = evidence
    assert client.put(DISPLAY, json={"mode": "STATION"}).is_success
    assert client.put(DISPLAY, json={"mode": "PATCH"}).status_code == 422
    assert choose(client, "title").status_code == 409
    assert client.get(DISPLAY).json()["mode"] == "STATION"
    inspector.assert_not_awaited()


@pytest.mark.parametrize("key,value", [("protected_device_ips", "192.0.2.42"), ("protected_device_ids", RADIO)])
def test_protection_precedes_inspection_and_local_writes(api, key, value):
    client, _, inspector = api
    before = original_settings()
    with app_db.SessionLocal() as db:
        db.add(Setting(key=key, value=value))
        db.commit()
    assert client.post(DISPLAY + "/inspect").status_code == 403
    assert choose(client, "song").status_code == 403
    assert original_settings() == before
    assert client.get(DISPLAY).json()["display_evidence"]["profile"] is None
    inspector.assert_not_awaited()


@pytest.mark.parametrize("live,error", [
    (INVALID, "display_inspection_unconfirmed"),
    (DisplayEvidence("stock", "live"), "display_inspection_diverged"),
    (DisplayEvidence("patched", "live", False), "display_inspection_diverged"),
])
def test_failed_inspection_cannot_rewrite_existing_receipt(api, live, error):
    client, _, inspector = api
    before = choose(client, "artist").json()["display_evidence"]
    inspector.return_value = live
    response = client.post(DISPLAY + "/inspect")
    assert response.status_code == 409 and response.json()["detail"]["error"] == error
    assert client.get(DISPLAY).json()["display_evidence"] == before


@pytest.mark.parametrize("change,status", [("address", 409), ("protected", 403)])
def test_target_is_rechecked_after_inspection(api, change, status):
    client, states, inspector = api
    states[RADIO] = UNMANAGED

    def during_inspection(device):
        assert device.ip_address == "192.0.2.42"
        with app_db.SessionLocal() as db:
            if change == "address":
                db.query(Device).filter_by(device_id=RADIO).one().ip_address = "192.0.2.44"
            else:
                db.add(Setting(key="protected_device_ids", value=RADIO))
            db.commit()
        return DisplayEvidence("patched", "live", True)

    inspector.side_effect = during_inspection
    assert client.post(DISPLAY + "/inspect").status_code == status
    assert client.get(DISPLAY).json()["display_evidence"]["state"] == "unknown"
