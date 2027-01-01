"""Reproduce the *control* portion of timed LAB startup with a simulated radio.

Run with pytest -s to compare request counts and cumulative milestones. Use
-k slow_first to contrast slow radio XML with pause at the BWAP/APRT boundary.
No Apple transport, decoder, external network or physical sound is measured.
SQLite and the real owner/backup/guard/restore paths run; wall times vary.
"""

import asyncio
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
import gc
import json
import os
import select
import socket
import threading
import time
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from basswiesn.app.services.airplay_bridge import timed_lab_app, timed_lab_control, timed_lab_owner, timed_xml_latency
from basswiesn.app.services.airplay_bridge.pilot_runner import PilotDevice
from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_provider_contract import AprtPacket, BackendEvent
from basswiesn.app.services.airplay_bridge.timed_provider_plan import prepare_timed_provider_plan
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TimedProviderRuntime
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.zone_changes import ZonePorts
from test_airplay_group_session_315 import MASTER, MEMBER
from test_airplay_group_zone_315 import Rig
from test_airplay_owned_pilot_315 import simulated_source_ports
from test_airplay_pilot_runner_315 import FakeServer
from test_airplay_timed_lab_app_500 import trial  # noqa: F401 (fixture)
from test_airplay_timed_provider_500 import _receive_frame, _wait, record, request, response_fields
from test_airplay_timed_provider_plan_500 import artifact, pilot, ports, runtime_root, topology
from test_maintenance_reboot_safety import ID, volume
from test_settings_write_safety import BUILD, info
from test_station_playback_safety import rig  # noqa: F401 (fixture)


pytestmark = pytest.mark.integration


def test_xml_observer_propagates_timeout_and_cancellation_without_storing_payloads(monkeypatch):
    latency = timed_xml_latency.XmlLatency()
    ticks = iter([0, 1_500_000, 2_000_000, 5_800_000, 8_000_000, 9_000_000])
    monkeypatch.setattr(timed_xml_latency, "monotonic_ns", lambda: next(ticks))
    calls = []

    class Client:
        async def get_xml(self, path):
            calls.append(path)
            if len(calls) == 2:
                raise TimeoutError("private-host")
            return "<info>private-device</info>"

        async def post_xml(self, path, body):
            calls.append(path)
            assert body == "<select>private-token</select>"
            raise asyncio.CancelledError

    async def run():
        phase = "PREPARING_RADIO"
        client = timed_xml_latency.MeasuredXmlClient(Client(), lambda: phase, latency)
        assert await client.get_xml("/info") == "<info>private-device</info>"
        with pytest.raises(TimeoutError, match="private-host"):
            await client.get_xml("/info")
        with pytest.raises(asyncio.CancelledError):
            await client.post_xml("/select", "<select>private-token</select>")
        assert await client.get_xml("/info?token=private") == "<info>private-device</info>"
        phase = "private-stage"
        await client.get_xml("/info")

    asyncio.run(run())
    assert calls == ["/info", "/info", "/select", "/info?token=private", "/info"]
    # Round only the aggregate, never each individual request.
    assert latency.snapshot_ms() == {"PREPARING_RADIO": {
        "GET_INFO": {"calls": 2, "raised": 1, "total": 5, "max": 3},
        "POST_SELECT": {"calls": 1, "raised": 1, "total": 1, "max": 1},
    }}


