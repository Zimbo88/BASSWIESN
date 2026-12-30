"""Physical room changes while a verified multiroom start is in progress."""

import json

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal
from basswiesn.app.routers import multiroom
from basswiesn.app.services.device_policy import device_lock
from test_room_favorites import check_status, has_intent, reviewed, rooms
from test_room_favorites import web  # noqa: F401
from test_zone_creation_safety import ADDRESSES, MASTER, MEMBER, request
from test_zone_creation_safety import rig  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("change", ["coordinator", "address"])
def test_first_volume_needs_unchanged_rooms_after_durable_intent(rig, monkeypatch, change):
    rig.volumes.update({MASTER: 3, MEMBER: 6})
    changed = False

    def factory(ip, **kwargs):
        client = rig.factory(ip, **kwargs)
        read = client.get_xml

        async def change_at_dispatch(path):
            nonlocal changed
            result = await read(path)
            # Move the member only *after* its final checked response. A
            # move before that is already stopped by live address policy.
            point = path == "/info" if change == "coordinator" else path == "/getZone" and ip == ADDRESSES[MEMBER]
            if not changed and point and has_intent("ZONE_CREATION_WRITE_INTENT"):
                changed = True
                if change == "coordinator":
                    rig.zones = dict.fromkeys(ADDRESSES, f'<zone master="{MEMBER}"><member>{MASTER}</member></zone>')
                else:
                    with app_db.SessionLocal() as db:
                        db.query(Device).filter_by(device_id=MEMBER).one().ip_address = "192.0.2.81"
                        db.commit()
            return result

        client.get_xml = change_at_dispatch
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    reply = request(preserve_volumes=False, set_start_volumes=True, start_volumes={MASTER: 9, MEMBER: 18})
    assert changed and reply.status_code == 409, reply.text
    detail = reply.json()["detail"]
    assert detail["status"] == "BLOCKED" and not detail["reconciliation_required"]
    expected = "ZONE_CREATION_PRECONDITION_CHANGED" if change == "coordinator" else "ZONE_CREATION_TARGET_CHANGED"
    assert detail["error"] == expected, detail["cause"]
    assert not rig.posts and rig.volumes == {MASTER: 3, MEMBER: 6}


@pytest.mark.parametrize("individual", [True, False], ids=["reverse-before-join", "leave-after-join"])
def test_manual_regroup_between_levels_stops_remaining_writes(rig, monkeypatch, individual):
    rig.volumes.update({MASTER: 6, MEMBER: 14})
    next_zone = f'<zone master="{MEMBER}"><member>{MASTER}</member></zone>' if individual else "<zone/>"

    def factory(ip, **kwargs):
        client = rig.factory(ip, **kwargs)
        post = client.post_xml

        async def change_from_radio(path, xml):
            response = await post(path, xml)
            if ip == ADDRESSES[MASTER] and path == "/volume":
                # Another controller regroups the same two known devices,
                # then a listener turns down the second room.
                rig.zones = dict.fromkeys(ADDRESSES, next_zone)
                rig.volumes[MEMBER] = 2
            return response

        client.post_xml = change_from_radio
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    policy = ({"set_start_volumes": True, "start_volumes": {MASTER: 9, MEMBER: 18}}
              if individual else {"volume": 9})
    reply = request(preserve_volumes=False, **policy)
    assert rig.volumes == {MASTER: 9, MEMBER: 2}, rig.posts
    assert rig.zones == dict.fromkeys(ADDRESSES, next_zone)
    assert [path for _, path, _ in rig.posts] == (
        ["/volume"] if individual else ["/rebroadcastlatencymode", "/rebroadcastlatencymode", "/setZone", "/volume"]
    )
    assert reply.status_code == 502, reply.text
    detail = reply.json()["detail"]
    assert detail["status"] == "DIVERGED" and detail["reconciliation_required"]
    assert not detail["automatic_retry"] and not detail["automatic_rollback"]
    assert not all(entry["ok"] for entry in detail["verification"])
    assert all(not device_lock(key).locked() for key in ADDRESSES)

    # A new explicit action may proceed from the newly observed topology.
    monkeypatch.setattr(multiroom, "SoundTouchClient", rig.factory)
    previous = len(rig.posts)
    retry = request(preserve_volumes=False, **policy)
    assert retry.status_code == 200 and all(item["ok"] for item in retry.json()["verification"])
    assert rig.volumes == {MASTER: 9, MEMBER: 18 if individual else 9}
    assert [key for key, path, _ in rig.posts[previous:] if path == "/volume"] == [MASTER, MEMBER]


def test_lost_saved_join_reply_then_offline_and_reused_member_address(web, rig, monkeypatch):
    rig.volumes.update({MASTER: 8, MEMBER: 21})
    body = rooms(web)
    approval = reviewed(web, body)
    rig.lost = "/setZone"
    offline = True

    def factory(ip, **kwargs):
        client = rig.factory(ip, **kwargs)
        read = client.get_xml

        async def lost_member(path):
            if offline and ip == ADDRESSES[MEMBER] and any(p == "/setZone" for _, p, _ in rig.posts):
                raise httpx.ReadTimeout("member disconnected after joining")
            return await read(path)

        client.get_xml = lost_member
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    reply = web.post("/api/multiroom/set", json=approval)
    assert reply.status_code == 502, reply.text
    detail = reply.json()["detail"]
    assert detail["status"] == "DIVERGED" and detail["reconciliation_required"]
    assert not detail["automatic_retry"] and not detail["automatic_rollback"]
    assert [path for _, path, _ in rig.posts] == ["/rebroadcastlatencymode", "/rebroadcastlatencymode", "/setZone"]
    writes = list(rig.posts)
    offline = False
    rig.wrong_identity = MEMBER
    rig.calls.clear()
    unavailable = check_status(web, body)
    assert unavailable["state"] == "UNKNOWN" and unavailable["observed_revision"] is None
    assert unavailable["rooms"][1]["role"] == "IDENTITY_MISMATCH"
    assert web.post("/api/multiroom/set", json=approval).status_code == 409
    assert (MEMBER, "/getZone") not in rig.calls
    rig.wrong_identity = ""
    assert check_status(web, body)["state"] == "MATCHED"
    assert web.post("/api/multiroom/set", json=approval).status_code == 409
    assert rig.posts == writes and rig.volumes == {MASTER: 8, MEMBER: 21}
    assert all(not device_lock(key).locked() for key in ADDRESSES)
    # A good coordinator read alone must not be the only evidence returned
    # for the failed join. The missing member needs its own negative result.
    assert {item["device_id"]: item["ok"] for item in detail["verification"]} == {MASTER: True, MEMBER: False}
    with app_db.SessionLocal() as db:
        failure = db.query(DeviceActionJournal).filter_by(phase="ZONE_CREATION_DIVERGED").one()
        observed = json.loads(failure.readback)
        assert MEMBER in observed[MASTER]["/getZone"] and "/getZone" not in observed[MEMBER]
