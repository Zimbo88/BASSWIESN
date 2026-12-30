"""One device, one ordered capture. Never poll for power or access pairing records."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Literal
from xml.etree.ElementTree import Element, ParseError

from pydantic import BaseModel

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services import smart_diagnostics
from basswiesn.app.services.native_audio_signals import audio_marker, native_prefix
from basswiesn.app.services.radio_error_catalog import lookup
from basswiesn.app.services.radio_signals import error_fields

MAX_BYTES = 262_144
MAX_EVENTS = 512
_MAX_LINES = 10_000

# WebInterface/KeyData. A sender field is not evidence that a physical
# remote is present: the same shape can appear in a saved request.
_SENDERS = {"IrRemote", "LightswitchRemote", "BoselinkRemote"}
_STATES = {"press", "release", "repeat", "pnh", "xpnh", "timeout"}
_KEYS = frozenset((
    "PLAY PAUSE STOP PREV_TRACK NEXT_TRACK THUMBS_UP THUMBS_DOWN BOOKMARK POWER MUTE "
    "VOLUME_UP VOLUME_DOWN PRESET_1 PRESET_2 PRESET_3 PRESET_4 PRESET_5 PRESET_6 AUX_INPUT "
    "SHUFFLE_OFF SHUFFLE_ON REPEAT_OFF REPEAT_ONE REPEAT_ALL PLAY_PAUSE ADD_FAVORITE REMOVE_FAVORITE"
).split())
_NATIVE = {
    "BATTERY_POWER_REPORTED", "AC_POWER_REPORTED", "BATTERY_COMM_ERROR",
    "BATTERY_TEMPERATURE_FAULT", "BATTERY_FAULT", "AMPLIFIER_FAULT",
}
_ACCESSORY_ERRORS = {2007, 2008, 2012, 2013, 2014, 3701, 4003}
_POWER_MODES = {"LowPowerStandby", "FullPower", "NetworkStandby", "LowPowerChargingStandby"}
_ON_MESSAGE = re.compile(r"(?:STSCertified|BoseApp|LegacyProduct|TPDA)\[[0-9]{1,10}\]: OnMessage: $")


class Event(BaseModel):
    line: int
    topic: Literal["battery", "critical", "native", "key", "notice"]
    codes: list[str] = []
    charge: int | None = None
    battery_power: bool | None = None
    power_mode: str | None = None
    present: bool | None = None
    capable: bool | None = None
    delta: int | None = None
    format_only: bool = False
    sender: str | None = None
    key: str | None = None
    state: str | None = None
    paired_line: int | None = None
    number: int | None = None
    de: str | None = None
    en: str | None = None


class History(BaseModel):
    events: list[Event] = []
    skipped: int = 0
    source_changes: int = 0
    completed_keys: int = 0
    incomplete_keys: int = 0
    unmatched_releases: int = 0


def _records(text: str) -> Iterator[tuple[int, str]]:
    if len(text.encode()) > MAX_BYTES or not text.strip():
        raise ValueError
    lines = text.splitlines()
    if len(lines) > _MAX_LINES:
        raise ValueError
    # A single formatted document, or one complete record per line.
    if text.lstrip().startswith("<") and len(lines) > 1:
        try:
            parse_xml(text.strip())
        except ParseError:
            pass
        else:
            yield next(i for i, line in enumerate(lines, 1) if line.strip()), text.strip()
            return
    for i, line in enumerate(lines, 1):
        if line.strip():
            yield i, line.strip()


def _events(line: int, record: str, identities: set[str]) -> Iterator[Event]:
    # A title or a line of free text can itself contain a copy of an XML
    # message. Only strip a native timestamp or a known message prefix.
    prefix, opening, payload = record.partition("<")
    if prefix and opening:
        message = _ON_MESSAGE.search(prefix)
        if not native_prefix(prefix[:message.start()] if message else prefix):
            return
        record = opening + payload
    if not record.startswith("<"):
        marker = audio_marker(record)
        if marker and marker.code in _NATIVE:
            yield Event(line=line, topic="native", codes=[marker.code], format_only=not marker.observed,
                        battery_power={"BATTERY_POWER_REPORTED": True, "AC_POWER_REPORTED": False}.get(marker.code))
        return
    if len(record.encode()) > smart_diagnostics.MAX_XML_BYTES:
        raise ValueError
    root = parse_xml(record)
    for node in root.iter():
        for key, value in node.attrib.items():
            if key.lower() == "deviceid" and value.strip():
                identities.add(value.strip().upper())
                if len(identities) > 1:
                    raise ValueError
    if root.tag in ("powerManagement", "powerManagementResponse", "criticalErrorUpdate"):
        reading = smart_diagnostics.inspect(record)
        values, codes = reading["values"], reading["codes"]
        if not isinstance(values, dict) or not isinstance(codes, list):
            raise ValueError
        modes = root.findall("powerState")
        mode = modes[0].text if len(modes) == 1 and not len(modes[0]) and "powerState" not in root.attrib else None
        yield Event(line=line, topic="critical" if root.tag == "criticalErrorUpdate" else "battery",
                    power_mode=mode if root.tag != "criticalErrorUpdate" and mode in _POWER_MODES else None,
                    charge=values.get("percent_charge"), battery_power=values.get("running_on_battery"),
                    present=values.get("present"), capable=values.get("capable"), codes=codes)
    elif root.tag == "key" and not len(root):
        sender, state, button = root.get("sender"), root.get("state"), (root.text or "").strip()
        if sender in _SENDERS and state in _STATES and button in _KEYS:
            yield Event(line=line, topic="key", sender=sender, key=button, state=state)
    elif root.tag in ("updates", "err", "errorUpdate", "errorNotification"):
        envelope = root
        if root.tag != "updates":
            envelope = Element("updates")
            envelope.append(root)
        for value, name in error_fields(envelope, next(iter(identities), "")):
            entry = lookup(value, name)
            if entry and entry.number in _ACCESSORY_ERRORS:
                yield Event(line=line, topic="notice", number=entry.number, de=entry.de, en=entry.en)


def _track_keys(report: History) -> None:
    pending: dict[tuple[str, str], int] = {}
    for event in report.events:
        if not event.sender or not event.key:
            continue
        key = (event.sender, event.key)
        if event.state == "press":
            report.incomplete_keys += int(key in pending)
            pending[key] = event.line
        elif event.state == "release":
            event.paired_line = pending.pop(key, None)
            if event.paired_line is not None:
                report.completed_keys += 1
            else:
                report.unmatched_releases += 1
        elif event.state == "timeout" and key in pending:
            report.incomplete_keys += 1
            del pending[key]
    report.incomplete_keys += len(pending)


def _track_power(report: History) -> None:
    power: bool | None = None
    charge: int | None = None
    for event in report.events:
        if event.topic != "battery" and event.battery_power is None:
            continue
        if event.battery_power is None or event.present is False or event.capable is False:
            power = charge = None
            continue
        if power is not None and power != event.battery_power:
            report.source_changes += 1
            charge = None
        power = event.battery_power
        # A change in percentage points, not a drain rate, inferred charging
        # state or battery health measurement. A missing sample breaks the trend.
        if event.topic == "battery":
            if event.charge is not None and charge is not None:
                event.delta = event.charge - charge
            charge = event.charge


def inspect(text: str) -> History:
    identities: set[str] = set()
    report = History()
    for line, record in _records(text):
        count = len(report.events)
        for event in _events(line, record, identities):
            if len(report.events) >= MAX_EVENTS:
                raise ValueError
            report.events.append(event)
        report.skipped += int(len(report.events) == count)
    _track_keys(report)
    _track_power(report)
    return report
