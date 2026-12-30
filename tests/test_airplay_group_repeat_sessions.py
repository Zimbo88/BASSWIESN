"""Exercise consecutive one-shot group owners; simulated XML and local receiver IPC only."""

import asyncio
import json
from xml.etree import ElementTree as ET

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.airplay_bridge.control_owner import AudioControl, AudioControlRejected
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.zone_changes import Zone, ZonePorts
from test_airplay_group_controller_315 import REAL_SLEEP, apple_event, build
from test_airplay_group_session_315 import GROUP, MASTER, MEMBER, OTHER, Inputs
from test_airplay_group_zone_315 import ADDRESSES, SELECTION, prime, rig  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("when", ["before_write", "during_zone_reply"])
def test_stop_during_formation_does_not_publish_an_active_zone(rig, monkeypatch, when):
    monkeypatch.setattr(asyncio, "sleep", REAL_SLEEP)

    async def run():
        prime(rig)
        controller, channels = await build(rig)
        channel = channels[MASTER]
        exchange = channel.exchange
        results = []
        interrupted = False

        async def stop_on_zone_hold(raw):
            nonlocal interrupted
            reply = await exchange(raw)
            if (when == "before_write" and json.loads(raw)["operation"] == "ack" and not interrupted
                    and rig.constructed and not rig.posts):
                interrupted = True
                controller.request_stop()
            return reply

        channel.exchange = stop_on_zone_hold

        def radios(device):
            client = rig.factory(device)
            send = client.post_xml

            async def post(path, body):
                nonlocal interrupted
                reply = await send(path, body)
                if when == "during_zone_reply" and path == "/setZone" and not interrupted:
                    interrupted = True
                    controller.request_stop()
                return reply

            client.post_xml = post
            return client

        async def validate(*args):
            results.append("VALIDATED")

        with app_db.SessionLocal() as db:
            result = await controller.run(
                db, db.query(Device).all(), ports=ZonePorts(client=radios, guard=enforce_ip_write_guard),
                selection=SELECTION, validate_output=validate, on_result=lambda item: results.append(item.status),
            )
        assert interrupted
        if when == "before_write":
            assert not rig.posts
        else:
            assert [p for _, p, _ in rig.posts].count("/setZone") == 2  # create, then verified removal
            assert all(Zone.parse(xml).standalone(key) for key, xml in rig.zones.items())
            assert set(rig.latency.values()) == {"SYNC_TO_ROOM"}
        assert result.status == "STOPPED" and results == ["STOPPED"]
        assert not channel.releases
        assert all(not device_lock(key).locked() for key in ADDRESSES)

    asyncio.run(asyncio.wait_for(run(), 8))


