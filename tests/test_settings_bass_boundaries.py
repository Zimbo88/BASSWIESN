"""Use the real settings routes with a narrow-range, in-memory SoundTouch."""

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from test_settings_write_safety import DEVICE_ID, info, post
from test_settings_write_safety import rig  # noqa: F401

pytestmark = pytest.mark.integration
BASE = f"/api/devices/{DEVICE_ID}"


@pytest.mark.parametrize("failure", ["outside", "missing", "disabled", "foreign", "unavailable", "actual"])
def test_unconfirmed_bass_range_stops_whole_settings_batch(rig, monkeypatch, failure):
    radio, client = rig
    before = radio.get_xml

    async def read(path):
        xml = await before(path)
        if path == "/bassCapabilities":
            if failure == "unavailable":
                raise httpx.ReadTimeout("no reliable range")
            if failure == "missing":
                return xml.replace("<bassMin>-4</bassMin>", "")
            if failure == "disabled":
                return xml.replace("true", "false")
            if failure == "foreign":
                return xml.replace("<bassMin>", '<bassMin deviceID="OTHER">')
        return xml

    monkeypatch.setattr(radio, "get_xml", read)
    if failure == "actual":
        radio.bass = -6
    payload = {"values": {"volume": 3, "bass": -5 if failure == "outside" else -3}}
    assert post(client, "settings-apply", {**payload, "dry_run": True}).status_code == 200
    assert not radio.calls
    reply = post(client, "settings-apply", payload)
    assert reply.status_code == 409, reply.text
    assert reply.json()["detail"]["status"] == "BLOCKED"
    assert all(method == "GET" for method, _ in radio.calls)
    assert radio.volume == 5


def test_bass_batch_honours_reported_bound_and_zero_without_replay(rig):
    radio, client = rig
    for level in (-4, 0):
        reply = post(client, "settings-apply", {
            "values": {"bass": level}, "expected_previous": {"bass": radio.bass},
        })
        assert reply.status_code == 200 and reply.json()["changed"][0]["after"] == level
        assert radio.calls.count(("GET", "/bassCapabilities")) == 1
        assert radio.calls.index(("GET", "/bassCapabilities")) < radio.calls.index(("POST", "/bass"))
        assert radio.calls.count(("POST", "/bass")) == 1
        radio.calls.clear()


@pytest.mark.parametrize("field", ["name", "address"])
def test_settings_probe_keeps_one_identity_and_endpoint_until_final_response(rig, monkeypatch, field):
    radio, client = rig
    original = radio.get_xml

    async def read(path):
        if path == "/info" and field == "name":
            return info().replace("<name>", '<name deviceID="OTHER">')
        if path == "/now_playing" and field == "address":
            with app_db.SessionLocal() as db:
                db.query(Device).filter_by(device_id=DEVICE_ID).one().ip_address = "192.0.2.93"
                db.commit()
            return f'<nowPlaying deviceID="{DEVICE_ID}" source="STANDBY"/>'
        return await original(path)

    monkeypatch.setattr(radio, "get_xml", read)
    reply = client.get(BASE + "/settings?probe=true")
    assert reply.status_code == 409, reply.text
    assert "OTHER" not in reply.text and "192.0.2." not in reply.text
    if field == "name":
        assert not radio.calls


@pytest.mark.parametrize("change", ["foreign_limit", "narrower_after_probe"])
def test_single_bass_request_requires_current_local_limits(rig, monkeypatch, change):
    radio, client = rig
    original = radio.get_xml

    async def read(path):
        xml = await original(path)
        if path == "/bassCapabilities":
            if change == "foreign_limit":
                return xml.replace("<bassMin>", '<bassMin deviceID="OTHER">')
            if radio.calls.count(("GET", path)) == 2:
                # The initial preview accepted -3. The transaction now
                # sees a narrower range that still permits the actual -2.
                return xml.replace("<bassMin>-4", "<bassMin>-2")
        return xml

    monkeypatch.setattr(radio, "get_xml", read)
    reply = post(client, "settings/bass", {"dry_run": False, "value": -3})
    assert reply.status_code == 409
    assert all(method == "GET" for method, _ in radio.calls)
    if change == "foreign_limit":
        assert radio.calls == [("GET", "/info"), ("GET", "/bassCapabilities")]
    else:
        assert radio.calls.count(("GET", "/bassCapabilities")) == 2


def test_contradictory_info_child_stops_authorization_before_setting_read(rig, monkeypatch):
    radio, client = rig
    original = radio.get_xml

    async def read(path):
        return (await original(path)).replace("<name>", '<name deviceID="OTHER">')

    monkeypatch.setattr(radio, "get_xml", read)
    reply = post(client, "settings-apply", {"values": {"volume": 2}})
    assert reply.status_code == 409
    assert reply.json()["detail"]["code"] == "IDENTITY_MISMATCH"
    assert radio.calls == [("GET", "/info")]
