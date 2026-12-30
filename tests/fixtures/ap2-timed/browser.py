"""Cold DNS-SD client for the isolated Docker bridge, never an installer."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import struct
import time
from typing import Any

from ap2_fixture_network import TIMED_BROWSER, TIMED_HOST, require_timed_bridge
from ap2_timed_peer_probe import current_records, encode_service_name, mdns_readback, received
from basswiesn.app.services.targeted_mdns import AIRPLAY_MDNS_SERVICES

EXPECTED = {7000: 'AP2 Isolated Fixture 1', 7001: 'AP2 Isolated Fixture 2'}
GROUP = ('224.0.0.251', 5353)


def questions(records: list[dict[str, Any]]) -> list[tuple[str, int]]:
    """Only learn instance/host names from replies. Never prime with EXPECTED."""
    live = current_records(records)
    instances: set[str] = set()
    pending: list[tuple[str, int]] = []
    for service in AIRPLAY_MDNS_SERVICES:
        found = {r['target'] for r in live if r['type'] == 12 and r['name'].casefold() == service
                 and r['target'].casefold().endswith('.' + service)}
        if len(found) < len(EXPECTED):
            pending.append((service, 12))
        instances.update(found)
    if len(instances) > len(EXPECTED) * 2:
        raise RuntimeError('UNEXPECTED_INSTANCE_COUNT')
    known = {(r['name'].casefold(), r['type']) for r in live}
    for instance in sorted(instances):
        for kind in (33, 16):
            if (instance.casefold(), kind) not in known:
                pending.append((instance, kind))
    hosts = {r['target'] for r in live if r['type'] == 33 and r.get('port') in EXPECTED
             and r['target'].casefold().endswith('.local')}
    pending.extend((host, 1) for host in sorted(hosts) if (host.casefold(), 1) not in known)
    if len(pending) > 12:
        raise RuntimeError('UNEXPECTED_QUESTION_COUNT')
    return pending


def check(records: list[dict[str, Any]]) -> bool:
    live = current_records(records)
    pubs = {r['name'].casefold(): r.get('txt', {}) for r in live if r['type'] == 16}
    service = {r['name'].casefold(): r['target'] for r in live if r['type'] == 33 and 'target' in r}
    for port, display in EXPECTED.items():
        name = display.casefold() + '.' + AIRPLAY_MDNS_SERVICES[0]
        txt = pubs.get(name, {})
        device = txt.get('deviceid', '').replace(':', '').casefold()
        raop = f'{device}@{display}.{AIRPLAY_MDNS_SERVICES[1]}'.casefold()
        host = f"shairport-{TIMED_HOST.replace('.', '-')}-{port}.local"
        if (not txt.get('pk') or txt['pk'] != pubs.get(raop, {}).get('pk')
                or service.get(name) != host or service.get(raop) != host):
            return False
    report = mdns_readback(records, EXPECTED, TIMED_HOST)
    return bool(report['distinct_device_ids'] and all(report['distinct_pairing_fields'].values())
                and all(all(row.values()) for row in report['ports'].values()) and not questions(records))


def query(pending: list[tuple[str, int]]) -> bytes:
    return struct.pack('!6H', 0, 0, len(pending), 0, 0, 0) + b''.join(
        encode_service_name(name) + struct.pack('!HH', kind, 1) for name, kind in pending
    )


def main() -> None:
    if (require_timed_bridge() != TIMED_BROWSER or os.getuid() != 10001
            or not Path('/.dockerenv').exists()):
        raise RuntimeError('ISOLATED_BROWSER_REQUIRED')
    start = time.monotonic()
    records: list[dict[str, Any]] = []
    counts: list[int] = []
    sizes: list[int] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
        interface = socket.inet_aton(TIMED_BROWSER)
        peer.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, interface)
        peer.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        peer.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(GROUP[0]) + interface)
        peer.bind((GROUP[0], GROUP[1]))
        for wait in (.35, .65, 1, 2):
            pending = questions(records)
            if not pending:
                break
            counts.append(len(pending))
            peer.sendto(query(pending), GROUP)
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline and len(sizes) < 64:
                peer.settimeout(max(.001, deadline - time.monotonic()))
                try:
                    packet, source = peer.recvfrom(65535)
                except TimeoutError:
                    break
                if source != (TIMED_HOST, GROUP[1]) or len(packet) < 12 or not packet[2] & 0x80:
                    continue
                sizes.append(len(packet))
                records.extend(received(packet))
                if check(records):
                    print(json.dumps({'cold_browse_ms': round((time.monotonic() - start) * 1000, 2),
                                      'questions': counts, 'mdns_bytes': sizes}))
                    print('BOTH_VISIBLE')
                    return
    print(json.dumps({'questions': counts, 'mdns_bytes': sizes, 'records': len(records),
                      'resolution': mdns_readback(records, EXPECTED, TIMED_HOST)}))
    raise RuntimeError('MULTICAST_PAIR_NOT_FOUND')


if __name__ == '__main__':
    main()
