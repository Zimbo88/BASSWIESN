"""Opt-in native audio probe; invoke via ap2_run_timed_fixture.sh only."""
from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from typing import Any
import uuid

from ap2_timed_sender import SAMPLE_SECONDS, sample_reference, sender_version
from ap2_fixture_network import TIMED_BROWSER, TIMED_HOST, TIMED_NETWORK, TIMED_PEERS, TIMED_SENDER
from ap2_run_local_fixture import CORE, ROOT, TOOLS, docker, fixture_mount, inspect

SCRIPTS = ROOT / 'tests/fixtures/ap2-timed'
LABEL = 'basswiesn.timed-audio-fixture'
ISOLATION = 'com.docker.network.bridge.gateway_mode_ipv4'


def fixture_cpus(value: str | None) -> str:
    """Optional Linux host affinity for the disposable receiver, never the radios."""
    if value is None:
        return ''
    if not re.fullmatch(r'(?:0|[1-9][0-9]{0,3})(?:-(?:0|[1-9][0-9]{0,3}))?', value):
        raise ValueError('INVALID_FIXTURE_CPU_RANGE')
    first, _, last = value.partition('-')
    low, high = int(first), int(last or first)
    if (last and low >= high) or not set(range(low, high + 1)) <= os.sched_getaffinity(0):
        raise ValueError('UNAVAILABLE_FIXTURE_CPUS')
    return value


def verify_receiver_budget(host: dict[str, Any], cpus: str, limited: bool) -> None:
    # A successful docker run is not proof the requested test conditions held.
    if (host.get('CpusetCpus') != cpus
            or host.get('NanoCpus') != (1_000_000_000 if limited else 0)
            or host.get('Memory') != (192 if limited else 512) * 1024**2):
        raise RuntimeError('RECEIVER_BUDGET_MISMATCH')


def check_container(info: dict[str, Any], *, cid: str, role: str, name: str, network: str, address: str) -> None:
    config, host = info['Config'], info['HostConfig']
    nets = info['NetworkSettings']['Networks']
    link = nets.get(name, {})
    if (info['Id'] != cid or info['Name'] != '/' + name + '-' + role
            or config['Labels'].get(LABEL) != name or config['User'] != '10001:10001'
            or host['Privileged'] or not host['ReadonlyRootfs'] or host['PortBindings']
            or host['CapDrop'] != ['ALL'] or host['CapAdd'] or host['PidMode']
            or 'no-new-privileges:true' not in host['SecurityOpt']
            or set(nets) != {name} or link.get('NetworkID') != network
            or link.get('IPAddress') != address or link.get('Gateway') or link.get('IPv6Gateway')):
        raise RuntimeError('ISOLATED_CONTAINER_REQUIRED')


def fixture_summary(cid: str) -> str:
    # Docker applies --tail to both streams together. A traceback on stderr
    # can otherwise hide the peer's sole error marker from captured stdout.
    lines = docker('logs', '--tail', '80', cid).splitlines()
    return '\n'.join(lines[-10:])


def cleanup(name: str, network: str, containers: list[str]) -> None:
    # A missing container or failed inspection must not strand the other rooms.
    failed: list[str] = []
    for kind, uid in [('container', cid) for cid in reversed(containers)] + [('network', network)]:
        try:
            info = inspect(kind, uid)
            labels = info['Config']['Labels'] if kind == 'container' else info['Labels']
            if info['Id'] != uid or labels.get(LABEL) != name:
                failed.append(kind)
            elif kind == 'container':
                docker('rm', '-f', uid)
            else:
                docker('network', 'rm', uid)
        except (subprocess.SubprocessError, OSError, ValueError, LookupError, TypeError):
            failed.append(kind)
    if failed:
        raise RuntimeError('FIXTURE_CLEANUP_UNCONFIRMED: ' + name + ' ' + ','.join(failed))


