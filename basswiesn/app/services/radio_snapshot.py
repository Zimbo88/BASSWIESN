"""Shared radio observations for identity-bound readback and preconditions.

Transport creation, ownership, write authorization and reconciliation belong to
the caller. This module parses already captured responses. Its one I/O helper
can only read and needs the transaction's live ownership check.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol, TypeAlias, cast
from xml.etree import ElementTree as ET

from defusedxml import ElementTree as SafeXML  # type: ignore[import-untyped]

from basswiesn.app.models import Device, utc_now
from basswiesn.app.services.device_settings_writer import IdentityMismatch, verify_settings_identity
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.settings_contract import read_actual_mute, read_actual_volume
from basswiesn.app.services.zone_changes import Zone

# Insertion order is also the normal observation sequence. Ceiling-constrained
# operations postpone topology and volume until after the slower catalogue reads.
PATHS: Final = {
    "/now_playing": "nowPlaying",
    "/volume": "volume",
    "/getZone": "zone",
    "/presets": "presets",
}
CEILING_PATHS: Final = tuple(path for path in PATHS if path not in {"/volume", "/getZone"})
CanonicalElement: TypeAlias = tuple[str, tuple[tuple[str, str], ...], str, tuple["CanonicalElement", ...]]


class SnapshotReader(Protocol):
    async def get_xml(self, path: str) -> str: ...


def snapshot_root(xml: str, tag: str, identity: str = "") -> ET.Element:
    """Check a bounded response, including the claimed ID when present.

    Some endpoints omit deviceID; this check does not replace live /info
    verification of identity and the exact device profile.
    """
    if not xml or len(xml.encode()) > 131072:
        raise ValueError("missing or excessive XML")
    root = cast(ET.Element, SafeXML.fromstring(xml, forbid_dtd=True))
    if root.tag != tag:
        raise ValueError("unexpected XML root")
    if identity and root.get("deviceID") is not None and root.get("deviceID", "").upper() != identity.upper():
        raise IdentityMismatch("observation belongs to another radio")
    return root


def canonical_element(node: ET.Element) -> CanonicalElement:
    return (
        node.tag,
        tuple(sorted(node.attrib.items())),
        (node.text or "").strip(),
        tuple(canonical_element(child) for child in node),
    )


def _matching_preset(presets: ET.Element, selection: Selection) -> int | None:
    """Never infer a physical button from duplicate selections or slot numbers."""
    buttons = presets.findall("preset")
    matches = [
        node for node in buttons
        if len(node.findall("ContentItem")) == 1 and selection.location
        and Selection.content(node.findall("ContentItem")[0]).same_content(selection)
    ]
    if len(matches) != 1:
        return None
    slot = matches[0].get("id", matches[0].get("buttonNumber", ""))
    if slot not in {"1", "2", "3", "4", "5", "6"}:
        return None
    if sum(node.get("id", node.get("buttonNumber", "")) == slot for node in buttons) != 1:
        return None
    return int(slot)


@dataclass(frozen=True)
class RadioSnapshot:
    raw: dict[str, str]
    selection: Selection
    volume: tuple[int, bool]
    zone: Zone
    presets: CanonicalElement
    preset_id: int | None
    captured_at: datetime

    @classmethod
    def parse(
        cls, raw: dict[str, str], identity: str, *,
        allow_pending: bool = False, require_settled_volume: bool = False,
    ) -> RadioSnapshot:
        roots = {path: snapshot_root(raw[path], tag, identity) for path, tag in PATHS.items()}
        selection = Selection.read(raw["/now_playing"], identity, allow_pending=allow_pending)
        if not selection.play_status:
            raise ValueError("playback state unknown")
        preset_id = _matching_preset(roots["/presets"], selection)
        level = roots["/volume"]
        volume = read_actual_volume(level, require_settled=require_settled_volume), read_actual_mute(level)
        return cls(
            dict(raw), selection, volume, Zone.parse(raw["/getZone"], device_id=identity),
            canonical_element(roots["/presets"]), preset_id, utc_now(),
        )

    def same_state(self, other: RadioSnapshot) -> bool:
        # Track text/artwork can advance; content/state/actual volume and mute,
        # zone and stored presets may not silently diverge.
        return (self.selection, self.volume, self.zone, self.presets) == (
            other.selection, other.volume, other.zone, other.presets)

    def summary(self, device_id: str) -> dict[str, object]:
        root = snapshot_root(self.raw["/now_playing"], "nowPlaying", device_id)
        content = root.find("ContentItem")
        return {
            "device_id": device_id,
            "source": self.selection.source,
            "play_status": self.selection.play_status,
            "content_item": dict(content.attrib) if content is not None else {},
            "volume": self.volume[0],
            "muted": self.volume[1],
            "confirmed_playing": self.selection.play_status == "PLAY_STATE",
            "standby": self.selection.source == "STANDBY",
            "preset_id": self.preset_id,
            "zone_active": not self.zone.standalone(device_id),
            "zone_master_id": self.zone.master,
            "zone_xml": self.raw["/getZone"][:2048],
            "reachable": True,
            "captured_at": self.captured_at.isoformat(),
            "stream_url": self.selection.location,
            "station_name": "",
            "station_id": None,
            "now_playing": {child.tag: (child.text or "").strip() for child in root if child.text},
        }


async def finish_ceiling_snapshot(
    raw: dict[str, str], device: Device, client: SnapshotReader, unchanged: Callable[[], None],
) -> None:
    """Keep the freshest observations next to dispatch, not before catalogue I/O.

    HTTP cannot lock out physical controls. Sample volume last and refuse a
    pending ramp even if its intermediate value would fit the limit.
    """
    unchanged()
    info = await client.get_xml("/info")
    snapshot_root(info, "info", device.device_id)
    verify_settings_identity(device, info)
    raw["/info"] = info
    unchanged()
    raw["/getZone"] = await client.get_xml("/getZone")
    unchanged()
    raw["/volume"] = await client.get_xml("/volume")
    unchanged()
    root = snapshot_root(raw["/volume"], "volume", device.device_id)
    read_actual_volume(root, require_settled=True)
