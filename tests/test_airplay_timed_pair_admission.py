"""TIMED Pi foreground pair: real per-room owners and rearm, in-memory I/O only."""

import asyncio
from collections import Counter
from dataclasses import replace
import time
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Station
from basswiesn.app.services.airplay_bridge import timed_lab_app
from basswiesn.app.services.airplay_bridge.timed_provider_contract import AprtPacket, BackendEvent
from basswiesn.app.services.zone_changes import ZonePorts
from test_airplay_group_session_315 import MASTER, MEMBER
from test_airplay_group_zone_315 import Rig
from test_airplay_owned_pilot_315 import simulated_source_ports
from test_airplay_timed_provider_500 import record, request, response_fields
from test_airplay_timed_rearm import _session, watch  # noqa: F401 (fixture)
from test_airplay_timed_startup_latency import _Room, dual_plan  # noqa: F401 (fixture)

pytestmark = pytest.mark.integration


def _pause_resume(room):
    """Probe the still-owned connection after its peer has settled."""
    assert room.phase == "RELEASED"
    room.pull()
    seq = room.pulls + 2

    def send(event, delta, queue, **audio):
        message = record(event, seq + delta, queue=queue, **audio)
        return room.provider.consume(replace(message, instance_id=room.instance))

    def receive(delta):
        return room.provider.answer_frame(
            room.connection, request(sequence=room.pulls + delta, offset=None)
        )

    assert send(BackendEvent.PAUSE, 1, 2)
    assert AprtPacket.decode(response_fields(receive(1))[5]).payload == bytes(882 * 4)
    assert send(BackendEvent.RESUME, 2, 3)
    assert not send(BackendEvent.AUDIO, 3, 1, frames=128, fill=0x5A)
    assert receive(2) is None
    assert send(BackendEvent.AUDIO, 4, 3, frames=128, fill=0x77)
    assert AprtPacket.decode(response_fields(receive(2))[5]).payload == bytes([0x77]) * 512


class _PairControl:
    """Synthetic sidecar only. TimedLabApp still owns every radio operation."""

    def __init__(self, plan, scenario, volumes):
        self.rooms = {t.device_id: _Room(t.instance_id) for t in plan.targets}
        self.first, self.second = self.rooms[MASTER], self.rooms[MEMBER]
        self.by_instance = {room.instance: room for room in self.rooms.values()}
        self.deployment = plan.deployment_digest
        self.scenario = scenario
        self.volumes = volumes
        self.start = volumes.copy()
        self.commands = Counter()
        self.ends = {}
        self.anchors = {}
        self.resumed = False

    def _renew(self, room):
        if room is self.second:
            self.ends[room] = "APSERVER_DISCONNECTED" if self.scenario == "disconnect" else "PRODUCER_END_RECEIVED"
        elif self.app.slots[MEMBER].trial_stage:
            _pause_resume(room)
            self.resumed = True
            self.ends[room] = "PRODUCER_END_RECEIVED"
        else:
            room.pull()
            return
        room.phase, room.expires = "CLOSED", None
        raise OSError("simulated terminal generation")

    def _observe(self, room, op):
        assert room.phase == "RELEASED"
        # The sender starts both at 50%; neither physical level may jump.
        value = None if op == "display" else self.anchors.setdefault(room, {
            "sequence": 1, "anchor_microdb": -15_000_000, "current_microdb": -15_000_000,
            "observed_ns": time.monotonic_ns(), "blocked": False,
        })
        return {"status": "OK", "instance": room.instance, "epoch": 10, "generation": 1,
                "deployment_digest": self.deployment, op: value}

    async def exchange(self, message):
        room = self.by_instance[message["instance"]]
        op = message["operation"]
        self.commands[room, op] += 1
        if room is self.second and self.scenario == "no_status" and op == "status":
            raise TimeoutError("no second owner reply")
        if op in {"display", "volume"}:
            return self._observe(room, op)
        # No late producer until the first live grant was renewed.
        active = room is self.first or (self.scenario != "idle" and len(self.first.grants) >= 2)
        if (room is self.second and self.scenario == "lost_before_pull"
                and op == "status" and room.phase == "HELD"):
            self.ends[room] = "APSERVER_DISCONNECTED"
            room.phase, room.expires = "CLOSED", None
        if op == "renew" and room.phase == "RELEASED":
            self._renew(room)
        reply = room.control(message, active)
        if room in self.ends:
            reply["producer"]["active"] = False
            reply["output"]["close_reason"] = self.ends[room]
        if op == "release":
            assert self.volumes == self.start
            if room is self.second:
                if self.scenario == "lost_release_ack":
                    raise TimeoutError("release accepted but acknowledgement lost")
                room.pull()
        return reply


