"""Two independent AP2 receivers, with the observed radio-before-Orion ordering."""

import asyncio
from collections import Counter
from dataclasses import replace
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal, Station
from basswiesn.app.services.airplay_bridge import timed_lab_app
from basswiesn.app.services.airplay_bridge.timed_lab_control import TimedLabControlError
from basswiesn.app.services.airplay_bridge.timed_provider_plan import prepare_timed_provider_plan
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TIMED_OUTPUT_PRODUCER_END
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from basswiesn.app.services.zone_changes import ZonePorts
from test_airplay_group_session_315 import MASTER, MEMBER
from test_airplay_group_zone_315 import Rig
from test_airplay_owned_pilot_315 import simulated_source_ports
from test_airplay_timed_provider_plan_500 import ports, runtime_root, topology
from test_airplay_timed_startup_latency import _Room, dual_plan  # noqa: F401 (fixture)
from test_maintenance_reboot_safety import now

pytestmark = pytest.mark.integration


@pytest.fixture(params=["SoundTouch 30", "SoundTouch Portable"])
def held_pair(dual_plan, request):
    config, plan = dual_plan
    wake = {MASTER: 10, MEMBER: 10}
    if request.param == "SoundTouch Portable":
        # Rebuild the plan from the changed inventory before any receiver
        # exists. Both the DB and simulated /info must identify the Portable.
        with app_db.SessionLocal() as db:
            device = db.query(Device).filter_by(device_id=MEMBER).one()
            device.model = request.param
            device.info_xml = (device.info_xml.replace("SoundTouch 30", device.model)
                               .replace("mojo", "taigan").replace("0x0924", "0x0925"))
            db.commit()
            first, second = config.devices
            config = replace(config, devices=(first, replace(second, fingerprint=device_fingerprint(device))))
        plan = prepare_timed_provider_plan(
            config, runtime_root=runtime_root(), provider_ports=ports(config), artifact=plan.artifact,
            topology=topology(config, plan.artifact), provider_host="10.77.0.10",
        )
        wake[MEMBER] = 30
    return config, plan, wake


