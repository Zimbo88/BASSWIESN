from __future__ import annotations

import socket
import struct
from typing import Any, cast

import pytest

from basswiesn.app.services.targeted_mdns import _encode_name
from tools import ap2_timed_peer_probe
from tools.ap2_timed_peer_probe import _read_rtsp, mdns_readback, validate_peer_scope


def _records() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for port, display, serial in ((7000, "AP2 One", "02:00:00:00:00:01"), (7001, "AP2 Two", "02:00:00:00:00:02")):
        host = f"test-{port}.local"
        result.append(dict(name=host, type=1, address="192.168.10.11"))
        for marker in ("_airplay", "_raop"):
            service = f"{marker}._tcp.local"
            instance = (display if marker == "_airplay" else serial.replace(":", "") + "@" + display) + "." + service
            result.extend((dict(name=service, type=12, target=instance),
                           dict(name=instance, type=33, target=host, port=port),
                           dict(name=instance, type=16, txt={
                               "deviceid": serial, "pi": f"pi-{port}",
                               "psi": f"psi-{port}", "pk": f"pk-{port}",
                           })))
    return [dict(row, ttl=120, **{"class": 1}) for row in result]


def test_instance_labels_preserve_embedded_dots_and_count_utf8_octets() -> None:
    value = "AP2 Büro 1.OG".encode()
    for service in ("_airplay._tcp.local", "_raop._tcp.local"):
        assert ap2_timed_peer_probe.encode_service_name(value.decode() + "." + service) == (
            bytes([len(value)]) + value + _encode_name(service)
        )
        with pytest.raises(ValueError):
            ap2_timed_peer_probe.encode_service_name("ä" * 32 + "." + service)


@pytest.mark.parametrize("index", [0, 1, 2, 3, 4, 5, 6])
def test_goodbye_expires_only_one_room_and_reannouncement_is_accepted(index: int) -> None:
    records = _records()
    row = records[index]
    original = ap2_timed_peer_probe.current_records(records)
    remaining = [r for r in original if r != row]
    for dead in (dict(row, ttl=0), dict(row, expires=0)):
        withdrawn = [*records, dead]
        assert ap2_timed_peer_probe.current_records(withdrawn) == remaining
        assert ap2_timed_peer_probe.current_records([*withdrawn, row]) == remaining + [row]


def test_duplicate_address_is_ambiguous_until_withdrawn() -> None:
    records = _records()
    expected = {7000: "AP2 One", 7001: "AP2 Two"}
    foreign = dict(records[0], address="192.168.10.12")
    assert mdns_readback(records + [foreign], expected, "192.168.10.11")["distinct_device_ids"] is False
    recovered = mdns_readback(records + [foreign, dict(foreign, ttl=0)], expected, "192.168.10.11")
    assert recovered["distinct_device_ids"] is True


def test_distinguishes_service_presence_from_exact_address_resolution() -> None:
    records = _records()
    expected = {7000: "AP2 One", 7001: "AP2 Two"}
    valid = mdns_readback(records, expected, "192.168.10.11")
    assert valid["distinct_device_ids"] is True
    assert valid["distinct_pairing_fields"] == {"pi": True, "psi": True, "pk": True}
    ports = cast(dict[str, dict[str, bool]], valid["ports"])
    assert all(row["raop_matches"] and row["airplay_matches"] for row in ports.values())
    records[-7]["address"] = "192.168.10.13"
    wrong = mdns_readback(records, expected, "192.168.10.11")
    wrong_ports = cast(dict[str, dict[str, bool]], wrong["ports"])
    assert wrong_ports["7001"]["airplay_ptr"] is True
    assert wrong_ports["7001"]["airplay_resolves"] is False
    assert wrong["distinct_device_ids"] is False
    assert wrong["distinct_pairing_fields"] == {"pi": False, "psi": False, "pk": False}


