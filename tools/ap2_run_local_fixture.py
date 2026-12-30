"""Run the native AP2 sender and MP3 output probe without a household route.

Requires a locally cached observer receiver image and a separately acquired,
hash-pinned cliairplay v0.5.8 binary. Does not pull images or publish ports.
Only this run's labelled Docker resources are removed, even on failure.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import uuid

from ap2_buffered_test_sender import binary_digest
from ap2_fixture_network import NETWORK, RECEIVERS, SENDER


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
CORE = ROOT / 'basswiesn/app/services/airplay_bridge'
LABEL = 'basswiesn.isolated-sender'
DOCKER = ('docker', '--host', 'unix:///var/run/docker.sock')
FIXTURE_EXIT_MARKERS = frozenset({
    'FIXTURE_DBUS_EXITED', 'FIXTURE_AVAHI_EXITED', 'FIXTURE_NQPTP_EXITED', 'FIXTURE_SHAIRPORT_EXITED',
    'FIXTURE_RELAY_FAILED', 'LOCAL_RELAY_NOT_READY',
    'RECEIVER_BINARY_MISMATCH', 'RELAY_EARLY_EOF', 'UNPRIVILEGED_NETWORK_NONE_REQUIRED',
})


def docker(*args: str, timeout: int = 20) -> str:
    result = subprocess.run([*DOCKER, *args], check=True, capture_output=True,
                            text=True, timeout=timeout)
    return result.stdout.strip()


def inspect(kind: str, name: str) -> dict:
    return json.loads(docker(kind, 'inspect', name))[0]


def fixture_mount(src: Path, target: str) -> str:
    # Docker represents mount options as CSV. Fail on metacharacters; never
    # allow a caller-controlled path to add options or change the destination.
    if not src.is_file() or ',' in str(src) or '"' in str(src):
        raise ValueError(f'Unsupported fixture file: {src.name}')
    return f'type=bind,src={src},dst={target},readonly'


def stopped_fixture_evidence(cid: str) -> dict:
    state = inspect('container', cid)['State']
    logs = subprocess.run([*DOCKER, 'logs', '--tail', '24', cid], check=True,
                          capture_output=True, text=True, timeout=5)
    markers = sorted({line.split('RuntimeError: ', 1)[1] for line in logs.stderr.splitlines()
                      if line.startswith('RuntimeError: ')} & FIXTURE_EXIT_MARKERS)
    return {'state': 'FIXTURE_STATUS_UNAVAILABLE', 'running': state['Running'],
            'exit_code': state['ExitCode'], 'oom_killed': state['OOMKilled'], 'exit_markers': markers}


def run(receiver_image: str, sender_image: str, binary: Path, mode: str) -> dict:
    receiver = inspect('image', receiver_image)
    sender = inspect('image', sender_image)
    machine = {'amd64': 'x86_64', 'arm64': 'aarch64'}.get(sender['Architecture'], '')
    if sha256(binary.read_bytes()).hexdigest() != binary_digest(machine):
        raise RuntimeError('SENDER_BINARY_MISMATCH')
    if mode not in {'buffered', 'realtime'} or any(image['Os'] != 'linux' for image in (sender, receiver)):
        raise ValueError('LINUX_FIXTURE_IMAGE_AND_EXPLICIT_MODE_REQUIRED')
    name = 'bw-ap2-local-' + uuid.uuid4().hex[:12]
    report: dict = {'result': 'FAIL', 'transport': mode, 'network': 'DOCKER_INTERNAL', 'radio_contacts': 0,
                    'apple_validation': 'NOT_RUN', 'receivers': [], 'cleanup': 'PASS',
                    'receiver_image': receiver['Id'], 'receiver_architecture': receiver['Architecture'],
                    'sender_image': sender['Id'], 'sender_architecture': sender['Architecture']}
    network = None
    created: list[str] = []

    def start(role: str, address: str, image: dict, mounts: dict[str, Path], script: str, user: str) -> str:
        args = ['run', '-d', '--pull=never', '--platform', 'linux/' + image['Architecture'],
                '--name', f'{name}-{role}', '--label', f'{LABEL}={name}', '--network', name,
                '--ip', address, '--read-only', '--user', user, '--cap-drop', 'ALL',
                '--security-opt', 'no-new-privileges:true', '--pids-limit', '64', '--memory', '512m',
                '--sysctl', 'net.ipv4.ip_unprivileged_port_start=0',
                '--sysctl', 'net.ipv6.conf.all.disable_ipv6=1',
                '--sysctl', 'net.ipv6.conf.default.disable_ipv6=1',
                '--tmpfs', '/run:rw,noexec,nosuid,nodev,mode=1777,size=16m',
                '--tmpfs', '/tmp:rw,noexec,nosuid,nodev,mode=1777,size=8m',
                '--env', 'BASSWIESN_ISOLATED_SENDER_FIXTURE=1',
                '--env', 'PYTHONDONTWRITEBYTECODE=1',
                '--env', f'BASSWIESN_TEST_STREAM={mode}']
        for dest, path in mounts.items():
            args.extend(('--mount', fixture_mount(path, dest)))
        cid = docker(*args, '--entrypoint', 'python3', image['Id'], '/tests/' + script)
        created.append(cid)
        info = inspect('container', cid)
        if (info['Image'] != image['Id'] or info['Config']['Labels'][LABEL] != name
                or set(info['NetworkSettings']['Networks']) != {name}
                or info['HostConfig']['PortBindings'] or info['HostConfig']['Privileged']):
            raise RuntimeError('FIXTURE_CONTAINER_BOUNDARY_MISMATCH')
        return cid

    try:
        network = docker('network', 'create', '--internal', '--subnet', str(NETWORK),
                         '--opt', 'com.docker.network.bridge.gateway_mode_ipv4=isolated',
                         '--label', f'{LABEL}={name}', name)
        info = inspect('network', network)
        if (not info['Internal'] or info['EnableIPv6'] or info['Labels'].get(LABEL) != name
                or info['Options'].get('com.docker.network.bridge.gateway_mode_ipv4') != 'isolated'):
            raise RuntimeError('FIXTURE_ISOLATION_REQUIRED')
        common = {'/tests/ap2_fixture_network.py': TOOLS / 'ap2_fixture_network.py'}
        # Mount current sources, not the snapshot embedded in the old observer
        # image. The report's image records the *native* receiver build.
        relay_sources = ('audio.py', 'http_relay.py', 'fifo_input.py', 'relay_runtime.py')
        relay = {f'/opt/basswiesn-ap2/airplay_core/{filename}': CORE / filename for filename in relay_sources}
        relay['/opt/basswiesn-ap2/metadata_wire.py'] = CORE / 'metadata_wire.py'
        report['relay_sources_sha256'] = {path.name: sha256(path.read_bytes()).hexdigest()
                                          for path in relay.values()}
        receiver_mounts = {**common, **relay,
                           '/tests/ap2_sender_receiver_fixture.py': TOOLS / 'ap2_sender_receiver_fixture.py'}
        endpoints = [start(f'receiver{i}', address, receiver, receiver_mounts,
                           'ap2_sender_receiver_fixture.py', 'avahi') for i, address in enumerate(RECEIVERS)]
        tx = start('sender', SENDER, sender, {**common, '/cliairplay': binary,
                   '/tests/ap2_buffered_test_sender.py': TOOLS / 'ap2_buffered_test_sender.py',
                   '/tests/ap2_test_sender.py': TOOLS / 'ap2_test_sender.py'},
                   'ap2_buffered_test_sender.py', '10001:10001')
        report['sender_exit'] = int(docker('wait', tx, timeout=150))
        sender_output = docker('logs', tx)
        if sender_output:
            report['sender'] = json.loads(sender_output)
        for cid, address in zip(endpoints, RECEIVERS, strict=True):
            try:
                state = docker('exec', cid, 'python3', '-c',
                    f'import urllib.request; print(urllib.request.urlopen("http://{address}:8765/status",'
                    'timeout=2).read().decode())')
                report['receivers'].append(json.loads(state))
            except (subprocess.SubprocessError, ValueError):
                report['receivers'].append(stopped_fixture_evidence(cid))
        if report['sender_exit'] == 0 and report.get('sender', {}).get('result') == 'PASS':
            report['result'] = 'PASS'
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        report['orchestrator_error'] = type(exc).__name__
        if isinstance(exc, subprocess.CalledProcessError):
            report['orchestrator_docker_operation'] = exc.cmd[len(DOCKER)]
    finally:
        for cid in reversed(created):
            try:
                info = inspect('container', cid)
                if info['Id'] != cid or info['Config']['Labels'].get(LABEL) != name:
                    raise RuntimeError('FIXTURE_OWNERSHIP_CHANGED')
                docker('rm', '--force', cid)
            except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError):
                report['cleanup'] = 'MANUAL_REQUIRED'
        if network is not None:
            try:
                info = inspect('network', network)
                if info['Id'] != network or info['Labels'].get(LABEL) != name or info['Containers']:
                    raise RuntimeError('FIXTURE_OWNERSHIP_CHANGED')
                docker('network', 'rm', network)
            except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError):
                report['cleanup'] = 'MANUAL_REQUIRED'
        if report['cleanup'] != 'PASS':
            report['result'] = 'FAIL'
            report['fixture_resource_name'] = name
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--receiver-image', required=True)
    parser.add_argument('--sender-image', default='python:3.12-slim')
    parser.add_argument('--sender-binary', required=True, type=Path)
    parser.add_argument('--mode', required=True, choices=('buffered', 'realtime'))
    args = parser.parse_args()
    report = run(args.receiver_image, args.sender_image, args.sender_binary.resolve(strict=True), args.mode)
    print(json.dumps(report, sort_keys=True))
    return 0 if report['result'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