@pytest.mark.parametrize("fault", [
    "none", "joint_start", "joint_long", "joint_default", "takeover", "lost_hold", "draining", "withdraw_bad",
    "withdraw_display", "other_room", "manual_level",
    "invalid_source", "unverified_close", "standby_reply_lost",
])
def test_held_pair_requires_each_own_descriptor_and_readback(held_pair, monkeypatch, fault):
    config, plan, wake_levels = held_pair
    joint_start = fault in {"joint_start", "joint_long", "joint_default"}
    pair_realtime = fault in {"joint_long", "joint_default"}
    withdrawal = {"withdraw_bad": "volume", "withdraw_display": "display"}.get(fault)
    # Match the isolated radio-volume fixture. No approval of a native artifact.
    monkeypatch.setattr(timed_lab_app, "RADIO_VOLUME_PATCH_SHA256", plan.artifact.backend_patch_sha256)
    targets = {target.device_id: target for target in plan.targets}
    by_instance = {target.instance_id: target.device_id for target in plan.targets}
    rooms = {key: _Room(target.instance_id) for key, target in targets.items()}
    radios = Rig()
    radios.held = radios.source_normalization = True
    radios.volumes.update({MASTER: 21, MEMBER: 32})
    base, states = simulated_source_ports(radios)
    before, levels = states.copy(), radios.volumes.copy()
    selected, locations, callbacks = {}, {}, []
    both_selected = asyncio.Event()
    releases, checks = Counter(), Counter()
    closing_reads = Counter()
    accepted = set()

    async def exchange(message):
        key = by_instance[message["instance"]]
        room, op = rooms[key], message["operation"]
        if withdrawal is not None and key == MEMBER:
            if op == withdrawal and all(peer.phase == "RELEASED" for peer in rooms.values()):
                # The sender removes only one room. No global stop yet:
                # the final slider or display read races that receiver's END.
                room.phase, room.expires = "CLOSED", None
                raise TimedLabControlError("receiver has ended")
            if op == "status" and room.phase == "CLOSED":
                ended = room.control(message, True)
                ended["producer"]["active"] = False
                ended["output"]["close_reason"] = TIMED_OUTPUT_PRODUCER_END
                return ended
        if op in {"volume", "display"}:
            assert room.phase == "RELEASED"
            return {"status": "OK", "instance": room.instance, "epoch": 10, "generation": 1,
                    "deployment_digest": plan.deployment_digest, op: None}
        if op == "status" and room.phase == "HELD":
            checks[key] += 1
            if key not in accepted:
                # The real APServer cannot pull before receiving its endpoint.
                return room.control({**message, "operation": "snapshot"}, True)
            if key == MEMBER and fault == "lost_hold":
                room.phase, room.expires = "CLOSED", None
        if op == "release":
            releases[key] += 1
            if joint_start:
                assert accepted == {MASTER, MEMBER} and all(peer.pulls for peer in rooms.values())
            assert key in accepted and states[key] == selected[key]
            assert radios.volumes[key] == levels[key] and room.pulls
        reply = room.control(message, True)
        if key == MEMBER and op == "close" and fault == "unverified_close":
            reply["output"]["close_reason"] = "OWNER_LEASE_EXPIRED"
        if op == "release":
            room.pull()
        return reply

    async def resolve(key):
        await both_selected.wait()
        target = targets[key]
        other = MEMBER if key == MASTER else MASTER
        transport = httpx.ASGITransport(app=app.server.provider, client=(target.radio_ip, 5311))
        async with httpx.AsyncClient(transport=transport) as client:
            foreign = await client.get(locations[other])
            assert foreign.status_code == 403 and "streamUrl" not in foreign.text
            result = await client.get(locations[key])
            assert result.status_code == 200 and rooms[key].phase == "HELD"
            assert radios.volumes[key] == wake_levels[key] and not rooms[key].pulls
            with app_db.SessionLocal() as db:
                gate = load_playback_safety_gate(db, key, timed_station_key=app.slots[key].station_key)
                assert gate["state"] == "ARMED" and gate["station_id"] == app.slots[key].station_id
            audio = result.json()["audio"]
            stream = urlsplit(audio["streams"][0]["streamUrl"])
            assert (stream.scheme, stream.hostname, stream.port) == (
                "stream", target.provider_host, target.provider_port,
            )
            assert audio["isRealtime"] is audio["streams"][0]["isRealtime"] is pair_realtime
            accepted.add(key)
            states[key] = now("AUX", "PLAY_STATE") if key == MEMBER and fault == "takeover" else selected[key]

    def factory(device):
        client = base.client(device)
        key = device.device_id
        post = client.post_xml
        read = client.get_xml
        info_xml = device.info_xml

        async def read_device(path):
            if rooms[key].phase == "CLOSED" and path == "/now_playing":
                # Restore reads twice; power checks START, backup and intent.
                # The sixth read is the final AP2 fence before the actual GET.
                closing_reads[key] += 1
                if key == MEMBER and closing_reads[key] == 6 and (withdrawal is not None or fault in {
                    "draining", "other_room", "manual_level", "invalid_source", "unverified_close",
                }):
                    content = selected[MASTER] if fault == "other_room" else selected[key]
                    states[key] = content.replace("PLAY_STATE", "BUFFERING_STATE")
                    if fault == "manual_level":
                        radios.volumes[key] += 1
                    if fault == "invalid_source":
                        states[key] = now("INVALID_SOURCE", "INVALID_SOURCE", "")
            if path == "/info":
                return info_xml
            reply = await read(path)
            if key == MEMBER and path == "/standby" and fault == "standby_reply_lost":
                raise TimeoutError("simulated loss after actual standby")
            return reply

        async def wake(path, body):
            reply = await post(path, body)
            if path == "/select":
                assert key not in selected
                locations[key] = ET.fromstring(body).attrib["location"]
                selected[key] = states[key]
                # The wake level is independent of the selected listening
                # volume. A previous item can claim PLAY until Orion responds.
                radios.volumes[key] = wake_levels[key]
                states[key] = (now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "old-station") if key == MASTER
                               else now("INVALID_SOURCE", "INVALID_SOURCE", ""))
                callbacks.append(asyncio.create_task(resolve(key)))
                if len(selected) == 2:
                    both_selected.set()
            return reply

        client.get_xml, client.post_xml = read_device, wake
        return client

    app = timed_lab_app.TimedLabApp(
        config, app_db.SessionLocal, plan=plan, owner_digest="5" * 64, exchange=exchange,
        preserve_current_levels=True, trial_radio_volume=True,
        trial_held_station=True, trial_pair_buffer=not pair_realtime,
        trial_pair_realtime=fault == "joint_long", trial_joint_start=joint_start,
        ports=ZonePorts(client=factory, guard=base.guard), manage_signals=False,
    )

    async def run():
        async with asyncio.timeout(12):
            async with asyncio.TaskGroup() as group:
                task = group.create_task(app.run())
                while not task.done():
                    if all(room.phase in {"RELEASED", "CLOSED"} for room in rooms.values()):
                        if withdrawal is not None:
                            if app.slots[MEMBER].active is not None:
                                await asyncio.sleep(.01)
                                continue
                            assert app.slots[MEMBER].terminal_cause == TIMED_OUTPUT_PRODUCER_END
                            assert states[MEMBER] == before[MEMBER]
                            assert rooms[MASTER].phase == "RELEASED" and states[MASTER] == selected[MASTER]
                        app.request_stop()
                        break
                    await asyncio.sleep(.01)
                await asyncio.gather(*callbacks)
            return task.result()

    receipt = asyncio.run(run())
    entries = {item["device_id"]: item for item in receipt["targets"]}
    closing = {key: latency["CLOSING"] for key, latency in zip(entries, receipt["xml_latency_ms"], strict=True)}
    clean = joint_start or withdrawal is not None or fault in {"none", "draining"}
    if withdrawal == "display":
        assert entries[MEMBER]["display_end_race"] is True
        assert entries[MEMBER]["display_degraded"] is False
        assert not entries[MASTER].get("display_end_race")
    if joint_start:
        delta = receipt["pair_release_ack_delta_ms"]
        assert type(delta) is int and delta >= 0
    else:
        assert "pair_release_ack_delta_ms" not in receipt
    assert accepted == {MASTER, MEMBER} and locations[MASTER] != locations[MEMBER]
    assert receipt["held_station_trial"] and receipt["hardware_validation"] == "MANUAL_REQUIRED"
    assert receipt["requested_is_realtime"] is pair_realtime
    assert not any(path == "/setZone" for _, path, _ in radios.posts)
    for key in targets:
        entry = entries[key]
        assert not entry["audible_audio_verified"] and rooms[key].phase == "CLOSED"
        assert sum(k == key and path == "/select" for k, path, _ in radios.posts) == 1
        if key == MEMBER and fault in {"takeover", "lost_hold"}:
            assert releases[key] == 0 and not entry["timed_output_released"]
            assert not entry["radio_readback_verified"]
            assert entry["restore"] == "MANUAL_REQUIRED"
            assert entry["station_cleanup"] == "RETAINED"
            if fault == "takeover":
                assert states[key] == now("AUX", "PLAY_STATE")
                assert [path for k, path, _ in radios.posts if k == key][-1] == "/select"
            else:
                assert checks[key] == 2
                assert radios.volumes[key] != levels[key]
            continue
        assert checks[key] >= 3 and releases[key] == 1
        assert entry["radio_readback_verified"] and entry["timed_output_released"]
        counts = closing[key]
        with app_db.SessionLocal() as db:
            ledger = db.query(DeviceActionJournal).filter_by(device_id=key, action="power_action").order_by(
                DeviceActionJournal.id).all()
            assert [row.phase for row in ledger[:2]] == ["POWER_START", "POWER_WRITE_INTENT"]
            last_phase, error = ledger[-1].phase, ledger[-1].error_category
        if key == MEMBER and not clean:
            assert entry["restore"] == "MANUAL_REQUIRED" and entry["station_cleanup"] == "RETAINED"
            if fault == "standby_reply_lost":
                assert last_phase == "POWER_PENDING_READBACK"
                assert counts["GET_STANDBY"]["calls"] == counts["GET_STANDBY"]["raised"] == 1
                assert closing_reads[key] == 7 and states[key] == before[key]
            else:
                assert "GET_STANDBY" not in counts and closing_reads[key] == 6
                assert (last_phase, error) == ("BLOCKED", "WRITE_PRECONDITION_FAILED")
            continue
        assert last_phase == "POWER_COMPLETED"
        assert counts["GET_STANDBY"]["calls"] == 1 and not counts["GET_STANDBY"]["raised"]
        for field in ("GET_INFO", "GET_NOW_PLAYING", "GET_VOLUME", "GET_ZONE", "GET_PRESETS"):
            assert counts[field]["calls"] == 8 and not counts[field]["raised"]
        assert entry["restore"] == "CAPTURED_STATE_RESTORED"
        assert entry["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"
        assert (states[key], radios.volumes[key]) == (before[key], levels[key])
    assert receipt["status"] == ("FINISHED" if clean else "MANUAL_REQUIRED")
    with app_db.SessionLocal() as db:
        retained = {row.id for row in db.query(Station).all()}
        assert retained == (set() if clean else {app.slots[MEMBER].station_id})
