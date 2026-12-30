"""Project one radio observation, never command receipts or cached presets."""
from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING
from xml.etree.ElementTree import Element, ParseError

import httpx

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.direct_selection import Selection

if TYPE_CHECKING:
    from basswiesn.app.services.firmware_lab import Reader

_MODES = {
    "shuffleSetting": {"SHUFFLE_OFF", "SHUFFLE_ON"},
    "repeatSetting": {"REPEAT_OFF", "REPEAT_ONE", "REPEAT_ALL"},
}


def _leaf(node: Element, field: str) -> Element | None:
    children = node.findall(field)
    return children[0] if len(children) == 1 and not len(children[0]) else None


def mode(node: Element, field: str) -> str | None:
    # Only offer modes for a selection whose change could be verified.
    items = node.findall("ContentItem")
    if (len(items) != 1 or not items[0].get("location", "").strip()
            or items[0].get("source") != node.get("source")
            or node.get("sourceAccount", items[0].get("sourceAccount", "")) != items[0].get("sourceAccount", "")
            or node.findtext("playStatus") not in {"PLAY_STATE", "PAUSE_STATE"}
            or node.findtext("streamType") == "NO_TRANSPORT_CONTROLS"):
        return None
    child = _leaf(node, field)
    value = child.text if child is not None else None
    return value if value in _MODES[field] else None


def mode_field(key: str) -> str | None:
    return next((field for field, values in _MODES.items() if key in values), None)


def _marked(node: Element, name: str) -> bool:
    # PlayerService's skip and advertisement markers are *empty* elements.
    # An arbitrary nonempty string is not a true flag.
    child = _leaf(node, name)
    return child is not None and not child.attrib and not (child.text or "").strip()


def feedback(node: Element) -> dict[str, bool | str]:
    """Report only explicit provider observations; never infer a writable action."""
    values: dict[str, bool | str] = {}
    for name in ("favoriteEnabled", "isFavorite", "rateEnabled"):
        if _marked(node, name):
            values[name] = True
    rating = _leaf(node, "rating")
    if rating is not None and not rating.attrib and rating.text in ("DOWN", "NONE", "UP"):
        values["rating"] = str(rating.text)
    return values


def _session_controls(node: Element) -> bool:
    # A provider may leave old control markers on a commercial, buffering
    # item or expired session. Invalid restriction markers also suppress
    # commands; they do not justify displaying the corresponding status.
    if any(node.find(tag) is not None for tag in (
        "isAdvertisement", "userAccountSuspended", "inactivityTimeoutExpired",
    )):
        return False
    stream = _leaf(node, "streamType")
    if node.find("streamType") is not None and (
        stream is None or stream.attrib or stream.text not in {"TRACK_ONDEMAND", "RADIO_STREAMING", "RADIO_TRACKS"}
    ):
        return False
    item = _leaf(node, "playStatus")
    return item is not None and not item.attrib and item.text in {"PLAY_STATE", "PAUSE_STATE"}


def _selection(node: Element) -> Selection | None:
    items = node.findall("ContentItem")
    if (len(items) != 1 or not items[0].get("location", "").strip()
            or items[0].get("source") != node.get("source")
            or node.get("source") in (None, "", "STANDBY", "INVALID_SOURCE", "AIRPLAY", "AUX", "BLUETOOTH")):
        return None
    selected = Selection.content(items[0])
    return selected if node.get("sourceAccount", selected.source_account) == selected.source_account else None


def _can_preview_seek(node: Element) -> bool:
    # A playlist location is not a track identity. Require both the source's
    # explicit permission and an identified, finite, on-demand track.
    flag = _leaf(node, "seekSupported")
    stream = _leaf(node, "streamType")
    track = _leaf(node, "trackID")
    return (
        flag is not None and flag.attrib == {"value": "true"} and not (flag.text or "").strip()
        and stream is not None and stream.text == "TRACK_ONDEMAND"
        and track is not None and bool((track.text or "").strip())
        and bool(node.get("deviceID", "").strip()) and node.find("isAdvertisement") is None
        and node.get("source") not in {"LOCAL_INTERNET_RADIO", "INTERNET_RADIO", "TUNEIN"}
        and _selection(node) is not None
    )


def transport(node: Element) -> dict[str, int | str | bool]:
    result: dict[str, int | str | bool] = {}
    status = _leaf(node, "playStatus")
    if node.get("source") in (None, "", "STANDBY", "INVALID_SOURCE") or status is None or (
        status.text not in {"PLAY_STATE", "PAUSE_STATE", "BUFFERING_STATE"}
    ):
        return result
    if _marked(node, "isAdvertisement"):
        result["isAdvertisement"] = True
    for name in ("userAccountSuspended", "inactivityTimeoutExpired"):
        if _marked(node, name):
            result[name] = True
    previous = _leaf(node, "skipPreviousSupported")
    enabled = _session_controls(node)
    result["next"] = enabled and _marked(node, "skipEnabled")
    result["previous"] = enabled and _marked(node, "skipPreviousEnabled") and (
        node.find("skipPreviousSupported") is None or
        previous is not None and previous.attrib == {"value": "true"} and not (previous.text or "").strip()
    )
    if enabled:
        for field in _MODES:
            if value := mode(node, field):
                result[field] = value
        if _selection(node) is not None:
            result.update(feedback(node))
    # Elapsed time is a snapshot, not a seek capability. A live station can
    # report elapsed seconds without any known end.
    time = _leaf(node, "time")
    if time is not None:
        elapsed, total = time.text or "", time.get("total", "")
        if all(re.fullmatch(r"[0-9]{1,9}", item) for item in (elapsed, total)):
            if 0 <= int(elapsed) <= int(total) and int(total) > 0:
                result.update(elapsed=int(elapsed), total=int(total))
                if (enabled and int(total) > 1
                        and int(elapsed) < int(total) and _can_preview_seek(node)):
                    result["seekSupported"] = True
    return result