def group_measurements(rooms: list[dict[str, Any]], *, soak: bool = False,
                       paused: bool = False) -> dict[str, object]:
    """Compare only packet arrival edges on this shared Linux kernel."""
    if [r['room'] for r in rooms] != [0, 1] or any(
        len(r['markers']) != (24 if soak else 6 if paused else 4) for r in rooms
    ):
        raise RuntimeError('GROUP_MARKERS_MISSING')
    first, second = rooms
    survivor = round((first['last_tone'] - second['end']) * 1000)
    if survivor < 2000:
        raise RuntimeError('SURVIVING_ROOM_NOT_OBSERVED')
    deltas = [abs(a-b)*1000 for a, b in zip(first['markers'], second['markers'], strict=True)]
    # Engineering alarms for the synthetic transport on a shared kernel,
    # not psychoacoustic thresholds. Two equally stalled peers are not a pass.
    if max(deltas) > 50:
        raise RuntimeError(f'GROUP_EDGE_SKEW_MS={max(deltas):.2f}')
    result: dict[str, object] = {
        'abs_arrival_delta_ms': [round(v, 2) for v in deltas],
        'survivor_after_peer_stop_ms': survivor, 'acoustic_sync': 'NOT_MEASURED'}
    if soak:
        offsets = [n + edge for n in (0, 3, *range(60, 601, 60)) for edge in (0, .5)]
        drift = [max(abs(t - room['markers'][0] - offset) * 1000
                     for t, offset in zip(room['markers'], offsets, strict=True)) for room in rooms]
        if max(drift) > 100:
            raise RuntimeError(f'GROUP_EDGE_CADENCE_MS={max(drift):.2f}')
        result['max_cadence_error_ms'] = [round(v, 2) for v in drift]
        # Arrival time includes receiver and Python scheduling; the PCM
        # cursor independently checks what a continuously clocked DAC gets.
        cursor = [max(abs(frame - r['edge_frames'][0] - offset * 44100) / 44.1
                      for frame, offset in zip(r['edge_frames'], offsets, strict=True)) for r in rooms]
        if max(cursor) > 50:
            raise RuntimeError(f'GROUP_EDGE_PCM_DRIFT_MS={max(cursor):.2f}')
        result['max_pcm_cadence_error_ms'] = [round(v, 2) for v in cursor]
    return result


def pause_measurements(rooms: list[dict[str, Any]], shared: dict[str, Any]) -> dict[str, object]:
    if shared.get('result') != 'PASS' or not shared.get('shared_clock'):
        raise ValueError('NO_SHARED_CLOCK')
    timings: dict[str, object] = {}
    for pos, event in enumerate(('pause_ms', 'play_ms')):
        latencies = []
        for room, cmd in zip(rooms, shared['rooms'], strict=True):
            if cmd['room'] != room['room'] or cmd[event] is None:
                raise ValueError('PAUSE_COMMAND_MISSING')
            delta = room['markers'][pos] * 1000 - shared['start_monotonic_ns'] / 1e6 - cmd[event]
            if not 0 <= delta <= 2500:
                raise ValueError('PAUSE_CONTROL_DELAY')
            latencies.append(round(delta, 2))
        timings[event] = latencies
    return timings


def joined_measurements(rooms: list[dict[str, Any]], logs: str) -> dict[str, object]:
    # All three timestamps are on the same host monotonic clock. No sender
    # wall clock or receiver PTP epoch is subtracted from a peer timestamp.
    releases = {}
    for line in logs.splitlines():
        if line.startswith('{'):
            sample = json.loads(line)
            if 'released_at' in sample:
                releases[sample['room']] = sample
    if set(releases) != {0, 1} or any(not item['released_at'] for item in releases.values()):
        raise ValueError('MISSING_RELEASE_PROOF')
    if releases[1]['hold_to_release_ms'] - releases[1]['hold_to_silent_pull_ms'] < 4199:
        raise ValueError('MISSING_DELAYED_VERIFICATION')
    delay = [round((r['first_tone'] - releases[r['room']]['released_at']) * 1000, 2) for r in rooms]
    if any(d < 0 for d in delay) or rooms[1]['first_tone'] - rooms[0]['first_tone'] < 5:
        raise ValueError('UNVERIFIED_LATE_JOIN')
    return {'release_to_tone_ms': delay, 'simulated_second_check_ms': 4200}


