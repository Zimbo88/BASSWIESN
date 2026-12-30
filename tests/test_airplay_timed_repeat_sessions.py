"""Rejoin the same simulated radios and SQLite store with fresh foreground owners.

Default: two sessions. For a longer local run set BASSWIESN_AP2_REPEAT_SESSIONS=12.
Only the supervisor cooldown is virtual. UNIX grants, APRT, SQLite and owner
heartbeats use real time; no Docker, LAN, iPhone or loudspeaker is involved.
"""
import asyncio
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
import os
from threading import Event
import time
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, RuntimeState, Station
from basswiesn.app.services.airplay_bridge.display_session import display_metadata
from basswiesn.app.services.airplay_bridge.multi_instance_topology import ReceiverRequest, build_topology
from basswiesn.app.services.airplay_bridge.runtime_contract import AddressScope
from basswiesn.app.services.airplay_bridge.timed_lab_control import TimedLabControlError
from basswiesn.app.services.airplay_bridge.timed_provider_contract import BackendEvent
from basswiesn.app.services.airplay_bridge.timed_provider_plan import prepare_timed_provider_plan
from basswiesn.app.services.airplay_bridge.timed_receiver_events import TimedReceiverEventAdapter
from test_airplay_group_session_315 import MASTER, MEMBER
from test_airplay_group_zone_315 import Rig
from test_airplay_owned_pilot_315 import simulated_source_ports
from test_airplay_timed_provider_plan_500 import ports, runtime_root
from test_airplay_timed_rearm import _session, watch  # noqa: F401 (fixture)
from test_airplay_timed_receiver_events_500 import item
from test_airplay_timed_startup_latency import _wire_pair, dual_plan  # noqa: F401 (fixture)

pytestmark = pytest.mark.integration


def _fresh_pair(dual_plan, root, index):
    template, plan = dual_plan
    config = replace(template, controller_nonce=f"{index:032x}", status_path=root / "progress",
                     receipt_path=root / "receipt", stop_path=root / "stop")
    # Keep radio fingerprints fixed. Each simulated activation, including
    # its receiver instances and private deployment, must be one-use.
    receivers = [
        ReceiverRequest(
            device_id=device.device_id, display_name=f"Room {i}", listen_address="10.77.0.10",
            listen_interface="eth0", port=7000 + i,
            identity_seed=sha256(f"fixture-{index}-{i}".encode()).digest(),
        ) for i, device in enumerate(config.devices)
    ]
    topology = build_topology(receivers, runtime_artifact=plan.artifact, address_scope=AddressScope.RFC1918_LAN)
    return config, prepare_timed_provider_plan(
        config, runtime_root=runtime_root(), provider_ports=ports(config), artifact=plan.artifact,
        topology=topology, provider_host="10.77.0.10",
    )


def _titles(app):
    with app_db.SessionLocal() as db:
        assert db.query(Station).filter_by(internal=True).count() == 2
        return {
            key: display_metadata(db, db.query(Device).filter_by(device_id=key).one(), db.get(Station, slot.station_id))
            for key, slot in app.slots.items()
        }


def _metadata(plan, index):
    enabled = Event()
    titles = {t.device_id: {"track": f"Session {index} room {i}", "artist": "Fixture"}
              for i, t in enumerate(plan.targets)}
    by_instance = {t.instance_id: t.device_id for t in plan.targets}
    adapters = {
        key: TimedReceiverEventAdapter(session=f"{2*index+i:032x}", receiver_name=f"Room {i}")
        for i, key in enumerate(titles)
    }

    def observe(instance, generation):
        if not enabled.is_set():
            return None
        key = by_instance[instance]
        batch = (item("ssnc", "mdst") + item("core", "minm", titles[key]["track"].encode())
                 + item("core", "asar", b"Fixture") + item("ssnc", "mden"))
        return adapters[key].feed(batch, observed_monotonic=time.monotonic()).as_private_payload()

    return observe, enabled, titles


