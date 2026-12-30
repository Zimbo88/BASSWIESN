"""Short LAB observation windows. Events are hints, not state or commands."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from typing import Literal
from xml.etree.ElementTree import Element, ParseError

import httpx
from pydantic import BaseModel

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.firmware_lab import Reader, bound_observation, playback_reading
from basswiesn.app.services.radio_error_catalog import AMBIGUOUS, CatalogEntry, lookup
from basswiesn.app.services.radio_notifications import event_topics, update_envelope
from basswiesn.app.services.radio_signals import error_fields
from basswiesn.app.services.settings_contract import LANGUAGE_CODES_BY_ID
from basswiesn.app.services.smart_diagnostics import critical_code, inspect
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.zone_observation import _zone

_WINDOW_SECONDS = 6.0
_FRAME_LIMIT = 24
_MESSAGE_LIMIT = 32
_TOPICS = {"name", "language", "configuration", "softwareUpdate", "connection", "playback", "info",
           "radio_error", "group", "zone", "library", "catalog", "critical", "services", "accounts", "sources"}


class Sample(BaseModel):
    # No room labels, addresses, raw XML, station names or track metadata leave the service.
    reception: Literal["CLOSED", "WINDOW", "LIMIT"] = "CLOSED"
    frames: int = 0
    hints: list[str] = []
    critical_codes: list[str] = []
    zone_role: Literal["MASTER", "MEMBER", "SOLO"] | None = None
    messages: list[CatalogEntry] = []
    ambiguous: list[int] = []
    unresolved: bool = False
    language: str | None = None
    playback: str | None = None
    configuration: str | None = None
    name_changed: bool | None = None
    name_differs_from_saved: bool | None = None


def _check_id(node: Element, identity: str) -> None:
    for key, value in node.attrib.items():
        if key.lower() == "deviceid" and value.strip().upper() != identity.upper():
            raise ValueError("IDENTITY_MISMATCH")


def _consume(report: Sample, frame: str | bytes, identity: str) -> None:
    envelope = update_envelope(frame, identity)
    report.frames += 1
    if envelope is None:
        return
    # Ignore unrelated nested references (e.g. zone members), but never attribute
    # a different device's notification to the selected radio.
    _check_id(envelope, identity)
    for child in envelope:
        if child.tag not in {"zoneUpdated", "groupUpdated"}:
            for descendant in child.iter():
                _check_id(descendant, identity)
        if child.tag == "criticalErrorUpdate":
            code = critical_code(child)
            if code not in report.critical_codes:
                report.critical_codes.append(code)
    for topic in event_topics(envelope):
        if topic in _TOPICS and topic not in report.hints:
            report.hints.append(topic)
    for value, name in error_fields(envelope, identity):
        entry = lookup(value, name)
        if entry is not None:
            if entry not in report.messages:
                if len(report.messages) < _MESSAGE_LIMIT:
                    report.messages.append(entry)
                else:
                    report.unresolved = True
        elif value in AMBIGUOUS and name is None:
            if int(value) not in report.ambiguous:
                report.ambiguous.append(int(value))
        else:
            report.unresolved = True


async def _listen(frames: AsyncGenerator[str | bytes, None], identity: str) -> Sample:
    report = Sample()
    window = asyncio.timeout(_WINDOW_SECONDS)
    async with aclosing(frames):
        try:
            async with window:
                async for frame in frames:
                    _consume(report, frame, identity)
                    if any(c != "ERROR_NONE" for c in report.critical_codes):
                        report.reception = "WINDOW"
                        break
                    if report.frames >= _FRAME_LIMIT:
                        report.reception = "LIMIT"
                        break
        except TimeoutError:
            if not window.expired():
                raise  # A transport timeout is not a quiet observation window.
            report.reception = "WINDOW"
    return report


async def _name(client: Reader, identity: str) -> str | None:
    info = bound_observation(await client.get_xml("/info"), identity, "info")
    names = info.findall("name")
    if len(names) == 1 and not len(names[0]):
        return (names[0].text or "").strip() or None
    return None


async def _optional(
    client: Reader, identity: str, path: Literal["/language", "/soundTouchConfigurationStatus", "/now_playing"],
) -> str | None:
    """Some language/configuration responses omit identity; /info brackets the sample."""
    try:
        xml = await client.get_xml(path)
    except (httpx.HTTPError, OSError):
        return None
    if len(xml.encode()) > 65536:
        raise ValueError("INVALID_RADIO_XML")
    if path == "/now_playing":
        node = bound_observation(xml, identity, "nowPlaying")
        if node.get("source") == "STANDBY":
            statuses = node.findall("playStatus")
            return "STANDBY" if not statuses or (
                len(statuses) == 1 and not len(statuses[0]) and statuses[0].text in {"STOP_STATE", "INVALID_PLAY_STATUS"}
            ) else None
        try:
            return str(playback_reading(node).values["playStatus"])
        except ValueError:
            return None
    node = parse_xml(xml)
    for child in node.iter():
        _check_id(child, identity)
    if path == "/language" and node.tag == "sysLanguage" and not len(node):
        value = (node.text or "").strip()
        if value.isascii() and value.isdecimal() and len(value) <= 2:
            return LANGUAGE_CODES_BY_ID.get(int(value))
    elif path == "/soundTouchConfigurationStatus" and node.tag in (
        "soundTouchConfigurationStatus", "SoundTouchConfigurationStatus",
    ):
        codes = inspect(xml)["codes"]
        if isinstance(codes, list) and len(codes) == 1 and codes[0] != "UNKNOWN":
            return str(codes[0])
    return None


async def sample(
    client: Reader, identity: str, saved_name: str | None,
    stream: Callable[[], AsyncGenerator[str | bytes, None]],
    disconnected: Callable[[], Awaitable[bool]],
    *, hints_only: bool = False,
) -> Sample:
    before = await _name(client, identity)
    report = await _listen(stream(), identity)
    if await disconnected():
        raise ValueError("STOPPED")
    if hints_only or any(c != "ERROR_NONE" for c in report.critical_codes):
        # Surface the fault promptly; don't keep sampling optional endpoints.
        await _name(client, identity)
        return report
    directory = bound_observation(await client.get_xml("/supportedURLs"), identity, "supportedURLs")
    routes = [url.get("location") for url in directory.findall("URL")]
    if routes.count("/getZone") == 1 and {"zone", "group"}.intersection(report.hints):
        try:
            zone = _zone(await client.get_xml("/getZone"), identity)
            if zone.standalone(identity):
                report.zone_role = "SOLO"
            elif zone.master == identity.upper():
                report.zone_role = "MASTER"
            elif identity.upper() in dict(zone.members):
                report.zone_role = "MEMBER"
        except IdentityMismatch:
            raise
        except (httpx.HTTPError, OSError, ValueError, ParseError, LookupError):
            pass  # An event isn't evidence that a group actually exists.
    try:
        if routes.count("/language") == 1:
            report.language = await _optional(client, identity, "/language")
        if routes.count("/soundTouchConfigurationStatus") == 1:
            report.configuration = await _optional(client, identity, "/soundTouchConfigurationStatus")
        report.playback = await _optional(client, identity, "/now_playing")
    except (ParseError, LookupError):
        raise ValueError("INVALID_RADIO_XML") from None
    after = await _name(client, identity)
    if before and after:
        report.name_changed = before != after
    if saved_name and after:
        report.name_differs_from_saved = saved_name.strip() != after
    return report