def decode_excerpt(path: Path) -> bytes:
    """Local regular FLAC only. No path, playlist, tags or protocol URLs reach FFmpeg."""
    if not path.is_absolute() or path.suffix.casefold() != '.flac':
        raise ValueError('ABSOLUTE_FLAC_PATH_REQUIRED')
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb', buffering=0) as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 512 * 1024**2 or source.read(4) != b'fLaC':
                raise ValueError('LOCAL_FLAC_REQUIRED')
            source.seek(0)
            pcm = subprocess.run([
                'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-max_alloc', '67108864',
                '-protocol_whitelist', 'pipe', '-threads', '1', '-filter_threads', '1',
                '-f', 'flac', '-i', 'pipe:0', '-map', '0:a:0', '-ss', '30', '-t', str(SAMPLE_SECONDS),
                '-map_metadata', '-1', '-ac', '2', '-ar', '48000', '-af', 'volume=0.25',
                '-f', 's32le', 'pipe:1',
            ], stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=15, check=True, env={'PATH': os.defpath}).stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError('LOCAL_FLAC_DECODE_FAILED') from None
    sample_reference(pcm)
    return pcm


@contextmanager
def sample_mount(sample: Path | None, mode: str, count: int) -> Iterator[Path | None]:
    if sample is None:
        yield None
        return
    if mode != 'buffered' or count != 1:
        raise ValueError('ONE_BUFFERED_SAMPLE_ROOM_REQUIRED')
    pcm = decode_excerpt(sample)
    # Private 0700 parent. UID 10001 sees only the read-only RAM-backed
    # bind mount, never the source file, its name or the host library.
    with tempfile.TemporaryDirectory(prefix='bw-ap2-', dir='/dev/shm') as folder:
        excerpt = Path(folder) / 'sample.s32'
        excerpt.write_bytes(pcm)
        excerpt.chmod(0o444)
        yield excerpt


def run(image: str, binary: Path, mode: str, count: int, *, sample: Path | None = None,
        cold: bool = False) -> None:
    if cold and sample is None:
        raise ValueError('COLD_SAMPLE_REQUIRED')
    with sample_mount(sample, mode, count) as excerpt:
        _run(image, binary, mode, count, excerpt, cold=cold)


