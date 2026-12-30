"""Radio event payloads are change hints, never proof that a command succeeded."""
from __future__ import annotations

from xml.etree.ElementTree import Element, ParseError

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.radio_signals import ERRORS, RadioReason, reported_reasons

_NAMES = {
    "volumeUpdated": "volume", "nowPlayingUpdated": "playback",
    "nowSelectionUpdated": "playback", "presetsUpdated": "presets",
    "zoneUpdated": "zone", "bassUpdated": "bass", "sourcesUpdated": "sources",
    "recentsUpdated": "recents", "connectionStateUpdated": "connection",
    "infoUpdated": "info", "errorNotification": "radio_error",
    "err": "radio_error", "errorUpdate": "radio_error",
    "inactivityUpdated": "inactivity", "clockDisplayUpdated": "clockDisplay",
    "balanceUpdated": "balance", "languageUpdated": "language", "nameUpdated": "name",
    "soundTouchConfigurationUpdated": "configuration", "swUpdateStatusUpdated": "softwareUpdate",
    # Firmware vocabulary, not a guarantee of delivery on every WebSocket.
    # A Group notification is not a SoundTouch Zone membership readback.
    "groupUpdated": "group", "browseUpdated": "catalog",
    "localMusicDiscoveryUpdated": "library", "criticalErrorUpdate": "critical",
    "servicesUpdated": "services", "sourceAccountSettingsUpdated": "accounts",
    "serviceSettingsUpdated": "services",
}


def bound_xml(value: str | bytes, device_id: str, tag: str | tuple[str, ...]) -> Element:
    try:
        if len(value) > 65536 or isinstance(value, str) and len(value.encode()) > 65536:
            raise ValueError
        node = parse_xml(value)
    except (ParseError, LookupError, ValueError):
        raise ValueError("INVALID_RADIO_XML") from None
    if node.tag not in ((tag,) if isinstance(tag, str) else tag):
        raise ValueError("UNEXPECTED_RADIO_FORMAT")
    if not device_id.strip() or node.get("deviceID", "").strip().upper() != device_id.strip().upper():
        raise ValueError("IDENTITY_MISMATCH")
    return node


def check_observation_ids(node: Element, identity: str) -> None:
    """Single-room XML only: a zone can legitimately name other rooms."""
    if any(value.strip().upper() != identity.upper() for child in node.iter()
           for key, value in child.attrib.items() if key.lower() == "deviceid"):
        raise ValueError("IDENTITY_MISMATCH")


def changes(value: str | bytes, device_id: str) -> tuple[str, ...]:
    return observation(value, device_id)[0]


def update_envelope(value: str | bytes, identity: str) -> Element | None:
    """A standalone activity marker can precede the actual volume update."""
    root = bound_xml(value, identity, ("updates", "userActivityUpdate"))
    if root.tag == "updates":
        return root
    if len(root) or (root.text or "").strip() or set(root.attrib) != {"deviceID"}:
        raise ValueError("UNEXPECTED_RADIO_FORMAT")
    return None


def event_topics(root: Element) -> tuple[str, ...]:
    """Shared allowlist for a previously identity-checked update envelope."""
    expected = root.get("deviceID", "").strip().upper()
    for update in root:
        if update.tag not in _NAMES:
            continue
        # A topology payload can reference other radios. Accept references
        # only below the event, never a conflicting event owner.
        nodes = (update,) if update.tag in {"groupUpdated", "zoneUpdated"} else update.iter()
        for node in nodes:
            for key, value in node.attrib.items():
                if key.lower() == "deviceid" and value.strip().upper() != expected:
                    raise ValueError("IDENTITY_MISMATCH")
    return tuple(dict.fromkeys(_NAMES[e.tag] for e in root if e.tag in _NAMES))


def observation(value: str | bytes, device_id: str) -> tuple[tuple[str, ...], tuple[int, ...]]:
    topics, errors, _ = notification(value, device_id)
    return topics, errors


def notification(value: str | bytes, device_id: str) -> tuple[tuple[str, ...], tuple[int, ...], Element | None]:
    topics, reasons, preset = notification_details(value, device_id)
    return topics, tuple(r.number for r in reasons if r.number in ERRORS), preset


def notification_details(
    value: str | bytes, device_id: str,
) -> tuple[tuple[str, ...], tuple[RadioReason, ...], Element | None]:
    """Keep the one direct preset hint in memory until its independent readback."""
    root = update_envelope(value, device_id)
    if root is None:
        return (), (), None
    return update_details(root, device_id)


def update_details(
    root: Element, device_id: str,
) -> tuple[tuple[str, ...], tuple[RadioReason, ...], Element | None]:
    """Interpret a verified updates envelope, never a transport greeting."""
    topics = event_topics(root)
    changes = root.findall("nowSelectionUpdated")
    preset = None
    if len(changes) == 1 and len(changes[0]) == 1:
        preset = changes[0].find("preset")
    return topics, reported_reasons(root, device_id), preset
