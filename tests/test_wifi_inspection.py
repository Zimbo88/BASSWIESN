"""Saved interface shapes, simulated radio, and capture boundaries. No LAN or credentials."""
from __future__ import annotations

import asyncio
from itertools import permutations
from xml.etree.ElementTree import fromstring

import pytest

from basswiesn.app.services.smart_timeline import inspect
from basswiesn.app.services.wifi_inspection import inspect_wifi

pytestmark = pytest.mark.unit
ROOM = "ROOM-ONE"
WIRED = '<interface type="ETHERNET_INTERFACE" state="NETWORK_ETHERNET_CONNECTED" signal="EXCELLENT_SIGNAL"/>'
ACTIVE = ('<interface type="WIFI_INTERFACE" mode="STATION" state="NETWORK_WIFI_CONNECTED" '
          'frequencyKHz="2412000" signal="GOOD_SIGNAL" ssid="PRIVATE"/>')
IDLE = '<interface type="WIFI_INTERFACE" state="NETWORK_WIFI_DISCONNECTED"/>'
STATS = ('<network-data><devices><device deviceID="ROOM-ONE"><interfaces><interface>'
         '<kind>Wireless</kind><running>true</running><frequencyKHz>0</frequencyKHz>'
         '<rssi>Good</rssi><ssid>PRIVATE</ssid></interface></interfaces></device></devices></network-data>')


def network(*rows: str) -> str:
    return '<networkInfo><interfaces>' + ''.join(rows) + '</interfaces></networkInfo>'


class Reader:
    def __init__(self, interface: str | Exception, stats: str | Exception, final: str = ROOM):
        self.calls: list[str] = []
        self.replies = {"/networkInfo": interface, "/netStats": stats, "/info": f'<info deviceID="{final}"/>'}

    async def get_xml(self, path: str) -> str:
        self.calls.append(path)
        result = self.replies[path]
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.parametrize("rows", list(permutations((WIRED, ACTIVE, IDLE))))
def test_parallel_interfaces_never_produce_a_spurious_reconnect(rows: tuple[str, ...]) -> None:
    xml = network(*rows)
    history = inspect(xml + "\n" + xml)
    assert history["wifi_losses"] == history["wifi_rejoins"] == 0
    assert history["wifi_history"]["last_state"] == "NETWORK_WIFI_CONNECTED"
    assert history["wifi_history"]["signal_samples"] == 2
    reader = Reader(xml, STATS)
    report = asyncio.run(inspect_wifi(reader, ROOM))
    assert reader.calls == ["/networkInfo", "/netStats", "/info"]
    assert report.readings[0].topic == "wifiConnected"
    assert next(r.values for r in report.readings if r.topic == "wifiInterface") == {
        "linkMode": "STATION", "linkState": "NETWORK_WIFI_CONNECTED", "wifiSignal": "GOOD_SIGNAL", "wifiChannel": 1,
    }
    assert "PRIVATE" not in repr((history, report)) and ROOM not in repr((history, report))


ETH_ALIAS = ('<interface type="ETHERNET_INTERFACE" state="NETWORK_ETHERNET_CONNECTED" '
             'name="eth0" ipAddress="192.0.2.18" macAddress="02:00:00:00:AB:15"/>')
WIFI_ALIAS = STATS.replace("<kind>", "<name>eth0</name><mac-addr>02000000ab15</mac-addr>"
                          "<bindings><ipv4address>192.0.2.18</ipv4address></bindings><kind>")


@pytest.mark.parametrize("signal,first", [("Excellent", "wifiSharedInterface"), ("Marginal", "wifiWeak")])
def test_same_interface_ethernet_label_is_not_a_cable_observation(signal: str, first: str) -> None:
    report = asyncio.run(inspect_wifi(Reader(network(ETH_ALIAS), WIFI_ALIAS.replace("Good", signal)), ROOM))
    topics = [r.topic for r in report.readings]
    assert topics[0] == first
    assert topics.count("wifiSharedInterface") == 1 and "wifiAlongsideLan" not in topics
    assert "wifiChannel" in topics and not any("wifiChannel" in r.values for r in report.readings)
    assert next(r for r in report.readings if r.topic == "wifiSharedInterface").state == "HINT_ONLY"
    for private in ("192.0.2", "02:00:", "02000000", "PRIVATE", "eth0"):
        assert private not in report.model_dump_json()


