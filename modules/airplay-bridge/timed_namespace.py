"""Explicit host owner for one short, DHCP-only timed AirPlay LAB namespace.

No work occurs at import or application startup. The root caller owns the
private launch bundle and must call cleanup in a finally block. The holder
has an independent deadline even if its owner dies. This module has no radio
API client: the only per-radio traffic it may admit is an explicit media pull.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import time
from typing import Any

from network_contract import LeaseRejected, dhcp_firewall, validate_config, validate_external_lease
from pilot_dhcp import read_root_json, root_path, save_json

HERE = Path(__file__).absolute().parent
DOCKER, IP, NSENTER = '/usr/bin/docker', '/usr/sbin/ip', '/usr/bin/nsenter'
NFT, BUSYBOX = '/usr/sbin/nft', '/usr/bin/busybox'
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'}
LABEL = 'basswiesn.private.timed-ap2-owner'
CONTAINER_CONFIG = '/run/basswiesn-ap2-config'
CONTAINER_CONTROL = '/run/basswiesn-ap2/control'
CONTROL_SOCKET = 'output-control.sock'
RUNTIME_DIR = '/run/basswiesn-ap2'
RUNTIME_RECEIPT = RUNTIME_DIR + '/timed-runtime-receipt.json'
ACTIVATION = 'activation.json'
OWNER_MARKER = '/run/basswiesn-ap2/owner-exec.pid'
UID = 10001
RUNTIME_IMAGE = re.compile(r'sha256:[a-f0-9]{64}')
CONTAINER_ID = re.compile(r'[a-f0-9]{64}')
PRIVATE_NETWORKS = tuple(IPv4Network(value) for value in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16',
))
CONFIG_FIELDS = {
    'trial_id', 'image_id', 'run_dir', 'lifetime_seconds', 'host_ip', 'network',
    'dhcp_server', 'protected_ips', 'radio_ips', 'provider_ports',
}
ACTIVATE_SCRIPT = f'''import os, runpy, sys
mode = sys.argv[2]
if mode not in ('receiver-only', 'guarded-output'):
    raise ValueError('unknown activation mode')
fd = os.open({OWNER_MARKER!r}, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, 'w') as stream:
    stream.write(str(os.getpid()))
sys.argv = ['tools.run_timed_airplay_runtime', 'activate-lab', '--bundle',
    {CONTAINER_CONFIG + '/' + ACTIVATION!r}, '--confirm', 'EXPLICIT_TIMED_AIRPLAY_LAB']
if mode == 'guarded-output':
    sys.argv.append('--guarded-output')
runpy.run_module('tools.run_timed_airplay_runtime', run_name='__main__')
'''
STOP_SCRIPT = f'''import os, signal, sys
from pathlib import Path
pid = int(Path({OWNER_MARKER!r}).read_text())
if pid <= 1:
    raise ValueError('bad activation PID')
fd = os.pidfd_open(pid)
try:
    args = Path(f'/proc/{{pid}}/cmdline').read_bytes().split(b'\\0')[:-1]
    if args[-3:] != [{ACTIVATE_SCRIPT!r}.encode(), sys.argv[1].encode(), sys.argv[2].encode()]:
        raise ValueError('activation ownership changed')
    signal.pidfd_send_signal(fd, signal.SIGTERM)
finally:
    os.close(fd)
'''
READ_RECEIPT_SCRIPT = f'''import os, stat, sys
try:
    fd = os.open({RUNTIME_RECEIPT!r}, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
except FileNotFoundError:
    sys.exit(3)
with os.fdopen(fd, 'rb') as stream:
    node = os.fstat(stream.fileno())
    if (not stat.S_ISREG(node.st_mode) or node.st_nlink != 1 or node.st_uid != {UID}
            or node.st_gid != {UID} or node.st_mode & 0o077 or node.st_size > 65536):
        sys.exit(4)
    data = stream.read(65537)
    if not data or len(data) > 65536:
        sys.exit(4)
    sys.stdout.buffer.write(data)
'''
VERIFY_CONTROL_SCRIPT = f'''import os, stat
from pathlib import Path
target = {CONTAINER_CONTROL!r}
info = os.lstat(target)
if (not stat.S_ISDIR(info.st_mode) or info.st_uid != {UID} or info.st_gid != {UID}
        or stat.S_IMODE(info.st_mode) != 0o700):
    raise SystemExit(4)
rows = [line.split() for line in Path('/proc/self/mountinfo').read_text().splitlines()]
if len([row for row in rows if row[4] == target and 'rw' in row[5].split(',')]) != 1:
    raise SystemExit(4)
'''


def _literal(pattern: str | re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _addresses(raw: object, network: IPv4Network) -> set[str]:
    if not isinstance(raw, (tuple, list)) or len(raw) > 64:
        raise ValueError('bounded IPv4 inventory required')
    addresses = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError('explicit IPv4 inventory required')
        address = IPv4Address(item)
        if address not in network or address in (network.network_address, network.broadcast_address):
            raise ValueError('inventory address outside receiver subnet')
        addresses.add(str(address))
    if len(addresses) != len(raw):
        raise ValueError('duplicate inventory address')
    return addresses


def validate_owner_config(value: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize an exact, bounded lease policy before any privileged IO."""
    if set(value) != CONFIG_FIELDS:
        raise ValueError('unexpected timed owner fields')
    if not _literal(r'[a-f0-9]{16,32}', value['trial_id']) or not _literal(RUNTIME_IMAGE, value['image_id']):
        raise ValueError('explicit trial and immutable image IDs required')
    if type(value['lifetime_seconds']) is not int or not 90 <= value['lifetime_seconds'] <= 600:
        raise ValueError('trial lifetime must be 90..600 seconds')
    # Docker's --mount is a comma-delimited field, not a shell command.
    raw_run_dir = value['run_dir']
    if not _literal(r'/run/[a-zA-Z0-9/_-]{3,160}', raw_run_dir):
        raise ValueError('owner run directory must be under /run')
    run_dir = Path(raw_run_dir)
    if len(run_dir.parts) < 4 or str(run_dir) != raw_run_dir:
        raise ValueError('a fresh private trial directory is required')
    if not all(isinstance(value[key], str) for key in ('network', 'host_ip', 'dhcp_server')):
        raise ValueError('explicit IPv4 subnet, host and router required')
    network = IPv4Network(value['network'], strict=True)
    if not any(network.subnet_of(private) for private in PRIVATE_NETWORKS):
        raise ValueError('only an explicitly addressed private IPv4 subnet is supported')
    protected = _addresses(value['protected_ips'], network)
    radios = _addresses(value['radio_ips'], network)
    if not protected:
        raise ValueError('explicit protected IPv4 inventory required')
    receiver = validate_config({
        'name': 'AP2 Timed Lab Lease', 'interface': 'ap2', 'external_network': True,
        'network': str(network), 'host_ip': value['host_ip'], 'dhcp_server': value['dhcp_server'],
        'deny_ips': sorted(protected | radios), 'lifetime_seconds': value['lifetime_seconds'],
    })
    grants = value['provider_ports']
    if not isinstance(grants, Mapping) or len(grants) > 2:
        raise ValueError('at most two distinct LAB output peers are supported')
    normalized_ports = {}
    for peer, ports in grants.items():
        if peer not in radios or peer in protected:
            raise ValueError('provider peer is not an allowed radio')
        if (not isinstance(ports, (tuple, list)) or not 1 <= len(ports) <= 2
                or any(type(port) is not int or not 1024 <= port <= 65535 for port in ports)
                or len(set(ports)) != len(ports)):
            raise ValueError('explicit nonprivileged provider ports required')
        normalized_ports[peer] = sorted(ports)
    if normalized_ports and len(os.fsencode(run_dir / 'control' / CONTROL_SOCKET)) >= 108:
        raise ValueError('guarded control socket path is too long')
    return {**value, 'receiver': receiver, 'provider_ports': normalized_ports,
            'protected_ips': sorted(protected), 'radio_ips': sorted(radios)}


