"""A stale group must not re-enlist an absent or locally removed radio."""
from xml.etree import ElementTree as ET

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal
from basswiesn.app.routers import multiroom, room_favorites
from basswiesn.app.services.device_policy import device_lock
from test_room_favorites import GROUPS, check_status, lab
from test_room_favorites import web  # noqa: F401
from test_zone_changes import ADDRESSES, MASTER, MEMBER, OTHER, request
from test_zone_changes import rig  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("recovery,standalone", [
    ("clear", "<zone/>"),
    ("remove", f'<zone master="{OTHER}"><member>{OTHER}</member></zone>'),
])
def test_stale_membership_cannot_rejoin_an_independent_room(web, rig, monkeypatch, recovery, standalone):
    lab()
    monkeypatch.setattr(room_favorites, "SoundTouchClient", rig.factory)
    group = {"name": "Evening", "master_device_id": MASTER, "member_device_ids": [MEMBER, OTHER]}
    saved = web.post(GROUPS, json=group).raise_for_status().json()
    body = {"room_group": {key: saved[key] for key in ("id", "revision")}}
    assert check_status(web, body)["state"] == "MATCHED"

    rig.fail_before = OTHER
    assert check_status(web, body)["state"] == "UNKNOWN"
    assert request("remove").status_code == 409 and not rig.posts
    rig.fail_before = ""
    rig.zones[OTHER] = standalone
    assert check_status(web, body)["state"] == "INCONSISTENT"
    blocked = request("remove")
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["error"] == "ZONE_CONFLICTING_TOPOLOGY"
    assert not rig.posts and rig.zones[OTHER] == standalone
    with app_db.SessionLocal() as db:
        assert not db.query(ConfigBackup).count()

    if recovery == "remove":
        # The user explicitly rejoins the other room before trying again.
        rig.zones[OTHER] = f'<zone master="{MASTER}"/>'
        assert check_status(web, body)["state"] == "MATCHED"
    rig.lost_reply = True
    result = request(recovery)
    assert result.status_code == 200, result.text
    assert len(rig.posts) == 1
    remaining = [node.text for node in ET.fromstring(rig.posts[0][2]).findall("member")]
    assert remaining == ([OTHER] if recovery == "remove" else [])
    assert check_status(web, body)["state"] == ("PARTIAL" if remaining else "SEPARATE")
    assert web.get(GROUPS).json() == [saved]
    assert all(not device_lock(key).locked() for key in ADDRESSES)


@pytest.mark.parametrize("action", ["remove", "clear"])
def test_local_removal_during_last_read_stops_zone_write(rig, monkeypatch, action):
    changed = False

    def factory(ip, **kwargs):
        client = rig.factory(ip, **kwargs)
        read = client.get_xml

        async def get_xml(path):
            nonlocal changed
            result = await read(path)
            if not changed and ip == ADDRESSES[OTHER] and path == "/getZone":
                with app_db.SessionLocal() as db:
                    if db.query(DeviceActionJournal).filter_by(phase="ZONE_INTENT").count():
                        db.delete(db.query(Device).filter_by(device_id=OTHER).one())
                        db.commit()
                        changed = True
            return result

        client.get_xml = get_xml
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    response = request(action)
    assert changed
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "ZONE_TARGET_CHANGED"
    assert not rig.posts
    assert all(not device_lock(key).locked() for key in ADDRESSES)