async def _exercise(app, rooms, radios, levels, previous_owner, index, enabled, titles):
    departing, survivor = (MEMBER, MASTER) if index % 2 else (MASTER, MEMBER)
    worker = asyncio.create_task(app.run())
    try:
        async with asyncio.timeout(12):
            while not all(room.runtime.output_readback.phase.value == "RELEASED" for room in rooms.values()):
                assert not worker.done(), worker.result()["targets"]
                await asyncio.sleep(.02)
        assert radios.volumes == levels
        assert _titles(app) == {MASTER: {}, MEMBER: {}}
        enabled.set()
        await asyncio.gather(*(asyncio.to_thread(room.pull) for room in rooms.values()))
        async with asyncio.timeout(4):
            while _titles(app) != titles:
                assert not worker.done()
                await asyncio.sleep(.03)
        if previous_owner:
            # Epoch and generation restart at the same values. Only the
            # current activation may manage its grant.
            with pytest.raises(TimedLabControlError, match="control request rejected"):
                await app.exchange(dict(operation="close", owner=previous_owner,
                                        instance=rooms[survivor].target.instance_id))
        leaving, staying = rooms[departing], rooms[survivor]
        await asyncio.to_thread(leaving.send, BackendEvent.PAUSE)
        radios.volumes[departing] += 1
        levels[departing] += 1
        await asyncio.gather(asyncio.to_thread(leaving.pull_while_sender_is_quiet), asyncio.to_thread(staying.pull))
        await asyncio.to_thread(leaving.send, BackendEvent.END)
        async with asyncio.timeout(5):
            while app.slots[departing].active is not None:
                assert not worker.done()
                await asyncio.sleep(.02)
        assert _titles(app) == {departing: {}, survivor: titles[survivor]}
        await asyncio.to_thread(staying.pull)
        await asyncio.to_thread(staying.send, BackendEvent.END)
        return await asyncio.wait_for(asyncio.shield(worker), 8)
    finally:
        if not worker.done():
            app.request_stop()
            await asyncio.wait_for(worker, 15)


def test_rejoin_pair_after_native_departure_without_carrying_over_media(dual_plan, watch, tmp_path):
    count = int(os.environ.get("BASSWIESN_AP2_REPEAT_SESSIONS", "2"))
    assert 2 <= count <= 32
    manager, ticks = watch
    radios = Rig()
    radios.held = True
    radios.volumes.update({MASTER: 22, MEMBER: 12})
    base, states = simulated_source_ports(radios)
    idle, levels = states.copy(), radios.volumes.copy()
    previous_owner = None
    for index in range(1, count + 1):
        root = tmp_path / str(index)
        root.mkdir(mode=0o700)
        config, plan = _fresh_pair(dual_plan, root, index)
        host = _session(index, rooms=2, app=SimpleNamespace(config=config, plan=plan))
        owner = host.args["ready"]["activation_owner_digest"]
        observe, enabled, titles = _metadata(plan, index)
        with manager.watch(host.owner, **host.args) as observation:
            with ExitStack() as resources:
                app, rooms = _wire_pair(
                    resources, root, config, plan, base, states, owner_digest=owner,
                    marker=0x31 + index * 2, display_reader=observe,
                )
                receipt = asyncio.run(_exercise(app, rooms, radios, levels, previous_owner, index, enabled, titles))
                assert receipt["status"] == "FINISHED", receipt["targets"]
                assert (states, radios.volumes) == (idle, levels)
                assert not app.server.live
                for room in rooms.values():
                    output = room.runtime.output_readback
                    assert output.phase.value == "CLOSED" and output.expires_monotonic_ns is None
                    assert output.close_reason == "PRODUCER_END_RECEIVED"
            assert not (root / "c.sock").exists()
            assert not any(room.runtime.backend_socket.exists() for room in rooms.values())
            with app_db.SessionLocal() as db:
                assert db.query(Station).filter_by(internal=True).count() == 0
                rows = db.query(RuntimeState).filter(RuntimeState.key.startswith("ap2-display:")).all()
                assert len(rows) == 2
                for row in rows:
                    saved = json.loads(row.value)
                    assert not saved["active"] and saved["fields"] == {}
            observation.record(receipt, returncode=0, host_stop_reason=None)
        review = manager.review()
        assert review.reason == "NATIVE_END"
        assert host.actions == ["lease", "stop", "read", "cleanup"]
        previous_owner = owner
        ticks[0] += review.wait_seconds