def timed_firewall(cfg: Mapping[str, Any]) -> str:
    """Allow only APServer-initiated TCP pulls at explicitly selected peers."""
    denied = ', '.join(cfg['receiver']['deny_ips'])
    grants = sorted(cfg['provider_ports'].items())
    inputs = ''.join(
        f'  ip saddr {peer} tcp dport {{ {", ".join(map(str, ports))} }} ct state {{ new, established }} accept\n'
        for peer, ports in grants
    )
    outputs = ''.join(
        f'  ip daddr {peer} tcp sport {{ {", ".join(map(str, ports))} }} ct state established ct direction reply accept\n'
        for peer, ports in grants
    )
    return f'''table ip ap2_guard {{
 chain input {{ type filter hook input priority 0; policy accept;
{inputs}  ip saddr {{ {denied} }} counter drop
 }}
 chain output {{ type filter hook output priority 0; policy accept;
{outputs}  ip daddr {{ {denied} }} counter drop
 }}
}}
''' + dhcp_firewall(cfg['receiver'])


def validate_activation_targets(bundle: Any, cfg: Mapping[str, Any], address: str) -> None:
    """Independently match the rendered outputs to this lease and firewall."""
    if (not isinstance(bundle, dict) or bundle.get('interface') != 'ap2'
            or bundle.get('namespace_address') != address
            or bundle.get('config_root') != CONTAINER_CONFIG):
        raise ValueError('activation bundle does not match the owned namespace')
    rows = bundle.get('receivers')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2:
        raise ValueError('one or two bounded receiver targets required')
    grants = {}
    for row in rows:
        target = row.get('target') if isinstance(row, dict) else None
        if not isinstance(target, dict) or target.get('provider_host') != address:
            raise ValueError('receiver provider is not bound to the owned lease')
        peer, port = target.get('radio_ip'), target.get('provider_port')
        if (not isinstance(peer, str) or peer not in cfg['radio_ips'] or peer in cfg['protected_ips']
                or peer in grants or type(port) is not int or not 1024 <= port <= 65535):
            raise ValueError('receiver target is not an allowed nonprotected radio')
        grants[peer] = [port]
    if cfg['provider_ports'] and cfg['provider_ports'] != grants:
        raise ValueError('activation outputs are not identical to the media firewall permissions')


def holder_command(cfg: Mapping[str, Any], name: str, config_dir: Path, cidfile: Path) -> list[str]:
    control_mount = (['--mount', f'type=bind,src={config_dir.parent / "control"},dst={CONTAINER_CONTROL}']
                     if cfg['provider_ports'] else [])
    return [DOCKER, 'run', '-d', '--name', name, '--cidfile', str(cidfile),
        '--pull=never', '--network', 'none', '--read-only', '--user', f'{UID}:{UID}',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true', '--init',
        '--log-driver', 'none', '--ipc', 'private', '--shm-size', '16m',
        '--sysctl', 'net.ipv6.conf.all.disable_ipv6=1',
        '--sysctl', 'net.ipv6.conf.default.disable_ipv6=1',
        '--sysctl', 'net.ipv4.ip_unprivileged_port_start=0',
        '--pids-limit', '128', '--memory', '192m', '--cpus', '1',
        '--tmpfs', f'/run/avahi-daemon:rw,nosuid,nodev,noexec,mode=0700,uid={UID},gid={UID},size=4m',
        '--tmpfs', f'/run/basswiesn-ap2:rw,nosuid,nodev,noexec,mode=0700,uid={UID},gid={UID},size=32m',
        '--mount', f'type=bind,src={config_dir},dst={CONTAINER_CONFIG},readonly',
        *control_mount,
        '--label', f'{LABEL}={cfg["trial_id"]}', '--entrypoint', '/bin/sleep',
        cfg['image_id'], str(cfg['lifetime_seconds'] + 10)]


