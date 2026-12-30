"""Use the staged app owner with real SQLite/transactions and simulated I/O."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import ExitStack
from dataclasses import replace
import json
import os
import socket
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from basswiesn.app import db as app_db
from basswiesn.app.core.errors import ProtectionPolicyUnavailable
from basswiesn.app.models import Device, Preset, Station
from basswiesn.app.services.airplay_bridge.display_session import display_metadata
from basswiesn.app.routers import cloud
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.airplay_bridge import timed_lab_app, timed_lab_owner, timed_provider_runtime
from basswiesn.app.services.airplay_bridge import timed_lab_control
from basswiesn.app.services.airplay_bridge.timed_receiver_events import TimedReceiverEventAdapter
from basswiesn.app.services.airplay_bridge.pilot_runner import PilotDevice
from basswiesn.app.services.airplay_bridge.timed_lab_app import TimedLabApp, TimedProviderMux
from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_provider_contract import (
    MUTED_MICRODB, AprtPacket, BackendEvent, TimedAudioRecord,
)
from basswiesn.app.services.airplay_bridge.timed_provider_plan import prepare_timed_provider_plan
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
    TimedOutputGeneration,
    TimedOutputPhase,
    TimedProviderRuntime,
)
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety, lock_audio_safety
from basswiesn.app.services.zone_changes import ZonePorts
from test_airplay_timed_provider_500 import _receive_frame, _wait, record, request, response_fields, runtime
from test_airplay_timed_provider_plan_500 import artifact, pilot, runtime_root, topology
from test_airplay_timed_receiver_events_500 import item
from test_maintenance_reboot_safety import ID, now, volume
from test_station_playback_safety import rig

pytestmark = pytest.mark.integration
_SLEEP = asyncio.sleep


@pytest.fixture
def trial(rig, tmp_path, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _SLEEP)
    # These SQLite tests assert ownership and write ordering, not wall-clock
    # leases. Keep the fake sidecar and owner on the same simulated clock;
    # synchronous test fixture I/O must not consume a simulated radio lease.
    monkeypatch.setattr(timed_lab_app, "time", SimpleNamespace(monotonic=lambda: 30.0))
    clock = SimpleNamespace(monotonic_ns=lambda: 30_000_000_000)
    monkeypatch.setattr(timed_lab_owner, "time", clock)
    rig.device.ip_address = "10.77.0.41"
    rig.db.commit()
    initial = pilot(tmp_path, lifetime_seconds=1.5)
    initial.status_path.parent.mkdir(mode=0o700)
    device = PilotDevice(ID, rig.device.ip_address, device_fingerprint(rig.device), initial.devices[0].receiver_socket)
    config = replace(initial, devices=(device,), master=ID, wait_seconds=1,
                     listen_host="10.77.0.80", base_url="http://10.77.0.80:1517")
    payload = artifact()
    plan = prepare_timed_provider_plan(
        config, runtime_root=runtime_root(), provider_ports={ID: 18091}, artifact=payload,
        topology=topology(config, payload), provider_host="10.77.0.10",
    )
    fake = SimpleNamespace(phase="WAITING", generation=None, active=True, events=[], tap=lambda *_: None,
                           exchange_override=None, backend_patch_sha256=payload.backend_patch_sha256)
    generation = {"process_epoch": 3, "session_generation": 7}
    owner_digest = "5" * 64

    class Listener:
        def __init__(self, app, cfg):
            assert isinstance(app, TimedProviderMux)
            assert cfg is config
            self.live = False
            fake.provider_app = app

        async def start(self):
            fake.events.append("listener_start")
            self.live = True

        async def close(self):
            fake.events.append("listener_close")
            self.live = False

    async def exchange(request):
        assert request["owner"] == owner_digest
        assert request["instance"] == plan.targets[0].instance_id
        operation = request["operation"]
        fake.events.append(operation)
        if fake.exchange_override is not None:
            return await fake.exchange_override(request)
        if operation == "volume_feedback":
            assert fake.phase == "RELEASED"
            assert (request["epoch"], request["generation"]) == (3, 7)
            assert request["not_after_monotonic_ns"] > time.monotonic_ns()
            return {"status": "OK", "instance": request["instance"], "epoch": 3,
                    "generation": 7, "deployment_digest": plan.deployment_digest,
                    "queued": fake.feedback(request)}
        if operation in {"volume", "volume_resume"}:
            assert fake.phase == "RELEASED"
            assert (request["epoch"], request["generation"]) == (3, 7)
            if operation == "volume_resume":
                assert request["not_after_monotonic_ns"] > time.monotonic_ns()
            return {"status": "OK", "instance": request["instance"], "epoch": 3,
                    "generation": 7, "deployment_digest": plan.deployment_digest,
                    "volume": fake.slider(request)}
        if operation == "display":
            assert fake.phase == "RELEASED"
            assert (request["epoch"], request["generation"]) == (3, 7)
            reply = {"status": "OK", "instance": request["instance"], "epoch": 3,
                     "generation": 7, "deployment_digest": plan.deployment_digest, "display": None}
            return fake.observe(reply) if hasattr(fake, "observe") else reply
        if operation in {"hold", "renew", "release"}:
            assert (request["epoch"], request["generation"]) == (3, 7)
        if operation == "hold":
            fake.phase, fake.generation = "HELD", generation
        if operation == "release":
            fake.phase = "RELEASED"
        if operation == "close":
            fake.phase = "CLOSED"
        fake.tap(operation)
        return {
            "status": "OK",
            "output": {
                "phase": fake.phase, "generation": fake.generation,
                "has_silent_pull": fake.phase in {"HELD", "RELEASED"},
                "expires_monotonic_ns": (
                    clock.monotonic_ns() + 1_000_000_000 if fake.phase in {"HELD", "RELEASED"} else None
                ),
                "close_reason": "OWNER_CLOSED" if fake.phase == "CLOSED" else None,
            },
            "producer": {"active": fake.active, **generation},
        }

    monkeypatch.setattr(timed_lab_app, "ProviderServer", Listener)

    def app(*, preserved=None, current=False, changed_config=None, trial_nonrealtime=False,
            trial_radio_volume=False, trial_held_station=False):
        return TimedLabApp(
            changed_config or config, app_db.SessionLocal, plan=plan, owner_digest=owner_digest, exchange=exchange,
            preserve_volumes=preserved, preserve_current_levels=current,
            trial_nonrealtime=trial_nonrealtime, trial_radio_volume=trial_radio_volume,
            trial_held_station=trial_held_station,
            ports=ZonePorts(client=rig.factory, guard=enforce_ip_write_guard),
            manage_signals=False,
        )

    return app, fake, config


@pytest.fixture
def radio_level_trial(trial, monkeypatch):
    # Pin only the in-process simulated owner. The production digest and
    # reviewed runtime artifact stay untouched.
    _, sidecar, _ = trial
    monkeypatch.setattr(timed_lab_app, "RADIO_VOLUME_PATCH_SHA256", sidecar.backend_patch_sha256)
    return trial


def _during_final_unmute(
    rig, sidecar, change: Callable[[], Awaitable[None]], monkeypatch: pytest.MonkeyPatch,
) -> list[int]:
    """Inject radio-side change after final MUTE press but before its release.

    The private Orion endpoint alone decides when it is safe for APServer to
    open the stream. Check the real ASGI contract then, while PCM is still
    held. No interface is bound or contacted by this fixture.
    """
    observed: list[int] = []
    original = rig.post_xml

    async def post(path: str, payload: str) -> str:
        response = await original(path, payload)
        element = ET.fromstring(payload)
        if (path, element.text, element.get("state")) == ("/key", "MUTE", "press"):
            selections = [ET.fromstring(body) for endpoint, body in rig.posts if endpoint == "/select"]
            if selections and not observed:
                assert len(selections) == 1 and sidecar.phase == "HELD"
                location = selections[0].get("location")
                assert location
                transport = httpx.ASGITransport(app=sidecar.provider_app, client=(rig.device.ip_address, 5678))
                async with httpx.AsyncClient(transport=transport, timeout=4) as private:
                    result = await asyncio.wait_for(private.get(location), timeout=4)
                assert result.status_code == 200
                stream_url = urlsplit(result.json()["audio"]["streams"][0]["streamUrl"])
                assert (stream_url.scheme, stream_url.hostname, stream_url.port) == ("stream", "10.77.0.10", 18091)
                observed.append(len(rig.posts))
                await change()
        return response

    monkeypatch.setattr(rig, "post_xml", post)
    return observed


def test_timed_source_failure_does_not_block_normal_station_resolution(trial, rig, monkeypatch):
    """Observed wrong source/level aborts the held LAB stream, not ordinary radio."""
    make, sidecar, config = trial
    rig.raw["/volume"] = volume(5)
    initial_presets = rig.raw["/presets"]

    async def invalidate() -> None:
        # An actual state change is not benign rebuffering. The LAB owner has
        # no authority to adopt this source or to force its old level back.
        rig.raw["/now_playing"] = now("INVALID_SOURCE", "INVALID_SOURCE", "")
        mute = ET.fromstring(rig.raw["/volume"]).findtext("muteenabled")
        rig.raw["/volume"] = volume(3, mute)

    read_at = _during_final_unmute(rig, sidecar, invalidate, monkeypatch)
    app = make(preserved={ID: 5})

    async def run():
        receipt = await app.run()
        owned_selection, = [ET.fromstring(body) for endpoint, body in rig.posts if endpoint == "/select"]
        aborted_location = owned_selection.get("location")
        assert aborted_location is not None
        retired = httpx.ASGITransport(app=sidecar.provider_app, client=(rig.device.ip_address, 5678))
        async with httpx.AsyncClient(transport=retired) as browser:
            after_abort = await browser.get(aborted_location)
        normal = FastAPI()
        normal.add_api_route(ORION_STATION_PATH, cloud.orion_station, methods=["GET"])
        transport = httpx.ASGITransport(app=normal, client=(rig.device.ip_address, 5678))
        descriptor = StationDescriptor("Ordinary Station", "https://example.invalid/radio.mp3")
        async with httpx.AsyncClient(transport=transport, base_url=config.base_url) as browser:
            normal_response = await browser.get(ORION_STATION_PATH, params={"data": encode_orion_data(descriptor)})
        return receipt, after_abort, normal_response

    receipt, after_abort, answer = asyncio.run(run())
    target = receipt["targets"][0]
    assert len(read_at) == 1
    assert receipt["status"] in {"FAILED", "MANUAL_REQUIRED"}
    assert target["trial_stage"] == "PREPARING_RADIO"
    assert target["producer_seen"] and not target["timed_output_released"]
    assert target["since_producer_ms"] == {"held": 0}
    assert not target["audible_audio_verified"] and not target["radio_readback_verified"]
    assert target["error_type"] is not None
    assert target["source_failure"]["error_type"] == "StationPlaybackError"
    assert target["source_failure"]["error_code"] == "STATION_OUTCOME_UNKNOWN"
    assert "release" not in sidecar.events
    assert sidecar.events[-2:] == ["close", "listener_close"]
    assert sum(path == "/select" for path, _ in rig.posts) == 1
    # Completing the previously dispatched button press is allowed, but a
    # second selection, level change, or standby would overwrite new state.
    assert len(rig.posts[read_at[0]:]) <= 1
    for path, body in rig.posts[read_at[0]:]:
        key = ET.fromstring(body)
        assert (path, key.text, key.get("state")) == ("/key", "MUTE", "release")
    assert ET.fromstring(rig.raw["/volume"]).findtext("actualvolume") == "3"
    assert ET.fromstring(rig.raw["/now_playing"]).get("source") == "INVALID_SOURCE"
    assert rig.raw["/presets"] == initial_presets
    assert after_abort.status_code == 503
    assert "audio" not in after_abort.json()
    assert answer.status_code == 200
    assert answer.json()["audio"]["streams"][0]["streamUrl"] == "https://example.invalid/radio.mp3"
    with app_db.SessionLocal() as db:
        assert not load_audio_safety(db, ID).locked


def test_preexisting_ordinary_audio_lock_prevents_any_timed_radio_write(trial, rig):
    make, sidecar, _ = trial
    start = lock_audio_safety(rig.db, ID, "EXISTING_OPERATOR_LOCK")
    assert start.locked and rig.raw["/volume"] == volume(15)

    result = asyncio.run(make(preserved={ID: 15}).run())

    with app_db.SessionLocal() as db:
        assert load_audio_safety(db, ID) == start
    assert not result["targets"][0]["timed_output_released"]
    assert result["targets"][0]["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
    assert not rig.posts and rig.raw["/volume"] == volume(15)
    assert "release" not in sidecar.events


def test_changed_level_at_silent_pull_does_not_authorize_audio(trial, rig):
    make, sidecar, config = trial
    rig.raw["/volume"] = volume(5)
    observed: list[str] = []

    def change_before_output_readback(operation: str) -> None:
        if operation == "status" and sidecar.phase == "HELD" and not observed:
            assert any(path == "/select" for path, _ in rig.posts)
            assert rig.raw["/volume"] == volume(5)
            observed.append(operation)
            rig.raw["/volume"] = volume(3)

    sidecar.tap = change_before_output_readback
    receipt = asyncio.run(make(preserved={ID: 5}).run())
    assert config.receipt_path.is_file()
    target = receipt["targets"][0]
    assert observed == ["status"]
    assert target["trial_stage"] == "VERIFYING_RADIO"
    assert set(target["since_producer_ms"]) == {"held", "radio_prepared", "silent_pull_verified"}
    assert target["source_failure"]["error_code"] == "AIRPLAY_TIMED_SOURCE_OUTPUT_DIVERGED"
    assert not target["timed_output_released"] and "release" not in sidecar.events
    assert target["restore"] == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"
    assert rig.raw["/volume"] == volume(3)
    assert sum(path == "/select" for path, _ in rig.posts) == 1


@pytest.mark.parametrize("held_station", [False, True])
def test_staged_radio_and_real_timed_aprt_handoff_through_flush(trial, rig, tmp_path, monkeypatch, held_station):
    """Use a loopback APServer and private UNIX producer, never an actual radio."""
    make, sidecar, _ = trial
    rig.raw["/volume"] = volume(5)
    if held_station:
        monkeypatch.setattr(timed_lab_app, "RADIO_VOLUME_PATCH_SHA256", sidecar.backend_patch_sha256)
        app = make(current=True, trial_radio_volume=True, trial_held_station=True)
    else:
        app = make(preserved={ID: 5})
    native = runtime(tmp_path, guarded_output=True, producer_wait_seconds=4.0, radio_volume=held_station)
    # Keep both ends on the same deterministic ownership clock. Transport I/O
    # still uses real, short timeouts so a missing sample cannot hang the test.
    monkeypatch.setattr(timed_provider_runtime, "time", SimpleNamespace(
        monotonic_ns=timed_lab_owner.time.monotonic_ns, monotonic=time.monotonic,
    ))
    monkeypatch.setattr(timed_lab_control, "time", timed_provider_runtime.time)
    instance = app.plan.targets[0].instance_id
    metadata = TimedReceiverEventAdapter(session="f" * 32, receiver_name="AP2 Fixture")

    def observe(which, generation):
        assert which == instance and generation == TimedOutputGeneration(10, 1)
        observation = metadata.feed(
            item("ssnc", "mdst") + item("core", "minm", b"Private Test Tone")
            + item("core", "asar", b"Calibration") + item("ssnc", "mden"),
            observed_monotonic=time.monotonic(),
        )
        return observation.as_private_payload()

    control = timed_lab_control.TimedLabControl(
        tmp_path / "c.sock", owner_digest=app.owner_digest, deployment_digest=app.plan.deployment_digest,
        uid=os.geteuid(), runtimes={instance: native}, display_reader=observe,
    )

    with native, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as backend:
        backend.settimeout(4)
        backend.connect(str(native.backend_socket))
        backend.sendall(record(BackendEvent.BEGIN, 1).encode())
        _wait(lambda: native.session_readback.active)

        async def run():
            released = asyncio.Event()
            peer: socket.socket | None = None
            offset = 0

            async def exchange(message):
                operation = message["operation"]
                reply = await asyncio.to_thread(timed_lab_control.timed_control_request, control.path,
                    uid=os.geteuid(), deployment_digest=app.plan.deployment_digest, request=message)
                output = native.output_readback
                sidecar.phase = output.phase.value
                if operation == "release":
                    assert output.has_silent_pull
                    assert rig.raw["/volume"] == volume(5)
                    released.set()
                return reply

            def pull(sequence: int) -> AprtPacket:
                nonlocal offset
                assert peer is not None
                peer.sendall(request(sequence=sequence, offset=offset))
                payload = response_fields(_receive_frame(peer))[5]
                assert isinstance(payload, bytes)
                offset += len(payload)
                return AprtPacket.decode(payload)

            async def held_pull() -> None:
                nonlocal peer
                # Do not let a real TCP peer be modelled as attached until
                # the simulated radio has obtained the verified contract.
                peer = socket.create_connection(("127.0.0.1", native.bound_port), timeout=4)
                # TCP connect can return before the server owns the socket;
                # producer frames before attach are deliberately discarded.
                await asyncio.to_thread(_wait, lambda: native.stats.apserver_connections == 1)
                backend.sendall(record(BackendEvent.AUDIO, 2, frames=128, fill=0x9E).encode())
                first = await asyncio.to_thread(pull, 1)
                assert first.payload.startswith(b"RIFF") and first.payload[44:] == bytes(128 * 4)
                # Client recv also races the server's post-send proof update.
                await asyncio.to_thread(_wait, lambda: native.output_readback.has_silent_pull)
                assert not native.stats.output_enabled

            sidecar.exchange_override = exchange
            pending = []

            async def boot(location, selected):
                transport = httpx.ASGITransport(app=sidecar.provider_app, client=(rig.device.ip_address, 5473))
                async with httpx.AsyncClient(transport=transport) as private:
                    response = await private.get(location)
                assert response.status_code == 200 and not native.output_readback.has_silent_pull
                assert not released.is_set() and rig.raw["/volume"] == volume(10)
                await held_pull()
                assert not released.is_set() and rig.raw["/volume"] == volume(10)
                rig.raw["/now_playing"] = selected

            def wake():
                if rig.posts[-1][0] == "/select":
                    selected = rig.raw["/now_playing"]
                    rig.raw["/now_playing"] = now("INVALID_SOURCE", "INVALID_SOURCE", "")
                    rig.raw["/volume"] = volume(10)
                    location = ET.fromstring(rig.posts[-1][1]).attrib["location"]
                    pending.append(asyncio.create_task(boot(location, selected)))

            if held_station:
                rig.after_write = wake
            else:
                _during_final_unmute(rig, sidecar, held_pull, monkeypatch)
            worker = asyncio.create_task(app.run())
            waiter = asyncio.create_task(released.wait())
            try:
                await asyncio.wait({worker, waiter}, timeout=12, return_when=asyncio.FIRST_COMPLETED)
                if held_station:
                    assert len(pending) == 1
                    await asyncio.wait_for(pending[0], timeout=4)
                assert released.is_set(), {
                    "failure": "application never released the verified silent pull",
                    "result": worker.result()["targets"] if worker.done() else None,
                    "operations": sidecar.events,
                    "APRT": native.stats,
                }
                normal = record(BackendEvent.AUDIO, 3, frames=128, fill=0x45)
                backend.sendall(normal.encode())
                assert (await asyncio.to_thread(pull, 2)).payload == normal.payload

                # Discard both queued and late old-generation PCM when a
                # sender flushes on a pause/seek. Resume with fresh samples
                # and a discontinuity marker, not a local playback restart.
                backend.sendall(record(BackendEvent.AUDIO, 4, frames=128, fill=0x99).encode())
                backend.sendall(record(BackendEvent.FLUSH, 5, queue=2).encode())
                backend.sendall(record(BackendEvent.AUDIO, 6, frames=128, fill=0x78).encode())
                fresh = record(BackendEvent.AUDIO, 7, queue=2, frames=128, fill=0x71)
                backend.sendall(fresh.encode())
                await asyncio.to_thread(_wait, lambda: native.session_readback.last_sequence == 7)
                resumed = await asyncio.to_thread(pull, 3)
                assert resumed.discontinuity == 1 and resumed.payload == fresh.payload
                assert native.stats.stale_backend_records == 1
                assert sum(path == "/select" for path, _ in rig.posts) == 1
                # The control socket is independent of audio delivery. Wait
                # for a committed projection, never infer it from release.
                async with asyncio.timeout(3):
                    while True:
                        with app_db.SessionLocal() as db:
                            radio = db.query(Device).filter_by(device_id=ID).one()
                            station = db.query(Station).filter_by(internal=True).one()
                            title = display_metadata(db, radio, station)
                        if title:
                            assert title == {"track": "Private Test Tone", "artist": "Calibration"}
                            break
                        await _SLEEP(.01)
                # The operator needs evidence during the trial, not only after
                # stopping it. Status must never contain a song or pairing data.
                async with asyncio.timeout(3):
                    while True:
                        snapshot = json.loads(app.config.status_path.read_text())
                        progress = snapshot.get("progress", {}).get(ID, {})
                        # Input frames can reach the status file before the next
                        # snapshot confirms a complete socket send. Zero ms is valid.
                        if (progress.get("display_projected") and progress.get("startup_pcm_frames")
                                and progress.get("first_pcm_sent_ms") is not None
                                and progress.get("first_signal_sent_ms") is not None):
                            break
                        await _SLEEP(.02)
                assert progress["trial_stage"] == "STREAMING"
                assert progress["radio_readback_verified"] and progress["timed_output_released"]
                assert 0 <= progress["first_pcm_sent_ms"] <= progress["first_signal_sent_ms"]
                assert "Private Test Tone" not in json.dumps(snapshot)
                assert "audible_audio_verified" not in progress
            finally:
                app.request_stop()
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
                try:
                    receipt = await asyncio.wait_for(worker, timeout=5)
                finally:
                    if peer is not None:
                        peer.close()
            return receipt

        control.start()
        try:
            result = asyncio.run(run())
        finally:
            control.stop()
        assert not control.path.exists()
        assert native.output_readback.phase.value == "CLOSED"

    target = result["targets"][0]
    assert result["status"] == "FINISHED"
    assert target["radio_readback_verified"] and target["timed_output_released"]
    assert target["display_projected"] and not target["physical_display_verified"]
    assert "Private Test Tone" not in json.dumps(result)
    assert not target["audible_audio_verified"]
    assert target["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"


def test_two_timed_receivers_keep_independent_pcm_on_pause_and_end(tmp_path):
    """Two independent producer generations and APRT consumers on loopback."""
    with ExitStack() as stack:
        def launch(instance_id: str, epoch: int):
            path = tmp_path / instance_id
            path.mkdir(mode=0o700)
            provider = TimedBosePullProvider(instance_id=instance_id)
            native = stack.enter_context(TimedProviderRuntime(
                provider, backend_socket=path / "bwap.sock", backend_uid=os.geteuid(),
                provider_host="127.0.0.1", provider_port=0, expected_apserver_ips=frozenset({"127.0.0.1"}),
                guarded_output=True, producer_wait_seconds=4.0, owner_lease_seconds=5.0,
            ))
            backend = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
            backend.settimeout(4)
            backend.connect(str(native.backend_socket))

            def send(sample: TimedAudioRecord) -> None:
                backend.sendall(replace(sample, instance_id=instance_id, process_epoch=epoch).encode())
                _wait(lambda: native.session_readback.last_sequence == sample.sequence)

            send(record(BackendEvent.BEGIN, 1))
            generation = TimedOutputGeneration(epoch, 1)
            native.hold_output(generation)
            peer = stack.enter_context(socket.create_connection(("127.0.0.1", native.bound_port), timeout=4))
            _wait(lambda: native.stats.apserver_connections == 1)
            sequence, offset = 1, 0

            def pull() -> AprtPacket:
                nonlocal sequence, offset
                peer.sendall(request(sequence=sequence, offset=offset))
                data = response_fields(_receive_frame(peer))[5]
                assert isinstance(data, bytes)
                sequence += 1
                offset += len(data)
                return AprtPacket.decode(data)

            seed = record(BackendEvent.AUDIO, 2, frames=128)
            send(seed)
            assert pull().payload[44:] == bytes(len(seed.payload))
            _wait(lambda: native.output_readback.has_silent_pull)
            native.release_output(generation)
            return native, peer, send, pull

        first, first_peer, send_first, pull_first = launch("one", 10)
        second, _, send_second, pull_second = launch("two", 20)
        for send, pull, fill in ((send_first, pull_first, 0x37), (send_second, pull_second, 0x8B)):
            sample = record(BackendEvent.AUDIO, 3, frames=128, fill=fill)
            send(sample)
            assert pull().payload == sample.payload

        send_first(record(BackendEvent.PAUSE, 4, queue=2))
        assert first.provider.paused and not second.provider.paused
        assert pull_first().payload == bytes(882 * 4)
        playing = record(BackendEvent.AUDIO, 4, frames=128, fill=0x9C)
        send_second(playing)
        assert pull_second().payload == playing.payload

        send_first(record(BackendEvent.END, 5, queue=2))
        assert first.output_readback.phase is TimedOutputPhase.CLOSED
        assert first_peer.recv(1) == b""
        assert second.output_readback.phase is TimedOutputPhase.RELEASED
        surviving = record(BackendEvent.AUDIO, 5, frames=128, fill=0xA6)
        send_second(surviving)
        assert pull_second().payload == surviving.payload


@pytest.mark.parametrize("level", [None, 0, 4, 37])
def test_staged_runner_guards_readback_and_cleans_owned_station(trial, rig, level):
    make, sidecar, config = trial
    app = make(preserved={ID: level} if level is not None else None)
    if level is not None:
        rig.raw["/volume"] = volume(level)
    before = rig.raw["/volume"]

    def tap(operation):
        if operation == "release":
            assert rig.raw["/volume"] == volume(level if level is not None else 1)
            assert any(path == "/select" for path, _ in rig.posts)
            app.request_stop()
        if operation == "close":
            assert ("/standby", "") not in rig.posts

    sidecar.tap = tap
    receipt = asyncio.run(app.run())
    assert receipt["status"] == "FINISHED"
    assert config.receipt_path.is_file()
    assert receipt["targets"][0]["restore"] == "CAPTURED_STATE_RESTORED"
    assert receipt["targets"][0]["radio_readback_verified"]
    assert receipt["targets"][0]["timed_output_released"]
    assert receipt["targets"][0]["trial_stage"] == "STREAMING"
    assert receipt["targets"][0]["producer_seen"]
    target = json.loads(config.receipt_path.read_text())["targets"][0]
    assert target["producer_wait_ms"] == 0
    assert target["since_producer_ms"] == {
        "held": 0, "radio_prepared": 0, "silent_pull_verified": 0,
        "radio_readback_verified": 0, "output_released": 0,
    }
    # The host accepts a single bounded receipt even for a full LAB scope.
    assert len(json.dumps({**receipt, "targets": [target] * 16}, indent=2).encode()) < 24_000
    assert not receipt["targets"][0]["audible_audio_verified"]
    assert receipt["targets"][0]["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"
    assert sidecar.events[-2:] == ["close", "listener_close"]
    assert rig.raw["/volume"] == before
    with app_db.SessionLocal() as db:
        assert not db.query(Station).filter_by(internal=True).all()


@pytest.mark.parametrize("live_level", [0, 29, 100])
def test_current_volume_is_read_when_the_producer_connects(trial, rig, live_level):
    make, sidecar, _ = trial
    rig.raw["/volume"] = volume(12)
    app = make(current=True)

    def tap(operation):
        if operation == "hold":
            # The physical dial changed while waiting for the producer.
            assert not rig.posts
            rig.raw["/volume"] = volume(live_level)
        elif operation == "release":
            assert rig.raw["/volume"] == volume(live_level)
            app.request_stop()

    sidecar.tap = tap
    receipt = asyncio.run(app.run())["targets"][0]
    assert receipt["timed_output_released"]
    assert receipt["restore"] == "CAPTURED_STATE_RESTORED"
    assert rig.raw["/volume"] == volume(live_level)


def test_current_volume_never_unmutes_already_muted_radio(trial, rig):
    make, sidecar, _ = trial
    rig.raw["/volume"] = volume(27, muted="true")
    receipt = asyncio.run(make(current=True).run())["targets"][0]
    assert receipt["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
    assert not receipt["timed_output_released"] and "release" not in sidecar.events
    assert not rig.posts and rig.raw["/volume"] == volume(27, muted="true")


def test_slider_rejects_patch_mismatch_and_quiet_or_pinned_level_before_io(trial, rig, monkeypatch):
    make, sidecar, _ = trial
    monkeypatch.setattr(timed_lab_app, "RADIO_VOLUME_PATCH_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="PLAN_SCOPE_CHANGED"):
        make(current=True, trial_radio_volume=True)
    monkeypatch.setattr(timed_lab_app, "RADIO_VOLUME_PATCH_SHA256", sidecar.backend_patch_sha256)
    for options in ({"current": True}, {"trial_radio_volume": True},
                    {"trial_radio_volume": True, "preserved": {ID: 1}}):
        with pytest.raises(ValueError, match="PLAN_SCOPE_CHANGED"):
            make(**options)
    assert not sidecar.events and not rig.constructed and not rig.posts


def test_stop_during_optional_display_does_not_poll_or_move_slider(radio_level_trial, rig):
    make, sidecar, _ = radio_level_trial
    app = make(current=True, trial_radio_volume=True)
    rig.raw["/volume"] = volume(18)

    def observe(reply):
        app.request_stop()
        return reply

    sidecar.observe = observe
    result = asyncio.run(asyncio.wait_for(app.run(), 8))
    target = result["targets"][0]
    assert result["status"] == "FINISHED", target
    assert "volume" not in sidecar.events and "volume_resume" not in sidecar.events
    assert target["display_issues"] == {"GUARD_REJECTED": 1}
    assert target["display_degraded"] and not target["display_projected"]
    assert target["restore"] == "CAPTURED_STATE_RESTORED"
    assert rig.raw["/volume"] == volume(18)


def test_stop_during_slider_read_returns_to_standby(radio_level_trial, rig):
    make, sidecar, _ = radio_level_trial
    app = make(current=True, trial_radio_volume=True)
    rig.raw["/volume"] = volume(18)

    def stop_during_request(_):
        app.request_stop()
        return None

    sidecar.slider = stop_during_request
    result = asyncio.run(asyncio.wait_for(app.run(), 8))
    assert result["status"] == "FINISHED", result["targets"]
    assert result["targets"][0]["restore"] == "CAPTURED_STATE_RESTORED"
    assert rig.raw["/volume"] == volume(18)


@pytest.mark.parametrize("short_buffer", [False, True], ids=["robust", "short"])
def test_slider_session_uses_radio_delta_stream_mute_and_verified_standby(radio_level_trial, rig, short_buffer):
    make, sidecar, config = radio_level_trial
    rig.raw["/volume"] = volume(18)
    app = make(current=True, trial_radio_volume=True, trial_nonrealtime=short_buffer)
    title = {"track": "Erster Titel", "artist": "Test"}
    samples = {}
    seen = []
    start = []

    def tap(operation):
        if operation == "release":
            assert rig.raw["/volume"] == volume(18)
            audio = sidecar.provider_app._providers[rig.device.ip_address].station_payload["audio"]
            assert audio["isRealtime"] is audio["streams"][0]["isRealtime"] is not short_buffer
            start.append(len(rig.posts))
        if operation == "close":
            assert rig.posts[start[0]:] == [("/volume", "<volume>28</volume>")]

    def slider(request):
        # Both the post-snapshot and final dispatch checks see the same position.
        index = sidecar.events.count("volume")
        if request["operation"] == "volume_resume":
            assert request["sequence"] == 4
            assert rig.raw["/volume"] == volume(28)
            samples[4] = {**samples[4], "blocked": False}
            return samples[4]
        if index <= 4:
            assert rig.raw["/volume"] == volume(18)
            sequence = 1 if index == 1 else 2
        else:
            assert rig.raw["/volume"] == volume(28)
            sequence = 3 if index == 5 else 4
        return samples.setdefault(sequence, {
            "sequence": sequence, "anchor_microdb": -15_000_000,
            "current_microdb": {1: -15_000_000, 2: -12_000_000, 3: MUTED_MICRODB, 4: -12_000_000}[sequence],
            "observed_ns": time.monotonic_ns(), "blocked": sequence in (3, 4),
        })

    def observe(reply):
        with app_db.SessionLocal() as db:
            radio = db.query(Device).filter_by(device_id=ID).one()
            station = db.query(Station).filter_by(internal=True).one()
            seen.append(display_metadata(db, radio, station))
        if "volume_resume" in sidecar.events:
            asyncio.get_running_loop().call_soon(app.request_stop)
        reply["display"] = {
            "version": 1, "session": "d" * 32, "sequence": len(seen), "active": True,
            "observed_monotonic": time.monotonic(), "fields": title,
        }
        return reply

    sidecar.tap, sidecar.slider, sidecar.observe = tap, slider, observe
    result = asyncio.run(asyncio.wait_for(app.run(), 8))
    target = result["targets"][0]
    assert result["status"] == "FINISHED", target
    assert result["radio_volume_policy"] == "RADIO_FIRST_THEN_PICKUP"
    assert target["volume_control"] == {
        "slider_observed": True, "verified_level_changes": 1, "superseded_before_write": 0,
        "expired_before_write": 0, "expired_before_resume": 0, "slider_floor_events": 0,
        "manual_rebases": 0, "stream_mutes": 1, "stream_resumes": 1,
    }
    assert sidecar.events.count("volume_resume") == 1
    assert sidecar.events[-2:] == ["close", "listener_close"]
    assert seen[0] == {} and seen[-1] == title and target["display_projected"]
    assert title["track"] not in config.receipt_path.read_text()
    assert target["restore"] == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"
    assert target["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"
    assert rig.posts[start[0]:] == [("/volume", "<volume>28</volume>"), ("/standby", "")]
    assert rig.raw["/volume"] == volume(28)
    assert not target["audible_audio_verified"] and not target["physical_display_verified"]


@pytest.mark.parametrize("short_buffer", [False, True], ids=["robust", "short"])
def test_periodic_verified_dial_change_hints_only_the_active_receiver(radio_level_trial, rig, short_buffer):
    make, sidecar, config = radio_level_trial
    app = make(current=True, trial_radio_volume=True, trial_nonrealtime=short_buffer)
    rig.raw["/volume"] = volume(27)
    samples, start = {}, []

    def slider(request):
        if not start:
            start.append(len(rig.posts))
        if sidecar.events.count("volume") == 2:
            # The physical knob moves while the phone stays on the same step.
            rig.raw["/volume"] = volume(12)
        return samples.setdefault(1, {
            "sequence": 1, "anchor_microdb": -21_900_000, "current_microdb": -21_900_000,
            "observed_ns": time.monotonic_ns(), "blocked": False,
        })

    def feedback(request):
        assert request["sequence"] == 1 and request["level"] == 12
        assert rig.raw["/volume"] == volume(12)
        assert rig.posts[start[0]:] == []
        asyncio.get_running_loop().call_soon(app.request_stop)
        return True

    sidecar.slider, sidecar.feedback = slider, feedback
    result = asyncio.run(asyncio.wait_for(app.run(), 9))
    target = result["targets"][0]
    assert result["status"] == "FINISHED", target
    assert sidecar.events.count("volume_feedback") == 1
    counts = target["volume_control"]
    assert counts["feedback_attempts"] == counts["feedback_queued"] == counts["manual_rebases"] == 1
    assert counts["feedback_matches"] == counts["verified_level_changes"] == 0
    assert "level" not in counts and "volume_feedback" not in config.receipt_path.read_text()
    assert rig.posts[start[0]:] == [("/standby", "")]
    assert target["restore"] == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"
    assert target["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"


def test_slider_expiring_at_dispatch_skips_post_and_keeps_mute_resume_live(radio_level_trial, rig, monkeypatch):
    make, sidecar, _ = radio_level_trial
    app = make(current=True, trial_radio_volume=True)
    rig.raw["/volume"] = volume(18)
    samples, start = {}, []
    delay_ns = 0
    clock = SimpleNamespace(monotonic_ns=lambda: time.monotonic_ns() + delay_ns)
    monkeypatch.setattr("basswiesn.app.services.airplay_bridge.timed_volume_control.time", clock)

    def slider(request):
        nonlocal delay_ns
        if request["operation"] == "volume_resume":
            assert request["sequence"] == 4
            assert rig.raw["/volume"] == volume(23)
            asyncio.get_running_loop().call_soon(app.request_stop)
            return {**samples[4], "blocked": False}
        index = sidecar.events.count("volume")
        if index == 1:
            start.append(len(rig.posts))
        if index == 4:
            # The final pre-POST check sees the same intent, now too old.
            # Poll that expired sample once more before the fresh mute.
            delay_ns = 2_500_000_000
        if index == 6:
            assert rig.posts[start[0]:] == []
            assert rig.raw["/volume"] == volume(18)
        sequence = (1, 2, 2, 2, 2, 3, 4, 4, 4)[index - 1]
        return samples.setdefault(sequence, {
            "sequence": sequence, "anchor_microdb": -15_000_000,
            "current_microdb": (-15_000_000, -12_000_000, MUTED_MICRODB, -13_500_000)[sequence - 1],
            "observed_ns": clock.monotonic_ns(), "blocked": sequence in (3, 4),
        })

    sidecar.slider = slider
    result = asyncio.run(asyncio.wait_for(app.run(), 8))
    target = result["targets"][0]
    assert result["status"] == "FINISHED", target
    counts = target["volume_control"]
    assert counts["expired_before_write"] == counts["verified_level_changes"] == 1
    assert counts["stream_mutes"] == counts["stream_resumes"] == 1
    assert rig.posts[start[0]:] == [("/volume", "<volume>23</volume>"), ("/standby", "")]
    assert target["restore"] == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"
    assert target["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"


def test_slider_burst_drops_outdated_level_before_post_and_rebases_after_dial(radio_level_trial, rig):
    make, sidecar, _ = radio_level_trial
    app = make(current=True, trial_radio_volume=True)
    rig.raw["/volume"] = volume(18)
    samples = {}
    start = []

    def slider(request):
        assert request["operation"] == "volume"
        index = sidecar.events.count("volume")
        if index == 1:
            start.append(len(rig.posts))
        # A newer request wins during the pre-write check. No command for
        # level 28 may escape. The following knob change reanchors at 11.
        sequence = (1, 2, 2, 3, 3, 3, 3, 4, 4, 5, 5, 5, 5)[index - 1]
        if index == 8:
            assert rig.raw["/volume"] == volume(23)
            rig.raw["/volume"] = volume(11)
        if index == 13:
            asyncio.get_running_loop().call_soon(app.request_stop)
        return samples.setdefault(sequence, {
            "sequence": sequence, "anchor_microdb": -15_000_000,
            "current_microdb": (-15_000_000, -12_000_000, -13_500_000, -15_000_000, -15_900_000)[sequence - 1],
            "observed_ns": time.monotonic_ns(), "blocked": False,
        })

    sidecar.slider = slider
    result = asyncio.run(asyncio.wait_for(app.run(), 8))
    target = result["targets"][0]
    assert result["status"] == "FINISHED", target
    assert target["volume_control"]["superseded_before_write"] == 1
    assert target["volume_control"]["manual_rebases"] == 1
    assert target["volume_control"]["verified_level_changes"] == 2
    assert rig.posts[start[0]:] == [
        ("/volume", "<volume>23</volume>"), ("/volume", "<volume>10</volume>"), ("/standby", ""),
    ]
    assert rig.raw["/volume"] == volume(10)


@pytest.mark.parametrize("kind", ["valid", "stale", "foreign", "timeout"])
def test_timed_display_is_private_optional_and_owned(trial, rig, kind):
    make, sidecar, config = trial
    app = make(current=True)
    title = {"track": "Nur lokaler Titel", "artist": "Beispiel"}
    seen = []

    def observe(reply):
        assert sidecar.events.index("display") > sidecar.events.index("release")
        with app_db.SessionLocal() as db:
            radio = db.query(Device).filter_by(device_id=ID).one()
            station = db.query(Station).filter_by(internal=True).one()
            seen.append(display_metadata(db, radio, station))
        if len(seen) == 2:
            app.request_stop()
        if kind == "timeout":
            raise TimeoutError("text only")
        if kind == "foreign":
            reply["generation"] = 8
        reply["display"] = {
            "version": 1, "session": "d" * 32, "sequence": len(seen), "active": True,
            "observed_monotonic": time.monotonic() - (30 if kind == "stale" else 0), "fields": title,
        }
        return reply

    sidecar.observe = observe
    result = asyncio.run(asyncio.wait_for(app.run(), 8))
    assert result["status"] == "FINISHED"
    assert seen == [{}, title if kind == "valid" else {}]
    target = result["targets"][0]
    assert target["timed_output_released"] and target["restore"] == "CAPTURED_STATE_RESTORED"
    assert target["display_projected"] == (kind == "valid")
    # A stop during the second reply removes the grant. Timeouts occur
    # before that second guard; do not infer a lost grant in that case.
    expected = {"GUARD_REJECTED": 1}
    if kind == "timeout":
        expected = {"TIMEOUT": 2}
    elif kind in {"stale", "foreign"}:
        expected["SESSION_UNVERIFIED"] = 1
    assert target["display_issues"] == expected
    assert not target["physical_display_verified"]
    assert title["track"] not in config.receipt_path.read_text()
    assert sum(path == "/select" for path, _ in rig.posts) == 1


@pytest.mark.parametrize("failure", ["timeout", "sqlite", "exclusive", "rollover"])
def test_optional_title_delay_does_not_consume_audio_lease_or_poison_later_updates(trial, rig, failure, monkeypatch):
    from basswiesn.app.services.airplay_bridge import display_session
    make, sidecar, _ = trial
    app = make(current=True)
    held = []
    seen = []
    wall = []
    shift = [0]
    monkeypatch.setattr(display_session, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + shift[0]))

    def observe(reply):
        if held:
            held.pop().close()
        wall.append(time.monotonic())
        with app_db.SessionLocal() as db:
            radio = db.query(Device).filter_by(device_id=ID).one()
            station = db.query(Station).filter_by(internal=True).one()
            seen.append(display_metadata(db, radio, station))
        if len(seen) == 4:
            app.request_stop()
        if len(seen) == 2:
            if failure == "timeout":
                raise TimeoutError("synthetic missed title")
            writer = app_db.engine.connect()
            writer.exec_driver_sql("BEGIN EXCLUSIVE" if failure == "exclusive" else "BEGIN IMMEDIATE")
            held.append(writer)
            # Unblock the *next* radio verification; a sync wait in the
            # current display call would prevent this callback from running.
            asyncio.get_running_loop().call_soon(writer.close)
            if failure == "rollover":
                shift[0] = 11
        reply["display"] = {"version": 1, "session": "e" * 32, "sequence": len(seen),
            "active": True, "observed_monotonic": time.monotonic() + shift[0], "fields": {"track": str(len(seen))}}
        return reply

    sidecar.observe = observe
    try:
        result = asyncio.run(asyncio.wait_for(app.run(), 14))
    finally:
        for writer in held:
            writer.close()
    assert result["status"] == "FINISHED"
    assert seen == [{}, {"track": "1"}, {} if failure == "rollover" else {"track": "1"}, {"track": "3"}]
    assert wall[2] - wall[1] < 3, "metadata blocked the shared audio event loop"
    assert result["targets"][0]["display_degraded"]
    issue = "TIMEOUT" if failure == "timeout" else "DATABASE_BUSY"
    assert result["targets"][0]["display_issues"] == {issue: 1, "GUARD_REJECTED": 1}


@pytest.mark.parametrize(("failure", "issue"), [
    ("none", None), ("replaced", "SESSION_UNVERIFIED"), ("exchange", "EXCHANGE_FAILED"),
    ("policy", "POLICY_UNAVAILABLE"), ("database", "DATABASE_ERROR"), ("close", "CLOSE_FAILED"),
])
def test_display_diagnostics_preserve_projection_and_never_serialize_private_data(
    trial, rig, failure, issue, monkeypatch,
):
    from basswiesn.app.services.airplay_bridge.display_session import DisplayPublisher

    make, sidecar, config = trial
    app = make(current=True)
    private = "private field; database is locked"

    def fail_end(self, db):
        raise ValueError(private)

    def observe(reply):
        sequence = sidecar.events.count("display")
        if sequence == 2:
            asyncio.get_running_loop().call_soon(app.request_stop)
            if failure == "exchange":
                raise OSError(private)
            if failure == "policy":
                raise ProtectionPolicyUnavailable()
            if failure == "database":
                # The message looks like a lock. No driver code proves one.
                raise OperationalError(private, None, Exception(private))
        reply["display"] = {
            "version": 1, "session": ("e" if sequence == 2 and failure == "replaced" else "d") * 32,
            "sequence": sequence, "active": True, "observed_monotonic": time.monotonic(),
            "fields": {"track": private},
        }
        return reply

    if failure == "close":
        monkeypatch.setattr(DisplayPublisher, "end", fail_end)
    sidecar.observe = observe
    result = asyncio.run(asyncio.wait_for(app.run(), 8))
    target, = result["targets"]
    assert result["status"] == "FINISHED" and target["timed_output_released"]
    assert target["display_projected"] and target["display_degraded"] == bool(issue)
    assert target["restore"] == "CAPTURED_STATE_RESTORED"
    assert sidecar.events.count("display") == 2
    assert sidecar.events.count("close") == 1
    assert sum(path == "/select" for path, _ in rig.posts) == 1
    if issue:
        assert target["display_issues"] == {issue: 1}
    else:
        assert "display_issues" not in target
    receipt = config.receipt_path.read_text()
    assert private not in receipt and "d" * 32 not in receipt and "e" * 32 not in receipt
    assert "display_issues" not in app.slots[ID].progress()


def test_listener_stops_after_idle_without_creating_radio_transport(trial, rig):
    make, sidecar, _ = trial
    sidecar.active = False
    receipt = asyncio.run(make().run())
    assert receipt["status"] == "FINISHED"
    assert receipt["targets"][0]["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
    assert receipt["targets"][0]["trial_stage"] == "WAITING_FOR_PRODUCER"
    assert not receipt["targets"][0]["producer_seen"]
    assert receipt["targets"][0]["producer_wait_ms"] is None
    assert receipt["targets"][0]["since_producer_ms"] == {}
    assert "hold" not in sidecar.events and "release" not in sidecar.events
    assert rig.constructed == 0 and not rig.posts


def test_presets_are_never_deleted_to_clean_up_staged_station(trial, rig):
    make, sidecar, _ = trial
    app = make()

    def tap(operation):
        if operation == "release":
            with app_db.SessionLocal() as db:
                row = db.query(Station).filter_by(internal=True).one()
                db.add(Preset(device_id=ID, station_id=row.id, button=1))
                db.commit()
            app.request_stop()

    sidecar.tap = tap
    receipt = asyncio.run(app.run())
    assert receipt["targets"][0]["station_cleanup"] == "RETAINED"
    with app_db.SessionLocal() as db:
        assert db.query(Station).filter_by(internal=True).count() == 1
        assert db.query(Preset).count() == 1


def test_nonrealtime_trial_keeps_live_level_and_requires_readback(trial, rig):
    make, sidecar, config = trial
    app = make(current=True, trial_nonrealtime=True)
    rig.raw["/volume"] = volume(18)

    def tap(operation):
        if operation == "release":
            assert rig.raw["/volume"] == volume(18)
            provider = sidecar.provider_app._providers[rig.device.ip_address]
            audio = provider.station_payload["audio"]
            assert audio["isRealtime"] is audio["streams"][0]["isRealtime"] is False
            app.request_stop()

    sidecar.tap = tap
    receipt = asyncio.run(app.run())
    assert receipt["status"] == "FINISHED"
    assert receipt["targets"][0]["radio_readback_verified"]
    assert receipt["targets"][0]["restore"] == "CAPTURED_STATE_RESTORED"
    assert json.loads(config.receipt_path.read_text())["requested_is_realtime"] is False
    assert rig.raw["/volume"] == volume(18)


def test_plan_and_explicit_volume_declaration_reject_retargeting(trial, rig):
    make, sidecar, config = trial
    for fields in ({"changed_config": replace(config, listen_port=1666)},
                   {"preserved": {ID: 101}}, {"preserved": {"ANOTHER": 1}},
                   {"preserved": {ID: 4}, "current": True}, {"current": 1}, {"trial_nonrealtime": 1}):
        with pytest.raises(ValueError, match="PLAN_SCOPE_CHANGED"):
            make(**fields)
    assert not sidecar.events and not rig.constructed


def test_mux_dispatch_ignores_forwarding_and_claims():
    class MockProvider:
        def __init__(self, label, peer):
            self.target = SimpleNamespace(radio_ip=peer)
            self.label = label

        async def __call__(self, scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": self.label.encode()})

    a, b = MockProvider("a", "10.77.0.10"), MockProvider("b", "10.77.0.20")
    mux = TimedProviderMux({a.target.radio_ip: a, b.target.radio_ip: b})

    async def run():
        for peer, expected in [(a.target.radio_ip, "a"), (b.target.radio_ip, "b"), ("10.77.0.30", None)]:
            transport = httpx.ASGITransport(app=mux, client=(peer, 5678))
            async with httpx.AsyncClient(transport=transport, base_url="http://10.77.0.80:1517") as client:
                result = await client.get("/", headers={"x-forwarded-for": a.target.radio_ip})
            if expected is None:
                assert result.status_code == 403
            else:
                assert result.text == expected

    asyncio.run(run())
