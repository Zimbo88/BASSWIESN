"""Pure counter rendering and redaction tests; no Linux or LAN dependency."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import sys

import pytest

MODULES = Path(__file__).resolve().parents[1] / "modules/airplay-bridge"
sys.path.insert(0, str(MODULES))
try:
    obs = importlib.import_module("timed_lab_observation")
finally:
    sys.path.remove(str(MODULES))

pytestmark = pytest.mark.unit


def plan() -> obs.ObservationPlan:
    return obs.ObservationPlan("10.77.240.42", (7000, 7001), ("10.77.240.6", "10.77.240.3"))


def counters(subject=None, **changes):
    subject = subject or plan()
    return {"nftables": [{"metainfo": {"version": "1.1.5"}}, *(
        {"counter": {"family": "ip", "table": "ap2_observe", "name": name, "handle": 11 + idx,
                     "packets": changes.get(name, 0), "bytes": changes.get(name, 0) * 55}}
        for idx, name in enumerate(subject.counter_names)
    )]}


def encoded(value):
    return json.dumps(value).encode()


def test_rules_have_no_packet_content_or_verdict_and_exclude_radios():
    rules = plan().rules()
    rule_lines = [line.strip() for line in rules.splitlines() if " counter name " in line]
    assert len(rule_lines) == 16
    assert all("10.77.240.3, 10.77.240.6" in line for line in rule_lines)
    assert all("iifname \"ap2\"" in line or "oifname \"ap2\"" in line for line in rule_lines)
    assert all("drop" not in line and "accept" not in line and "log" not in line for line in rule_lines)
    assert all("10.77.240.42" in line for line in rule_lines if "tcp " in line)
    assert "tcp dport 7000" in rules and "tcp dport 7001" in rules and "7002" not in rules
    assert "udp dport { 319, 320 }" in rules and "udp dport 5353" in rules


def test_report_has_only_deltas_and_no_peer_details():
    subject = plan()
    first = subject.parse(encoded(counters(mdns_tx=2, r0_syn_rx=1)))
    last = subject.parse(encoded(counters(mdns_tx=5, r0_syn_rx=2, r0_synack_tx=1, r1_established_rx=4)))
    receipt = subject.receipt(first, last)
    assert receipt["evidence"] == "NETWORK_EDGES_ONLY"
    assert receipt["discovery_and_timing"]["mdns_tx"] == {"packets": 3, "ip_octets": 165}
    assert receipt["receivers"][0]["syn_rx"] == {"packets": 1, "ip_octets": 55}
    assert receipt["receivers"][0]["synack_tx"] == {"packets": 1, "ip_octets": 55}
    assert receipt["receivers"][1]["established_rx"] == {"packets": 4, "ip_octets": 220}
    exported = encoded(receipt)
    assert not any(test in exported for test in (b"10.77.240.", b"7000", b"7001", b"handle", b"version"))


def test_single_receiver_has_only_one_exact_slot():
    subject = obs.ObservationPlan("172.18.11.40", (7005,), ("172.18.11.6",))
    data = subject.parse(encoded(counters(subject)))
    assert len(subject.receipt(data, data)["receivers"]) == 1
    assert "r1_" not in subject.rules()


@pytest.mark.parametrize("address, ports, radios", [
    ("255.255.255.255", (7000,), ("10.77.240.6",)),
    ("10.77.240.42", (), ("10.77.240.6",)),
    ("10.77.240.42", (7000, 7000), ("10.77.240.6",)),
    ("10.77.240.42", (7000, 7001, 7002), ("10.77.240.6",)),
    ("10.77.240.42", (True,), ("10.77.240.6",)),
    ("10.77.240.42", (7000,), ("10.77.240.42",)),
    ("10.77.240.42", (7000,), ("10.77.240.6", "10.77.240.6")),
    ("10.77.240.42", (7000,), ("10.77.240.6; log",)),
])
def test_scope_is_narrow_and_cannot_inject_nft_syntax(address, ports, radios):
    with pytest.raises(ValueError):
        obs.ObservationPlan(address, ports, radios)


@pytest.mark.parametrize("field,value", [
    ("name", "unreviewed"), ("table", "filter"), ("family", "inet"), ("handle", -1),
    ("packets", -1), ("packets", True), ("bytes", 1 << 64), ("bytes", "9"),
])
def test_rejects_bad_counter_exports(field, value):
    data = counters()
    data["nftables"][1]["counter"][field] = value
    with pytest.raises(ValueError):
        plan().parse(encoded(data))


def test_invalid_or_replaced_counter_is_not_rendered_as_no_traffic():
    subject = plan()
    baseline = subject.parse(encoded(counters(mdns_rx=1)))
    with pytest.raises(ValueError, match="changed owner or reset"):
        subject.receipt(baseline, subject.parse(encoded(counters())))
    replaced = counters(mdns_rx=2)
    replaced["nftables"][1]["counter"]["handle"] = 101
    with pytest.raises(ValueError, match="changed owner or reset"):
        subject.receipt(baseline, subject.parse(encoded(replaced)))
    del replaced["nftables"][-1]
    with pytest.raises(ValueError, match="missing counters"):
        subject.parse(encoded(replaced))