def _require_selection_identity(node: Element, identity: str) -> None:
    if any(item.get("deviceID", identity).upper() != identity.upper() for item in node.findall("ContentItem")):
        raise IdentityMismatch("selection belongs to another device")


def radio_xml(xml: str, tag: str, identity: str) -> Element:
    if len(xml) > 131072 or len(xml.encode()) > 131072:
        raise ValueError("invalid radio payload size")
    node = parse_xml(xml)
    if node.tag != tag:
        raise ValueError("unexpected radio payload")
    # /presets and some older state responses lack deviceID. The remote also
    # reads /info; a slot derived from snapshots alone is not identity proof.
    if node.get("deviceID", "" if tag == "info" else identity).upper() != identity.upper():
        raise IdentityMismatch("identity mismatch")
    if tag == "nowPlaying":
        _require_selection_identity(node, identity)
    return node


def _direct_slot(node: Element) -> str | None:
    """Absence permits content matching. A malformed claim must not."""
    direct = node.findall("ContentItem/preset")
    if not direct:
        return None
    if (len(direct) != 1 or len(direct[0]) or (direct[0].text or "").strip()
            or set(direct[0].attrib) != {"id"}):
        return ""
    return direct[0].get("id", "")


def _match_slot(selected: Selection, slots: Element, identity: str, reported: str | None) -> int | None:
    seen: set[str] = set()
    matches: list[int] = []
    for row in slots:
        if any(e.get("deviceID", identity).upper() != identity.upper() for e in row.iter()):
            raise IdentityMismatch("preset belongs to another device")
        key = row.get("id", row.get("buttonNumber", ""))
        items = row.findall("ContentItem")
        if (row.tag != "preset" or key in seen or not re.fullmatch("[1-6]", key)
                or row.get("buttonNumber", key) != key or len(items) > 1 or _direct_slot(row) not in (None, key)):
            return None
        seen.add(key)
        if items and (reported is None or key == reported) and selected.same_content(Selection.content(items[0])):
            matches.append(int(key))
    return matches[0] if len(matches) == 1 else None


def _preset_claim(node: Element, *, event: Element | None = None) -> tuple[Selection, str | None] | None:
    """No claim means invalid selection. A valid selection may lack a reported number."""
    selected = _selection(node)
    status = _leaf(node, "playStatus")
    if selected is None or status is None or status.text not in {"PLAY_STATE", "PAUSE_STATE", "BUFFERING_STATE"}:
        return None
    # ContentItem.Preset and updates.NowSelectionUpdate carry the same 1–6
    # slot. Zero is UNDEFINED_PRESET. Never fall back after a contradiction.
    reported = _direct_slot(node)
    if event is not None:
        items = event.findall("ContentItem")
        slot = event.get("id", "")
        if (len(items) != 1 or not selected.same_content(Selection.content(items[0]))
                or event.get("buttonNumber", slot) != slot or _direct_slot(event) not in (None, slot)
                or reported not in (None, slot)):
            return None
        reported = slot
    if reported is not None and not re.fullmatch("[1-6]", reported):
        return None
    return selected, reported


def preset_from_snapshot(node: Element, presets_xml: str, identity: str) -> int | None:
    """Apply the remote's rules to two diagnostic reads without probing again."""
    claim = _preset_claim(node)
    if claim is None:
        return None
    selected, reported = claim
    return _match_slot(selected, radio_xml(presets_xml, "presets", identity), identity, reported)


async def selected_preset(client: Reader, node: Element, identity: str, *, event: Element | None = None) -> int | None:
    """Verify the reported slot, or match unique content when there is no report."""
    # Event readbacks arrive through bound_xml, not the remote's radio_xml.
    _require_selection_identity(node, identity)
    claim = _preset_claim(node, event=event)
    if claim is None:
        return None
    selected, reported = claim
    try:
        # A nonessential slot indication must not block volume or transport
        # feedback on a radio that does not supply /presets.
        async with asyncio.timeout(1.5):
            radio_xml(await client.get_xml("/info"), "info", identity)
            slots = radio_xml(await client.get_xml("/presets"), "presets", identity)
        return _match_slot(selected, slots, identity, reported)
    except IdentityMismatch:
        raise
    except (OSError, ValueError, LookupError, ParseError, httpx.HTTPError):
        return None