def _json_output(result: subprocess.CompletedProcess[bytes]) -> Any:
    if len(result.stdout) > 1024 * 1024:
        raise ValueError('excessive namespace command result')
    return json.loads(result.stdout)


def _stable_route_readback(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    # RA lease countdown and kernel usage counters change under an otherwise
    # identical routing policy. Ignore those, not next hops or destinations.
    return sorted(json.dumps({key: value for key, value in row.items()
                  if key not in {'expires', 'lastuse', 'used'}}, sort_keys=True) for row in rows)


def _stable_nft_readback(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _stable_nft_readback(item) for key, item in value.items()
                if key not in {'packets', 'bytes', 'handle', 'metainfo'}}
    if isinstance(value, list):
        return [_stable_nft_readback(item) for item in value
                if not isinstance(item, dict) or set(item) != {'metainfo'}]
    return value


class TimedNamespaceOwner:
    """Externally owned L2 lifecycle; no privileged processes inside Docker."""

    def __init__(self, value: Mapping[str, Any]) -> None:
        self.cfg = validate_owner_config(value)
        self.run_dir = Path(self.cfg['run_dir'])
        self.config_dir = self.run_dir / 'config'
        self.control_dir = self.run_dir / 'control'
        self.cidfile = self.run_dir / 'container.cid'
        self.lease_path = self.run_dir / 'network/lease.json'
        self.name = 'bw-timed-' + self.cfg['trial_id']
        digest = sha256(('timed-namespace:' + self.cfg['trial_id']).encode()).hexdigest()
        self.link = 'bwt' + digest[:12]
        self.mac = '02:' + ':'.join(digest[i:i + 2] for i in range(0, 10, 2))
        self.cid: str | None = None
        self.pid: int | None = None
        self.netns: str | None = None
        self.ns_fd: int | None = None
        self.dhcp: subprocess.Popen[bytes] | None = None
        self.activation: subprocess.Popen[bytes] | None = None
        self.activation_nonce: str | None = None
        self.ready_digest: str | None = None
        self.activation_mode: str | None = None
        self.activation_bundle: dict[str, Any] | None = None
        self.lease: dict[str, Any] | None = None
        self.deadline: float | None = None
        self.host_routes: dict[str, Any] | None = None
        self.guard: tuple[Any, Any] | None = None
        self.stage = 'CONFIG_VALIDATED'
        self.directory_created = self.link_created = self.holder_requested = self.control_created = False

    def call(self, args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(args, check=kwargs.pop('check', True), capture_output=True,
                              timeout=kwargs.pop('timeout', 10), env=ENV, **kwargs)

    def inspect(self, kind: str, target: str) -> dict[str, Any]:
        result = self.call([DOCKER, 'inspect', '--type', kind, target], check=False)
        if result.returncode:
            # A daemon error or permission/network issue is not proof of absence.
            missing = (f'Error: No such container: {target}', f'Error: No such object: {target}',
                       f'Error response from daemon: No such container: {target}')
            if kind == 'container' and result.stderr.strip() in {item.encode() for item in missing}:
                raise FileNotFoundError('owned holder does not exist')
            raise RuntimeError(f'{kind} identity could not be inspected')
        value = _json_output(result)
        if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
            raise ValueError('exact inspection object required')
        return value[0]

    def routes(self) -> dict[str, Any]:
        return {af: _stable_route_readback(_json_output(self.call([IP, '-j', af, 'route', 'show', 'table', 'all'])))
                for af in ('-4', '-6')}

    def owned_holder(self) -> dict[str, Any]:
        if self.cid is None:
            raise RuntimeError('exact holder ID is not available')
        info = self.inspect('container', self.cid)
        if info.get('Id') != self.cid or not self._matches_holder(info):
            raise ValueError('timed holder ownership changed')
        return info

    def _matches_holder(self, info: Mapping[str, Any]) -> bool:
        return (_literal(CONTAINER_ID, info.get('Id')) and info.get('Image') == self.cfg['image_id']
                and info.get('Name') == '/' + self.name
                and (info.get('Config', {}).get('Labels') or {}).get(LABEL) == self.cfg['trial_id'])

    def _namespace(self) -> list[str]:
        info = self.owned_holder()
        if (self.ns_fd is None or self.pid is None or self.netns is None
                or info['State'].get('Running') is not True or info['State'].get('Pid') != self.pid
                or os.readlink(f'/proc/{self.pid}/ns/net') != self.netns):
            raise ValueError('private namespace ownership changed')
        # Pin the opened namespace inode, not a PID which could be reused
        # between a Docker check and entry. The fd remains owned by this process.
        return [NSENTER, f'--net=/proc/{os.getpid()}/fd/{self.ns_fd}']

    def _capture_cid(self) -> None:
        if not self.cidfile.exists():
            return
        root_path(self.cidfile)
        if self.cidfile.stat().st_size > 65:
            raise ValueError('holder ID is excessive')
        value = self.cidfile.read_text().strip()
        if not _literal(CONTAINER_ID, value) or (self.cid is not None and value != self.cid):
            raise ValueError('exact immutable holder ID required')
        self.cid = value

    def _read_guard(self, ns: Sequence[str]) -> tuple[Any, Any]:
        return (
            _stable_nft_readback(_json_output(self.call([*ns, NFT, '-j', 'list', 'table', 'ip', 'ap2_guard']))),
            _stable_nft_readback(_json_output(self.call([*ns, NFT, '-j', 'list', 'table', 'ip', 'ap2_dhcp_guard']))),
        )

    def _refusal(self, fallback: str) -> LeaseRejected:
        try:
            recorded = read_root_json(self.lease_path.with_name('last-refusal.json')).get('code')
        except (OSError, ValueError):
            recorded = None
        code = recorded if isinstance(recorded, str) and _literal(r'DHCP_[A-Z_]{1,48}', recorded) else fallback
        return LeaseRejected(code, 'private DHCP did not establish a verifiable lease')

    def setup(self) -> dict[str, Any]:
        self.stage = 'CHECK_ROOT_STAGING'
        if os.geteuid() != 0:
            raise ValueError('the explicit host owner must be invoked as root')
        root_path(self.run_dir.parent, directory=True, private=True)
        if self.run_dir.exists():
            raise ValueError('trial directory must not be reused')
        root_path(HERE, directory=True)
        for name in ('pilot_dhcp.py', 'network_contract.py'):
            root_path(HERE / name)
        hook = HERE / 'pilot_dhcp.py'
        if not os.access(hook, os.X_OK):
            raise ValueError('DHCP hook is not executable')
        self.stage = 'CHECK_WIRED_PARENT'
        parent = _json_output(self.call([IP, '-j', 'link', 'show', 'dev', 'eth0']))
        if (len(parent) != 1 or parent[0].get('operstate') != 'UP'
                or parent[0].get('link_type') != 'ether'):
            raise ValueError('required wired parent is not up')
        host = _json_output(self.call([IP, '-j', '-4', 'addr', 'show', 'dev', 'eth0']))
        receiver = self.cfg['receiver']
        prefix = IPv4Network(receiver['network']).prefixlen
        if len(host) != 1 or not any(item.get('local') == receiver['host_ip']
                and item.get('prefixlen') == prefix for item in host[0].get('addr_info', [])):
            raise ValueError('configured host or subnet does not match wired parent')
        links = _json_output(self.call([IP, '-j', 'link', 'show']))
        if any(link.get('ifname') == self.link or link.get('address') == self.mac for link in links):
            raise ValueError('owned link name or MAC is already in use')
        try:
            self.inspect('container', self.name)
        except FileNotFoundError:
            pass
        else:
            raise ValueError('holder name is already in use')
        self.stage = 'CHECK_ARM64_IMAGE'
        image = self.inspect('image', self.cfg['image_id'])
        if (image.get('Id'), image.get('Os'), image.get('Architecture'), image['Config'].get('User')) != (
                self.cfg['image_id'], 'linux', 'arm64', f'{UID}:{UID}'):
            raise ValueError('exact ARM64 unprivileged runtime image required')
        self.host_routes = self.routes()
        self.run_dir.mkdir(mode=0o700)
        self.directory_created = True
        self.config_dir.mkdir(mode=0o755)
        self.config_dir.chmod(0o755)
        if self.cfg['provider_ports']:
            self.control_dir.mkdir(mode=0o700)
            self.control_created = True
            self.control_dir.chmod(0o700)
            os.chown(self.control_dir, UID, UID)
        self.lease_path.parent.mkdir(mode=0o700)
        # The hook consumes a root-only config next to its separate root-only
        # lease journal. Neither is the application's read-only bundle mount.
        dhcp_config = self.run_dir / 'dhcp.json'
        save_json(dhcp_config, receiver)
        self.deadline = time.monotonic() + self.cfg['lifetime_seconds']
        self.holder_requested = True
        self.stage = 'START_PRIVATE_HOLDER'
        try:
            self.call(holder_command(self.cfg, self.name, self.config_dir, self.cidfile), timeout=30)
        finally:
            self._capture_cid()
        info = self.owned_holder()
        host_config = info['HostConfig']
        if (host_config.get('NetworkMode') != 'none' or host_config.get('ReadonlyRootfs') is not True
                or host_config.get('Privileged') is not False):
            raise ValueError('holder isolation changed')
        pid = info['State'].get('Pid')
        if type(pid) is not int or pid <= 1:
            raise ValueError('holder PID unavailable')
        self.pid = pid
        self.ns_fd = os.open(f'/proc/{pid}/ns/net', os.O_RDONLY | os.O_CLOEXEC)
        ns_path = f'/proc/{os.getpid()}/fd/{self.ns_fd}'
        self.netns = os.readlink(ns_path)
        if self.netns == os.readlink('/proc/1/ns/net') or self.netns == os.readlink('/proc/self/ns/net'):
            raise ValueError('only a distinct network namespace is permitted')
        ns = self._namespace()
        # A timed-out netlink command is ambiguous; cleanup does exact readback.
        self.link_created = True
        self.stage = 'CREATE_PRIVATE_LINK'
        self.call([IP, 'link', 'add', 'link', 'eth0', 'name', self.link,
                   'address', self.mac, 'type', 'macvlan', 'mode', 'bridge'])
        self.call([IP, 'link', 'set', 'dev', self.link, 'netns', ns_path])
        self.call([*ns, IP, 'link', 'set', 'dev', self.link, 'name', 'ap2'])
        self.call([*ns, '/usr/sbin/sysctl', '-w', 'net.ipv6.conf.ap2.disable_ipv6=1'])
        self.stage = 'INSTALL_PRIVATE_GUARDS'
        self.call([*ns, NFT, '-f', '-'], input=timed_firewall(self.cfg).encode())
        self.guard = self._read_guard(ns)
        for peer in receiver['deny_ips']:
            if peer not in self.cfg['provider_ports']:
                self.call([*ns, IP, '-4', 'route', 'add', 'prohibit', peer + '/32'])
        if self._namespace() != ns or time.monotonic() >= self.deadline:
            raise RuntimeError('owner expired before DHCP')
        # No packet-capable link exists until the namespace guards are installed.
        self.call([*ns, IP, 'link', 'set', 'dev', 'ap2', 'up'])
        self.stage = 'START_DHCP_CLIENT'
        self.dhcp = subprocess.Popen(['/usr/bin/timeout', '--kill-after=3',
            str(self.cfg['lifetime_seconds']), *ns, BUSYBOX, 'udhcpc', '-f', '-n', '-B', '-R',
            '-i', 'ap2', '-s', str(hook), '-t', '3', '-T', '3', '-x', 'hostname:basswiesn-ap2-timed'],
            env={**ENV, 'BASSWIESN_AP2_CONFIG': str(dhcp_config), 'BASSWIESN_AP2_NETNS': self.netns,
                 'BASSWIESN_AP2_DHCP_DIAGNOSTICS': '1'},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        lease_deadline = min(self.deadline, time.monotonic() + 22)
        self.stage = 'AWAIT_DHCP_JOURNAL'
        while time.monotonic() < lease_deadline:
            if self.lease_path.exists():
                try:
                    status = read_root_json(self.lease_path)
                except (OSError, ValueError) as exc:
                    raise LeaseRejected('DHCP_JOURNAL_UNREADABLE', 'could not read lease journal') from exc
                if status.get('state') in ('ADDRESS_CONFLICT', 'REJECTED'):
                    self.stage = 'DHCP_HOOK_REFUSED_LEASE'
                    raise self._refusal('DHCP_HOOK_REFUSED')
                if status.get('state') == 'BOUND':
                    self.lease = self.assert_lease_current()
                    self.stage = 'DHCP_VERIFIED'
                    return dict(self.lease)
            if self.dhcp.poll() is not None:
                raise self._refusal('DHCP_CLIENT_EXITED')
            time.sleep(.2)
        raise self._refusal('DHCP_ACK_TIMEOUT')

    def assert_lease_current(self) -> dict[str, Any]:
        self.stage = 'VERIFY_DHCP_WORKER'
        if self.deadline is None or time.monotonic() >= self.deadline:
            raise LeaseRejected('DHCP_OWNER_EXPIRED', 'timed owner expired')
        if self.dhcp is None or self.dhcp.poll() is not None:
            raise self._refusal('DHCP_CLIENT_EXITED')
        self.stage = 'VERIFY_NAMESPACE_OWNERSHIP'
        ns = self._namespace()
        self.stage = 'VERIFY_DHCP_ATTESTATION'
        try:
            status = read_root_json(self.lease_path)
        except (OSError, ValueError) as exc:
            raise LeaseRejected('DHCP_JOURNAL_UNREADABLE', 'could not read lease journal') from exc
        lease = validate_external_lease(self.cfg['receiver'], status, time.monotonic())
        if self.lease is not None and lease['address'] != self.lease['address']:
            raise LeaseRejected('DHCP_ADDRESS_CHANGED', 'lease address changed; staged endpoints are no longer valid')
        self.stage = 'VERIFY_NAMESPACE_LINK'
        links = _json_output(self.call([*ns, IP, '-j', 'link', 'show', 'dev', 'ap2']))
        if (len(links) != 1 or links[0].get('address') != self.mac or links[0].get('ifname') != 'ap2'
                or 'UP' not in links[0].get('flags', []) or type(links[0].get('ifindex')) is not int):
            raise LeaseRejected('DHCP_LINK_READBACK_MISMATCH', 'namespace link does not match the DHCP owner')
        self.stage = 'VERIFY_NAMESPACE_IPV4'
        # -4 filters link-layer fields on some iproute2 builds. Match the
        # verified link to its IPv4 address by ifindex, not a missing MAC.
        addresses = _json_output(self.call([*ns, IP, '-j', '-4', 'addr', 'show', 'dev', 'ap2']))
        if (len(addresses) != 1 or addresses[0].get('ifindex') != links[0]['ifindex']
                or addresses[0].get('ifname') != 'ap2'
                or [(a.get('local'), a.get('prefixlen')) for a in addresses[0].get('addr_info', [])]
                != [(lease['address'], lease['prefix'])]):
            raise LeaseRejected('DHCP_INTERFACE_ADDRESS_READBACK_MISMATCH',
                                'namespace link does not match the DHCP lease')
        self.stage = 'VERIFY_NAMESPACE_DEFAULT_ROUTE'
        if _json_output(self.call([*ns, IP, '-j', '-4', 'route', 'show', 'default'])):
            raise LeaseRejected('DHCP_NAMESPACE_DEFAULT_ROUTE_UNEXPECTED',
                                'receiver namespace must not have a default route')
        self.stage = 'VERIFY_NAMESPACE_FIREWALL'
        if self.guard is None or self._read_guard(ns) != self.guard:
            raise LeaseRejected('DHCP_FIREWALL_READBACK_CHANGED', 'receiver namespace firewall changed')
        self.stage = 'VERIFY_HOST_ROUTE_BASELINE'
        if self.routes() != self.host_routes:
            raise LeaseRejected('DHCP_HOST_ROUTES_CHANGED', 'host route baseline changed during provisioning')
        self.stage = 'DHCP_VERIFIED'
        return lease

    def network_attestation(self, deployment_digest: str) -> dict[str, object]:
        if not _literal(CONTAINER_ID, deployment_digest):
            raise ValueError('explicit deployment digest required')
        lease = self.assert_lease_current()
        return {'schema': 1, 'state': 'BOUND', 'mode': 'DEDICATED_L2_NAMESPACE',
                'interface': 'ap2', 'address': lease['address'], 'deployment_digest': deployment_digest}

    def launch(self, *, guarded_output: bool = False) -> subprocess.Popen[bytes]:
        if self.activation is not None:
            raise ValueError('activation was already attempted')
        if type(guarded_output) is not bool or guarded_output != bool(self.cfg['provider_ports']):
            raise ValueError('explicit guarded output must match owned media firewall permissions')
        if guarded_output:
            control = self.control_dir.lstat()
            if (not self.control_created or not stat.S_ISDIR(control.st_mode) or control.st_uid != UID
                    or control.st_gid != UID or stat.S_IMODE(control.st_mode) != 0o700):
                raise ValueError('guarded output control mount is not owned')
        lease = self.assert_lease_current()
        self.stage = 'VALIDATE_RECEIVER_BUNDLE'
        fd = os.open(self.config_dir / ACTIVATION, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != UID or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 262144):
                raise ValueError('owner-only activation bundle not staged')
            content = stream.read(262145)
        if len(content) > 262144:
            raise ValueError('activation bundle is excessive')
        bundle = json.loads(content)
        validate_activation_targets(bundle, self.cfg, lease['address'])
        command = self._runtime_command()
        if guarded_output:
            self.stage = 'VERIFY_GUARDED_CONTROL_MOUNT'
            mounts = self.owned_holder().get('Mounts', [])
            if not any(row.get('Destination') == CONTAINER_CONTROL and row.get('Type') == 'bind'
                       and row.get('Source') == str(self.control_dir) and row.get('RW') is True for row in mounts):
                raise ValueError('guarded output has no exact private control bind mount')
            self.call([*command, '-c', VERIFY_CONTROL_SCRIPT])
        self.stage = 'VERIFY_RECEIVER_BUNDLE_IN_IMAGE'
        verified = self.call([*command, '-m', 'tools.run_timed_airplay_runtime',
            'verify', '--bundle', f'{CONTAINER_CONFIG}/{ACTIVATION}'])
        if _json_output(verified).get('status') != 'VERIFIED_NOT_STARTED':
            raise RuntimeError('explicit runtime bundle verification failed')
        self.assert_lease_current()
        self.stage = 'START_TIMED_RECEIVER'
        self.activation_nonce = secrets.token_hex(16)
        self.activation_mode = 'guarded-output' if guarded_output else 'receiver-only'
        self.activation_bundle = bundle
        self.activation = subprocess.Popen([*command, '-c', ACTIVATE_SCRIPT,
            self.activation_nonce, self.activation_mode], env=ENV,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return self.activation

    def _runtime_command(self) -> list[str]:
        self.owned_holder()
        return [DOCKER, 'exec', '--user', f'{UID}:{UID}', self.cid or '',
                '/usr/bin/python3.12', '-E', '-B', '-S']

    def runtime_receipt(self) -> dict[str, Any] | None:
        sample = self.call([*self._runtime_command(), '-c', READ_RECEIPT_SCRIPT], check=False, timeout=5)
        if sample.returncode == 3:
            return None
        if sample.returncode:
            raise RuntimeError('private runtime receipt unavailable')
        value = _json_output(sample)
        if not isinstance(value, dict):
            raise ValueError('private runtime receipt must be an object')
        # The PID marker identifies the process to signal. The runtime
        # generates its own nonce inside the container. Pin its digest only
        # from a validated READY read through this owner's exact holder.
        if value.get("state") == "READY":
            if (self.activation is None or self.activation.poll() is not None
                    or self.activation_bundle is None or self.netns is None):
                raise ValueError("unowned runtime readiness")
            self.ready_digest = _validate_runtime_receipt(
                value, self.activation_bundle, self.netns, state="READY", owner_digest=self.ready_digest,
            )
        return value

    def stop_activation(self) -> bool:
        if self.activation is None:
            return True
        stopped = self.activation.poll()
        if stopped is not None:
            return stopped == 0
        self.call([*self._runtime_command(), '-c', STOP_SCRIPT,
                  self.activation_nonce or '', self.activation_mode or ''], timeout=5)
        return self.activation.wait(timeout=12) == 0

    def cleanup(self) -> bool:
        """Remove only proven resources; retain private config and diagnostics."""
        clean = True
        holder_absent = not self.holder_requested
        try:
            # A process which already exited with failure is not proof of a
            # leak, and still gets the exact holder/network cleanup below.
            if self.activation is not None and self.activation.poll() is None:
                clean = self.stop_activation()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            # Timed stop still follows, but cannot claim graceful readback.
            clean = False
        try:
            if self.dhcp is not None and self.dhcp.poll() is None:
                self.dhcp.terminate()
                # The timeout wrapper also applies its own kill deadline. Do
                # not kill the wrapper alone and thus strand the worker.
                self.dhcp.wait(timeout=6)
        except (OSError, subprocess.SubprocessError):
            clean = False
        try:
            if self.directory_created:
                self._capture_cid()
            if self.cid is None and self.holder_requested:
                try:
                    by_name = self.inspect('container', self.name)
                except FileNotFoundError:
                    holder_absent = True
                else:
                    if not self._matches_holder(by_name):
                        raise ValueError('candidate holder cannot be proven owned')
                    self.cid = by_name['Id']
            if self.cid is not None:
                try:
                    info = self.owned_holder()
                except FileNotFoundError:
                    holder_absent = True
                else:
                    if info['State'].get('Running') is True:
                        self.call([DOCKER, 'stop', '--time', '4', self.cid])
                    self.owned_holder()
                    self.call([DOCKER, 'rm', self.cid])
                    try:
                        self.owned_holder()
                    except FileNotFoundError:
                        holder_absent = True
                    else:
                        raise ValueError('holder still exists after cleanup')
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            clean = False
        finally:
            if self.ns_fd is not None:
                try:
                    ns_path = f'/proc/{os.getpid()}/fd/{self.ns_fd}'
                    ns_name = os.readlink(ns_path)
                    if self.link_created and ns_name == self.netns and ns_name not in (
                            os.readlink('/proc/1/ns/net'), os.readlink('/proc/self/ns/net')):
                        ns = [NSENTER, f'--net={ns_path}']
                        links = _json_output(self.call([*ns, IP, '-j', 'link', 'show']))
                        for item in links:
                            if item.get('ifname') not in ('ap2', self.link):
                                continue
                            if item.get('address') != self.mac:
                                raise ValueError('namespace link ownership changed; refusing deletion')
                            self.call([*ns, IP, 'link', 'delete', 'dev', item['ifname']])
                except (OSError, ValueError, subprocess.SubprocessError):
                    clean = False
                os.close(self.ns_fd)
                self.ns_fd = None
        if self.link_created:
            try:
                links = _json_output(self.call([IP, '-j', 'link', 'show']))
                remaining = [entry for entry in links if entry.get('ifname') == self.link]
                if remaining:
                    if len(remaining) != 1 or remaining[0].get('address') != self.mac:
                        raise ValueError('host link ownership changed; refusing deletion')
                    self.call([IP, 'link', 'delete', 'dev', self.link])
            except (OSError, ValueError, subprocess.SubprocessError):
                clean = False
        if self.host_routes is not None:
            try:
                clean = self.routes() == self.host_routes and clean
            except (OSError, ValueError, subprocess.SubprocessError):
                clean = False
        if self.control_created:
            try:
                if not holder_absent:
                    raise ValueError('control cleanup requires verified holder absence')
                endpoint = self.control_dir / CONTROL_SOCKET
                if os.path.lexists(endpoint):
                    endpoint_info = endpoint.lstat()
                    if not stat.S_ISSOCK(endpoint_info.st_mode) or endpoint_info.st_uid != UID:
                        raise ValueError('control endpoint ownership changed; refusing deletion')
                    endpoint.unlink()
                self.control_dir.rmdir()
                self.control_created = False
            except (OSError, ValueError):
                clean = False
        return clean


StageReceiver = Callable[[TimedNamespaceOwner, Mapping[str, Any]], None]


def _validate_runtime_receipt(
        value: Mapping[str, Any], bundle: Mapping[str, Any], netns: str, *, state: str,
        owner_digest: str | None = None) -> str:
    actual_owner = value.get('activation_owner_digest')
    if (value.get('schema') != 1 or value.get('state') != state or value.get('maturity') != 'LAB'
            or value.get('hardware_validation') != 'NOT_RUN' or type(value.get('radio_writes')) is not int
            or value['radio_writes'] != 0 or value.get('deployment_digest') != bundle['deployment_digest']
            or not isinstance(actual_owner, str) or not _literal(CONTAINER_ID, actual_owner)
            or (owner_digest is not None and actual_owner != owner_digest)):
        raise ValueError('runtime receipt does not match the owned deployment')
    if (value.get('network') != {'network_namespace': netns, 'interface': 'ap2',
            'address': bundle['namespace_address'], 'capabilities': 'NONE',
            'network_mode': 'DEDICATED_L2_NAMESPACE'}):
        raise ValueError('runtime receipt does not match the leased namespace')
    targets = bundle['receivers']
    contracts = {row['runtime_contract_digest'] for row in targets}
    if contracts != {value.get('runtime_contract_digest')}:
        raise ValueError('runtime receipt artifact differs from activation bundle')
    expected_receivers = []
    for row in targets:
        receiver, target = row['receiver'], row['target']
        expected_receivers.append({'role': row['role'], 'instance_id': target['instance_id'],
            'endpoint': f"{bundle['namespace_address']}:{receiver['port']}",
            'nqptp_shared_memory_interface': receiver['nqptp_shared_memory_interface'],
            'backend_socket': target['backend_socket'], 'metadata_fifo': target['metadata_fifo'],
            'provider_endpoint': f"{target['provider_host']}:{target['provider_port']}",
            'radio_ip': target['radio_ip']})
    if value.get('receivers') != expected_receivers:
        raise ValueError('runtime receipt receivers differ from activation bundle')
    if state == 'READY':
        children, providers, events = value.get('children'), value.get('providers'), value.get('event_consumers')
        roles = {'dbus', 'avahi', 'nqptp', *(item['role'] for item in expected_receivers)}
        expected = {item['instance_id']: item for item in expected_receivers}
        instances = set(expected)
        if (not isinstance(children, list) or len(children) != len(roles)
                or {item.get('role') for item in children} != roles
                or any(type(item.get('pid')) is not int or item['pid'] <= 1 for item in children)
                or not isinstance(providers, list) or len(providers) != len(instances)
                or {item.get('instance_id') for item in providers} != instances
                or any(item.get('output_enabled') is not False for item in providers)
                or any(item.get('endpoint') != expected[item['instance_id']]['provider_endpoint']
                       or item.get('backend_socket') != expected[item['instance_id']]['backend_socket']
                       for item in providers)
                or not isinstance(events, list) or len(events) != len(instances)
                or {item.get('instance_id') for item in events} != instances
                or any(item.get('alive') is not True or item.get('error') is not None
                       or item.get('metadata_fifo') != expected[item['instance_id']]['metadata_fifo']
                       for item in events)):
            raise ValueError('receipt does not prove a ready receiver-only runtime')
    else:
        resources = value.get('resources')
        if (any(value.get(key) != [] for key in ('children', 'providers', 'event_consumers'))
                or not isinstance(resources, list) or len(resources) > 1
                or any(item.get('path') != RUNTIME_RECEIPT or item.get('kind') != 'STATUS_RECEIPT'
                       for item in resources)):
            raise ValueError('runtime receipt still owns processes or listeners')
    return actual_owner


def verify_receiver(owner: TimedNamespaceOwner, *, stage_receiver: StageReceiver) -> dict[str, object]:
    """Run address→staging→READY→STOPPED→cleanup, without enabling audio output."""
    result: dict[str, object] = {'status': 'RECEIVER_VERIFY_FAILED', 'stage': 'VALIDATE_RECEIVER_SCOPE',
        'hardware_validation': 'NOT_RUN', 'radio_writes': 0, 'receiver_ready': False}
    try:
        if owner.cfg['provider_ports']:
            raise ValueError('receiver-only verification prohibits media grants')
        lease = owner.setup()
        owner.stage = 'STAGE_RECEIVER_CONFIG'
        stage_receiver(owner, dict(lease))
        owner.stage = 'START_RECEIVER_ONLY'
        running = owner.launch(guarded_output=False)
        bundle, netns = owner.activation_bundle, owner.netns
        if bundle is None or netns is None or owner.deadline is None:
            raise ValueError('verified runtime ownership unavailable')
        limit = min(time.monotonic() + 40, owner.deadline - 16)
        owner.stage = 'WAIT_RECEIVER_READY'
        while time.monotonic() < limit:
            receipt = owner.runtime_receipt()
            if receipt is not None and receipt.get('state') == 'READY':
                ready_owner = _validate_runtime_receipt(receipt, bundle, netns, state='READY')
                owner.assert_lease_current()
                result['receiver_ready'] = True
                break
            if (running.poll() is not None or (receipt is not None and
                    receipt.get('state') in ('FAILED', 'STOPPED', 'RECOVERY_REQUIRED'))):
                raise RuntimeError('receiver did not reach READY')
            time.sleep(.25)
        else:
            raise TimeoutError('receiver readiness deadline expired')
        owner.stage = 'VERIFY_RECEIVER_STOPPED'
        if not owner.stop_activation():
            raise RuntimeError('receiver did not stop gracefully')
        stopped = owner.runtime_receipt()
        if stopped is None:
            raise RuntimeError('terminal runtime receipt unavailable')
        _validate_runtime_receipt(stopped, bundle, netns, state='STOPPED', owner_digest=ready_owner)
        result.update(status='RECEIVER_VERIFIED', stage='RECEIVER_STOPPED',
                      receiver_count=len(bundle['receivers']))
    except (Exception, KeyboardInterrupt) as exc:
        result.update(stage=owner.stage, reason=exc.code if isinstance(exc, LeaseRejected) else type(exc).__name__)
    finally:
        try:
            clean = owner.cleanup()
        except (Exception, KeyboardInterrupt):
            clean = False
    result['cleanup'] = 'VERIFIED' if clean else 'MANUAL_REQUIRED'
    if not clean:
        result['status'] = 'RECEIVER_VERIFY_FAILED'
    return result


def main(argv: Sequence[str] | None = None, *, stage_receiver: StageReceiver | None = None) -> int:
    """Explicit host validation; receiver stager supplied by trusted launcher code."""
    cli = argparse.ArgumentParser(description=main.__doc__)
    modes = cli.add_mutually_exclusive_group(required=True)
    modes.add_argument('--verify-dhcp', type=Path, metavar='OWNER_JSON')
    modes.add_argument('--verify-receiver', type=Path, metavar='OWNER_JSON')
    args = cli.parse_args(argv)
    owner = None
    result: dict[str, object] = {'status': 'DHCP_VERIFY_FAILED', 'stage': 'READ_OWNER_CONFIG',
                                 'receiver_started': False, 'radio_writes': 0}

    def interrupt(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, interrupt)
    if args.verify_receiver is not None:
        try:
            if os.geteuid() != 0 or stage_receiver is None:
                raise ValueError('root owner and trusted receiver stager required')
            checked_owner = TimedNamespaceOwner(read_root_json(args.verify_receiver, private=True))
            outcome = verify_receiver(checked_owner, stage_receiver=stage_receiver)
        except (Exception, KeyboardInterrupt) as exc:
            outcome = {'status': 'RECEIVER_VERIFY_FAILED', 'stage': 'READ_OWNER_CONFIG',
                'reason': type(exc).__name__, 'cleanup': 'VERIFIED', 'hardware_validation': 'NOT_RUN',
                'radio_writes': 0, 'receiver_ready': False}
        finally:
            signal.signal(signal.SIGTERM, previous)
        print(json.dumps(outcome, sort_keys=True), flush=True)
        return 0 if outcome['status'] == 'RECEIVER_VERIFIED' else 1
    try:
        if os.geteuid() != 0:
            raise ValueError('root verification owner required')
        owner = TimedNamespaceOwner(read_root_json(args.verify_dhcp, private=True))
        if owner.cfg['provider_ports']:
            raise ValueError('lease-only verification does not permit media peers')
        lease = owner.setup()
        result.update(status='DHCP_VERIFIED', stage=owner.stage,
                      address=lease['address'], prefix=lease['prefix'])
    except (Exception, KeyboardInterrupt) as exc:
        result.update(stage=owner.stage if owner is not None else 'READ_OWNER_CONFIG',
                      reason=exc.code if isinstance(exc, LeaseRejected) else type(exc).__name__)
    finally:
        try:
            clean = owner is None or owner.cleanup()
        except (Exception, KeyboardInterrupt):
            clean = False
        signal.signal(signal.SIGTERM, previous)
    result['cleanup'] = 'VERIFIED' if clean else 'MANUAL_REQUIRED'
    if not clean:
        result['status'] = 'DHCP_VERIFY_FAILED'
    if result['status'] != 'DHCP_VERIFIED':
        result.pop('address', None)
        result.pop('prefix', None)
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['status'] == 'DHCP_VERIFIED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