def test_legacy_ptr_omission_does_not_override_named_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    target, source = "192.168.10.11", "192.168.10.10"
    expected = {7000: "AP2 One", 7001: "AP2 Two"}
    records = _records()
    ap2_service = "_airplay._tcp.local"
    peer_ap2_ptr = next(
        row for row in records if row["type"] == 12 and row["name"] == ap2_service
        and row["target"].startswith("AP2 Two.")
    )
    observations: dict[bytes, list[dict[str, Any]]] = {}

    class Peer:
        packets: list[tuple[bytes, tuple[str, int]]]

        def __init__(self) -> None:
            self.packets = []

        def __enter__(self) -> Peer:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def bind(self, addr: tuple[str, int]) -> None:
            assert addr == (source, 0)

        def settimeout(self, seconds: float) -> None:
            assert 0 < seconds <= 1

        def sendto(self, packet: bytes, endpoint: tuple[str, int]) -> None:
            assert endpoint == (target, 5353)
            ident = struct.unpack_from("!H", packet)[0]
            assert ident
            browse = packet[12:] == _encode_name(ap2_service) + struct.pack("!HH", 12, 1)
            if browse:
                # The actual pinned ARM64 Avahi fixture produces this length
                # with TC clear and just one _airplay PTR, yet announces both
                # receivers in standard multicast.
                reply = struct.pack("!6H", ident, 0x8400, 1, 4, 0, 0).ljust(496, b"\0")
                observations[reply] = [row for row in records if row["type"] == 12
                                       and row["name"] == ap2_service and row != peer_ap2_ptr]
            else:
                reply = struct.pack("!6H", ident, 0x8400, 1, 0, 0, 0)
                observations[reply] = [row for row in records if row["name"] != ap2_service]
            self.packets.append((reply, endpoint))

        def recvfrom(self, size: int) -> tuple[bytes, tuple[str, int]]:
            assert size == 8192
            if not self.packets:
                raise TimeoutError
            return self.packets.pop(0)

    monkeypatch.setattr(socket, "socket", lambda *_args: Peer())
    monkeypatch.setattr(ap2_timed_peer_probe, "parse_mdns_packet", observations.__getitem__)
    report = ap2_timed_peer_probe.probe_mdns(target, source, expected)
    assert report["response_kind"] == "LEGACY_UNICAST_NOT_MULTICAST"
    browse_replies = cast(dict[str, list[dict[str, object]]], report["legacy_unicast_ptr_responses"])
    assert browse_replies[ap2_service] == [{
        "bytes": 496, "tc": False, "answer_count": 4, "additional_count": 0, "ptr_count": 1,
    }]
    ports = cast(dict[str, dict[str, bool]], report["ports"])
    assert ports["7000"]["airplay_matches"] is True
    assert ports["7001"]["airplay_ptr"] is False
    assert ports["7001"]["airplay_resolves"] is True
    assert report["distinct_pairing_fields"] == {"pi": True, "psi": True, "pk": True}


@pytest.mark.parametrize("bound", ("192.168.10.25", "192.168.10.10", "127.0.0.1", "192.168.10.255"))
def test_peer_scope_refuses_protected_own_and_off_scope(bound: str) -> None:
    with pytest.raises(ValueError):
        validate_peer_scope(bound, "192.168.10.10", "192.168.10.0/24", ("192.168.10.25",))


def test_read_rtsp_uses_bounded_explicit_response() -> None:
    request = b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n"

    class Peer:
        chunks = iter((b"RTSP/1.0 200 OK\r\nCSeq: 1\r\nPublic: FLUSHBUFFERED\r\n",
                       b"Content-Length: 3\r\n\r\na", b"bc"))

        def sendall(self, sent: bytes) -> None:
            assert sent == request

        def settimeout(self, seconds: float) -> None:
            assert 0 < seconds <= 2

        def recv(self, size: int) -> bytes:
            assert size == 4096
            return next(self.chunks, b"")

    headers, body = _read_rtsp(cast(socket.socket, Peer()), request)
    assert headers["cseq"] == "1"
    assert body == b"abc"
