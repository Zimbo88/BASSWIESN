"""A sender naming the coordinator must not point at a different room."""
import asyncio

import pytest

from basswiesn.app.routers import multiroom
from test_lab_scenes import ROOMS, rig, web  # noqa: F401
from test_room_favorites import has_intent
from test_scenario_confirmation import CLASSIC, _approval
from test_zone_changes import ADDRESSES as DEPARTING_IP, MASTER as COORDINATOR, OTHER, request
from test_zone_changes import rig as departing  # noqa: F401
from test_zone_creation_safety import ADDRESSES, MASTER, MEMBER

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("sender,valid", [
    ("192.0.2.111", False), (ADDRESSES[MEMBER], False),
    ("::ffff:" + ADDRESSES[MASTER], True), ("0.0.0.0", True),
])
def test_scene_needs_consistent_sender_before_applying_common_volume(web, rig, monkeypatch, sender, valid):
    async def no_wait(_):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    rig.volumes.update({MASTER: 2, MEMBER: 1})
    saved = web.post(CLASSIC, json={**ROOMS, "preserve_volumes": False, "volume": 5}).raise_for_status().json()
    base = f"{CLASSIC}/{saved['id']}"
    approval = _approval(web, base)

    def factory(ip, **kwargs):
        client = rig.factory(ip, **kwargs)
        read = client.get_xml

        async def get_xml(path):
            if (path == "/getZone" and ip == ADDRESSES[MEMBER]
                    and any(p == "/setZone" for _, p, _ in rig.posts)):
                return f'<zone master="{MASTER}" senderIPAddress="{sender}" senderIsMaster="true"/>'
            return await read(path)

        client.get_xml = get_xml
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    reply = web.post(base + "/activate", json=approval)
    levels = [identity for identity, path, _ in rig.posts if path == "/volume"]
    assert sum(path == "/setZone" for _, path, _ in rig.posts) == 1
    if valid:
        assert reply.status_code == 200 and levels == [MASTER, MEMBER], reply.text
        assert rig.volumes == {MASTER: 5, MEMBER: 5}
    else:
        assert reply.status_code == 502 and not levels, reply.text
        assert rig.volumes == {MASTER: 2, MEMBER: 1}
        detail = reply.json()["detail"]
        assert detail["reconciliation_required"] and not detail["automatic_retry"]
        assert not detail["verification"][1]["ok"]


@pytest.mark.parametrize("stage", ["first", "after-intent", "after-write", "consistent"])
def test_removing_another_member_checks_retained_room_sender_at_each_stage(departing, monkeypatch, stage):
    def factory(ip, **kwargs):
        client = departing.factory(ip, **kwargs)
        read = client.get_xml

        async def get_xml(path):
            if path == "/getZone" and ip == DEPARTING_IP[OTHER]:
                sender = DEPARTING_IP[COORDINATOR]
                if (stage == "first" or (stage == "after-intent" and has_intent("ZONE_INTENT"))
                        or (stage == "after-write" and departing.changed)):
                    sender = DEPARTING_IP[OTHER]
                return f'<zone master="{COORDINATOR}" senderIPAddress="{sender}" senderIsMaster="true"/>'
            return await read(path)

        client.get_xml = get_xml
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    departing.lost_reply = True
    result = request("remove")
    if stage == "consistent":
        assert result.status_code == 200 and result.json()["verified"], result.text
        assert len(departing.posts) == 1
    elif stage == "after-write":
        assert result.status_code == 502 and len(departing.posts) == 1, result.text
        detail = result.json()["detail"]
        assert detail["reconciliation_required"] and not detail["automatic_retry"]
        assert not detail["verification"][OTHER]["ok"]
    else:
        assert result.status_code == 409 and not departing.posts, result.text
        assert not result.json()["detail"]["reconciliation_required"]