def test_hundred_consecutive_group_owners_reject_stale_replies(rig, monkeypatch):
    # Yield to the real heartbeat task without 100 wall-clock poll intervals.
    async def tick(_):
        await REAL_SLEEP(0)

    monkeypatch.setattr(asyncio, "sleep", tick)
    baseline = dict(rig.volumes)
    originals = rig.factory
    starts = 0

    def radios(device):
        # Rig's normal POST double expects exactly one START in the entire
        # database. This run deliberately retains every previous journal.
        client = originals(device)
        key = device.device_id
        read = client.get_xml

        async def get(path):
            # A real XML round trip yields to the receiver monitor. Without
            # that boundary, a full synchronous SQLite-backed formation can
            # starve its two-second IPC heartbeat on a busy test worker.
            await REAL_SLEEP(0)
            return await read(path)

        async def post(path, body):
            assert rig.held and key != OTHER
            assert all(device_lock(k).owned_by_current_task() for k in ADDRESSES)
            with app_db.SessionLocal() as db:
                journal = db.query(DeviceActionJournal).filter_by(phase="AIRPLAY_ZONE_START")
                assert journal.count() == starts
                assert journal.order_by(DeviceActionJournal.id.desc()).first().backup_ref
            rig.posts.append((key, path, body))
            if path == "/setZone":
                assert key == MASTER
                members = {node.text for node in ET.fromstring(body).findall("member")}
                for room in ADDRESSES:
                    rig.zones[room] = body if room in members | {key} else "<zone />"
            else:
                assert path == "/rebroadcastlatencymode"
                rig.latency[key] = ET.fromstring(body).attrib["mode"]
            return "<status>OK</status>"

        client.get_xml = get
        client.post_xml = post
        return client

    async def cycle(index, previous_reply):
        nonlocal starts
        case = index % 5
        rig.posts.clear()
        rig.constructed.clear()
        rig.inputs = Inputs()
        # PID and revision numbers recur on rapid reconnects; only the
        # per-activation receiver binding distinguishes this delayed sample.
        for n, record in enumerate(rig.inputs.records.values()):
            record["nonce"] = f"{index * 10 + n:032x}"
        apple_event(rig, {MASTER: GROUP, MEMBER: GROUP if case in (1, 2, 3) else ""})
        controller, channels = await build(rig)
        owner_nonce = f"{index:032x}"
        controller.audio = AudioControl(owner_nonce, controller.receivers[MASTER], clock=lambda: rig.inputs.now)
        channel = channels[MASTER]
        exchange = channel.exchange
        sample = None
        stopped = False

        async def ipc(raw):
            nonlocal sample, stopped
            reply = await exchange(raw)
            operation = json.loads(raw)["operation"]
            if operation == "observe" and sample is None:
                sample = reply
                if case == 4:
                    return previous_reply
            if operation == "ack":
                if case == 2 and rig.constructed and not rig.posts:
                    stopped = True
                    controller.request_stop()
                return json.dumps(dict(json.loads(reply), nonce=owner_nonce)).encode()
            if operation == "control" and channel.record["allow_audio"]:
                # Heartbeat pulses also carry allow_audio. Wait for the
                # verified member departure before deselecting the leader.
                if case == 1 and len(outcomes) == 1:
                    if rig.inputs.records[MEMBER]["state"] != "IDLE":
                        apple_event(rig, {MEMBER: ""})
                elif rig.inputs.records[MASTER]["state"] != "IDLE":
                    apple_event(rig, {MASTER: "", MEMBER: ""})
            return reply

        channel.exchange = ipc
        outcomes = []

        async def validate(zone, frames):
            assert frames()[MASTER].display["session"] == rig.inputs.records[MASTER]["nonce"]
            assert await zone.volumes() == tuple(sorted(baseline.items()))

        with app_db.SessionLocal() as db:
            call = controller.run(
                db, db.query(Device).all(), ports=ZonePorts(client=radios, guard=enforce_ip_write_guard),
                selection=SELECTION, validate_output=validate, on_result=lambda item: outcomes.append(item.status),
            )
            if case == 4:
                with pytest.raises(RuntimeError, match="OBSERVATION_LOST"):
                    await call
                assert not rig.constructed and not channel.releases
            else:
                starts += 1
                result = await call
                assert result.status == "STOPPED"
                if case == 2:
                    assert stopped and not channel.releases and outcomes == ["STOPPED"]
                else:
                    assert outcomes == ["ACTIVE"] * (2 if case == 1 else 1) + ["STOPPED"]
            assert sum(path == "/setZone" for _, path, _ in rig.posts) == (2 if case in (1, 3) else 0)
            assert all(Zone.parse(xml).standalone(key) for key, xml in rig.zones.items())
            assert set(rig.latency.values()) == {"SYNC_TO_ROOM"} and rig.volumes == baseline
            assert all(not device_lock(key).locked() for key in ADDRESSES)
            assert rig.held and sample is not None
            with pytest.raises(AudioControlRejected):
                await controller.audio.release()
            return sample

    async def run():
        prior = None
        for index in range(1, 101):
            prior = await asyncio.wait_for(cycle(index, prior), timeout=12)
        assert starts == 80

    asyncio.run(run())
