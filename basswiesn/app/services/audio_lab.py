"""On-demand, non-mutating checks for native audio. No URLs or speaker commands from a client."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hmac
import json
import secrets
from typing import Literal
from xml.etree.ElementTree import Element

from pydantic import BaseModel

from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.firmware_lab import Reader, bound_observation, player_selection
from basswiesn.app.services.radio_intelligence import diagnostic_facts, volume_readings
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.setup_rebuild.profiles.base import DeviceFacts
from basswiesn.app.services.setup_rebuild.profiles.detection import detect_profile
from basswiesn.app.services.zone_changes import Zone, require_selected_scope

# An opaque comparison within the current process. Neither a playback URL
# nor an account ID belongs in the response. A restart invalidates comparisons.
_COMPARISON_KEY = secrets.token_bytes(32)
_BUILD = "27.0.6.46330.5043500"


class Observation(BaseModel):
    model: str
    native_profile: bool
    stereo_capable: bool | None = None
    group_routes: bool = False
    channel: Literal["LEFT", "RIGHT", "NORMAL"] | None = None
    pair_channel: Literal["LEFT", "RIGHT"] | None = None
    standalone: bool
    notification_route: bool = False
    volume: int | None = None
    muted: bool | None = None
    selection: str | None = None
    player: Literal["PLAYING", "PAUSED", "STOPPED", "STANDBY", "BUFFERING", "UNKNOWN"] = "UNKNOWN"


class AudioReport(BaseModel):
    status: Literal["NATIVE_UNCONFIRMED", "NOT_ADVERTISED", "ST10_CANDIDATES", "ACTIVE_ZONE",
                    "ROLE_CONFLICT", "ZONE_ROLES", "GROUP_MATCH", "GROUP_SWAPPED",
                    "NOTICE_CANDIDATE", "NOTICE_UNCONFIRMED", "NOTICE_GROUP", "NOTICE_MUTED"]
    rooms: list[Observation]
    device_write_available: Literal[False] = False
    acoustic_tested: Literal[False] = False


@dataclass(frozen=True)
class Group:
    identifier: str
    master: str
    left: str
    right: str


@dataclass(frozen=True)
class Snapshot:
    room: Observation
    zone: Zone
    group: Group | None = None
    roles: tuple[tuple[str, str], ...] = ()


def _rhino(facts: DeviceFacts) -> bool:
    return (facts.model == "SoundTouch 10" and facts.variant == "rhino" and facts.platform == "sm2"
            and facts.product_id.upper() in {"0939", "0X0939"} and facts.firmware.partition(" ")[0] == _BUILD)


def _one(root: Element, field: str) -> str:
    fields = root.findall(field)
    if len(fields) != 1 or len(fields[0]) or len(fields[0].text or "") > 128:
        return ""
    return (fields[0].text or "").strip()


def _group_root(xml: str, identity: str) -> Element | None:
    if len(xml.encode()) > 65536:
        raise ValueError("GROUP_TOO_LARGE")
    root = parse_xml(xml)
    if root.tag != "group" or root.get("deviceID", identity).upper() != identity.upper():
        raise ValueError("INVALID_GROUP")
    # A connection in progress can have a status but no id or members yet.
    # Only an explicitly empty document is a negative observation.
    if not len(root) and not (root.text or "").strip() and not set(root.attrib) - {"deviceID"}:
        return None
    return root


def group_readback(xml: str, identity: str, targets: dict[str, str]) -> Group | None:
    """An ID and matching roles on both devices matter; GROUP_OK_MARGE_ONLY is insufficient."""
    root = _group_root(xml, identity)
    if root is None:
        return None
    identifier = root.get("id", "").strip()
    master = _one(root, "masterDeviceId").upper()
    if (not identifier or len(identifier) > 128 or master not in targets or _one(root, "status") != "GROUP_OK"
            or len(root.findall("roles")) != 1 or len(root.findall("roles/groupRole")) != 2):
        raise ValueError("INCOMPLETE_GROUP")
    members = {}
    for member in root.findall("roles/groupRole"):
        room = _one(member, "deviceId").upper()
        role = _one(member, "role")
        if (room not in targets or role not in {"LEFT", "RIGHT"} or role in members
                or member.findall("ipAddress") and canonical_peer(_one(member, "ipAddress")) != targets[room]):
            raise ValueError("GROUP_MISMATCH")
        members[role] = room
    if set(members.values()) != targets.keys():
        raise ValueError("GROUP_MISMATCH")
    return Group(identifier, master, members["LEFT"], members["RIGHT"])


def _compare_key(identity: str, *parts: str) -> str:
    data = json.dumps([identity, *parts], separators=(",", ":")).encode()
    return hmac.digest(_COMPARISON_KEY, data, "sha256").hex()


async def _notice(client: Reader, identity: str, room: Observation) -> None:
    # Take readings on both sides of the volume sample. A station switch is
    # not a usable baseline, even if both sources are INTERNET_RADIO.
    previous, first = player_selection(await client.get_xml("/now_playing"), identity)
    volume = bound_observation(await client.get_xml("/volume"), identity, "volume")
    readings = volume_readings(volume)
    current, last = player_selection(await client.get_xml("/now_playing"), identity)
    if (previous != current or first.get("sourceAccount") != last.get("sourceAccount")
            or any(r.topic == "volumeChanging" for r in readings)):
        return
    room.volume = int(readings[0].values["volume"])
    room.muted = readings[0].values["mute"] is True
    if current.source == "STANDBY" and current.play_status == "STOP_STATE":
        room.player = "STANDBY"
    elif current.location and current.source not in ("", "INVALID_SOURCE", "STANDBY"):
        if current.play_status == "PLAY_STATE":
            room.player = "PLAYING"
        elif current.play_status == "PAUSE_STATE":
            room.player = "PAUSED"
        elif current.play_status == "STOP_STATE":
            room.player = "STOPPED"
        elif current.play_status in {"BUFFERING", "BUFFERING_STATE"}:
            room.player = "BUFFERING"
    if room.player != "UNKNOWN":
        room.selection = _compare_key(identity, current.source, current.source_account,
                                      current.location, last.get("sourceAccount", ""))


async def sample(client: Reader, identity: str, targets: dict[str, str], *, stereo: bool) -> Snapshot:
    info = bound_xml(await client.get_xml("/info"), identity, "info")
    facts = diagnostic_facts(info)
    urls = bound_xml(await client.get_xml("/supportedURLs"), identity, "supportedURLs")
    routes = Counter(u.get("location") for u in urls.findall("URL"))
    zone_xml = await client.get_xml("/getZone")
    if len(zone_xml.encode()) > 65536:
        raise ValueError("ZONE_TOO_LARGE")
    zone = Zone.parse(zone_xml, device_id=identity)
    root = parse_xml(zone_xml)
    if (root.text or "").strip() or any(
        c.tag != "member" or len(c) or (c.tail or "").strip() for c in root
    ):
        raise ValueError("INVALID_ZONE")
    eligible = _rhino(facts)
    # The Portable AP flag alone does not establish a stereo or notice profile.
    room = Observation(model=facts.model or "—", standalone=zone.standalone(identity), native_profile=eligible)
    group = None
    roles: list[tuple[str, str]] = []
    if stereo:
        require_selected_scope(zone, targets)
        caps = bound_xml(await client.get_xml("/capabilities"), identity, "capabilities")
        room.stereo_capable = {"true": True, "false": False}.get(_one(caps, "lrStereoCapable"))
        room.group_routes = all(routes[p] == 1 for p in ("/getGroup", "/addGroup", "/removeGroup"))
        for member in root.findall("member"):
            member_id = (member.text or "").strip().upper()
            role = member.get("role")
            if role is not None:
                if role not in {"LEFT", "RIGHT", "NORMAL"}:
                    raise ValueError("INVALID_ROLE")
                roles.append((member_id, role))
            if member_id == identity.upper():
                if role == "LEFT":
                    room.channel = "LEFT"
                elif role == "RIGHT":
                    room.channel = "RIGHT"
                elif role == "NORMAL":
                    room.channel = "NORMAL"
        # /getGroup can hang on an unpaired Portable. Never poll it or
        # follow a peer mentioned by the device.
        if eligible and room.stereo_capable and routes["/getGroup"] == 1:
            group = group_readback(await client.get_xml("/getGroup"), identity, targets)
            if group:
                room.pair_channel = "LEFT" if group.left == identity.upper() else "RIGHT"
    else:
        # A persistent stereo group and a temporary zone are independent.
        # Never follow a peer's identity or address for a single-room read.
        if eligible and room.standalone and routes["/getGroup"] == 1:
            group_root = _group_root(await client.get_xml("/getGroup"), identity)
            if group_root is not None:
                if _one(group_root, "status") != "GROUP_OK" or not group_root.get("id", "").strip():
                    raise ValueError("GROUP_UNCERTAIN")
                room.standalone = False
        room.native_profile = (eligible and routes["/getGroup"] == 1) or (
            facts.model in {"SoundTouch 20", "SoundTouch 30"} and detect_profile(facts).profile is not None
        )
        room.notification_route = routes["/playNotification"] == 1
        await _notice(client, identity, room)
    if diagnostic_facts(bound_xml(await client.get_xml("/info"), identity, "info")) != facts:
        raise ValueError("PROFILE_CHANGED")
    return Snapshot(room, zone, group, tuple(sorted(roles)))


def report(samples: list[Snapshot], identities: list[str]) -> AudioReport:
    rooms = [s.room for s in samples]
    if len(rooms) == 1:
        room = rooms[0]
        if not room.standalone:
            return AudioReport(status="NOTICE_GROUP", rooms=rooms)
        if room.muted or room.volume == 0:
            return AudioReport(status="NOTICE_MUTED", rooms=rooms)
        enough = (room.notification_route and room.native_profile and room.selection and room.volume is not None
                  and room.player in {"PLAYING", "PAUSED", "STANDBY", "STOPPED"})
        return AudioReport(status="NOTICE_CANDIDATE" if enough else "NOTICE_UNCONFIRMED", rooms=rooms)
    a, b = samples
    channels = [r.channel for r in rooms]
    # One speaker can describe its own role correctly but report a stale
    # or contradictory role for its peer. Never combine such snapshots.
    has_roles = any(role in {"LEFT", "RIGHT"} for s in samples for _, role in s.roles)
    if has_roles or a.group or b.group:
        if a.zone.master != b.zone.master or a.roles != b.roles or (
            a.zone.master and any({key for key, _ in s.zone.members} != set(identities) for s in samples)
        ):
            return AudioReport(status="ROLE_CONFLICT", rooms=rooms)
    if a.group or b.group:
        if not a.group or a.group != b.group:
            return AudioReport(status="ROLE_CONFLICT", rooms=rooms)
        expected = [a.group.left, a.group.right]
        for s, identity in zip(samples, identities, strict=True):
            role = "LEFT" if identity == expected[0] else "RIGHT"
            if s.room.channel and s.room.channel != role or not s.room.standalone and s.zone.master != a.group.master:
                return AudioReport(status="ROLE_CONFLICT", rooms=rooms)
        return AudioReport(status="GROUP_MATCH" if expected == identities else "GROUP_SWAPPED", rooms=rooms)
    if has_roles:
        roles = set(channels) == {"LEFT", "RIGHT"} and a.zone.master == b.zone.master and bool(a.zone.master)
        return AudioReport(status="ZONE_ROLES" if roles else "ROLE_CONFLICT", rooms=rooms)
    if any(r.stereo_capable is False for r in rooms):
        return AudioReport(status="NOT_ADVERTISED", rooms=rooms)
    if not all(r.standalone for r in rooms):
        return AudioReport(status="ACTIVE_ZONE", rooms=rooms)
    eligible = all(r.native_profile and r.stereo_capable and r.group_routes for r in rooms)
    return AudioReport(status="ST10_CANDIDATES" if eligible else "NATIVE_UNCONFIRMED", rooms=rooms)
