"""Opt-in, payload-free socket-edge evidence in the owned AirPlay namespace.

This module intentionally has no subprocess, socket or file I/O. The namespace
owner installs and reads this isolated nftables table. The receipts contain
bounded aggregates only, with neither peer addresses nor packet contents.
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import json


TABLE = "ap2_observe"
FAMILY = "ip"
READ_ARGS = ("-j", "-a", "list", "counters", FAMILY, TABLE)
MAX_COUNTER_OUTPUT = 64 * 1024
MAX_U64 = (1 << 64) - 1
PRIVATE = tuple(IPv4Network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
RTSP_KEYS = ("syn_rx", "synack_tx", "established_rx", "established_tx", "reset_rx", "reset_tx")
DISCOVERY_KEYS = ("mdns_rx", "mdns_tx", "ptp_rx", "ptp_tx")


def _private_ip(value: str) -> IPv4Address:
    ip = IPv4Address(value)
    if str(ip) != value or not any(ip in prefix for prefix in PRIVATE):
        raise ValueError("canonical private IPv4 address required")
    return ip


@dataclass(frozen=True)
class Counter:
    packets: int
    octets: int
    handle: int


@dataclass(frozen=True)
class ObservationSnapshot:
    entries: tuple[tuple[str, Counter], ...]


@dataclass(frozen=True)
class ObservationPlan:
    """The owner passes the exact leased IPv4 and ordered bundle RTSP ports."""

    leased_ipv4: str
    rtsp_ports: tuple[int, ...]
    excluded_radio_ips: tuple[str, ...]

    def __post_init__(self) -> None:
        lease = _private_ip(self.leased_ipv4)
        ports = tuple(self.rtsp_ports)
        excluded = tuple(self.excluded_radio_ips)
        if (not 1 <= len(ports) <= 2 or any(type(port) is not int or not 1024 <= port <= 65535 for port in ports)
                or len(set(ports)) != len(ports)):
            raise ValueError("one or two distinct unprivileged RTSP ports required")
        if not 1 <= len(excluded) <= 64 or len(set(excluded)) != len(excluded):
            raise ValueError("exact excluded radio inventory required")
        radio_ips = tuple(sorted(_private_ip(peer) for peer in excluded))
        if lease in radio_ips:
            raise ValueError("namespace observation cannot cover a radio IP")
        object.__setattr__(self, "rtsp_ports", ports)
        object.__setattr__(self, "excluded_radio_ips", tuple(map(str, radio_ips)))

    @property
    def counter_names(self) -> tuple[str, ...]:
        return DISCOVERY_KEYS + tuple(f"r{slot}_{key}" for slot in range(len(self.rtsp_ports)) for key in RTSP_KEYS)

    def rules(self) -> str:
        """Build a separate counting-only table, evaluated after LAB guards."""
        declarations = [f" counter {name} {{ packets 0 bytes 0; }}" for name in self.counter_names]
        excluded = ", ".join(self.excluded_radio_ips)
        rx = f'iifname "ap2" ip saddr != {{ {excluded} }}'
        tx = f'oifname "ap2" ip daddr != {{ {excluded} }} ip saddr {self.leased_ipv4}'
        inbound = [f"{rx} udp dport 5353 counter name mdns_rx",
                   f"{rx} udp dport {{ 319, 320 }} counter name ptp_rx"]
        outbound = [f"{tx} udp sport 5353 counter name mdns_tx",
                    f"{tx} udp sport {{ 319, 320 }} counter name ptp_tx"]
        for slot, port in enumerate(self.rtsp_ports):
            rx_tcp = f"{rx} ip daddr {self.leased_ipv4} tcp dport {port}"
            tx_tcp = f"{tx} tcp sport {port}"
            inbound.extend((
                f"{rx_tcp} tcp flags & (syn | ack) == syn counter name r{slot}_syn_rx",
                f"{rx_tcp} tcp flags & (syn | rst) == 0 ct state established counter name r{slot}_established_rx",
                f"{rx_tcp} tcp flags & rst == rst counter name r{slot}_reset_rx",
            ))
            outbound.extend((
                f"{tx_tcp} tcp flags & (syn | ack) == (syn | ack) counter name r{slot}_synack_tx",
                f"{tx_tcp} tcp flags & (syn | rst) == 0 ct state established counter name r{slot}_established_tx",
                f"{tx_tcp} tcp flags & rst == rst counter name r{slot}_reset_tx",
            ))
        return "\n".join((
            f"table {FAMILY} {TABLE} {{",
            *declarations,
            " chain inbound {", "  type filter hook input priority 5; policy accept;",
            *(f"  {line}" for line in inbound), " }",
            " chain outbound {", "  type filter hook output priority 5; policy accept;",
            *(f"  {line}" for line in outbound), " }", "}", "",
        ))

    def parse(self, output: bytes) -> ObservationSnapshot:
        """Accept only the expected named counters; discard handles in receipts."""
        if not output or len(output) > MAX_COUNTER_OUTPUT:
            raise ValueError("counter output has invalid length")
        value = json.loads(output)
        rows = value.get("nftables") if isinstance(value, dict) else None
        if not isinstance(rows, list) or not 1 <= len(rows) <= len(self.counter_names) + 1:
            raise ValueError("invalid named counter export")
        entries: dict[str, Counter] = {}
        handles: set[int] = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("invalid counter entry")
            if set(row) == {"metainfo"}:
                continue
            data = row.get("counter")
            if not isinstance(data, dict) or data.get("family") != FAMILY or data.get("table") != TABLE:
                raise ValueError("counter does not belong to this observation table")
            name, packets, octets, handle = (data.get(key) for key in ("name", "packets", "bytes", "handle"))
            if (not isinstance(name, str) or name not in self.counter_names or name in entries
                    or type(packets) is not int or not 0 <= packets <= MAX_U64
                    or type(octets) is not int or not 0 <= octets <= MAX_U64
                    or type(handle) is not int or not 1 <= handle <= MAX_U64 or handle in handles):
                raise ValueError("unknown, duplicate or invalid named counter")
            entries[name] = Counter(packets=packets, octets=octets, handle=handle)
            handles.add(handle)
        if set(entries) != set(self.counter_names):
            raise ValueError("missing counters in named export")
        return ObservationSnapshot(tuple((name, entries[name]) for name in self.counter_names))

    def receipt(self, baseline: ObservationSnapshot, final: ObservationSnapshot) -> dict[str, object]:
        """Return bounded deltas with no traffic content, addresses or names."""
        first, last = dict(baseline.entries), dict(final.entries)
        if set(first) != set(self.counter_names) or set(first) != set(last):
            raise ValueError("observation snapshots do not cover the same fixed counters")
        counts: dict[str, dict[str, int]] = {}
        for key in self.counter_names:
            a, b = first[key], last[key]
            if a.handle != b.handle or b.packets < a.packets or b.octets < a.octets:
                raise ValueError("observation counters changed owner or reset")
            counts[key] = {"packets": b.packets - a.packets, "ip_octets": b.octets - a.octets}
        return {
            "schema": 1,
            "evidence": "NETWORK_EDGES_ONLY",
            "discovery_and_timing": {key: counts[key] for key in DISCOVERY_KEYS},
            "receivers": [
                {"slot": slot + 1, **{key: counts[f"r{slot}_{key}"] for key in RTSP_KEYS}}
                for slot in range(len(self.rtsp_ports))
            ],
        }
