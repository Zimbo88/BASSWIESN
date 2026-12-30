"""One explicit inspection. Interface rows are simultaneous, never a sequence."""
from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address
import re
from xml.etree.ElementTree import Element, ParseError

import httpx

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.firmware_lab import Reader, Reading, Report
from basswiesn.app.services.radio_intelligence import diagnostic_facts
from basswiesn.app.services.radio_notifications import bound_xml, check_observation_ids
from basswiesn.app.services.radio_patch_policy import FIRMWARE
from basswiesn.app.services.setup_rebuild.profiles import detect_profile
from basswiesn.app.services.wireless_diagnostics import (
    INTERFACE_TYPES,
    NETWORK_SIGNALS,
    NETWORK_STATES,
    STATS_SIGNALS,
    channel_hint,
    net_stats_fields,
)


def descriptor(value: str, values: tuple[str, ...]) -> str | None:
    if value in values:
        return value
    if len(value) == 1 and value in "0123456789" and int(value) < len(values):
        return values[int(value)]
    return None


@dataclass(frozen=True, slots=True)
class Interface:
    medium: str
    state: str | None
    signal: str | None = None
    mode: str | None = None
    frequency: int | None = None
    ambiguous: bool = False


def interfaces(root: Element) -> list[Interface]:
    """Never merge fields from different interfaces or pick the last XML row."""
    groups: dict[str, list[Interface]] = {}
    for node in root.findall("./interfaces/interface"):
        medium = descriptor(node.get("type", ""), INTERFACE_TYPES)
        if not medium or medium == "NO_INTERFACE":
            continue
        wifi = medium == "WIFI_INTERFACE"
        state = descriptor(node.get("state", ""), NETWORK_STATES)
        if state and state != "NETWORK_UNKNOWN" and wifi == state.startswith("NETWORK_ETHERNET_"):
            raise ValueError("CONFLICTING_NETWORK")
        signal = descriptor(node.get("signal", ""), NETWORK_SIGNALS) if wifi else None
        mode = descriptor(node.get("mode", ""), ("STATION", "ACCESS_POINT")) if wifi else None
        value = node.get("frequencyKHz", "") if wifi else ""
        frequency = int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 else None
        row = Interface(medium, state, signal, mode, frequency)
        groups.setdefault(medium, []).append(row)
    result = []
    for medium, rows in groups.items():
        # A retained three-row capture has a connected station next to a
        # disconnected, modeless Wi-Fi row. The latter is not a later loss.
        if len(rows) == 1:
            result.append(rows[0])
            continue
        active = [r for r in rows if r.state in ("NETWORK_WIFI_CONNECTED", "NETWORK_ETHERNET_CONNECTED")]
        if len(active) == 1 and active[0].mode != "ACCESS_POINT" and all(
            r is active[0] or (r.mode is None and r.state in (
                "NETWORK_WIFI_DISCONNECTED", "NETWORK_ETHERNET_DISCONNECTED",
            )) for r in rows
        ):
            result.append(active[0])
        else:
            result.append(Interface(medium, "NETWORK_UNKNOWN", ambiguous=True))
    return result


def _interface_reading(row: Interface) -> Reading:
    wifi = row.medium == "WIFI_INTERFACE"
    result = Reading(topic="wifiInterface" if wifi else "ethernetInterface", state="READ_BACK")
    if row.ambiguous:
        return Reading(topic="wifiAmbiguous" if wifi else "ethernetInterface", state="UNCONFIRMED")
    if row.state:
        result.values["linkState"] = row.state
    if row.mode:
        result.values["linkMode"] = row.mode
    if row.signal:
        result.values["wifiSignal"] = row.signal
    _, channel = channel_hint(row.frequency, row.state == "NETWORK_WIFI_CONNECTED" and row.mode != "ACCESS_POINT")
    if channel:
        result.values["wifiChannel"] = channel
    if not result.values:
        result.state = "UNCONFIRMED"
    return result


def _stats_reading(root: Element, identity: str) -> Reading:
    projected = net_stats_fields(root, identity)
    running = projected["wireless_interface_running"]
    result = Reading(topic="wifiStats", state="READ_BACK", values={"wifiRunning": running})
    if running:
        if signal := STATS_SIGNALS.get(projected["wireless_signal_label"]):
            result.values["wifiSignal"] = signal
        if channel := projected["wireless_channel_hint"]:
            result.values["wifiChannel"] = channel
    return result


def _shared_interface(network: Element, stats: Element) -> bool:
    """Some SCM radios expose one active Wi-Fi link as Ethernet in networkInfo.

    Compare identifiers in memory only. Matching the name alone also matches
    a disconnected Ethernet adapter on a radio with a separate Wi-Fi station.
    """
    links = network.findall("./interfaces/interface")
    samples = stats.findall("./devices/device/interfaces/interface")
    if len(links) != 1 or len(samples) != 1:
        return False
    link, sample = links[0], samples[0]
    if descriptor(link.get("state", ""), NETWORK_STATES) != "NETWORK_ETHERNET_CONNECTED":
        return False
    fields = ("name", "mac-addr", "bindings/ipv4address", "ssid")
    if len(sample.findall("bindings")) != 1 or any(
        len(sample.findall(field)) != 1 or not sample.findtext(field, "").strip() for field in fields
    ):
        return False
    if link.get("name") != sample.findtext("name"):
        return False
    addresses = (link.get("macAddress", ""), sample.findtext("mac-addr", ""))
    if not all(re.fullmatch(r"(?:[0-9A-F]{12}|(?:[0-9A-F]{2}:){5}[0-9A-F]{2})", item, re.I) for item in addresses):
        return False
    mac, other = (item.replace(":", "").upper() for item in addresses)
    if mac != other or int(mac, 16) == 0 or int(mac[:2], 16) & 1:
        return False
    try:
        address = IPv4Address(link.get("ipAddress", ""))
    except ValueError:
        return False
    return not (address.is_unspecified or address.is_loopback or address.is_multicast) and (
        str(address) == sample.findtext("bindings/ipv4address")
    )


