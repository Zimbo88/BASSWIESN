"""Manual snapshot, not an automatic recovery decision or proof of speaker output."""
from __future__ import annotations

import re
from collections import Counter
from xml.etree.ElementTree import Element

import httpx

from basswiesn.app.services.device_state import parse_service_availability_xml
from basswiesn.app.services.firmware_lab import Reader, Reading, Report, signal_readings
from basswiesn.app.services.provider_registry import SERVICE_MANIFEST
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.radio_signals import reason_code
from basswiesn.app.services.setup_rebuild.profiles.base import DeviceFacts
from basswiesn.app.services.setup_rebuild.profiles.detection import detect_profile
from basswiesn.app.services.smart_volume import wake_bounds

_SERVICES = frozenset(SERVICE_MANIFEST) | {"BMX", "MUSIC_LIBRARY", "DLNA"}
_MODELS = {f"soundtouch {suffix.lower()}": f"SoundTouch {suffix}" for suffix in ("10", "20", "30", "Portable")}


def _single(node: Element, *tags: str) -> str:
    fields = [child for tag in tags for child in node.findall(tag)]
    if not fields:
        return ""
    if len(fields) != 1 or len(fields[0]) or not (fields[0].text or "").strip():
        raise ValueError("AMBIGUOUS_FIELD")
    return (fields[0].text or "").strip()


def diagnostic_facts(info: Element) -> DeviceFacts:
    # The packaged product can have its own softwareVersion. Only use the
    # module build when the radio supplies component categories.
    modules = info.findall(".//component[componentCategory='SCM']")
    if len(modules) > 1:
        raise ValueError("AMBIGUOUS_MODULE")
    firmware = _single(modules[0], "softwareVersion") if modules else _single(info, ".//softwareVersion")
    model = _single(info, "type").lower().replace("_", " ")
    model = re.sub(r" series (?:i|ii|iii)$", "", model)
    return DeviceFacts(
        info.get("deviceID", ""), "", _MODELS.get(model, ""), firmware,
        product_id=_single(info, "productID", "productId", "product_id", "productCode"),
        variant=_single(info, "variant").lower(), platform=_single(info, "moduleType").lower(),
    )


def _wake(info: Element) -> Reading:
    unknown = Reading(topic="wakeVolume", state="UNCONFIRMED")
    try:
        facts = diagnostic_facts(info)
    except ValueError:
        return unknown
    profile = detect_profile(facts).profile
    if profile:
        bounds = wake_bounds(profile.key)
    elif (facts.model == "SoundTouch 10" and facts.variant == "rhino" and facts.platform == "sm2"
          and facts.product_id.upper() in {"", "0939", "0X0939"}):
        # Rhino is a diagnostic profile only, not a new approved write target.
        bounds = wake_bounds("soundtouch-10-sm2-" + facts.firmware.partition(" ")[0])
    else:
        return unknown
    if bounds is None:
        return unknown
    return Reading(topic="wakeVolume", state="HINT_ONLY", values={
        "model": facts.model, "variant": facts.variant, "platform": facts.platform,
        "low": bounds[0], "high": bounds[1],
    })


def _level(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,3}", value) or int(value) > 100:
        raise ValueError("INVALID_VOLUME")
    return int(value)


def volume_readings(node: Element) -> list[Reading]:
    mute = _single(node, "muteenabled")
    if mute not in {"true", "false"}:
        raise ValueError("INVALID_MUTE")
    actual = _level(_single(node, "actualvolume"))
    target = _single(node, "targetvolume")
    readings = [Reading(topic="volume", state="READ_BACK", values={"volume": actual, "mute": mute == "true"})]
    if target and _level(target) != actual:
        readings.append(Reading(topic="volumeChanging", state="HINT_ONLY"))
    if actual == 0 or mute == "true":
        readings.append(Reading(topic="silentLevel", state="HINT_ONLY"))
    return readings


def _services(xml: str, identity: str, source: str) -> list[Reading]:
    if len(xml) > 65536 or len(xml.encode()) > 65536:
        raise ValueError("OVERSIZE")
    rows, providers = parse_service_availability_xml(xml, expected_device_id=identity)
    counts = Counter(row["service"] for row in rows)
    # Only show the active service, local radio and negative observations.
    # An unrelated service is never offered as the explanation for a stop.
    results: list[Reading] = []
    for row in rows:
        name = str(row["service"])
        if name not in _SERVICES:
            continue
        available = providers[name]["service_available"]
        if name not in {source, "LOCAL_INTERNET_RADIO"} and available is not False:
            continue
        if counts.pop(name, 0) != 1 or type(available) is not bool:
            continue
        state = Reading(topic="serviceState", state="READ_BACK",
                        values={"service": name, "available": available})
        if source in _SERVICES:
            state.values["selected"] = name == source
        results.append(state)
        reason = row.get("reason")
        code = reason_code(reason)
        if not available and isinstance(reason, str) and code is not None:
            results.append(Reading(topic=reason, state="HINT_ONLY", values={"service": name, "code": code}))
    if not results or (source in _SERVICES and not any(r.values.get("service") == source for r in results)):
        missing = Reading(topic="serviceState", state="UNCONFIRMED")
        if source in _SERVICES:
            missing.values["service"] = source
        results.insert(0, missing)
    return results


async def _optional(client: Reader, path: str) -> str | None:
    try:
        return await client.get_xml(path)
    except (OSError, httpx.HTTPError):
        return None


async def inspect_intelligence(client: Reader, identity: str, info: Element) -> Report:
    """The router verified /info. Read only known paths explicitly listed once."""
    wake = _wake(info)
    routes = bound_xml(await client.get_xml("/supportedURLs"), identity, "supportedURLs")
    paths = Counter(item.get("location") for item in routes.findall("URL"))
    readings = [wake]
    source = ""
    for path, topic in (("/now_playing", "activeSource"), ("/volume", "volume"),
                        ("/serviceAvailability", "serviceState")):
        if paths[path] != 1:
            state = "NOT_ADVERTISED" if not paths[path] else "UNCONFIRMED"
            readings.append(Reading(topic=topic, state=state))
            continue
        xml = await _optional(client, path)
        if xml is None:
            readings.append(Reading(topic=topic, state="UNAVAILABLE"))
            continue
        try:
            if path == "/now_playing":
                player = bound_xml(xml, identity, "nowPlaying")
                candidate = player.get("source", "")
                if candidate in _SERVICES or candidate in {"STANDBY", "INVALID_SOURCE"}:
                    source = candidate
                    readings.append(Reading(topic=topic, state="READ_BACK", values={"source": source}))
                else:
                    readings.append(Reading(topic=topic, state="UNCONFIRMED"))
                readings.extend(signal_readings(player, identity))
            elif path == "/volume":
                readings.extend(volume_readings(bound_xml(xml, identity, "volume")))
            else:
                readings.extend(_services(xml, identity, source))
        except ValueError as exc:
            if str(exc) == "IDENTITY_MISMATCH":
                raise
            readings.append(Reading(topic=topic, state="UNCONFIRMED"))
    # serviceAvailability can omit its ID. Discard the whole snapshot on a
    # changed endpoint; a matching ID does not prove a continuous session.
    final = bound_xml(await client.get_xml("/info"), identity, "info")
    if _wake(final) != wake:
        raise ValueError("IDENTITY_MISMATCH")
    return Report(status="OBSERVED", readings=readings)
