"""Read-only display evidence. This module cannot select a source or set a radio."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from html import escape as html_escape
from typing import Any, Protocol
from xml.etree import ElementTree as ET

from basswiesn.app.core import rejections as reject

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Device
from basswiesn.app.services.catalogs import DISPLAY_METADATA_MODES
from basswiesn.app.services.playback_state import INACTIVE_SOURCES
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.radio_notifications import bound_xml

_FIELDS = {"/now_playing": "nowPlaying", "/networkInfo": "networkInfo"}


class Reader(Protocol):
    async def get_xml(self, path: str) -> str: ...


def _display_xml_root(xml: str) -> ET.Element | None:
    try:
        return parse_xml(xml)
    except (ET.ParseError, ValueError, LookupError):
        return None


async def _verify(reader: Reader, identity: str) -> None:
    try:
        bound_xml(await reader.get_xml("/info"), identity, "info")
    except Exception:
        raise reject.StateConflict({"code": "DISPLAY_IDENTITY_UNCONFIRMED"}) from None


async def read_display_sources(
    device: Device, *, probe: bool, client: Callable[..., Reader],
) -> dict[str, str]:
    result = dict.fromkeys(_FIELDS, "")
    if probe is not True:
        return result
    require_unprotected_device(device, action="display_preview", requester="api")
    identity = (device.device_id or "").strip()
    if not identity or not device.ip_address:
        raise reject.StateConflict({"code": "DISPLAY_TARGET_MISSING"})
    reader = client(device.ip_address, device_id=identity, request_purpose="display_preview", trigger="manual")
    await _verify(reader, identity)
    for endpoint, tag in _FIELDS.items():
        try:
            xml = await reader.get_xml(endpoint)
        except Exception:
            result[endpoint] = "ERROR: READ_FAILED"
            continue
        root = _display_xml_root(xml)
        if root is None or root.tag != tag:
            result[endpoint] = "ERROR: INVALID_XML"
        elif root.get("deviceID", identity).strip().upper() != identity.upper():
            raise reject.StateConflict({"code": "DISPLAY_IDENTITY_MISMATCH"})
        else:
            result[endpoint] = xml
    # networkInfo can omit deviceID; do not combine data across a DHCP change.
    await _verify(reader, identity)
    return result


def _play_state(source: str, play_status: str) -> str:
    status = play_status.upper()
    if source.upper() == "STANDBY" or status in ("STOP_STATE", "STOPPED", "STANDBY"):
        return "stopped"
    if source.upper() in INACTIVE_SOURCES:
        return "unknown"
    if status in ("PAUSE_STATE", "PAUSED"):
        return "paused"
    return "playing" if status == "PLAY_STATE" else "unknown"


def _now_playing_metadata(xml: str) -> dict[str, str]:
    root = _display_xml_root(xml)
    if root is None or root.tag != "nowPlaying":
        root = ET.Element("nowPlaying")

    def get(field: str) -> str:
        return (root.findtext(field) or "").strip()

    source = root.get("source", "")
    item_name = get(".//ContentItem/itemName")
    station = get("stationName") or item_name
    track, artist = get("track"), get("artist")
    play_status = get("playStatus") or get("playbackStatus")
    return {
        "source": source, "station": station, "item_name": item_name,
        "track": track, "artist": artist, "album": get("album"), "image_url": get("art"),
        "preset": root.get("preset", ""), "play_status": play_status,
        "playback_state": _play_state(source, play_status),
        "label": station or track or artist or source or "SoundTouch",
    }


def _network_signal_metadata(xml: str) -> dict[str, Any]:
    root = _display_xml_root(xml)
    if root is None or root.tag != "networkInfo":
        return {"kind": "unknown", "label": "NET ?", "percent": None, "reliability": "no networkInfo XML"}
    signal_map = {"EXCELLENT_SIGNAL": 100, "GOOD_SIGNAL": 80, "FAIR_SIGNAL": 55, "MARGINAL_SIGNAL": 45, "POOR_SIGNAL": 20}
    interfaces = root.findall(".//interface")
    wifi = next((node for node in interfaces if "WIFI" in (node.attrib.get("type", "") + node.attrib.get("state", "")).upper()), None)
    if wifi is not None:
        signal = wifi.attrib.get("signal", "")
        percent = signal_map.get(signal)
        label = f"WiFi {percent}%" if percent is not None else f"WiFi {signal or '?'}"
        return {
            "kind": "wifi",
            "state": wifi.attrib.get("state", ""),
            "ssid": wifi.attrib.get("ssid", ""),
            "signal": signal,
            "percent": percent,
            "label": label,
            "reliability": "preferred source: /networkInfo WiFi interface signal",
        }
    ethernet = next((node for node in interfaces if "ETHERNET" in (node.attrib.get("type", "") + node.attrib.get("state", "")).upper()), None)
    if ethernet is not None:
        return {"kind": "ethernet", "state": ethernet.attrib.get("state", ""), "label": "LAN", "percent": None, "reliability": "wired interface; no WiFi level"}
    return {"kind": "unknown", "label": "NET ?", "percent": None, "reliability": "no WiFi/Ethernet interface in /networkInfo"}


def _battery_metadata(xml: str) -> dict[str, Any]:
    root = _display_xml_root(xml)
    if root is None:
        root = ET.Element("powerManagement")
    percent = (root.get("percentCharge") or root.findtext("percentCharge") or "").strip()
    running = (root.findtext("runningOnBattery") or root.get("runningOnBattery") or "").strip()
    try:
        value = float(percent)
    except ValueError:
        value = -1
    if not 0 <= value <= 100:
        percent = ""
    return {
        "percent": percent, "running_on_battery": running,
        "level_bucket": next((step for step in (20, 40, 60, 75, 100) if value <= step), None) if percent else None,
        "label": f"Bat {percent}%" if percent else "Bat ?",
        "reliability": "HTTP mirror; use safe CLI17000 ba 8 in battery diagnostics as the hardware-near source of truth",
    }


def _display_clock_label(include_date: bool) -> str:
    return datetime.now().strftime("%d.%m %H:%M" if include_date else "%H:%M")


def _display_metadata_fields(mode: str) -> list[str]:
    selected = next((item for item in DISPLAY_METADATA_MODES if item["key"] == mode), None)
    if selected is None:
        raise reject.InvalidInput("unsupported display metadata mode")
    fields = selected.get("fields")
    if not isinstance(fields, list) or not all(isinstance(field, str) for field in fields):
        raise ValueError("invalid display metadata catalogue")
    if "battery" in fields:
        raise reject.FeatureRetired("display battery metadata was removed in BASSWIESN 1.5.0")
    return list(fields)


def _build_display_status_label(mode: str, now: dict[str, Any], network: dict[str, Any], battery: dict[str, Any], include_date: bool, *, clock: str | None = None) -> str:
    fields = _display_metadata_fields(mode)
    parts = []
    if any(field in fields for field in ["station", "artist", "track"]):
        parts.append(str(now.get("label") or "SoundTouch"))
    if "clock" in fields:
        parts.append(clock or _display_clock_label(include_date))
    if "wifi" in fields:
        parts.append(str(network.get("label") or "WiFi ?"))
    text = " | ".join(part for part in parts if part).strip()
    return text[:120] if text else "SoundTouch"


def _direct_metadata_select_xml(base_label: str, status_label: str, stream_url: str, image_url: str = "") -> str:
    # /select is a playback/source action. It may carry normal station metadata,
    # but arbitrary clock/battery/WiFi text is not a reliable native overlay.
    display_name = base_label or "Basswiesn"
    return (
        f'<ContentItem source="LOCAL_INTERNET_RADIO" type="stationurl" '
        f'location="{html_escape(stream_url, quote=True)}" sourceAccount="" isPresetable="true">'
        f"<itemName>{html_escape(display_name)}</itemName>"
        f"<containerArt>{html_escape(image_url or '')}</containerArt>"
        f"</ContentItem>"
    )