def _diagnosis(wifi: Reading | None, stats: Reading, wired: bool) -> str:
    interface = wifi.values if wifi else {}
    state = interface.get("linkState")
    running = stats.values.get("wifiRunning")
    connected = state == "NETWORK_WIFI_CONNECTED"
    inactive = state in {"NETWORK_WIFI_RADIO_OFF", "NETWORK_WIFI_DISCONNECTED"}
    if wifi and wifi.topic == "wifiAmbiguous":
        return "wifiUnclear"
    if (connected and running is False) or (inactive and running is True):
        return "wifiDifferent"
    if interface.get("linkMode") == "ACCESS_POINT" or state == "NETWORK_ENTERED_AP_MODE":
        return "wifiSetupMode"
    if state == "NETWORK_WIFI_CONNECTING":
        return "wifiConnecting"
    if inactive or running is False:
        return "wifiInactive"
    if not connected and running is not True:
        return "wifiUnclear"
    if any(interface.get(k) and stats.values.get(k) and interface[k] != stats.values[k]
           for k in ("wifiChannel", "wifiSignal")):
        return "wifiDifferent"
    if (interface.get("wifiSignal") or stats.values.get("wifiSignal")) in {"MARGINAL_SIGNAL", "POOR_SIGNAL"}:
        return "wifiWeak"
    if wired and not wifi:
        return "wifiAlongsideLan"
    return "wifiConnected" if connected else "wifiRunningOnly"


async def _read(client: Reader, identity: str, path: str) -> Element | None:
    # /networkInfo may lack a deviceID. The inspector brackets both reads by
    # /info, rejects any conflicting ID and never asks for wireless credentials.
    try:
        xml = await client.get_xml(path)
        if not xml or len(xml.encode()) > 131072:
            return None
        root = parse_xml(xml)
    except (httpx.HTTPError, OSError, LookupError, ParseError):
        return None
    for node in root.iter():
        for key, value in node.attrib.items():
            if key.lower() == "deviceid" and value.strip().upper() != identity.upper():
                raise ValueError("IDENTITY_MISMATCH")
    return root


def _recovery_hint(before: Element, after: Element) -> str:
    """Classify research paths only. Setup/display eligibility grants no WLAN writes."""
    try:
        initial = diagnostic_facts(before)
        current = diagnostic_facts(after)
    except ValueError:
        return "wifiRecoveryUnknown"
    if initial != current:
        return "wifiRecoveryChanged"
    if current.firmware.split(" ", 1)[0] != FIRMWARE or not detect_profile(current).profile:
        return "wifiRecoveryUnknown"
    return {
        ("SoundTouch 30", "mojo", "scm"): "wifiRecoveryBench",
        ("SoundTouch Portable", "taigan", "scm"): "wifiRecoveryPortable",
        ("SoundTouch 20", "spotty", "sm2"): "wifiRecoverySm2",
    }.get((current.model, current.variant, current.platform), "wifiRecoveryUnknown")


async def inspect_wifi(client: Reader, identity: str, initial_info: Element | None = None) -> Report:
    """Keep radio-reported interface state and driver statistics separate."""
    if initial_info is not None:
        check_observation_ids(initial_info, identity)
    network = await _read(client, identity, "/networkInfo")
    data = await _read(client, identity, "/netStats")
    final_info = bound_xml(await client.get_xml("/info"), identity, "info")
    check_observation_ids(final_info, identity)
    profile_hint = _recovery_hint(initial_info, final_info) if initial_info is not None else None
    if profile_hint == "wifiRecoveryChanged":
        return Report(status="UNCONFIRMED", readings=[Reading(topic=profile_hint, state="UNCONFIRMED")])
    rows = interfaces(network) if network is not None and network.tag == "networkInfo" else []
    readings = [_interface_reading(row) for row in rows]
    if not readings:
        readings.append(Reading(topic="networkInterfaces", state="UNCONFIRMED"))
    stats = Reading(topic="wifiStats", state="UNCONFIRMED")
    if data is not None:
        try:
            stats = _stats_reading(data, identity)
        except ValueError:
            # A missing or ambiguous Wireless interface is not a negative result.
            pass
    readings.append(stats)
    wifi = next((r for r in readings if r.topic in ("wifiInterface", "wifiAmbiguous")), None)
    wired = any(r.topic == "ethernetInterface" for r in readings)
    diagnosis = _diagnosis(wifi, stats, wired)
    if wired and not wifi and stats.values.get("wifiRunning"):
        hint = "wifiAlongsideLan"
        if network is not None and data is not None and _shared_interface(network, data):
            hint = "wifiSharedInterface"
        if diagnosis == "wifiAlongsideLan":
            diagnosis = hint
        else:
            readings.append(Reading(topic=hint, state="HINT_ONLY"))
    if not any(r.values.get("wifiChannel") for r in readings):
        readings.append(Reading(topic="wifiChannel", state="UNCONFIRMED"))
    if profile_hint:
        readings.append(Reading(topic=profile_hint, state="HINT_ONLY"))
    return Report(
        status="OBSERVED" if any(r.values for r in readings) else "UNCONFIRMED",
        readings=[Reading(topic=diagnosis, state="HINT_ONLY"), *readings],
    )
