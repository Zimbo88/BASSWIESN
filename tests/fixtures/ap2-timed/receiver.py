"""Disposable native receiver with a synthetic volume/source approval only."""
from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path
from secrets import token_hex
import sys
import time

from ap2_fixture_network import TIMED_HOST, TIMED_PEERS, require_timed_bridge
from clock_probe import GroupClock

sys.path.insert(0, '/opt/basswiesn-ap2/python')
from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_lab_control import (
    TimedLabControl, TimedLabControlError, timed_control_request,
)
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import (
    TIMED_OUTPUT_PRODUCER_END, TimedOutputGeneration, TimedOutputPhase, TimedOutputReadback, TimedProviderRuntime,
)
from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import load_launch_bundle
from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import TimedRuntimeSupervisor
from basswiesn.app.services.airplay_bridge.runtime_contract import RADIO_VOLUME_PATCH_SHA256


def clean_end_during_renewal(before: TimedOutputReadback, after: TimedOutputReadback,
                             error: TimedLabControlError) -> bool:
    # The producer may send END between the snapshot and the control call.
    # Only an acknowledged rejection plus that exact session's terminal
    # readback can supersede a renewal. No replay or inferred success.
    return (
        error.args == ('control request rejected',)
        and before.phase is TimedOutputPhase.RELEASED
        and before.generation is not None and before.generation == after.generation
        and after.phase is TimedOutputPhase.CLOSED
        and after.close_reason == TIMED_OUTPUT_PRODUCER_END and after.provider_failure is None
    )


