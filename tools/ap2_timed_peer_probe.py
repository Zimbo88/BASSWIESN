#!/usr/bin/env python3
"""Read-only AirPlay transport probe from a peer of an owned LAB receiver.

No discovery sweep, pairing, playback or control commands. Fixed legacy-unicast
queries to the current test lease are not a Bonjour multicast browse. Passive
mode can observe multicast from that same lease without sending a query.
Do not retain wire TXT, device IDs or property list data in the report.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from ipaddress import IPv4Address, IPv4Network
import json
import plistlib
import secrets
import socket
import struct
import time
from typing import Any

from basswiesn.app.services.targeted_mdns import AIRPLAY_MDNS_SERVICES, _encode_name, parse_mdns_packet


def validate_peer_scope(target: str, source: str, lan: str, exclusions: Sequence[str]) -> None:
    bound, sender, subnet = IPv4Address(target), IPv4Address(source), IPv4Network(lan)
    if (not exclusions or bound == sender or bound in {IPv4Address(item) for item in exclusions}
            or any(item not in subnet or item in (subnet.network_address, subnet.broadcast_address)
                   for item in (bound, sender))
            or not any(subnet.subnet_of(IPv4Network(block)) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
        raise ValueError("exact dedicated LAN lease required")


def encode_service_name(name: str) -> bytes:
    # "AP2 Büro 1.OG" is a single instance label, not a DNS subdomain.
    for service in AIRPLAY_MDNS_SERVICES:
        if name.casefold().endswith("." + service):
            instance = name[:-len(service) - 1].encode("utf-8")
            if not 1 <= len(instance) <= 63:
                raise ValueError("invalid instance label")
            return bytes([len(instance)]) + instance + _encode_name(service)
    return _encode_name(name)


def current_records(records: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Conservative snapshot, not an mDNS cache. Withdrawn records are not proof."""
    now = time.monotonic()
    current: dict[tuple[object, ...], Mapping[str, Any]] = {}
    for row in records:
        kind = row.get("type")
        if row.get("class") != 1 or kind not in {1, 12, 16, 33}:
            continue
        key = (row["name"].casefold(), kind, row.get("target", "").casefold(),
               row.get("address"), row.get("port"), tuple(sorted(row.get("txt", {}).items())))
        if row.get("ttl", 0) <= 0 or row.get("expires", float("inf")) <= now:
            current.pop(key, None)
        else:
            current[key] = row
    # Different simultaneous values for a unique record are not a match,
    # even if one of them happens to point at the desired receiver.
    counts: dict[tuple[object, ...], int] = {}
    for key in current:
        counts[key[:2]] = counts.get(key[:2], 0) + 1
    return [row for key, row in current.items() if key[1] == 12 or counts[key[:2]] == 1]


def received(packet: bytes) -> list[dict[str, Any]]:
    now = time.monotonic()
    return [dict(row, expires=now + row["ttl"]) for row in parse_mdns_packet(packet)]


def mdns_readback(records: Sequence[Mapping[str, Any]], expected: Mapping[int, str],
                  target: str) -> dict[str, object]:
    live = current_records(records)
    ptrs = {(r["name"].casefold(), r["target"].casefold()) for r in live if r.get("type") == 12}
    txt = {r["name"].casefold(): r.get("txt", {}) for r in live if r.get("type") == 16}
    hosts = {r["name"].casefold() for r in live if r.get("type") == 1 and r.get("address") == target}
    rows = {r["name"].casefold(): r for r in live if r.get("type") == 33 and r.get("target", "").casefold() in hosts}
    results: dict[str, object] = {}
    ids: dict[str, set[str]] = {field: set() for field in ("deviceid", "pi", "psi", "pk")}
    for port, display in expected.items():
        name = f"{display}._airplay._tcp.local".casefold()
        service = AIRPLAY_MDNS_SERVICES[0]
        resolves = rows.get(name, {}).get("port") == port
        present = (service, name) in ptrs and resolves
        identity = txt.get(name, {})
        identifier = str(identity.get("deviceid", "")).replace(":", "").casefold()
        if resolves:
            for field, values in ids.items():
                value = identity.get(field)
                if isinstance(value, str) and value:
                    normalized = identifier if field == "deviceid" else value.casefold()
                    if normalized:
                        values.add(normalized)
        raop_name = f"{identifier}@{display}._raop._tcp.local".casefold()
        raop = (bool(identifier) and (AIRPLAY_MDNS_SERVICES[1], raop_name) in ptrs
                and rows.get(raop_name, {}).get("port") == port)
        results[str(port)] = {"airplay_ptr": (service, name) in ptrs, "airplay_matches": present,
                              "raop_matches": raop, "txt_has_deviceid": bool(identifier),
                              "airplay_resolves": resolves}
    return {
        "ports": results,
        "distinct_device_ids": len(ids["deviceid"]) == len(expected),
        "distinct_pairing_fields": {
            field: len(ids[field]) == len(expected) for field in ("pi", "psi", "pk")
        },
    }