def _run(image: str, binary: Path, mode: str, count: int, excerpt: Path | None, *, cold: bool = False) -> None:
    lead = os.environ.get('BASSWIESN_AP2_FIXTURE_LEAD_MS', '0')
    if lead not in {'0', '400', '800'} or (lead != '0' and not cold):
        raise ValueError('INVALID_COLD_SAMPLE_LEAD')
    gain_probe = os.environ.get('BASSWIESN_AP2_FIXTURE_RADIO_VOLUME', '0')
    if gain_probe not in {'0', '1'} or (gain_probe == '1' and mode not in {'buffered', 'realtime'}):
        raise ValueError('INVALID_FIXTURE_RADIO_VOLUME')
    cpus = fixture_cpus(os.environ.get('BASSWIESN_AP2_FIXTURE_CPUS'))
    budget = os.environ.get('BASSWIESN_AP2_FIXTURE_BUDGET', 'emulator')
    if budget not in {'emulator', 'holder'}:
        raise ValueError('INVALID_FIXTURE_BUDGET')
    receiver = inspect('image', image)
    sender = inspect('image', 'python:3.12-slim')
    machine = {'amd64': 'x86_64', 'arm64': 'aarch64'}[sender['Architecture']]
    version = sender_version(binary, machine)
    if receiver['Id'] != image or receiver['Config']['User'] != '10001:10001':
        raise ValueError('FIXTURE_IMAGE_REQUIRED')
    shared = mode in {'group', 'join', 'mix', 'soak', 'pause'}
    if (not shared and mode not in {'buffered', 'realtime'}) or count not in {1, 2} or (shared and count != 2):
        raise ValueError('EXPLICIT_FIXTURE_MODE_REQUIRED')
    name = 'bw-ap2-audio-' + uuid.uuid4().hex[:12]
    containers: list[str] = []
    network = docker('network', 'create', '--internal', '--ipv6=false', '--subnet', str(TIMED_NETWORK),
                     '--opt', ISOLATION + '=isolated', '--label', LABEL + '=' + name, name)

    def start(role: str, address: str, source: dict[str, Any], script: str) -> str:
        files = {'probe.py': SCRIPTS / script, 'ap2_fixture_network.py': TOOLS / 'ap2_fixture_network.py'}
        args = ['run', '-d', '--pull=never', '--platform', 'linux/' + source['Architecture'],
                '--user', '10001:10001', '--read-only', '--cap-drop', 'ALL', '--ipc', 'private',
                '--security-opt', 'no-new-privileges:true', '--pids-limit', '96',
                '--name', name + '-' + role, '--label', LABEL + '=' + name, '--network', network,
                '--ip', address, '--sysctl', 'net.ipv4.ip_unprivileged_port_start=0',
                '-e', 'BASSWIESN_TIMED_AUDIO_FIXTURE=1', '-e', 'PROBE_ROOMS=' + str(count),
                '-e', 'PROBE_MODE=' + mode, '-e', 'PROBE_SENDER=' + version]
        if gain_probe == '1':
            args += ['-e', 'PROBE_RADIO_VOLUME=1']
            if role == 'receiver':
                files['volume_probe.py'] = SCRIPTS / 'volume_probe.py'
                for module in ('volume', 'timed_volume', 'timed_volume_control'):
                    files['owner/' + module + '.py'] = CORE / (module + '.py')
        if role == 'receiver' and budget == 'holder':
            args += ['--memory', '192m', '--cpus', '1']
        else:
            args += ['--memory', '512m']
        executable = '/usr/bin/python3.12' if role == 'receiver' else '/usr/local/bin/python3.12'
        if role == 'receiver':
            if cpus:
                args += ['--cpuset-cpus', cpus]
            files['clock_probe.py'] = SCRIPTS / 'clock_probe.py'
            for path in ('/run/basswiesn-ap2', '/run/avahi-daemon'):
                args += ['--tmpfs', path + ':rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001']
        elif role == 'browser':
            files['ap2_timed_peer_probe.py'] = TOOLS / 'ap2_timed_peer_probe.py'
            wire = 'basswiesn/app/services/targeted_mdns.py'
            files[wire] = ROOT / wire
        else:
            args += ['--tmpfs', '/tmp:rw,noexec,nosuid,nodev,mode=1777', '--mount',
                     fixture_mount(binary, '/cliairplay')]
            files['ap2_timed_sender.py'] = TOOLS / 'ap2_timed_sender.py'
            files['timed_provider_contract.py'] = CORE / 'timed_provider_contract.py'
            if role == 'room0' and excerpt is not None:
                files['sample.s32'] = excerpt
                args += ['-e', 'PROBE_LOCAL_SAMPLE=1']
                if cold:
                    args += ['-e', 'PROBE_COLD_SAMPLE=1', '-e', 'PROBE_LEAD_MS=' + lead]
        for filename, path in files.items():
            args += ['--mount', fixture_mount(path, '/probe/' + filename)]
        cid = docker(*args, '--entrypoint', executable, source['Id'], '-E', '-B', '-S', '-u', '/probe/probe.py')
        containers.append(cid)
        info = inspect('container', cid)
        check_container(info, cid=cid, role=role, name=name, network=network, address=address)
        if role == 'receiver':
            verify_receiver_budget(info['HostConfig'], cpus, budget == 'holder')
            print(json.dumps({'receiver_budget': budget, 'receiver_cpus': cpus or 'default'}), flush=True)
        return cid

    try:
        net = inspect('network', network)
        if (not net['Internal'] or net['EnableIPv6'] or net['Options'].get(ISOLATION) != 'isolated'
                or net['Containers'] or net['Labels'].get(LABEL) != name):
            raise RuntimeError('ISOLATED_NETWORK_REQUIRED')
        owner = start('receiver', TIMED_HOST, receiver, 'receiver.py')
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            if 'BOTH_READY' in docker('logs', owner).splitlines():
                break
            if not inspect('container', owner)['State']['Running']:
                raise RuntimeError('RECEIVER_START_FAILED')
            time.sleep(.2)
        else:
            raise TimeoutError('RECEIVER_START_TIMEOUT')
        # A local Avahi lookup is not evidence that a different client can
        # discover either endpoint. Browse from scratch before sending audio.
        browser = start('browser', TIMED_BROWSER, sender, 'browser.py')
        if docker('wait', browser, timeout=12) != '0' or 'BOTH_VISIBLE' not in docker('logs', browser).splitlines():
            raise RuntimeError('EXTERNAL_DISCOVERY_UNVERIFIED')
        peers = [start('room' + str(index), TIMED_PEERS[index], sender, 'peer.py') for index in range(count)]
        if excerpt is not None:
            # The sender's mount pins the inode through container teardown.
            excerpt.unlink()
        if shared:
            control = start('shared', TIMED_SENDER, sender, 'group_sender.py')
        deadline = time.monotonic() + (675 if mode == 'soak' else 75)
        remaining = set(containers)
        while remaining and time.monotonic() < deadline:
            for cid in list(remaining):
                state = inspect('container', cid)['State']
                if not state['Running']:
                    if state['ExitCode'] != 0:
                        print(json.dumps({'failed_fixture_role': inspect('container', cid)['Name'].rsplit('-', 1)[-1],
                                          'exit_code': state['ExitCode'], 'oom': bool(state.get('OOMKilled'))}))
                        raise RuntimeError('NATIVE_AUDIO_PROBE_FAILED')
                    remaining.remove(cid)
            time.sleep(.3)
        if remaining:
            raise TimeoutError('NATIVE_AUDIO_PROBE_TIMEOUT')
        if excerpt is not None:
            report = json.loads(docker('logs', '--tail', '1', peers[0]))
            if report.get('stage') != 'done' or report.get('sample_verified') is not True:
                raise RuntimeError('LOCAL_SAMPLE_UNVERIFIED')
            if cold and report.get('cold_music_verified') is not True:
                raise RuntimeError('COLD_SAMPLE_UNVERIFIED')
        if shared:
            rooms = [json.loads(docker('logs', '--tail', '1', cid)) for cid in peers]
            result = group_measurements(rooms, soak=mode == 'soak', paused=mode == 'pause')
            if mode == 'pause':
                result.update(pause_measurements(rooms, json.loads(docker('logs', '--tail', '1', control))))
            if mode == 'join':
                result.update(joined_measurements(rooms, docker('logs', owner)))
            if mode == 'mix':
                result['stereo_peaks_s16'] = [r['mix_peaks'] for r in rooms]
            print(json.dumps(result))
    finally:
        try:
            for cid in containers:
                # Only fixture stdout. Never forward raw receiver stderr.
                print(fixture_summary(cid))
        finally:
            cleanup(name, network, containers)
    print(json.dumps({'software': 'PASS', 'mode': mode, 'rooms': count, 'cleanup': 'PASS',
                      'simulated_radio_volume': gain_probe == '1',
                      'sender': version, 'apple_group': 'NOT_RUN', 'hardware': 'NOT_RUN', 'receiver_image': image}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image')
    parser.add_argument('binary', type=Path)
    parser.add_argument('mode', choices=('buffered', 'realtime', 'group', 'join', 'mix', 'soak', 'pause'))
    parser.add_argument('count', type=int, choices=(1, 2))
    local = parser.add_mutually_exclusive_group()
    local.add_argument('--sample', type=Path, help='local FLAC after calibration; single buffered room only')
    local.add_argument('--cold-sample', type=Path, help='start with the local FLAC before calibration')
    args = parser.parse_args()
    try:
        run(args.image, args.binary.resolve(strict=True), args.mode, args.count,
            sample=args.sample or args.cold_sample, cold=args.cold_sample is not None)
    except subprocess.SubprocessError:
        raise RuntimeError('LOCAL_DOCKER_OPERATION_FAILED') from None
