"""One bounded, explicitly requested read per room. Never discover peers from XML."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
import re
from typing import Literal
from xml.etree.ElementTree import ParseError

import httpx
from typing_extensions import TypedDict

from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.firmware_lab import Reader as Reader
from basswiesn.app.services.firmware_lab import player_selection
from basswiesn.app.services.firmware_media import _SOURCES
from basswiesn.app.services.protected_devices import is_device_access_protected
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.zone_changes import Zone

_Topology = Literal["CONSISTENT", "STANDALONE", "DIVERGED", "INCOMPLETE"]
_Playback = Literal["PLAYING", "BUFFERING", "IDLE", "MIXED", "UNKNOWN"]
_Issue = Literal[
    "READ_FAILED", "IDENTITY_MISMATCH", "INVALID_ZONE", "INVALID_PLAYBACK",
    "OUTSIDE_SELECTION", "ADDRESS_MISMATCH", "MASTER_MISMATCH", "MEMBERSHIP_MISMATCH",
]


class RoomObservation(TypedDict):
    device_id: str
    role: Literal["MASTER", "MEMBER", "STANDALONE", "UNKNOWN"]
    master_device_id: str | None
    source: str | None
    play_status: str | None
    issues: list[_Issue]


class ZoneObservation(TypedDict):
    topology: _Topology
    master_device_id: str | None
    playback: _Playback
    acoustic_sync_verified: Literal[False]
    rooms: list[RoomObservation]


_KNOWN_SOURCES = _SOURCES | {"SPOTIFY_CONNECT", "UPNP", "STANDBY", "INVALID_SOURCE"}
_BUFFERING = {"BUFFERING", "BUFFERING_STATE"}
_IDLE = {"STOP_STATE", "PAUSE_STATE"}
_INVALID = {"INVALID_PLAY_STATUS", "INVALID_SOURCE"}
_KNOWN_STATES = _BUFFERING | _IDLE | _INVALID | {"PLAY_STATE"}


def _selection(readers: Mapping[str, Reader], addresses: Mapping[str, str] | None) -> dict[str, str]:
    if not 2 <= len(readers) <= 8 or any(
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", key) for key in readers
    ) or len({key.upper() for key in readers}) != len(readers):
        raise ValueError("INVALID_ROOM_SELECTION")
    peers: dict[str, str] = {}
    if addresses is not None:
        peers = {key.upper(): canonical_peer(ip) for key, ip in addresses.items()}
        if addresses.keys() != readers.keys() or "" in peers.values() or len(set(peers.values())) != len(readers):
            raise ValueError("INVALID_ROOM_SELECTION")
    # Check the whole selection before any room starts. SoundTouchClient
    # rechecks the live policy against its pinned target on every GET.
    if any(is_device_access_protected(peers.get(key.upper()), key) for key in readers):
        raise ValueError("DEVICE_ACCESS_DENIED")
    return peers


def _zone(xml: str, identity: str) -> Zone:
    if len(xml.encode()) > 65536:
        raise ValueError("INVALID_ZONE")
    root = parse_xml(xml)
    if root.get("deviceID", identity).strip().upper() != identity.upper():
        raise IdentityMismatch("IDENTITY_MISMATCH")
    # Zone.parse normalizes the master and rejects duplicate members. An
    # unknown structure must not be interpreted as an empty standalone zone.
    if (root.text or "").strip() or any(
        child.tag != "member" or len(child) or (child.tail or "").strip() for child in root
    ):
        raise ValueError("INVALID_ZONE")
    return Zone.parse(xml, device_id=identity)


def _playback(xml: str, identity: str) -> Selection:
    # Unlike /getZone, the live player report normally carries an identity.
    selection, _ = player_selection(xml, identity)
    if (selection.source not in _KNOWN_SOURCES or selection.play_status not in _KNOWN_STATES
            or selection.source == "INVALID_SOURCE" and selection.play_status == "PLAY_STATE"):
        raise ValueError("INVALID_PLAYBACK")
    return selection


def _empty(identity: str) -> RoomObservation:
    return {"device_id": identity, "role": "UNKNOWN", "master_device_id": None,
            "source": None, "play_status": None, "issues": []}


async def _observe(identity: str, reader: Reader) -> tuple[RoomObservation, Zone | None]:
    room = _empty(identity)
    try:
        bound_xml(await reader.get_xml("/info"), identity, "info")
        zone_xml = await reader.get_xml("/getZone")
        try:
            zone = _zone(zone_xml, identity)
        except IdentityMismatch:
            raise
        except (ValueError, LookupError, ParseError):
            room["issues"].append("INVALID_ZONE")
            zone = None
        try:
            playing = _playback(await reader.get_xml("/now_playing"), identity)
            room["source"], room["play_status"] = playing.source, playing.play_status
        except (OSError, httpx.HTTPError):
            # A failed player endpoint is not a failed topology read.
            # Keep the latter only if /info still confirms this room.
            room["issues"].append("READ_FAILED")
        except (ValueError, LookupError, ParseError) as error:
            if isinstance(error, IdentityMismatch) or str(error) == "IDENTITY_MISMATCH":
                raise
            room["issues"].append("INVALID_PLAYBACK")
        # A missing or changed final identity invalidates the entire room,
        # especially a /getZone response with no deviceID of its own.
        bound_xml(await reader.get_xml("/info"), identity, "info")
        return room, zone
    except Exception as error:
        # Never expose radio XML, URLs, account data or transport errors.
        # Task cancellation is not a failed read and propagates normally.
        room = _empty(identity)
        mismatch = isinstance(error, IdentityMismatch) or str(error) == "IDENTITY_MISMATCH"
        room["issues"].append("IDENTITY_MISMATCH" if mismatch else "READ_FAILED")
        return room, None


def _role(room: RoomObservation, zone: Zone, names: dict[str, str], peers: dict[str, str]) -> None:
    identity = room["device_id"].upper()
    if zone.standalone(identity):
        room["role"] = "STANDALONE"
    else:
        room["role"] = "MASTER" if zone.master == identity else "MEMBER"
        room["master_device_id"] = names.get(zone.master)
    members = dict(zone.members)
    if (zone.master and zone.master not in names) or members.keys() - names.keys():
        room["issues"].append("OUTSIDE_SELECTION")
    if any(ip and key in peers and canonical_peer(ip) != peers[key] for key, ip in zone.members):
        room["issues"].append("ADDRESS_MISMATCH")
    # A member can legitimately report just the master. Only the master
    # is authoritative for the complete list, which can include itself.
    if room["role"] == "MASTER" and names.keys() - {identity} - members.keys():
        room["issues"].append("MEMBERSHIP_MISMATCH")


def _topology(rooms: list[RoomObservation]) -> tuple[_Topology, str | None]:
    visible = [room for room in rooms if room["role"] != "UNKNOWN"]
    if any("OUTSIDE_SELECTION" in room["issues"] for room in visible):
        return "INCOMPLETE", None
    leaders = {room["master_device_id"] for room in visible}
    if len(leaders) > 1:
        for room in visible:
            room["issues"].append("MASTER_MISMATCH")
        return "DIVERGED", None
    if any("ADDRESS_MISMATCH" in room["issues"] or "MEMBERSHIP_MISMATCH" in room["issues"]
           for room in visible):
        return "DIVERGED", None
    if len(visible) != len(rooms):
        return "INCOMPLETE", None
    leader = leaders.pop()
    return ("CONSISTENT", leader) if leader else ("STANDALONE", None)


def _state(rooms: list[RoomObservation]) -> _Playback:
    states = {room["play_status"] for room in rooms}
    if None in states or states & _INVALID or any(room["source"] == "INVALID_SOURCE" for room in rooms):
        return "UNKNOWN"
    if states & _BUFFERING:
        return "BUFFERING"
    if states == {"PLAY_STATE"}:
        return "PLAYING" if len({room["source"] for room in rooms}) == 1 else "MIXED"
    if states <= _IDLE:
        return "IDLE"
    return "MIXED"


async def observe_zone(
    readers: Mapping[str, Reader], *, addresses: Mapping[str, str] | None = None,
) -> ZoneObservation:
    """Compare selected reports, not speaker timing or actual audible output."""
    peers = _selection(readers, addresses)
    names = {identity.upper(): identity for identity in readers}
    # Bound the snapshot as a whole; serialize each room's identity fence.
    # Sibling reads must not survive cancellation or outlive the router lock.
    async with asyncio.timeout(12), asyncio.TaskGroup() as group:
        tasks = [group.create_task(_observe(key, reader)) for key, reader in readers.items()]
    rooms = []
    for task in tasks:
        room, zone = task.result()
        if zone is not None:
            _role(room, zone, names, peers)
        rooms.append(room)
    topology, master = _topology(rooms)
    return {"topology": topology, "master_device_id": master, "playback": _state(rooms),
            "acoustic_sync_verified": False, "rooms": rooms}
