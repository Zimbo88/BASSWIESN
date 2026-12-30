"""Short LAB interruptions of a single, identified local station only.

The caller owns every participant via device_transaction, including while
its audio is running. An unrelated source or level change ends ownership:
we must not "restore" across another controller's selection.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.orm import Session

from basswiesn.app.core.device_ingress import cached_device_peer
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Device, Station
from basswiesn.app.services.lab_media_guard import quiet_level_allowed
from basswiesn.app.services.write_guard import enforce_ip_write_guard
from basswiesn.app.services.announcements import _validate_target
from basswiesn.app.services.device_settings_writer import ClientFactory, XmlClient, verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.direct_selection import Selection, SelectionError, select_direct
from basswiesn.app.services.firmware_lab import bound_observation, player_selection
from basswiesn.app.services.orion import ORION_STATION_PATH, _orion_base_url, decode_orion_data
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.room_transfer_preview import station_location_matches
from basswiesn.app.services.settings_contract import read_actual_mute, read_actual_volume
from basswiesn.app.services.xml import content_item_xml
from basswiesn.app.services.zone_changes import Zone


@dataclass(frozen=True)
class Baseline:
    selection: Selection
    volume: int
    station_id: int
    xml: str
    origin: str
    profile: str
    target: tuple[str, str, str, str, str]


def _descriptor(location: str, origin: str) -> dict[str, str]:
    if not location.startswith(f"{origin}{ORION_STATION_PATH}?data="):
        raise ValueError("LOCAL_STATION_REQUIRED")
    url = urlsplit(location)
    if url.fragment or not url.query or len(location) > 16384:
        raise ValueError("INVALID_LOCATION")
    data = decode_orion_data(parse_qs(url.query, strict_parsing=True, max_num_fields=1)["data"][0])
    if not data.keys() <= {"name", "streamUrl", "imageUrl", "streamUrlResolved", "streamFormat", "streamMime",
                           "compatibilityWarning", "tuneinId"} or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("UNSUPPORTED_STATION")
    return data


def _restore_item(db: Session, selection: Selection, origin: str) -> tuple[int, str]:
    # Never replay an arbitrary ContentItem supplied by a device. Pin the
    # local provider and reconstruct the item from the human-owned catalogue.
    data = _descriptor(selection.location, origin)
    rows = db.query(Station).filter_by(name=data["name"], provider="LOCAL_INTERNET_RADIO",
                                      internal=False, lab_only=False).limit(2).all()
    if (len(rows) != 1 or not station_location_matches(selection.location, rows[0])
            or data.get("imageUrl", "") not in ("", rows[0].image_url)
            or data.get("tuneinId", "") not in ("", rows[0].provider_station_id)):
        raise ValueError("STATION_CHANGED")
    return rows[0].id, content_item_xml(rows[0], selection.location, include_container_art=False)


class SessionRadio:
    def __init__(self, db: Session, device: Device, factory: ClientFactory,
                 guard: Callable[[Session, Device], None]) -> None:
        self.db = db
        self.device = device
        self.factory = factory
        self.extra_guard = guard
        self.target = device_fingerprint(device)
        self.backups: list[str] = []
        self._client: XmlClient | None = None

    def _guard(self, db: Session, device: Device) -> None:
        db.expire_all()
        require_lab(db)
        if device_fingerprint(device) != self.target:
            raise ValueError("ROOM_CHANGED")
        _validate_target(db, device.device_id)
        enforce_ip_write_guard(db, device)
        if cached_device_peer(device.device_id) != device.ip_address or load_playback_safety_gate(db, device.device_id):
            raise ValueError("ROOM_BUSY")
        self.extra_guard(db, device)

    def _transport(self) -> XmlClient:
        self._guard(self.db, self.device)
        if self._client is None:
            self._client = self.factory(self.target[1], device_id=self.target[0],
                                        request_purpose="lab_interruption", trigger="manual")
        return self._client

    async def _state(self, *, allow_buffer: bool = False) -> tuple[Selection, int, str]:
        identity = self.target[0]
        client = self._transport()
        profile = verify_settings_identity(self.device, await client.get_xml("/info"))
        zone_xml = await client.get_xml("/getZone")
        if len(zone_xml.encode()) > 65536:
            raise ValueError("SOLO_RADIO_REQUIRED")
        root = parse_xml(zone_xml)
        if (not Zone.parse(zone_xml, device_id=identity).standalone(identity)
                or (root.text or "").strip() or any(
                    m.tag != "member" or len(m) or (m.tail or "").strip()
                    or m.get("role", "NORMAL") != "NORMAL" or m.get("ipaddress", self.target[1]) != self.target[1]
                    for m in root)):
            raise ValueError("SOLO_RADIO_REQUIRED")
        player, node = player_selection(await client.get_xml("/now_playing"), identity)
        if (player.source != "LOCAL_INTERNET_RADIO" or player.source_account or node.get("sourceAccount")
                or not player.location or not (player.play_status == "PLAY_STATE" or
                (allow_buffer and player.play_status in {"BUFFERING", "BUFFERING_STATE"}))):
            raise ValueError("LOCAL_STATION_REQUIRED")
        level = bound_observation(await client.get_xml("/volume"), identity, "volume")
        volume = read_actual_volume(level, require_settled=True)
        self._guard(self.db, self.device)
        if not quiet_level_allowed(self.db, volume, read_actual_mute(level)):
            raise ValueError("QUIET_VOLUME_REQUIRED")
        return player, volume, profile

    async def baseline(self) -> Baseline:
        selection, volume, profile = await self._state()
        identity = self.target[0]
        directory = bound_observation(await self._transport().get_xml("/supportedURLs"), identity, "supportedURLs")
        if sum(u.get("location") == "/select" for u in directory.findall("URL")) != 1:
            raise ValueError("SELECT_UNCONFIRMED")
        origin = _orion_base_url(self.db)
        station_id, xml = _restore_item(self.db, selection, origin)
        before = Baseline(selection, volume, station_id, xml, origin, profile, self.target)
        await self.verify(before, selection)
        return before

    async def _read(self, before: Baseline, *, allow_buffer: bool) -> Selection:
        if self.target != before.target:
            raise ValueError("ROOM_CHANGED")
        selection, volume, profile = await self._state(allow_buffer=allow_buffer)
        if ((volume, profile) != (before.volume, before.profile)
                or _orion_base_url(self.db) != before.origin
                or _restore_item(self.db, before.selection, before.origin) != (before.station_id, before.xml)):
            raise ValueError("STATE_CHANGED")
        return selection

    async def current(self, before: Baseline) -> Selection:
        return await self._read(before, allow_buffer=False)

    async def verify(self, before: Baseline, expected: Selection) -> None:
        if await self.current(before) != expected:
            raise ValueError("SOURCE_CHANGED")

    async def switch(self, before: Baseline, expected: Selection, xml: str) -> Selection:
        item = parse_xml(xml)
        desired = Selection.content(item)
        _descriptor(desired.location, before.origin)
        if (desired.same_content(expected) or (expected != before.selection and xml != before.xml)
                or expected.play_status != "PLAY_STATE"):
            raise ValueError("UNEXPECTED_SWITCH")
        await self.verify(before, expected)
        dispatch = _Dispatch(self, before, expected, xml)
        try:
            result = await select_direct(self.db, self.device, xml, client_factory=dispatch,
                                         guard=self._guard, expected_previous=asdict(expected))
        except SelectionError as err:
            if err.result.get("backup_ref"):
                self.backups.append(err.result["backup_ref"])
            raise
        self.backups.append(result["backup_ref"])
        # A receiver may be filling its buffer. Observe only, never replay a
        # lost /select or infer ownership from a response status.
        for attempt in range(13):
            if attempt:
                await asyncio.sleep(0.5)
            observed = await self._read(before, allow_buffer=True)
            if not observed.same_content(desired) or not dispatch.sent:
                raise ValueError("SOURCE_CHANGED")
            if observed.play_status == "PLAY_STATE":
                return observed
        raise ValueError("PLAYBACK_UNCONFIRMED")


class _Dispatch:
    """Close the gap between the service precheck and select_direct's own START.

    The inner transaction verifies its own volume never changes. We also
    require that volume to be the exact original *session* level.
    """

    def __init__(self, owner: SessionRadio, before: Baseline, expected: Selection, xml: str) -> None:
        self.owner = owner
        self.before = before
        self.expected = expected
        self.xml = xml
        self.sent = False

    def __call__(self, ip_address: str, *, device_id: str, request_purpose: str, trigger: str) -> XmlClient:
        if (device_id, ip_address) != self.owner.target[:2]:
            raise ValueError("ROOM_CHANGED")
        return self

    async def get_xml(self, path: str) -> str:
        return await self.owner._transport().get_xml(path)

    async def post_xml(self, path: str, xml: str) -> str:
        if self.sent or path != "/select" or xml != self.xml:
            raise ValueError("UNEXPECTED_COMMAND")
        await self.owner.verify(self.before, self.expected)
        client = self.owner._transport()
        self.sent = True
        return await client.post_xml(path, xml)
