"""Compare a saved room selection against a complete, explicitly requested read.

A firmware member may name its coordinator without listing all peers. Only the
coordinator's list plus every room's own answer can establish the topology.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Literal
from xml.etree import ElementTree as ET

from pydantic import BaseModel

from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.zone_changes import Zone, ZoneChangeError, require_selected_scope

Failure = Literal["UNAVAILABLE", "INVALID", "IDENTITY_MISMATCH"]
Role = Literal["STANDALONE", "COORDINATOR", "MEMBER", "FOREIGN", "DISAGREES"] | Failure
State = Literal["MATCHED", "SEPARATE", "PARTIAL", "CONFLICT", "INCONSISTENT", "UNKNOWN"]


class RoomReading(BaseModel):
    device_id: str
    role: Role


class Topology(BaseModel):
    state: State
    rooms: list[RoomReading]
    observed_revision: str | None


@dataclass(frozen=True)
class RejoinApproval:
    current: Callable[[], bool]
    observed_revision: str

    def matches(self, master: str, targets: Mapping[str, str], readings: Mapping[str, str]) -> bool:
        return compare(master, targets, readings).observed_revision == self.observed_revision


def _parsed_zone(xml: str, identity: str) -> Zone:
    # Unrecognized children cannot silently become an empty <zone/> and
    # therefore permission to regroup an apparently standalone device.
    root = parse_xml(xml)
    if set(root.attrib) - {"master", "deviceID", "senderIPAddress", "senderIsMaster"}:
        raise ValueError("unrecognized zone fields")
    if (root.text or "").strip() or any(
        item.tag != "member" or len(item) or (item.tail or "").strip() or set(item.attrib) - {"ipaddress"}
        for item in root
    ):
        raise ValueError("unrecognized zone content")
    return Zone.from_root(root, device_id=identity)


def checked_addresses(targets: Mapping[str, str]) -> dict[str, str]:
    addresses = {key.upper(): canonical_peer(ip) for key, ip in targets.items()}
    if (
        len(targets) < 2
        or len(addresses) != len(targets)
        or not all(addresses.values())
        or len(set(addresses.values())) != len(targets)
    ):
        raise ValueError("ambiguous device selection")
    return addresses


def compare(
    master: str,
    targets: Mapping[str, str],
    readings: Mapping[str, str],
    failures: Mapping[str, Failure] | None = None,
) -> Topology:
    coordinator = master.upper()
    roles: dict[str, Role] = {}
    zones: dict[str, Zone] = {}
    checked_addresses(targets)
    if master not in targets:
        raise ValueError("missing coordinator")

    def result(state: State) -> Topology:
        revision = None
        if state in {"SEPARATE", "PARTIAL"}:
            # The browser only carries an expected previous state, never
            # authority. Device identity and ownership are checked separately.
            facts = sorted((key, ip, zones[key].master, zones[key].members) for key, ip in targets.items())
            revision = sha256(json.dumps([master, facts]).encode()).hexdigest()
        return Topology(
            state=state,
            rooms=[RoomReading(device_id=key, role=roles[key]) for key in targets],
            observed_revision=revision,
        )

    for identity in targets:
        if identity not in readings:
            roles[identity] = failures.get(identity, "UNAVAILABLE") if failures else "UNAVAILABLE"
            continue
        try:
            zone = _parsed_zone(readings[identity], identity)
            require_selected_scope(zone, targets)
        except ZoneChangeError:
            roles[identity] = "FOREIGN"
            continue
        except (ValueError, ET.ParseError):
            roles[identity] = "INVALID"
            continue
        zones[identity] = zone
        if zone.standalone(identity):
            roles[identity] = "STANDALONE"
        elif zone.master != coordinator:
            roles[identity] = "FOREIGN"
        else:
            roles[identity] = "COORDINATOR" if identity == master else "MEMBER"

    if "FOREIGN" in roles.values():
        return result("CONFLICT")
    if len(zones) != len(targets):
        return result("UNKNOWN")

    joined = {member for member, _ in zones[master].members} - {coordinator}
    for identity, zone in zones.items():
        if identity == master:
            continue
        claims_membership = roles[identity] == "MEMBER"
        reported_peers = {member for member, _ in zone.members} - {coordinator}
        if claims_membership != (identity.upper() in joined) or (
            claims_membership and not reported_peers.issubset(joined)
        ):
            roles[identity] = "DISAGREES"
    if "DISAGREES" in roles.values():
        return result("INCONSISTENT")
    if not joined:
        return result("SEPARATE")
    return result("MATCHED" if len(joined) == len(targets) - 1 else "PARTIAL")
