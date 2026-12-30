"""Single source of zone request, member, and volume policy for UI and timers.

Preparing a plan only reads local state. Even a full plan is not authorization
to write: the creation transaction checks every participant again on dispatch.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree as ET

from basswiesn.app.core import rejections as reject
from sqlalchemy.orm import Session

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.core.room_ids import split_csv as split_csv
from basswiesn.app.models import Device, Station
from basswiesn.app.services.protected_devices import is_protected_device, require_unprotected_device
from basswiesn.app.services.room_favorites import check_group
from basswiesn.app.services.room_topology import RejoinApproval
from basswiesn.app.services.write_guard import memory_check_plan, require_memory_checked
from basswiesn.app.services.zone_changes import Zone


def preserve_volumes(payload: dict[str, Any]) -> bool:
    """An omitted volume policy must not turn grouping into a volume write.

    Keep explicit legacy common-volume requests compatible. The UI sends its
    chosen preserve flag, so its inactive volume field cannot override it.
    Existing saved scenes retain their previously selected policy.
    """
    for key in ("preserve_volumes", "no_volume_change", "set_start_volumes"):
        if key in payload and type(payload[key]) is not bool:
            raise reject.InvalidInput(f"{key} must be boolean")
    if payload.get("preserve_volumes") or payload.get("no_volume_change"):
        return True
    if "preserve_volumes" in payload or "no_volume_change" in payload:
        return False
    return not payload.get("set_start_volumes", False) and payload.get("volume") in (None, "")


def require_supported_volume_contract(payload: dict[str, Any]) -> None:
    # Joining a zone can restore a firmware-owned source volume after the
    # preflight. No-volume-writes is not a hard maximum. Never silently discard
    # an explicitly requested safety cap until a muted transition is qualified.
    if payload.get("safe_volume") is not None:
        raise reject.StateConflict({
            "code": "ZONE_SAFE_VOLUME_NOT_ESTABLISHED", "status": "BLOCKED",
            "command_sent": False, "automatic_retry": False,
            "message": "A fixed safe volume during zone creation is not established; no radio command was sent.",
        })


def zone_payload(master: Device, members: list[Device]) -> str:
    root = ET.Element("zone", {"master": str(master.device_id)})
    for member in members:
        if member.device_id == master.device_id:
            continue
        node = ET.SubElement(root, "member", {"ipaddress": str(member.ip_address)})
        node.text = str(member.device_id)
    return ET.tostring(root, encoding="unicode", short_empty_elements=True)


def zone_summary(xml: str, *, device_id: str = "") -> dict[str, Any]:
    root = parse_xml(xml)
    if device_id:
        zone = Zone.from_root(root, device_id=device_id)
        if zone.standalone(device_id):
            return {**zone.summary(device_id), "sender_ip": "", "sender_is_master": False}
    return {
        "active": bool(root.attrib.get("master")),
        "master_device_id": root.attrib.get("master", ""),
        "sender_ip": root.attrib.get("senderIPAddress", ""),
        "sender_is_master": root.attrib.get("senderIsMaster", "").lower() == "true",
        "members": [{"device_id": (node.text or "").strip(), "ip_address": node.attrib.get("ipaddress", "")} for node in root.findall("member")],
    }


def require_unprotected_devices(devices: list[Device], *, action: str) -> None:
    for device in devices:
        require_unprotected_device(device, action=action, requester="multiroom", method="POST", endpoint="/setZone")


def devices_for_ids(db: Session, device_ids: list[str]) -> list[Device]:
    ids = list(dict.fromkeys(split_csv(device_ids)))
    if not ids:
        return []
    by_id = {
        device.device_id: device
        for device in db.query(Device).filter(Device.device_id.in_(ids)).all()
    }
    return [by_id[device_id] for device_id in ids if device_id in by_id]


def known_devices_or_404(db: Session, device_ids: object, *, role: str) -> list[Device]:
    ids = list(dict.fromkeys(split_csv(device_ids)))
    devices = devices_for_ids(db, ids)
    found = {device.device_id for device in devices}
    missing = [device_id for device_id in ids if device_id not in found]
    if missing:
        raise reject.TargetNotFound({
                "error": "unknown multiroom devices",
                "role": role,
                "missing_device_ids": missing,
            },
        )
    return devices


def members_or_404(db: Session, member_ids: object, master: Device) -> list[Device]:
    ids = list(dict.fromkeys(split_csv(member_ids)))
    if master.device_id in ids:
        raise reject.InvalidInput({
                "error": "master cannot also be requested as a member",
                "master_device_id": master.device_id,
            },
        )
    return known_devices_or_404(db, ids, role="member")


def zone_integer(value: object, field: str, minimum: int, maximum: int) -> int:
    # Existing form submissions carry decimal station IDs as strings. Do not
    # treat true as button 1 or silently round a fractional volume.
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    if type(value) is not int:
        raise reject.InvalidInput(f"{field} must be an integer")
    if not minimum <= value <= maximum:
        raise reject.InvalidInput(f"{field} must be {minimum}..{maximum}")
    return value


def _zone_playback(db: Session, payload: dict[str, object]) -> tuple[int, int | None, int | None]:
    """Reject invalid selections before a preview probe or any zone mutation.

    This DB lookup does not replace the live scenario-revision and station
    checks at selection time: the catalogue can change during zone creation.
    """
    for key in ("dry_run", "memory_checked", "read_volumes"):
        if key in payload and type(payload[key]) is not bool:
            raise reject.InvalidInput(f"{key} must be boolean")
    volume = zone_integer(payload.get("volume", 5), "volume", 0, 100)
    station = payload.get("station_id")
    if station not in (None, ""):
        station_id = zone_integer(station, "station_id", 1, (1 << 63) - 1)
        if db.get(Station, station_id) is None:
            raise reject.TargetNotFound("station not found")
        # A saved timer can carry both. Its station remains authoritative.
        return volume, station_id, None
    button = payload.get("preset_button")
    preset = zone_integer(button, "preset_button", 1, 6) if button not in (None, "") else None
    return volume, None, preset


def scene_playback(db: Session, payload: dict[str, Any]) -> tuple[int | None, int | None, bool, int | None]:
    """Validate before replacing a saved scene; never drop a requested volume policy."""
    require_supported_volume_contract(payload)
    preserve = preserve_volumes(payload)
    if payload.get("set_start_volumes"):
        raise reject.InvalidInput("individual start volumes cannot be stored in a scene")
    if payload.get("preset_button") not in (None, ""):
        raise reject.InvalidInput("preset playback cannot be stored in a scene")
    # A blank, optional form value is not a request to store the fallback.
    empty_volume = payload.get("volume") in (None, "")
    volume, station, _ = _zone_playback(db, {**payload, "volume": 5} if empty_volume else payload)
    button = payload.get("trigger_button")
    trigger = zone_integer(button, "trigger_button", 1, 6) if button not in (None, "") else None
    return station, None if empty_volume else volume, preserve, trigger


def _requested_start_volumes(payload: dict[str, Any], devices: list[Device]) -> dict[str, int]:
    if not payload.get("set_start_volumes"):
        return {}
    raw = payload.get("start_volumes")
    if not isinstance(raw, dict):
        raise reject.InvalidInput("start_volumes must be an object keyed by device id")
    expected_ids = {device.device_id for device in devices}
    supplied_ids = {str(key) for key in raw}
    if supplied_ids != expected_ids:
        raise reject.InvalidInput({"error": "start_volumes must contain exactly the selected radios", "expected": sorted(expected_ids), "received": sorted(supplied_ids)},
        )
    result: dict[str, int] = {}
    for device_id, value in raw.items():
        result[str(device_id)] = zone_integer(value, f"start volume for {device_id}", 0, 100)
    return result


@dataclass(frozen=True)
class ZoneRequest:
    master: Device
    members: list[Device]
    volume: int
    station_id: int | None
    preset_button: int | None
    preserve_volumes: bool
    start_volumes: dict[str, int]
    latency_mode: str
    xml: str
    favorite_current: RejoinApproval | None
    dry_run: bool

    @property
    def devices(self) -> list[Device]:
        return [self.master, *self.members]

    @property
    def common_volume(self) -> int | None:
        return None if self.preserve_volumes or self.start_volumes else self.volume

    def requested_state(self) -> dict[str, Any]:
        return {
            "master": self.master.device_id, "members": [item.device_id for item in self.members],
            "preserve_volumes": self.preserve_volumes, "set_start_volumes": bool(self.start_volumes),
            "start_volumes": self.start_volumes, "volume": self.common_volume, "latency_mode": self.latency_mode,
        }

    def preview(self) -> dict[str, Any]:
        protected = [device.device_id for device in self.devices if is_protected_device(device)]
        return {
            "dry_run": True, "target": self.master.ip_address, "xml": self.xml,
            "memory_check": memory_check_plan(self.master),
            "preserve_volumes": self.preserve_volumes, "set_start_volumes": bool(self.start_volumes),
            "start_volumes": self.start_volumes, "protected_devices": protected, "blocked": bool(protected),
        }


def prepare_zone(payload: dict[str, Any], db: Session, *, preview: bool = False) -> ZoneRequest:
    favorite = check_group(db, payload) if "room_group" in payload else None
    require_supported_volume_contract(payload)
    master_id = payload.get("master_device_id")
    if not isinstance(master_id, str):
        raise reject.TargetNotFound("master device not found")
    master = db.query(Device).filter(Device.device_id == master_id).one_or_none()
    if master is None:
        raise reject.TargetNotFound("master device not found")
    members = members_or_404(db, payload.get("member_device_ids", []), master)
    if not preview and not members:
        raise reject.InvalidInput("choose at least one additional radio")
    volume, station_id, preset_button = _zone_playback(db, payload)
    preserve = preserve_volumes(payload)
    starts = _requested_start_volumes(payload, [master, *members])
    if preserve and starts:
        raise reject.InvalidInput("preserve_volumes and set_start_volumes are mutually exclusive")
    if not preview:
        require_memory_checked(master, payload)
    latency = str(payload.get("latency_mode") or "SYNC_TO_ZONE")
    if latency not in {"SYNC_TO_ZONE", "SYNC_TO_ROOM"}:
        raise reject.InvalidInput("latency_mode must be SYNC_TO_ZONE or SYNC_TO_ROOM")
    return ZoneRequest(
        master=master, members=members, volume=volume, station_id=station_id, preset_button=preset_button,
        preserve_volumes=preserve, start_volumes=starts, latency_mode=latency, xml=zone_payload(master, members),
        favorite_current=favorite, dry_run=preview or payload.get("dry_run", True),
    )
