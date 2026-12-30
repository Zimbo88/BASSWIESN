"""Time the real, held controller through a *modeled* radio startup.

No decoder, receiver process, IP socket, or household radio participates. A
separate audio fixture measures decoding. These samples explain what the
application could add, not an estimate of any model's acoustic latency.
"""
import asyncio
from dataclasses import replace
import json
from xml.etree import ElementTree as ET

import pytest

from basswiesn.app.services.airplay_bridge.control_owner import AudioControl
from basswiesn.app.services.zone_changes import ZonePorts
from test_airplay_group_controller_315 import REAL_SLEEP, apple_event
from test_airplay_group_session_315 import GROUP, MASTER, MEMBER
from test_airplay_group_zone_315 import rig  # noqa: F401 (fixture for setup)
from test_airplay_pilot_runner_315 import setup, until  # noqa: F401 (fixture)


@pytest.mark.integration
@pytest.mark.parametrize('paired,player_buffer,request_delay,test_volume', [
    pytest.param(False, 0.0, 0.0, 1, id='one-room-immediate'),
    pytest.param(True, 0.0, 0.0, 1, id='two-rooms-immediate'),
    pytest.param(True, 0.0, .005, 1, id='two-rooms-paced'),
    pytest.param(True, 0.0, .005, 10, id='two-rooms-paced-hearing-level'),
    pytest.param(True, 4.0, .005, 1, id='two-rooms-buffering'),
])
def test_controller_cold_start_timing(setup, monkeypatch, paired, player_buffer, request_delay, test_volume):
    owner, rig, channels, _ = setup
    owner.manage_signals = False
    owner.config = replace(owner.config, test_volume=test_volume)
    if not paired:
        owner.config = replace(owner.config, devices=tuple(
            target for target in owner.config.devices if target.device_id == MASTER))
    channels[MASTER].playback = {'state': 'WAITING', 'sequence': 0, 'buffer_epoch': 0}
    timestamps = {}
    requests = {'GET': 0, 'POST': 0, 'BUFFERING_STATE': 0}
    cumulative_requests = {}
    first_ack = asyncio.Event()
    previous_release = AudioControl.release
    previous_status = owner.status
    ports = owner.ports
    original_volume = dict(rig.volumes)

    def clock():
        return asyncio.get_running_loop().time()

    def mark(event):
        if event not in timestamps:
            timestamps[event] = clock()
            cumulative_requests[event] = dict(requests)

    def status(phase):
        if phase in {'PREPARING', 'ACTIVE'}:
            mark(phase)
        return previous_status(phase)

    async def ack_release(control):
        assert 'first_play_readback' in timestamps
        assert all(rig.volumes[target.device_id] == test_volume for target in owner.config.devices)
        result = await previous_release(control)
        assert result.audio_released
        mark('release_ack')
        first_ack.set()
        return result

    def factory(device):
        client = ports.client(device)

        class SimulatedTransport:
            async def get_xml(self, path):
                if not first_ack.is_set():
                    requests['GET'] += 1
                await REAL_SLEEP(request_delay)
                raw = await client.get_xml(path)
                if (device.device_id != MASTER or path != '/now_playing'
                        or 'select' not in timestamps):
                    return raw
                document = ET.fromstring(raw)
                play = document.find('playStatus')
                if play is None or play.text != 'PLAY_STATE':
                    return raw
                if clock() < timestamps['select'] + player_buffer:
                    requests['BUFFERING_STATE'] += 1
                    assert not first_ack.is_set(), 'must not release on BUFFERING_STATE'
                    play.text = 'BUFFERING_STATE'
                    return ET.tostring(document, encoding='unicode')
                mark('first_play_readback')
                return raw

            async def post_xml(self, path, body):
                if not first_ack.is_set():
                    requests['POST'] += 1
                if path == '/select':
                    assert device.device_id == MASTER and 'select' not in timestamps
                    mark('select')
                await REAL_SLEEP(request_delay)
                return await client.post_xml(path, body)

        return SimulatedTransport()

    monkeypatch.setattr(owner, 'ports', ZonePorts(client=factory, guard=ports.guard))
    monkeypatch.setattr(owner, 'status', status)
    monkeypatch.setattr(AudioControl, 'release', ack_release)

    async def run():
        task = asyncio.create_task(owner.run())
        try:
            await until(lambda: owner.receipt['status'] == 'WAITING' or task.done())
            assert not task.done(), owner.receipt
            assert not rig.posts and not rig.constructed
            rooms = {MASTER: GROUP, **({MEMBER: GROUP} if paired else {})}
            mark('synthetic_play_start')
            apple_event(rig, rooms)
            channels[MASTER].playback = {'state': 'PLAYING', 'sequence': 1, 'buffer_epoch': 0}
            await until(lambda: first_ack.is_set() or task.done(), timeout=12)
            assert first_ack.is_set(), owner.receipt
        finally:
            owner.stop.set()
            result = await asyncio.wait_for(task, 12)
        assert result['status'] == 'FINISHED', result
        assert result['restore'] == 'CAPTURED_STATE_RESTORED'

    asyncio.run(run())
    stages = ('synthetic_play_start', 'PREPARING', 'select', 'first_play_readback', 'ACTIVE', 'release_ack')
    ordered = [timestamps[event] for event in stages]
    assert ordered == sorted(ordered)
    assert timestamps['first_play_readback'] >= timestamps['select'] + player_buffer
    assert bool(requests['BUFFERING_STATE']) == bool(player_buffer)
    assert sum(path == '/select' for _, path, _ in rig.posts) == 1 and rig.volumes == original_volume
    print(json.dumps({
        'name': 'radio_readback_simulation', 'radios_modeled': 2 if paired else 1,
        'injected_player_buffer_ms': player_buffer * 1000,
        'injected_request_latency_ms': request_delay * 1000,
        'verified_test_volume': test_volume,
        'cumulative_requests': cumulative_requests,
        'relative_ms': {stage: round((timestamps[stage] - ordered[0]) * 1000, 1) for stage in stages},
        'audible_playback': 'NOT_MEASURED',
    }, sort_keys=True))