def probe_mdns(target: str, source: str, expected: Mapping[int, str]) -> dict[str, object]:
    records: list[dict[str, Any]] = []
    browse_replies: dict[str, list[dict[str, object]]] = {name: [] for name in AIRPLAY_MDNS_SERVICES}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
        peer.bind((source, 0))
        next_ident = secrets.randbelow(65535) + 1

        def query(questions: Sequence[tuple[str, int]]) -> None:
            nonlocal next_ident
            pending: dict[int, tuple[str, int]] = {}
            for name, kind in questions:
                ident = next_ident
                next_ident = ident % 65535 + 1
                pending[ident] = (name, kind)
                message = (struct.pack("!HHHHHH", ident, 0, 1, 0, 0, 0)
                           + encode_service_name(name) + struct.pack("!HH", kind, 1))
                peer.sendto(message, (target, 5353))
            until = time.monotonic() + 1.0
            for _ in range(32):
                remaining = until - time.monotonic()
                if remaining <= 0:
                    break
                peer.settimeout(remaining)
                try:
                    packet, endpoint = peer.recvfrom(8192)
                except TimeoutError:
                    break
                if endpoint == (target, 5353) and len(packet) >= 12 and packet[2] & 0x80:
                    ident, flags, _, answers, _, additional = struct.unpack_from("!6H", packet)
                    question = pending.get(ident)
                    if question is None:
                        continue
                    try:
                        parsed = received(packet)
                    except ValueError:
                        continue
                    records.extend(parsed)
                    name, kind = question
                    if kind == 12 and name in browse_replies:
                        browse_replies[name].append({
                            "bytes": len(packet),
                            "tc": bool(flags & 0x0200),
                            "answer_count": answers,
                            "additional_count": additional,
                            "ptr_count": sum(
                                row.get("type") == 12 and row.get("name", "").casefold() == name
                                and row.get("ttl", 0) > 0 for row in parsed
                            ),
                        })

        query([(service, 12) for service in AIRPLAY_MDNS_SERVICES] + [
            (f"{name}._airplay._tcp.local", kind) for name in expected.values() for kind in (33, 16)
        ])
        raop_suffix = "." + AIRPLAY_MDNS_SERVICES[1]
        raop_names = {str(r["target"]) for r in records if r.get("type") == 12
                      and str(r.get("name", "")).casefold() == AIRPLAY_MDNS_SERVICES[1]
                      and any(str(r.get("target", "")).casefold().endswith(f"@{name}{raop_suffix}".casefold())
                              for name in expected.values())}
        query([(name, 33) for name in sorted(raop_names)[:2]])
        hosts = {str(r["target"]) for r in records if r.get("type") == 33
                 and r.get("port") in expected and str(r.get("target", "")).casefold().endswith(".local")}
        query([(host, 1) for host in sorted(hosts)[:2]])
    return {
        **mdns_readback(records, expected, target),
        "response_kind": "LEGACY_UNICAST_NOT_MULTICAST",
        "legacy_unicast_ptr_responses": browse_replies,
    }