def run() -> None:
    if require_timed_bridge() != TIMED_HOST:
        raise RuntimeError('RECEIVER_NAMESPACE_REQUIRED')
    spec = load_launch_bundle(Path('/run/basswiesn-ap2-config/activation.json'), activation_nonce=token_hex(16))
    gain_probe = os.environ.get('PROBE_RADIO_VOLUME') == '1'
    if gain_probe != (spec.artifact.backend_patch_sha256 == RADIO_VOLUME_PATCH_SHA256):
        raise RuntimeError('VOLUME_PROBE_BUILD_MISMATCH')
    if gain_probe:
        # Only the three pure owner modules are mounted, not the radio
        # transports. Never modify the staged receiver code or its pins.
        from basswiesn.app.services import airplay_bridge
        airplay_bridge.__path__.append('/probe/owner')
        from volume_probe import LevelProbe
    probes = {}
    count = int(os.environ['PROBE_ROOMS'])
    if count not in (1, 2) or sorted((r.provider_host, r.radio_ip, r.provider_port)
            for r in spec.receivers) != [(TIMED_HOST, peer, 16200+i) for i, peer in enumerate(TIMED_PEERS)]:
        raise RuntimeError('SYNTHETIC_PEERS_ONLY')
    providers = {
        r.instance_id: TimedProviderRuntime(
            TimedBosePullProvider(instance_id=r.instance_id), backend_socket=r.backend_socket,
            backend_uid=10001, provider_host=r.provider_host, provider_port=r.provider_port,
            expected_apserver_ips=frozenset({r.radio_ip}), guarded_output=True,
            radio_volume=gain_probe,
        ) for r in spec.receivers
    }
    supervisor = TimedRuntimeSupervisor.real(spec, provider_runtimes=providers)
    control = TimedLabControl(spec.runtime_root / 'probe-control.sock',
        owner_digest=spec.owner_digest, deployment_digest=spec.deployment_digest,
        uid=os.geteuid(), runtimes=providers, display_reader=supervisor.display_observation)
    names = {r.provider_port: r.instance_id for r in spec.receivers}

    def command(p: TimedProviderRuntime, action: str, generation: TimedOutputGeneration) -> dict[str, object]:
        data: dict[str, object] = {
            'owner': spec.owner_digest, 'operation': action, 'instance': names[p.provider_port],
            'epoch': generation.process_epoch, 'generation': generation.session_generation,
        }
        if action != 'display':
            data['not_after_monotonic_ns'] = time.monotonic_ns() + 500_000_000
        return timed_control_request(control.path, uid=os.geteuid(),
                                     deployment_digest=spec.deployment_digest, request=data)
    held: dict[int, float] = {}
    proof: dict[int, float] = {}
    released: dict[int, float] = {}
    renew: dict[int, float] = {}
    ended: set[int] = set()
    initial_title: set[int] = set()
    metadata: set[int] = set()
    second_title: set[int] = set()
    display_check = 0.0
    soak = os.environ['PROBE_MODE'] == 'soak'
    join = os.environ['PROBE_MODE'] == 'join'
    mix = os.environ['PROBE_MODE'] == 'mix'
    pause_test = os.environ['PROBE_MODE'] == 'pause'
    clocks = GroupClock() if soak or join or mix or pause_test or os.environ['PROBE_MODE'] == 'group' else None
    try:
        ready = supervisor.start()
        if ready['state'] != 'READY' or len(ready['receivers']) != 2 or ready['radio_writes'] != 0:
            raise RuntimeError('INCOMPLETE_RECEIVERS')
        control.start()
        print('BOTH_READY')
        deadline = time.monotonic() + (670 if soak else 70)
        progress = time.monotonic() + 30
        while time.monotonic() < deadline:
            for p in providers.values():
                index = p.provider_port - 16200
                session = p.session_readback
                out = p.output_readback
                now = time.monotonic()
                if index >= count:
                    if session.active or p.stats.apserver_connections:
                        raise RuntimeError('UNSELECTED_ROOM_ACTIVE')
                    continue
                if out.phase == TimedOutputPhase.CLOSED:
                    if out.close_reason != TIMED_OUTPUT_PRODUCER_END or index not in released:
                        raise RuntimeError('UNEXPECTED_CLOSE')
                    ended.add(index)
                elif out.phase == TimedOutputPhase.WAITING:
                    if session.active:
                        assert session.process_epoch is not None and session.session_generation is not None
                        command(p, 'hold', TimedOutputGeneration(session.process_epoch, session.session_generation))
                        held[index] = renew[index] = now
                else:
                    assert out.generation is not None
                    if now - renew[index] > .3:
                        try:
                            command(p, 'renew', out.generation)
                        except TimedLabControlError as error:
                            if index not in released or not clean_end_during_renewal(out, p.output_readback, error):
                                raise
                            print(json.dumps({'producer_end_during_renewal': index}), flush=True)
                            # The next loop still verifies END and all normal
                            # metadata, clock and sample-count requirements.
                            continue
                        renew[index] = now
                    if out.phase == TimedOutputPhase.HELD:
                        if not out.has_silent_pull:
                            proof.pop(index, None)
                        elif now - proof.setdefault(index, now) >= (4.2 if join and index else .15):
                            # Simulated verification delay, never evidence of a device readback.
                            command(p, 'release', out.generation)
                            released[index] = now
                            if gain_probe:
                                probes[index] = LevelProbe(
                                    room=index, generation=out.generation, instance=names[p.provider_port],
                                    owner_digest=spec.owner_digest, deployment_digest=spec.deployment_digest,
                                    socket=control.path,
                                )
                    elif gain_probe and out.phase == TimedOutputPhase.RELEASED:
                        try:
                            probes[index].poll(out.generation)
                        except TimedLabControlError as error:
                            if not clean_end_during_renewal(out, p.output_readback, error):
                                raise
            if clocks and len(released) == 2 and not ended and now >= display_check:
                clocks.observe(
                    [s for s in supervisor.owned_paths if s.kind == 'NQPTP_SHARED_MEMORY'],
                    paused=pause_test and any(p.provider.paused for p in providers.values()),
                )
                if soak and now > progress:
                    print(json.dumps({'progress': clocks.report(),
                        'frames': [p.stats.accepted_pcm_frames for p in providers.values()]}))
                    progress = now + 30
            for worker in supervisor.owned_event_consumers if now >= display_check else []:
                display_check = now + .1
                if not supervisor.event_consumers.ready(worker):
                    raise RuntimeError('METADATA_READER_EXITED')
                p = providers[worker.instance_id]
                room = p.provider_port - 16200
                current = p.output_readback
                if current.phase != TimedOutputPhase.RELEASED or current.generation is None:
                    continue
                try:
                    observation = command(p, 'display', current.generation)['display']
                except TimedLabControlError:
                    if p.output_readback.phase == TimedOutputPhase.CLOSED:
                        continue
                    raise
                if isinstance(observation, dict) and observation['fields']:
                    fields = observation['fields']
                    if (room not in metadata and fields.get('track') == f'Initial {room}'
                            and fields.get('artist') == 'Synthetic'):
                        initial_title.add(room)
                    elif (mix and room in metadata and fields.get('track') == f'Next {room}'
                            and fields.get('artist') == 'Synthetic'):
                        second_title.add(room)
                    elif (room not in second_title and fields.get('track') == f'Calibration {room}'
                          and fields.get('artist') == 'Synthetic'):
                        metadata.add(room)
                    elif fields.get('track') or fields.get('artist'):
                        raise RuntimeError('CROSS_ROOM_METADATA')
            if len(ended) == count:
                for p in providers.values():
                    if p.provider_port - 16200 not in ended:
                        continue
                    snapshot = p.output_readback
                    if (snapshot.startup_pcm_band not in {'M36_TO_M18_DBFS', 'M18_TO_M6_DBFS'}
                            or snapshot.startup_pcm_frames != 3 * 44100):
                        raise RuntimeError('STARTUP_PCM_LEVEL_NOT_OBSERVED')
                    if (snapshot.first_pcm_sent_ms is None or snapshot.first_signal_sent_ms is None
                            or not 0 <= snapshot.first_pcm_sent_ms <= snapshot.first_signal_sent_ms):
                        raise RuntimeError('RELEASED_SIGNAL_NOT_SENT')
                if metadata != ended:
                    raise RuntimeError('MISSING_METADATA')
                if gain_probe:
                    if initial_title != ended:
                        raise RuntimeError('MISSING_INITIAL_TITLE')
                    for index in ended:
                        probes[index].verify()
                if mix and second_title != ended:
                    raise RuntimeError('MISSING_TITLE_CHANGE')
                if clocks and not clocks.report()['same_advancing_source']:
                    raise RuntimeError('CLOCK_ADVANCE_NOT_VERIFIED')
                return
            time.sleep(.005)
        raise TimeoutError('PROBE_DEADLINE')
    finally:
        for probe in probes.values():
            print(json.dumps(probe.close()))
        if clocks:
            print(json.dumps({'receiver_clock': clocks.report()}))
        for p in providers.values():
            idx = p.provider_port - 16200
            # Distinguish a missing producer socket from a dead receiver or
            # a new generation. Keep process IDs and session data private.
            role = next(r.role for r in spec.receivers if r.provider_port == p.provider_port)
            child = next((c for c in supervisor.children if c.role == role), None)
            final = p.output_readback
            session = p.session_readback
            generation = final.generation
            print(json.dumps({'room': idx, 'phase': final.phase.value, 'metadata': idx in metadata,
                'close': final.close_reason, 'stats': asdict(p.stats),
                'receiver_alive': supervisor.processes.alive(child) if child else None,
                'producer_active': session.active,
                'generation_changed': None if generation is None else (
                    (generation.process_epoch, generation.session_generation) !=
                    (session.process_epoch, session.session_generation)),
                'provider_stats': asdict(p.provider.stats),
                'startup_pcm_band': p.output_readback.startup_pcm_band,
                'startup_pcm_frames': p.output_readback.startup_pcm_frames,
                'first_pcm_sent_ms': p.output_readback.first_pcm_sent_ms,
                'first_signal_sent_ms': p.output_readback.first_signal_sent_ms,
                'hold_to_silent_pull_ms': round(1000 * (proof[idx]-held[idx]), 1) if idx in proof else None,
                'released_at': released.get(idx),
                'initial_title': idx in initial_title,
                'second_title': idx in second_title,
                'hold_to_release_ms': round(1000 * (released[idx]-held[idx]), 1) if idx in released else None}))
        control.stop()
        stopped = supervisor.stop()
        if stopped['state'] != 'STOPPED' or supervisor.lock_path.exists():
            raise RuntimeError('INCOMPLETE_SHUTDOWN')


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        print(json.dumps({'receiver_error': type(exc).__name__, 'line': exc.__traceback__.tb_next.tb_lineno}))
        raise