@pytest.mark.parametrize("other", [
    WIFI_ALIAS.replace("eth0", "wlan0"),
    WIFI_ALIAS.replace("192.0.2.18", "192.0.2.19"),
    WIFI_ALIAS.replace("ab15", "ab16"),
    WIFI_ALIAS.replace("ab15", "a:b15"),
    WIFI_ALIAS.replace("PRIVATE", ""),
    WIFI_ALIAS.replace("true", "false"),
    WIFI_ALIAS.replace("</name>", "</name><name>other</name>"),
    WIFI_ALIAS.replace("</bindings>", "</bindings><bindings/>"),
])
def test_simultaneous_interfaces_alone_do_not_prove_a_shared_link(other: str) -> None:
    report = asyncio.run(inspect_wifi(Reader(network(ETH_ALIAS), other), ROOM))
    assert all(r.topic != "wifiSharedInterface" for r in report.readings)


def test_ethernet_report_plus_wireless_driver_is_not_lan_only_or_channel_zero() -> None:
    report = asyncio.run(inspect_wifi(Reader(network(WIRED), STATS), ROOM))
    assert report.readings[0].topic == "wifiAlongsideLan"
    assert all("wifiChannel" not in r.values for r in report.readings)
    assert next(r.values for r in report.readings if r.topic == "wifiStats") == {
        "wifiRunning": True, "wifiSignal": "GOOD_SIGNAL",
    }
    assert "EXCELLENT_SIGNAL" not in report.model_dump_json()


@pytest.mark.parametrize("network_info,stats,hint", [
    (network(ACTIVE, ACTIVE), STATS, "wifiUnclear"),
    (network(IDLE), STATS, "wifiDifferent"),
    (network(IDLE), TimeoutError(), "wifiInactive"),
    (network(ACTIVE), STATS.replace("Good", "Poor"), "wifiDifferent"),
    (network(ACTIVE), STATS.replace(">0<", ">2462000<"), "wifiDifferent"),
    (network(ACTIVE.replace("STATION", "ACCESS_POINT")), STATS, "wifiSetupMode"),
    (network(ACTIVE.replace("CONNECTED", "CONNECTING")), STATS, "wifiConnecting"),
    (network(ACTIVE), OSError(), "wifiConnected"),
    (network(WIRED), STATS.replace("Good", "Poor"), "wifiWeak"),
    (OSError(), STATS, "wifiRunningOnly"),
    ("<!DOCTYPE networkInfo><networkInfo/>", "<network-data/>", "wifiUnclear"),
])
def test_partial_evidence_is_explained(network_info: str | Exception, stats: str | Exception, hint: str) -> None:
    report = asyncio.run(inspect_wifi(Reader(network_info, stats), ROOM))
    assert report.readings[0].topic == hint
    if isinstance(network_info, str) and network_info.startswith("<!DOCTYPE"):
        assert report.status == "UNCONFIRMED"
    assert "PRIVATE" not in report.model_dump_json()


@pytest.mark.parametrize("reader,steps", [
    (Reader(network(ACTIVE.replace("<interface ", '<interface deviceID="OTHER" ')), STATS), 1),
    (Reader(network(ACTIVE), STATS.replace(ROOM, "OTHER")), 2),
    (Reader(network(ACTIVE), STATS, "OTHER"), 3),
])
def test_foreign_identity_stops_immediately(reader: Reader, steps: int) -> None:
    with pytest.raises(ValueError, match="IDENTITY_MISMATCH"):
        asyncio.run(inspect_wifi(reader, ROOM))
    assert len(reader.calls) == steps


def test_profile_change_with_same_identity_discards_ambiguous_measurements() -> None:
    reader = Reader(network(ACTIVE), STATS)
    before = fromstring(f'<info deviceID="{ROOM}"><type>SoundTouch 20</type></info>')
    result = asyncio.run(inspect_wifi(reader, ROOM, before))
    assert result.status == "UNCONFIRMED"
    assert [row.topic for row in result.readings] == ["wifiRecoveryChanged"]
    assert not result.readings[0].values