def test_cancelled_xml_read_retains_only_the_bounded_counter_in_final_receipt(trial, rig, monkeypatch):
    make, sidecar, config = trial

    async def cancel(path):
        assert path == "/info"
        raise asyncio.CancelledError("private-radio-name")

    monkeypatch.setattr(rig, "get_xml", cancel)
    receipt = asyncio.run(make(current=True).run())
    assert receipt["status"] == "FAILED"
    assert "private-radio-name" not in config.receipt_path.read_text()
    assert receipt["targets"][0]["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
    assert "release" not in sidecar.events and not rig.posts
    timings, = receipt["xml_latency_ms"]
    assert set(timings) == {"PREPARING_RADIO"}
    assert set(timings["PREPARING_RADIO"]) == {"GET_INFO"}
    row = timings["PREPARING_RADIO"]["GET_INFO"]
    assert row["calls"] == row["raised"] == 1
    assert row["total"] == row["max"] >= 0


@pytest.mark.parametrize("level,delay_ms,explicit,changed", [
    pytest.param(5, 0, False, None, id="current-5-immediate"),
    pytest.param(5, 5, False, None, id="current-5-paced"),
    pytest.param(29, 0, False, None, id="current-29-immediate"),
    pytest.param(29, 5, False, None, id="current-29-paced"),
    pytest.param(5, 5, True, 8, id="preserved-5-operator-8"),
    pytest.param(29, 5, False, 21, id="current-29-operator-21"),
])
def test_timed_owner_control_startup(trial, rig, monkeypatch, level, delay_ms, explicit, changed):
    make, sidecar, _ = trial
    rig.raw["/volume"] = volume(level)
    app = make(preserved={ID: level}) if explicit else make(current=True)
    before = rig.raw.copy()
    startup, cleanup = Counter(), Counter()
    at = {}
    exchange, get_xml, post_xml = app.exchange, rig.get_xml, rig.post_xml

    # trial freezes its lease clock for unrelated SQLite tests. Measure
    # actual owner time here; only a grant, never a status read, extends
    # the simulated sidecar's three-second lease.
    monkeypatch.setattr(timed_lab_owner, "time", time)
    expiry = None

    async def control(message):
        nonlocal expiry
        reply = await exchange(message)
        operation = message["operation"]
        if operation in {"hold", "renew", "release"}:
            expiry = time.monotonic_ns() + 3_000_000_000
        if sidecar.phase in {"HELD", "RELEASED"}:
            reply["output"]["expires_monotonic_ns"] = expiry
        if operation == "status" and sidecar.phase == "WAITING":
            assert not rig.constructed and not rig.posts
            at["producer"] = time.monotonic_ns()
        if operation == "release":
            assert rig.raw["/volume"] == volume(level)
            assert "first_play_readback" in at
            at["release"] = time.monotonic_ns()
            app.request_stop()
        elif operation == "close":
            assert "release" in at
            at["close"] = time.monotonic_ns()
            if changed is not None:
                # The operator's new level must survive source restoration.
                rig.raw["/volume"] = volume(changed)
        return reply

    async def request(method, path):
        bucket = cleanup if "release" in at else startup
        bucket[f"{method} {path}"] += 1
        await asyncio.sleep(delay_ms / 1000)

    async def read(path):
        await request("GET", path)
        raw = await get_xml(path)
        if path == "/now_playing" and "select" in at:
            if ET.fromstring(raw).findtext("playStatus") == "PLAY_STATE":
                at.setdefault("first_play_readback", time.monotonic_ns())
        return raw

    async def write(path, body):
        if path == "/select":
            assert "select" not in at and sidecar.phase == "HELD"
            assert ET.fromstring(rig.raw["/volume"]).findtext("muteenabled") == "true"
            at["select"] = time.monotonic_ns()
        await request("POST", path)
        return await post_xml(path, body)

    monkeypatch.setattr(app, "exchange", control)
    monkeypatch.setattr(rig, "get_xml", read)
    monkeypatch.setattr(rig, "post_xml", write)
    receipt = asyncio.run(asyncio.wait_for(app.run(), timeout=20))
    returned = time.monotonic_ns()
    target, = receipt["targets"]
    assert receipt["status"] == "FINISHED", target
    assert target["timed_output_released"] and target["radio_readback_verified"]
    assert not target["audible_audio_verified"]
    expected = ("CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED" if changed is not None
                else "CAPTURED_STATE_RESTORED")
    assert target["restore"] == expected
    assert rig.raw == {**before, "/volume": volume(changed if changed is not None else level)}
    assert startup["POST /select"] == 1
    assert cleanup["GET /standby"] == 1 and not cleanup["POST /volume"]
    if 1 <= level <= 5:
        assert not startup["POST /volume"]
    assert at["producer"] <= at["select"] <= at["first_play_readback"] <= at["release"] <= at["close"]
    timing = target["since_producer_ms"]
    values = [timing[key] for key in (
        "held", "radio_prepared", "silent_pull_verified", "radio_readback_verified", "output_released",
    )]
    assert values == sorted(values)
    phases_ms = target["preparation_ms"]
    assert set(phases_ms) == {"snapshot_backup", "stage_level", "station", "play_state", "listening_level"}
    assert all(type(ms) is int and ms >= 0 for ms in phases_ms.values())
    assert sum(phases_ms.values()) <= timing["radio_prepared"]
    timings, = receipt["xml_latency_ms"]
    assert set(timings) == {"PREPARING_RADIO", "VERIFYING_RADIO", "CLOSING"}
    for phases, counted in ((("PREPARING_RADIO", "VERIFYING_RADIO"), startup), (("CLOSING",), cleanup)):
        measured = Counter()
        for phase in phases:
            for name, row in timings[phase].items():
                assert 0 <= row["max"] <= row["total"] and row["raised"] == 0
                measured[name] += row["calls"]
        assert measured == {
            timed_xml_latency._ROUTES[tuple(route.split())]: count for route, count in counted.items()
        }
    print(json.dumps({
        "name": "timed_lab_control_simulation", "injected_request_ms": delay_ms,
        "policy": "PRESERVE" if explicit else "PRESERVE_CURRENT",
        "initial_volume": level, "operator_volume_after_release": changed,
        "startup_requests": startup, "cleanup_requests": cleanup,
        "startup_request_count": startup.total(), "cleanup_request_count": cleanup.total(),
        "xml_latency_ms": timings,
        "since_producer_ms": timing,
        "transport_since_producer_ms": {key: round((at[key] - at["producer"]) / 1e6, 1)
                                       for key in ("select", "first_play_readback", "release")},
        "close_ack_to_app_return_ms": round((returned - at["close"]) / 1e6, 1),
        "audible_playback": "NOT_MEASURED",
    }, sort_keys=True))


class _WireRoom:
    """Local transmitter -> authenticated Unix control -> loopback APRT."""

    def __init__(self, resources, root, target, marker, *, radio_volume=False):
        self.marker = marker
        self.target = target
        self.resources = resources
        root.mkdir(mode=0o700)
        self.runtime = resources.enter_context(TimedProviderRuntime(
            TimedBosePullProvider(instance_id=target.instance_id),
            backend_socket=root / "b", backend_uid=os.geteuid(),
            provider_host="127.0.0.1", provider_port=0, expected_apserver_ips=frozenset({"127.0.0.1"}),
            guarded_output=True, producer_wait_seconds=5, radio_volume=radio_volume,
        ))
        self.backend = resources.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
        self.backend.settimeout(4)
        self.backend.connect(str(self.runtime.backend_socket))
        self.sequence = self.offset = self.pulls = 0
        self.queue = 1
        self.peer = None
        self.send(BackendEvent.BEGIN)

    def send(self, event, *, wait=True):
        self.sequence += 1
        if event in {BackendEvent.PAUSE, BackendEvent.RESUME}:
            self.queue += 1
        sample = record(event, self.sequence, frames=128 if event is BackendEvent.AUDIO else 0,
                        fill=self.marker, queue=self.queue)
        self.backend.sendall(replace(sample, instance_id=self.target.instance_id).encode())
        if wait:
            _wait(lambda: self.runtime.session_readback.last_sequence == self.sequence)

    def _request(self):
        self.pulls += 1
        self.peer.sendall(request(sequence=self.pulls, offset=self.offset))

    def _payload(self):
        frame = response_fields(_receive_frame(self.peer))[5]
        self.offset += len(frame)
        return AprtPacket.decode(frame).payload

    def pull_while_sender_is_quiet(self):
        # A paused Apple sender can stop supplying PCM altogether. The
        # radio must still receive silence without a synthetic AUDIO event.
        assert self.runtime.output_readback.phase.value == "RELEASED"
        self._request()
        assert self._payload() == bytes(882 * 4)

    def measure_pause(self):
        # A real, pending pull must wake on PAUSE even if no further input
        # arrives. Do not include the fixture's 5 ms state poll in this time.
        self._request()
        assert not select.select([self.peer], [], [], .02)[0]
        pause = time.monotonic_ns()
        self.send(BackendEvent.PAUSE, wait=False)
        assert self._payload() == bytes(882 * 4)
        silent = time.monotonic_ns()
        self.send(BackendEvent.RESUME)
        self._request()
        # A slow source after RESUME is not a reason to replay old audio.
        assert not select.select([self.peer], [], [], .08)[0]
        fresh = time.monotonic_ns()
        self.send(BackendEvent.AUDIO, wait=False)
        assert self._payload() == bytes([self.marker]) * 512
        return {
            "pause_to_first_quiet_pull_ms": round((silent - pause) / 1e6, 2),
            "resume_to_injected_pcm_ms": round((fresh - silent) / 1e6, 2),
            "fresh_pcm_to_pull_ms": round((time.monotonic_ns() - fresh) / 1e6, 2),
        }

    def pull(self, *, paused=False):
        held = self.peer is None
        if held:
            assert self.runtime.output_readback.phase.value == "HELD"
            self.peer = self.resources.enter_context(socket.create_connection(
                ("127.0.0.1", self.runtime.bound_port), timeout=4))
            _wait(lambda: self.runtime.stats.apserver_connections == 1)
        else:
            assert self.runtime.output_readback.phase.value == "RELEASED"
        self.send(BackendEvent.AUDIO)
        self._request()
        payload = self._payload()
        if held:
            assert payload.startswith(b"RIFF") and payload[44:] == bytes(512)
            _wait(lambda: self.runtime.output_readback.has_silent_pull)
        elif paused:
            assert payload == bytes(882 * 4)
        else:
            assert payload == bytes([self.marker]) * 512


class _Room:
    """Simulated owner lease, real in-memory BWAP -> APRT pulls, no listener."""

    def __init__(self, instance):
        self.instance = instance
        self.phase = "WAITING"
        self.expires = None
        self.grants = []
        self.pulls = 0
        self.provider = TimedBosePullProvider(instance_id=instance)
        for i, event in enumerate((BackendEvent.BEGIN, BackendEvent.CONFIG), 1):
            assert self.provider.consume(replace(record(event, i), instance_id=instance))
        self.connection = self.provider.open_connection()

    def pull(self):
        assert self.phase in {"HELD", "RELEASED"} and time.monotonic_ns() < self.expires
        self.pulls += 1
        # A distinct marker per request catches a frozen/replayed first frame.
        marker = 0 if self.phase == "HELD" else 1 + self.pulls % 255
        pcm = record(BackendEvent.AUDIO, self.pulls + 2, frames=128, fill=marker)
        assert self.provider.consume(replace(pcm, instance_id=self.instance))
        frame = self.provider.answer_frame(
            self.connection, request(sequence=self.pulls, offset=0 if self.pulls == 1 else None),
        )
        audio = AprtPacket.decode(response_fields(frame)[5]).payload
        assert (audio[44:] if self.pulls == 1 else audio) == pcm.payload

    def control(self, message, active):
        operation, now = message["operation"], time.monotonic_ns()
        generation = {"process_epoch": 10, "session_generation": 1}
        if self.phase in {"HELD", "RELEASED"}:
            assert now < self.expires
        if operation in {"hold", "renew", "release"}:
            assert active and (message["epoch"], message["generation"]) == (10, 1)
            assert now < message["not_after_monotonic_ns"]
            self.expires = now + 3_000_000_000
            if operation == "hold":
                assert self.phase == "WAITING"
                self.phase = "HELD"
            if operation == "release":
                assert self.phase == "HELD" and self.pulls
                self.phase = "RELEASED"
            if self.phase == "RELEASED":
                self.grants.append(now)
        elif operation == "status" and self.phase == "HELD":
            self.pull()
        elif operation == "close":
            self.phase, self.expires = "CLOSED", None
        return {
            "status": "OK", "producer": {"active": active, **(generation if active else {})},
            "output": {"phase": self.phase, "generation": generation if self.phase != "WAITING" else None,
                       "has_silent_pull": bool(self.pulls), "expires_monotonic_ns": self.expires,
                       "close_reason": "OWNER_CLOSED" if self.phase == "CLOSED" else None},
        }


@pytest.fixture
def dual_plan(tmp_path, monkeypatch, request):
    initial = pilot(tmp_path, wait_seconds=getattr(request, "param", 20))
    initial.status_path.parent.mkdir(mode=0o700)
    targets = []
    with app_db.SessionLocal() as db:
        for identity, template in zip((MASTER, MEMBER), initial.devices, strict=True):
            device = Device(device_id=identity, ip_address=template.ip_address, name=identity,
                            model="SoundTouch 30", firmware=BUILD, info_xml=info(device_id=identity))
            db.add(device)
            targets.append(PilotDevice(identity, template.ip_address, device_fingerprint(device),
                                       template.receiver_socket))
        db.commit()
    config = replace(initial, devices=tuple(targets), master=MASTER, listen_host="10.77.0.80",
                     base_url="http://10.77.0.80:1517")
    payload = artifact()
    plan = prepare_timed_provider_plan(
        config, runtime_root=runtime_root(), provider_ports=ports(config), artifact=payload,
        topology=topology(config, payload), provider_host="10.77.0.10",
    )
    monkeypatch.setattr(timed_lab_app, "ProviderServer", FakeServer)
    monkeypatch.setattr(FakeServer, "instances", [])
    return config, plan


def test_pair_buffer_requires_exact_pair_and_preserved_current_levels(dual_plan):
    config, plan = dual_plan
    for options in ({"trial_pair_buffer": True},
                    {"trial_joint_start": True, "preserve_current_levels": True},
                    {"trial_pair_buffer": True, "preserve_current_levels": True, "trial_joint_start": True},
                    {"trial_pair_buffer": True, "preserve_current_levels": True, "trial_joint_start": 1},
                    {"trial_pair_buffer": 1, "preserve_current_levels": True},
                    {"trial_nonrealtime": True, "preserve_current_levels": True},
                    {"trial_pair_buffer": True, "trial_nonrealtime": True, "preserve_current_levels": True}):
        with pytest.raises(ValueError, match="PLAN_SCOPE_CHANGED"):
            timed_lab_app.TimedLabApp(config, app_db.SessionLocal, plan=plan, owner_digest="6" * 64,
                                      exchange=None, manage_signals=False, **options)


def _wire_pair(resources, tmp_path, config, plan, base, states, *, owner_digest,
               display_reader=None, marker=0x31, slow_requests=None, short_pair=False):
    """Independent producer/consumer sockets; XML and the host listener stay simulated."""
    # Collect cycles inherited from earlier tests before the real-time window.
    # A full collection can stall both ends of the control socket mid-renewal.
    gc.collect()
    # Exercise the actual pinned receiver variant, including owner polls
    # on builds that require the bidirectional volume channel.
    with_slider = plan.artifact.backend_patch_sha256 == timed_lab_app.RADIO_VOLUME_PATCH_SHA256
    rooms = {t.device_id: _WireRoom(resources, tmp_path / str(i), t, marker + i, radio_volume=with_slider)
             for i, t in enumerate(plan.targets)}
    control = timed_lab_control.TimedLabControl(
        tmp_path / "c.sock", owner_digest=owner_digest, deployment_digest=plan.deployment_digest,
        uid=os.geteuid(), display_reader=display_reader,
        runtimes={room.target.instance_id: room.runtime for room in rooms.values()},
    )
    control.start()
    resources.callback(control.stop)

    async def exchange(message):
        return await asyncio.to_thread(timed_lab_control.timed_control_request, control.path,
            uid=os.geteuid(), deployment_digest=plan.deployment_digest, request=message)

    def factory(device):
        client = base.client(device)
        room = rooms[device.device_id]

        async def delay(method, path):
            if slow_requests is not None and device.device_id == MASTER and room.runtime.output_readback.phase.value == "HELD":
                slow_requests[method + " " + path] += 1
                await asyncio.sleep(.04)

        class Client:
            async def get_xml(self, path):
                await delay("GET", path)
                return await client.get_xml(path)

            async def post_xml(self, path, body):
                await delay("POST", path)
                response = await client.post_xml(path, body)
                key = ET.fromstring(body)
                if path == "/key" and key.text == "MUTE" and key.get("state") == "press":
                    item = ET.fromstring(states[device.device_id]).find("ContentItem")
                    if item is not None and room.peer is None:
                        peer = (device.ip_address, 5678)
                        transport = httpx.ASGITransport(app=app.server.provider, client=peer)
                        async with httpx.AsyncClient(transport=transport) as private:
                            result = await asyncio.wait_for(private.get(item.attrib["location"]), 4)
                        assert result.status_code == 200
                        audio = result.json()["audio"]
                        assert audio["isRealtime"] is audio["streams"][0]["isRealtime"] is (not short_pair)
                        stream = urlsplit(audio["streams"][0]["streamUrl"])
                        assert (stream.scheme, stream.hostname, stream.port) == (
                            "stream", "10.77.0.10", ports(config)[device.device_id])
                        await asyncio.to_thread(room.pull)
                return response

        return Client()

    app = timed_lab_app.TimedLabApp(
        config, app_db.SessionLocal, plan=plan, owner_digest=owner_digest, exchange=exchange,
        preserve_current_levels=True, ports=ZonePorts(client=factory, guard=base.guard), manage_signals=False,
        trial_pair_buffer=short_pair, trial_radio_volume=with_slider,
    )
    return app, rooms


def _stall_first_status(monkeypatch, delayed):
    """Block the single control worker until a real local client times out."""
    dispatch = timed_lab_control.TimedLabControl.dispatch
    exchange = timed_lab_control.timed_control_request

    def blocked(control, message):
        response = dispatch(control, message)
        if message["operation"] == "status" and not delayed.is_set():
            if not delayed.wait(2):
                raise RuntimeError("expected a local status timeout")
        return response

    def observe(*args, **kwargs):
        try:
            return exchange(*args, **kwargs)
        except TimeoutError:
            if kwargs["request"]["operation"] == "status":
                delayed.set()
            raise

    monkeypatch.setattr(timed_lab_control.TimedLabControl, "dispatch", blocked)
    monkeypatch.setattr(timed_lab_control, "timed_control_request", observe)


def _room_evidence(slot, room):
    """Bounded diagnostics only; never dump the control exchange or the XML."""
    state = room.runtime.output_readback
    owner = slot.active[0] if slot.active else None
    failure = (slot.source.primary_failure if slot.source else None) or {}
    return {
        "owner_stage": slot.trial_stage or slot.progress()["trial_stage"],
        "producer_seen": owner.producer_seen if owner else slot.producer_seen,
        "terminal_cause": owner.terminal_cause if owner else slot.terminal_cause,
        "output_phase": state.phase.value,
        "close_reason": state.close_reason,
        "error": slot.error_code or slot.error,
        "source_failure": failure.get("error_code") or failure.get("error_type"),
    }


async def _pause_across_renewal(app, rooms):
    await asyncio.gather(*(asyncio.to_thread(r.send, BackendEvent.PAUSE) for r in rooms.values()))
    # A receiver updates its deadline *before* returning the ACK. A changed
    # deadline (even None on close) cannot prove that the owner saw a grant.
    deadlines = {key: r.runtime.output_readback.expires_monotonic_ns for key, r in rooms.items()}
    async with asyncio.timeout(3):
        while True:
            renewed = True
            for key, room in rooms.items():
                slot = app.slots[key]
                assert slot.active is not None, _room_evidence(slot, room)
                owner = slot.active[0]
                assert owner.progress_stage == "STREAMING", _room_evidence(slot, room)
                owner.guard()
                assert deadlines[key] is not None
                if owner._lease.expires_ns <= deadlines[key]:
                    renewed = False
            if renewed:
                break
            await asyncio.sleep(.02)
    await asyncio.gather(*(asyncio.to_thread(r.pull_while_sender_is_quiet) for r in rooms.values()))


@pytest.mark.parametrize("departure", [
    "end", "paused_end", "manual_level", "slow_first", "lost_consumer", "lost_sender", "short_pair",
    "slow_status", "lost_renew_ack",
])
def test_simultaneous_start_and_partial_departure_over_real_local_sockets(dual_plan, tmp_path, departure, monkeypatch):
    """Two cold starts; B leaves. Only the XML devices and Apple inputs are simulated."""
    config, plan = dual_plan
    radios = Rig()
    radios.held = True
    slow = departure == "slow_first"
    radios.volumes.update({MASTER: 29, MEMBER: 4} if slow else {MASTER: 4, MEMBER: 29})
    base, states = simulated_source_ports(radios)
    before = states.copy(), radios.volumes.copy()
    short_pair = departure == "short_pair"
    paused = departure in {"paused_end", "lost_renew_ack"}
    renew_attempts = []
    normal_end = departure in {"end", "paused_end", "manual_level", "slow_first", "short_pair", "slow_status"}
    delayed = threading.Event()
    if departure == "slow_status":
        _stall_first_status(monkeypatch, delayed)
    slow_requests = Counter()
    timings = {}
    expected_levels = before[1].copy()
    owner_digest = "6" * 64
    with ExitStack() as resources:
        app, rooms = _wire_pair(
            resources, tmp_path, config, plan, base, states, owner_digest=owner_digest,
            slow_requests=slow_requests if slow else None, short_pair=short_pair,
        )

        async def run():
            worker = asyncio.create_task(app.run())
            try:
                async with asyncio.timeout(12):
                    if slow:
                        member = rooms[MEMBER]
                        while member.runtime.output_readback.phase.value != "RELEASED":
                            assert not worker.done(), worker.result()["targets"]
                            await asyncio.sleep(.01)
                        await asyncio.to_thread(member.pull)
                        timings["other_while_first_is_held"] = await asyncio.to_thread(member.measure_pause)
                        assert rooms[MASTER].runtime.output_readback.phase.value == "HELD"
                    # The output can open before the app has validated its ACK.
                    while not all(room.runtime.output_readback.phase.value == "RELEASED"
                                  and app.slots[key].progress()["trial_stage"] == "STREAMING"
                                  for key, room in rooms.items()):
                        errors = [_room_evidence(slot, rooms[key]) for key, slot in app.slots.items() if slot.error]
                        assert not errors, errors
                        assert not worker.done(), worker.result().get("error_type")
                        await asyncio.sleep(.01)
                assert radios.volumes == before[1]
                await asyncio.gather(*(asyncio.to_thread(r.pull) for r in rooms.values()))
                if slow:
                    timings["first_after_release"] = await asyncio.to_thread(rooms[MASTER].measure_pause)
                if paused:
                    await _pause_across_renewal(app, rooms)
                    assert all(states[key] != before[0][key] for key in rooms)
                if departure == "manual_level":
                    # Preserve a physical adjustment through a pause and
                    # through restoration of this room only. The other
                    # receiver keeps serving its own marker uninterrupted.
                    member = rooms[MEMBER]
                    await asyncio.to_thread(member.send, BackendEvent.PAUSE)
                    radios.volumes[MEMBER] = expected_levels[MEMBER] = 7
                    await asyncio.gather(asyncio.to_thread(member.pull, paused=True),
                                         asyncio.to_thread(rooms[MASTER].pull))
                    await asyncio.to_thread(member.send, BackendEvent.RESUME)
                    await asyncio.to_thread(member.pull)
                    assert radios.volumes == expected_levels
                if normal_end:
                    await asyncio.to_thread(rooms[MEMBER].send, BackendEvent.END)
                elif departure == "lost_renew_ack":
                    # The receiver really renews. Only its response is lost;
                    # no second grant or teardown of the other room is safe.
                    exchange = app.exchange

                    async def lose_ack(message):
                        if message["operation"] == "renew" and message["instance"] == rooms[MEMBER].target.instance_id:
                            renew_attempts.append("sent")
                            reply = await exchange(message)
                            assert reply["output"]["phase"] == "RELEASED"
                            renew_attempts.append("accepted")
                            raise TimeoutError
                        return await exchange(message)

                    app.exchange = lose_ack
                elif departure == "lost_consumer":
                    rooms[MEMBER].peer.close()
                else:
                    rooms[MEMBER].backend.close()
                async with asyncio.timeout(6):
                    while states[MEMBER] != before[0][MEMBER]:
                        assert not worker.done(), worker.result()["targets"]
                        await asyncio.sleep(.01)
                assert states[MASTER] != before[0][MASTER]
                # Ending the second room must not erase the fact that its
                # verified output ran, or claim the first room ended too.
                async with asyncio.timeout(3):
                    while True:
                        progress = json.loads(config.status_path.read_text()).get("progress", {})
                        member_status = progress.get(MEMBER, {})
                        if member_status.get("trial_stage") == "ENDED":
                            break
                        assert not worker.done()
                        await asyncio.sleep(.02)
                assert member_status["timed_output_released"]
                assert radios.volumes == expected_levels
                assert member_status["first_signal_sent_ms"] is not None
                assert not {"source_failure", "device_id", "backup_id"} & set(member_status)
                assert progress[MASTER]["trial_stage"] == "STREAMING", _room_evidence(app.slots[MASTER], rooms[MASTER])
                if paused:
                    await asyncio.to_thread(rooms[MASTER].pull_while_sender_is_quiet)
                    await asyncio.to_thread(rooms[MASTER].send, BackendEvent.RESUME)
                await asyncio.to_thread(rooms[MASTER].pull)
                await asyncio.to_thread(rooms[MASTER].send, BackendEvent.END)
                await asyncio.wait_for(asyncio.shield(worker), 8)
            finally:
                app.request_stop()
                receipt = await asyncio.wait_for(worker, 15)
            return receipt

        receipt = asyncio.run(run())
        assert delayed.is_set() == (departure == "slow_status")
        if delayed.is_set():
            assert any(row.get("startup_status_timeouts") == 1 for row in receipt["targets"])
        assert receipt.get("requested_is_realtime", True) is (not short_pair)
        assert receipt["status"] == ("FINISHED" if normal_end else "FAILED"), receipt["targets"]
        assert (states, radios.volumes) == (before[0], expected_levels)
        assert len(receipt["targets"]) == 2
        if paused:
            assert not receipt.get("stop_reason")
        if departure == "lost_renew_ack":
            assert renew_attempts == ["sent", "accepted"]
        for target in receipt["targets"]:
            if paused:
                lost = departure == "lost_renew_ack" and target["device_id"] == MEMBER
                assert target["terminal_cause"] == ("CONTROL_RENEW_REJECTED" if lost else "PRODUCER_END_RECEIVED")
                assert target["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"
            manual = departure == "manual_level" and target["device_id"] == MEMBER
            assert target["restore"] == ("CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED" if manual
                                         else "CAPTURED_STATE_RESTORED")
            assert target["timed_output_released"] and not target["audible_audio_verified"]
            assert target["startup_pcm_band"] == "M18_TO_M6_DBFS"
            expected_frames = 256 if target["device_id"] == MASTER else 128
            if slow:
                expected_frames += 128 if target["device_id"] == MASTER else 256
            assert target["startup_pcm_frames"] == expected_frames + (128 if departure == "manual_level" else 0)
            assert 0 <= target["first_pcm_sent_ms"] <= target["first_signal_sent_ms"]
            failed = not normal_end and target["device_id"] == MEMBER
            assert bool(target["error_type"]) == failed
        if slow:
            assert slow_requests["POST /select"] == 1
            observed = {t["device_id"]: rows for t, rows in zip(
                receipt["targets"], receipt["xml_latency_ms"], strict=True)}
            assert observed[MASTER]["PREPARING_RADIO"]["POST_SELECT"]["calls"] == 1
            assert observed[MEMBER]["STREAMING"]["GET_NOW_PLAYING"]["calls"] > 0
            assert "POST_VOLUME" not in observed[MEMBER]["PREPARING_RADIO"]
            assert "POST_VOLUME" in observed[MASTER]["PREPARING_RADIO"]
            assert config.receipt_path.stat().st_size < 24_000
            print(json.dumps({
                "name": "timed_slow_first", "injected_first_request_ms": 40,
                "first_startup_requests": slow_requests.total(),
                "xml_latency_ms": receipt["xml_latency_ms"],
                "since_producer_ms": {t["device_id"]: t["since_producer_ms"] for t in receipt["targets"]},
                "first_signal_since_release_ms": {t["device_id"]: t["first_signal_sent_ms"] for t in receipt["targets"]},
                "bwap_to_aprt": timings, "audible_playback": "NOT_MEASURED",
            }, sort_keys=True))


@pytest.mark.parametrize("second_ms", [5, 15, 30])
def test_second_room_start_keeps_first_lease_and_pcm_alive(dual_plan, second_ms):
    """The second sender appears only after the first room has released."""
    config, plan = dual_plan
    rooms = {target.device_id: _Room(target.instance_id) for target in plan.targets}
    first, second = rooms[MASTER], rooms[MEMBER]
    by_instance = {room.instance: room for room in rooms.values()}
    radios = Rig()
    radios.held = True
    radios.volumes.update({MASTER: 5, MEMBER: 29})
    base, states = simulated_source_ports(radios)
    before = states.copy(), radios.volumes.copy()
    during = Counter()

    async def exchange(message):
        room = by_instance[message["instance"]]
        if message["operation"] == "display":
            return {"status": "OK", "instance": room.instance, "epoch": 10, "generation": 1,
                    "deployment_digest": plan.deployment_digest, "display": None}
        out = room.control(message, room is first or first.phase == "RELEASED")
        if room is second and message["operation"] == "release":
            first.pull()
            second.pull()
            app.request_stop()
        if message["operation"] == "close":
            app.request_stop()
        return out

    def factory(device):
        client = base.client(device)
        identity = device.device_id

        async def pace(method, path):
            await asyncio.sleep((5 if identity == MASTER else second_ms) / 1000)
            if second.phase == "HELD":
                during[f"{identity} {method} {path}"] += 1
                if identity == MEMBER:
                    # Interleave a first-room PCM probe with every second-room
                    # radio round trip. This is not a real-time audio clock.
                    assert first.phase == "RELEASED"
                    first.pull()

        class Client:
            async def get_xml(self, path):
                await pace("GET", path)
                return await client.get_xml(path)

            async def post_xml(self, path, body):
                await pace("POST", path)
                return await client.post_xml(path, body)

        return Client()

    app = timed_lab_app.TimedLabApp(
        config, app_db.SessionLocal, plan=plan, owner_digest="5" * 64, exchange=exchange,
        preserve_current_levels=True, ports=ZonePorts(client=factory, guard=base.guard), manage_signals=False,
    )
    receipt = asyncio.run(asyncio.wait_for(app.run(), timeout=30))
    assert receipt["status"] == "FINISHED", receipt["targets"]
    assert len(receipt["targets"]) == 2
    for target in receipt["targets"]:
        assert target["timed_output_released"] and target["radio_readback_verified"]
        assert target["restore"] == "CAPTURED_STATE_RESTORED" and not target["audible_audio_verified"]
    assert (states, radios.volumes) == before
    assert during[f"{MEMBER} POST /select"] == 1
    assert not any(key.startswith(f"{MASTER} POST") for key in during)
    assert len(first.grants) > 1
    print(json.dumps({
        "name": "timed_second_room", "injected_second_request_ms": second_ms,
        "during_second_hold": during, "first_renewals": len(first.grants) - 1,
        "first_max_grant_gap_ms": round(max(b - a for a, b in zip(first.grants, first.grants[1:])) / 1e6, 1),
        "since_producer_ms": {t["device_id"]: t["since_producer_ms"] for t in receipt["targets"]},
        "audible_playback": "NOT_MEASURED",
    }, sort_keys=True))