def _check_room(room, entry, control, transports, with_slider):
    scenario, second = control.scenario, control.second
    commands, ends = control.commands, control.ends
    assert not entry["audible_audio_verified"]
    assert entry["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"
    if room is second and scenario in {"idle", "no_status"}:
        assert transports[MEMBER] == 0 and not second.grants
        assert not entry["producer_seen"] and entry["backup_id"] is None
        assert entry["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
        assert {op for target, op in commands if target is second} == {"status"}
        if scenario == "no_status":
            assert commands[room, "status"] == entry["startup_status_timeouts"] == 2
            assert entry["error_code"] == "AIRPLAY_TIMED_CONTROL_READBACK_TIMEOUT"
        return
    assert commands[room, "hold"] == 1
    assert room.phase == "CLOSED"
    assert entry["restore"] == "CAPTURED_STATE_RESTORED"
    if room is second and scenario == "lost_before_pull":
        assert not entry["radio_readback_verified"] and not entry["timed_output_released"]
        assert not second.grants and not commands[room, "release"]
        assert "silent_pull_verified" not in entry["since_producer_ms"]
        assert entry["terminal_cause"] == ends[room]
        return
    assert commands[room, "release"] == 1
    assert entry["radio_readback_verified"]
    if room is second and scenario == "lost_release_ack":
        assert not entry["timed_output_released"]
        assert "output_released" not in entry["since_producer_ms"]
        assert commands[room, "close"] == 1
    else:
        assert entry["timed_output_released"]
        assert entry["terminal_cause"] == ends[room]
        if with_slider:
            assert entry["volume_control"]["slider_observed"]
            assert entry["volume_control"]["verified_level_changes"] == 0


@pytest.mark.parametrize("dual_plan,scenario,outcome", [
    (1, "idle", "PARTIAL_END"),
    (10, "no_status", "UNSETTLED"),
    (10, "late", "NATIVE_END"),
    (10, "lost_before_pull", "UNSETTLED"),
    (10, "lost_release_ack", "UNSETTLED"),
    (10, "disconnect", "DISCONNECTED"),
], indirect=["dual_plan"])
def test_timed_admission_owns_each_room_until_its_own_end(dual_plan, watch, scenario, outcome, monkeypatch):
    config, plan = dual_plan
    with_slider = scenario in {"late", "disconnect"}
    if with_slider:
        # Like radio_level_trial, simulate the candidate receiver contract
        # in this process only. No image, digest or runtime is actually approved.
        monkeypatch.setattr(timed_lab_app, "RADIO_VOLUME_PATCH_SHA256", plan.artifact.backend_patch_sha256)
    manager, ticks = watch
    host = _session(rooms=2, app=SimpleNamespace(config=config, plan=plan))
    radios = Rig()
    radios.held = True
    radios.volumes.update({MASTER: 4, MEMBER: 29})
    base, states = simulated_source_ports(radios)
    before = states.copy(), radios.volumes.copy()
    transports = Counter()
    control = _PairControl(plan, scenario, radios.volumes)

    def factory(device):
        transports[device.device_id] += 1
        return base.client(device)


    app = timed_lab_app.TimedLabApp(
        config, app_db.SessionLocal, plan=plan, exchange=control.exchange,
        owner_digest=host.args["ready"]["activation_owner_digest"], preserve_current_levels=True,
        trial_radio_volume=with_slider, trial_pair_buffer=with_slider,
        ports=ZonePorts(client=factory, guard=base.guard), manage_signals=False,
    )
    control.app = app
    with manager.watch(host.owner, **host.args) as observation:
        receipt = asyncio.run(asyncio.wait_for(app.run(), timeout=12))
        assert control.resumed, receipt["targets"]
        assert (states, radios.volumes) == before
        with app_db.SessionLocal() as db:
            assert db.query(Station).count() == 0
        assert host.actions == ["lease"]
        observation.record(receipt, returncode=0 if receipt["status"] == "FINISHED" else 1, host_stop_reason=None)

    assert host.actions == ["lease", "stop", "read", "cleanup"]
    assert manager.review().reason == outcome, receipt["targets"]
    assert receipt["hardware_validation"] == "MANUAL_REQUIRED"
    if with_slider:
        assert receipt["radio_volume_policy"] == "RADIO_FIRST_THEN_PICKUP"
        assert receipt["requested_is_realtime"] is False
        # 29 must take the muted safety stage and return to 29 before the
        # grant. No additional write may follow the sender's 50% anchor.
        assert [(key, body) for key, path, body in radios.posts if path == "/volume"] == [
            (MEMBER, "<volume>1</volume>"), (MEMBER, "<volume>29</volume>"),
        ]
    assert receipt["status"] == ("FINISHED" if scenario in {"late", "idle"} else "FAILED")
    entries = {item["device_id"]: item for item in receipt["targets"]}
    assert entries[MASTER]["terminal_cause"] == "PRODUCER_END_RECEIVED"
    for identity, room in control.rooms.items():
        _check_room(room, entries[identity], control, transports, with_slider)

    # Cooldown is not an implicit re-selection; an ambiguous grant stays blocked.
    ticks[0] += 60
    assert manager.review().state == ("MANUAL_REQUIRED" if outcome == "UNSETTLED" else "AWAITING_CONFIRMATION")
    assert manager.review().attempts == 1