def listen_multicast(target: str, source: str, expected: Mapping[int, str], seconds: int) -> dict[str, object]:
    """Listen for announcements from the exact test lease; send no DNS query."""
    if not 3 <= seconds <= 45:
        raise ValueError("bounded passive observation required")
    records: list[dict[str, Any]] = []
    packets = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
        peer.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        peer.bind(("", 5353))
        # IGMP membership is local to this interface. Nothing is sent to any
        # radio and no packet from a different sender enters the report.
        membership = socket.inet_aton("224.0.0.251") + socket.inet_aton(source)
        peer.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
        until = time.monotonic() + seconds
        for _ in range(512):
            remaining = until - time.monotonic()
            if remaining <= 0:
                break
            peer.settimeout(remaining)
            try:
                packet, endpoint = peer.recvfrom(8192)
            except TimeoutError:
                break
            if endpoint == (target, 5353) and len(packet) >= 12 and packet[2] & 0x80:
                packets += 1
                try:
                    records.extend(received(packet))
                except ValueError:
                    continue
    return {"matching_responses": packets, **mdns_readback(records, expected, target)}


def _read_rtsp(peer: socket.socket, request: bytes) -> tuple[dict[str, str], bytes]:
    peer.sendall(request)
    until = time.monotonic() + 2.0
    data = b""
    while len(data) < 70_000:
        remaining = until - time.monotonic()
        if remaining <= 0:
            break
        peer.settimeout(remaining)
        part = peer.recv(4096)
        if not part:
            break
        data += part
        head, sep, body = data.partition(b"\r\n\r\n")
        if not sep:
            continue
        lines = head.decode("ascii").split("\r\n")
        headers = {key.lower(): val.strip() for line in lines[1:] for key, _, val in (line.partition(":"),)}
        length = int(headers.get("content-length", "0"))
        if not 0 <= length <= 65_536 or not lines[0].startswith("RTSP/1.0 200 "):
            raise ValueError("invalid receiver reply")
        if len(body) >= length:
            return headers, body[:length]
    raise TimeoutError("bounded receiver probe incomplete")


def probe_rtsp(target: str, source: str, port: int, expected_name: str) -> dict[str, object]:
    result: dict[str, object] = {"tcp_open": False, "options_ap2": False, "info_name_matches": False}
    try:
        with socket.create_connection((target, port), 2, source_address=(source, 0)) as peer:
            result["tcp_open"] = True
            header, _ = _read_rtsp(peer, b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")
            result["options_ap2"] = header.get("cseq") == "1" and "FLUSHBUFFERED" in header.get("public", "")
            header, body = _read_rtsp(peer, b"GET /info RTSP/1.0\r\nCSeq: 2\r\n\r\n")
            info = plistlib.loads(body)
            result["info_name_matches"] = (header.get("cseq") == "2" and isinstance(info, dict)
                                           and info.get("name") == expected_name
                                           and isinstance(info.get("deviceID"), str))
    except (OSError, ValueError, UnicodeError, plistlib.InvalidFileException) as error:
        result["error_type"] = type(error).__name__
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", choices=("EXACT_LEASED_RECEIVER_ONLY",), required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--lan", required=True)
    parser.add_argument("--exclude", action="append", required=True)
    parser.add_argument("--name-7000", required=True)
    parser.add_argument("--name-7001", required=True)
    parser.add_argument("--passive-seconds", type=int, default=0)
    args = parser.parse_args()
    validate_peer_scope(args.target, args.source, args.lan, args.exclude)
    expected = {7000: args.name_7000, 7001: args.name_7001}
    if len(set(expected.values())) != 2 or any(not name.startswith("AP2 ") for name in expected.values()):
        raise ValueError("two exact named LAB receivers required")
    if args.passive_seconds:
        print(json.dumps({"mdns_passive": listen_multicast(args.target, args.source, expected, args.passive_seconds)},
                         sort_keys=True))
        return
    print(json.dumps({
        "mdns_unicast": probe_mdns(args.target, args.source, expected),
        "rtsp": {port: probe_rtsp(args.target, args.source, port, name) for port, name in expected.items()},
    }, sort_keys=True))


if __name__ == "__main__":
    main()
