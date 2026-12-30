import asyncio
from collections.abc import Callable
from contextvars import ContextVar
from hashlib import sha256
import json
import re
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException
from basswiesn.app.core.errors import rejection_status
from basswiesn.app.core.rejections import OperationRejected
from basswiesn.app.core.xml_safety import parse_xml
from sqlalchemy.orm import Session

from basswiesn.app.db import get_db
from basswiesn.app.repositories.device_repository import DeviceRepository
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.repositories.multiroom import MultiroomRepository
from basswiesn.app.models import ConfigBackup, Device, MultiroomScenario, ScheduledAction, Station, utc_now
from basswiesn.app.routers.shared import (
    control_error_response, device_or_404, enforce_ip_write_guard, memory_check_plan,
    require_memory_checked, setting_plan, station_error_response,
)
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.services import radio_commands, station_activation
from basswiesn.app.services.alarm_claims import invalidate_claims
from basswiesn.app.services.alarm_plan import GROUP_END_UNSUPPORTED, schedule_block, schedule_values
from basswiesn.app.services.radio_client_factory import radio_client_for
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.services.protected_devices import is_protected_device, require_unprotected_device
from basswiesn.app.services.action_journal import record_action
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.firmware_measurements import Measurement, measure
from basswiesn.app.services.radio_notifications import check_observation_ids
from basswiesn.app.services.setup_rebuild.profiles.base import DeviceFacts
from basswiesn.app.services.station_reserve import catalog_revision
from basswiesn.app.services.device_settings_writer import apply_settings_batch, SettingsOperationError
from basswiesn.app.services.zone_changes import Zone, ZonePorts, ZoneChangeError, change_zone, read_zone
from basswiesn.app.services.zone_creation import ZoneCreationError, creation_client, read_zone_value
from basswiesn.app.services.zone_request import (
    devices_for_ids as _devices_for_ids,
    known_devices_or_404 as _known_devices_or_404,
    members_or_404 as _members_or_404,
    prepare_zone,
    preserve_volumes as _preserve_volumes,  # noqa: F401 - compatibility import
    require_supported_volume_contract as _require_supported_volume_contract,
    require_unprotected_devices as _require_unprotected_devices,
    scene_playback,
    split_csv as split_csv,
    zone_payload as zone_payload,
    zone_summary as _zone_summary,
)
from basswiesn.app.services.zone_start import (
    IdentityCheckedClient as _IdentityCheckedClient, shareable_source, start_zone, zone_change_ports,
)
import xml.etree.ElementTree as ET

router = APIRouter(prefix="/api", tags=["multiroom"])
_remote_identity_guard = ContextVar("remote_multiroom_identity_guard", default=False)


def _client_for(device: Device, *, purpose: str):
    client = radio_client_for(device, purpose=purpose, trigger="webui", factory=SoundTouchClient)
    client = _IdentityCheckedClient(client, device) if _remote_identity_guard.get() else client
    return creation_client(device, client)


def _stop_action(value) -> str:
    action = str(value or "stop_standby").strip().lower()
    if action not in {"stop", "standby", "stop_standby"}:
        raise HTTPException(status_code=400, detail="stop_action must be stop, standby or stop_standby")
    return action


MULTIROOM_METHODS = [
    {
        "id": "zone",
        "label": "SoundTouch Zone",
        "recommended": True,
        "endpoint": "/setZone + /getZone",
        "purpose": "Mehrere Radios spielen dieselbe Quelle synchron.",
        "detail": "Die Gruppe funktioniert ohne Bose-Cloud. Nach dem Start prüft BASSWIESN, welche Radios zur Gruppe gehören.",
    },
    {
        "id": "room_sync",
        "label": "Raum-Synchronisation",
        "recommended": False,
        "endpoint": "/rebroadcastlatencymode",
        "purpose": "Legt fest, wie ein Radio seine Audioverzögerung ausrichtet.",
        "detail": "SYNC_TO_ZONE ist für eine SoundTouch-Zone optimiert. SYNC_TO_ROOM richtet die Ausgabe auf den einzelnen Raum aus. Dieser Schalter bildet selbst keine Gruppe.",
    },
    {
        "id": "group",
        "label": "Bose Group Engine",
        "recommended": False,
        "endpoint": "/getGroup + /addGroup + /updateGroup + /removeGroup",
        "purpose": "Modernere interne Gruppen-Zustandsmaschine der Bose-App.",
        "detail": "Real in der Firmware vorhanden, aber komplexer und von Account-/Versionszustand abhängig. BASSWIESN nutzt für Endnutzer die stabilere Zone und hält Group als Kompatibilitäts-/Diagnoseweg bereit.",
    },
    {
        "id": "capabilities",
        "label": "Fähigkeiten erkennen",
        "recommended": False,
        "endpoint": "/capabilities + /sources",
        "purpose": "Liest nur, was Modell und aktuelle Quelle erlauben.",
        "detail": "Das ist keine Multiroom-Methode. Es verhindert lediglich, dass eine ungeeignete Quelle wie AirPlay mit multiroomallowed=false angeboten wird.",
    },
]


def _zone_contains_device(summary: dict, device: Device) -> bool:
    for member in summary.get("members") or []:
        if member.get("device_id") == device.device_id:
            return True
        if member.get("ip_address") == device.ip_address:
            return True
    return False


def _reject_protected_batch_ids(db: Session, device_ids: list[str], *, action: str) -> None:
    for device in _devices_for_ids(db, device_ids):
        require_unprotected_device(device, action=action, requester="multiroom_batch", method="POST", endpoint="batch")


def _preview_mode(payload: dict, *, supported: bool = False) -> bool:
    # These dedicated actions historically omit dry_run. An explicit
    # preview (or a malformed flag) must never be treated as a live request.
    preview = payload.get("dry_run", False)
    if type(preview) is not bool or (preview and not supported):
        raise HTTPException(status_code=400, detail="invalid preview mode for this operation")
    return preview


async def _read_volume(device: Device) -> int | None:
    try:
        raw = await _client_for(device, purpose="multiroom_volume_readback").get_xml("/volume")
        level = read_zone_value("/volume", raw, device)
        return level if type(level) is int else None
    except (HTTPException, OperationRejected):
        if _remote_identity_guard.get():
            raise  # A detected identity change must never be swallowed.
        return None
    except Exception:
        return None


def _optional_xml(value, device_id: str, tag: str) -> tuple[ET.Element | None, str | None]:
    if isinstance(value, BaseException):
        return None, value.__class__.__name__
    try:
        root = parse_xml(value)
        if root.tag != tag:
            return None, "UNEXPECTED_RADIO_FORMAT"
        check_observation_ids(root, device_id)
        return root, None
    except (ET.ParseError, TypeError, LookupError, ValueError) as exc:
        return None, exc.__class__.__name__


def _volume_level(root: ET.Element, field: str) -> int | None:
    # Historic status replies use either an attribute or a child. Do not
    # choose between duplicates, or round malformed readings to a real level.
    values = [root.attrib[field]] if field in root.attrib else []
    values.extend((node.text or "") if not len(node) else "" for node in root.findall(field))
    if len(values) != 1 or not re.fullmatch(r"[0-9]{1,3}", values[0]):
        return None
    level = int(values[0])
    return level if level <= 100 else None


def _volume_contract(root: ET.Element | None, error: str | None) -> dict:
    if root is None:
        return {"known": False, "actual": None, "target": None, "muted": None, "evidence": "/volume", "error": error}
    mute_text = root.findtext("muteenabled")
    if mute_text is None:
        mute_text = root.findtext("mute") or root.attrib.get("mute")
    actual = _volume_level(root, "actualvolume")
    return {
        "known": actual is not None,
        "actual": actual,
        "target": _volume_level(root, "targetvolume"),
        "muted": {"true": True, "false": False}.get(str(mute_text).lower()),
        "evidence": "/volume",
        "error": None if actual is not None else "INVALID_RESPONSE",
    }


def _source_contract(now_playing: ET.Element | None, sources: ET.Element | None, error: str | None) -> dict:
    content = now_playing.find("ContentItem") if now_playing is not None else None
    source_id = ""
    if now_playing is not None:
        source_id = now_playing.attrib.get("source", "") or (content.attrib.get("source", "") if content is not None else "")
    capability = None
    if sources is not None and source_id:
        capability = next((node for node in sources.findall("sourceItem") if node.attrib.get("source", "") == source_id), None)
    return {
        "known": now_playing is not None,
        "source": source_id or None,
        "source_account_present": bool(content is not None and content.attrib.get("sourceAccount")),
        "play_status": now_playing.findtext("playStatus") if now_playing is not None else None,
        "station_name": now_playing.findtext("stationName") if now_playing is not None else None,
        "multiroom_allowed": (
            capability.attrib.get("multiroomallowed", "").lower() == "true"
            if capability is not None and "multiroomallowed" in capability.attrib
            else None
        ),
        "evidence": "/now_playing",
        "error": error,
    }


def _output_latency_ms(xml: str, identity: str) -> int | None:
    if len(xml) > 65536:
        raise ValueError("INVALID_RADIO_XML")
    try:
        root = parse_xml(xml)
    except (ET.ParseError, LookupError):
        raise ValueError("INVALID_RADIO_XML") from None
    if root.tag not in {"OutputLatency", "outputLatency"}:
        raise ValueError("UNEXPECTED_RADIO_FORMAT")
    check_observation_ids(root, identity)
    fields = [root.attrib[key] for key in ("outputLatency", "latency", "value") if key in root.attrib]
    fields.extend((child.text or "") if not len(child) else "" for child in root
                  if child.tag in {"outputLatency", "latency"})
    if (root.text or "").strip():
        fields.append(root.text or "")
    if len(fields) != 1 or not re.fullmatch(r"[0-9]{1,10}(?:\.0+)?", fields[0].strip()):
        return None
    return int(fields[0].partition(".")[0])


def _output_latency_contract(sample: Measurement | BaseException) -> dict:
    if isinstance(sample, BaseException):
        mismatch = isinstance(sample, ValueError) and str(sample) == "IDENTITY_MISMATCH"
        sample = Measurement("IDENTITY_MISMATCH" if mismatch else "UNAVAILABLE")
    return {
        "known": sample.value is not None,
        "milliseconds": sample.value,
        "state": sample.state,
        "deferred": sample.deferred,
        "evidence": "/outputLatency",
        "error": sample.state if sample.state in {"TIMEOUT", "UNAVAILABLE", "INVALID_RESPONSE", "IDENTITY_MISMATCH"} else None,
    }


@router.get("/multiroom/methods")
async def multiroom_methods() -> list[dict]:
    return MULTIROOM_METHODS


@router.get("/multiroom/status/{device_id}")
async def multiroom_status(device_id: str, db: Session = Depends(get_db)) -> dict:
    device = DeviceRepository(db).get_by_device_id(device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="device not found")
    require_unprotected_device(device, action="multiroom_status", requester="multiroom", method="GET", endpoint="/getZone")
    client = SoundTouchClient(device.ip_address, device_id=device.device_id)
    facts = DeviceFacts(device.device_id, device.ip_address, device.model, device.firmware)
    results = await asyncio.gather(
        client.get_xml("/getZone"),
        client.get_xml("/rebroadcastlatencymode"),
        client.get_xml("/sources"),
        client.get_xml("/now_playing"),
        client.get_xml("/volume"),
        measure(client, facts, "/outputLatency", _output_latency_ms),
        return_exceptions=True,
    )
    if isinstance(results[0], BaseException):
        raise results[0]
    try:
        zone = _zone_summary(results[0], device_id=device.device_id)
    except (ET.ParseError, TypeError, LookupError, ValueError):
        raise HTTPException(status_code=502, detail={"error": "ZONE_STATE_UNAVAILABLE"}) from None
    latency, latency_error = _optional_xml(results[1], device.device_id, "rebroadcastlatencymode")
    sources, sources_error = _optional_xml(results[2], device.device_id, "sources")
    now_playing, now_playing_error = _optional_xml(results[3], device.device_id, "nowPlaying")
    volume_root, volume_error = _optional_xml(results[4], device.device_id, "volume")
    source = _source_contract(now_playing, sources, now_playing_error or sources_error)
    volume = _volume_contract(volume_root, volume_error)
    output_latency = _output_latency_contract(results[5])
    master_id = zone["master_device_id"] or None
    configured_ids = [member["device_id"] for member in zone["members"] if member["device_id"]]
    if master_id:
        configured_ids.append(master_id)
    configured = {item.device_id: item for item in _devices_for_ids(db, configured_ids)}
    master_device = configured.get(master_id or "")
    master_contract = {
        "device_id": master_id,
        "configured": master_device is not None,
        "name": master_device.name if master_device is not None else None,
        "queried_device": master_id == device.device_id if master_id else False,
    }
    member_contracts = []
    for member in zone["members"]:
        configured_member = configured.get(member["device_id"])
        member_contracts.append(
            {
                **member,
                "configured": configured_member is not None,
                "name": configured_member.name if configured_member is not None else None,
                "volume": volume if member["device_id"] == device.device_id else {"known": False},
            }
        )
    clock = {
        "known": bool(master_id),
        "master_device_id": master_id,
        "sender_ip": zone["sender_ip"] or None,
        "sender_is_master": zone["sender_is_master"],
        "confidence": "INFERRED_FROM_TOPOLOGY" if master_id else "UNKNOWN",
        "evidence": "/getZone",
    }
    topology = {**zone, "evidence": "/getZone"}
    return {
        "device_id": device.device_id,
        "name": device.name,
        # Existing projections remain stable; the separated contracts below
        # are additive and do not imply one combined multiroom state.
        "zone": zone,
        "latency_mode": latency.attrib.get("mode", "") if latency is not None else "",
        "latency_controllable": latency.attrib.get("controllable", "").lower() == "true" if latency is not None else False,
        "sources": [
            {"source": node.attrib.get("source", ""), "status": node.attrib.get("status", ""), "multiroom_allowed": node.attrib.get("multiroomallowed", "").lower() == "true"}
            for node in (sources.findall("sourceItem") if sources is not None else [])
        ],
        "topology": topology,
        "master": master_contract,
        "members": member_contracts,
        "source": source,
        "clock": clock,
        "output_latency": output_latency,
        "volume": volume,
        "contracts": {
            "topology": topology,
            "master": master_contract,
            "members": member_contracts,
            "source": source,
            "clock": clock,
            "output_latency": output_latency,
            "volume": volume,
            "rebroadcast_latency_mode": {
                "known": latency is not None,
                "mode": latency.attrib.get("mode") if latency is not None else None,
                "controllable": latency.attrib.get("controllable", "").lower() == "true" if latency is not None else None,
                "evidence": "/rebroadcastlatencymode",
                "error": latency_error,
            },
        },
    }


@router.post("/multiroom/latency")
async def multiroom_latency(payload: dict, db: Session = Depends(get_db)) -> dict:
    _preview_mode(payload)
    mode = str(payload.get("mode") or "SYNC_TO_ZONE")
    if mode not in {"SYNC_TO_ZONE", "SYNC_TO_ROOM"}:
        raise HTTPException(status_code=400, detail="mode must be SYNC_TO_ZONE or SYNC_TO_ROOM")
    ids = list(dict.fromkeys(split_csv(payload.get("device_ids") or [])))
    if not ids:
        raise HTTPException(status_code=400, detail="choose at least one latency target")
    devices = _known_devices_or_404(db, ids, role="latency target")
    _require_unprotected_devices(devices, action="multiroom_latency")
    try:
        results = await apply_settings_batch(
            db, devices, setting_plan("rebroadcastlatencymode", mode),
            client_factory=SoundTouchClient, guard=enforce_ip_write_guard,
        )
    except SettingsOperationError as exc:
        raise HTTPException(status_code=409, detail=exc.result) from None
    return {"mode": mode, "results": results, "explanation": "ZONE synchronisiert eine SoundTouch-Gruppe; ROOM optimiert die Ausgabe eines einzelnen Raums und bildet keine Gruppe."}


@router.post("/multiroom/remote-start")
async def remote_multiroom_start(payload: dict, db: Session = Depends(get_db)) -> dict:
    """Share the current source, never select a station or send volume writes.

    The simpler remote has no expert 'memory checked' checkbox. Its server
    preflight actually verifies identity and stores the relevant before-state.
    Existing zones are not silently replaced. Backups survive a partial failure.
    """
    _preview_mode(payload)
    _require_supported_volume_contract(payload)
    master = DeviceRepository(db).get_by_device_id(payload.get("master_device_id"))
    if master is None:
        raise HTTPException(status_code=404, detail="master device not found")
    members = _members_or_404(db, payload.get("member_device_ids", []), master)
    if not members:
        raise HTTPException(status_code=400, detail="choose at least one additional radio")
    devices = [master, *members]
    _require_unprotected_devices(devices, action="remote_multiroom_start")
    async with device_transaction(device.device_id for device in devices):
        job = uuid4().hex
        backup_refs = []
        token = _remote_identity_guard.set(True)
        try:
            before = {}
            for device in devices:
                client = _client_for(device, purpose="remote_multiroom_backup")
                state = {}
                for endpoint in ("/info", "/now_playing", "/volume", "/getZone", "/sources", "/presets", "/rebroadcastlatencymode"):
                    xml = await client.get_xml(endpoint)
                    root = parse_xml(xml)
                    expected_root = {"/now_playing": "nowPlaying", "/getZone": "zone"}.get(endpoint, endpoint[1:])
                    if root.tag != expected_root:
                        raise HTTPException(status_code=502, detail={"error": "invalid_backup_readback", "endpoint": endpoint})
                    if endpoint == "/getZone":
                        zone = Zone.from_root(root, device_id=device.device_id)
                        if not zone.standalone(device.device_id):
                            raise HTTPException(status_code=409, detail={"error": "existing_zone_requires_explicit_management"})
                    else:
                        check_observation_ids(root, device.device_id)
                        if endpoint in {"/info", "/volume", "/rebroadcastlatencymode"}:
                            read_zone_value(endpoint, xml, device)
                    state[endpoint] = xml
                before[device.device_id] = state
            snapshot = before[master.device_id]
            source = shareable_source(master.device_id, snapshot["/now_playing"], snapshot["/sources"])
            if source is None:
                raise HTTPException(status_code=409, detail={"error": "master_source_not_ready_for_zone"})
            for device in devices:
                state = before[device.device_id]
                manifest = {path: sha256(xml.encode()).hexdigest() for path, xml in state.items()}
                backup = ConfigBackup(device_id=device.device_id, path=f"remote-multiroom/{job}/before.json",
                                      content=json.dumps({"http": state, "sha256": manifest}, ensure_ascii=False))
                db.add(backup)
                db.flush()
                backup_refs.append(backup.id)
                record_action(db, job_id=job, device_id=device.device_id, ip_address=device.ip_address,
                              action="remote_multiroom_start", trigger="remote", phase="BACKUP_VERIFIED",
                              backup_ref=f"config_backup:{backup.id}", before_state={"sha256": manifest}, verified=True)
            db.commit()  # hard gate: persisted backup before ANY radio write
            result = await _set_checked({"master_device_id": master.device_id,
                "member_device_ids": [member.device_id for member in members],
                "preserve_volumes": True, "set_start_volumes": False,
                "dry_run": False, "memory_checked": True}, db, remote_source=source)
            return {**result, "backup_ids": backup_refs}
        except (HTTPException, OperationRejected) as exc:
            db.rollback()
            if backup_refs:
                status = rejection_status(exc) if isinstance(exc, OperationRejected) else exc.status_code
                raise HTTPException(status_code=status, detail={"error": "remote_zone_not_confirmed", "cause": exc.detail, "backup_ids": backup_refs}) from None
            raise
        except Exception:
            db.rollback()
            raise HTTPException(status_code=502, detail={"error": "remote_zone_not_confirmed", "backup_ids": backup_refs}) from None
        finally:
            _remote_identity_guard.reset(token)


@router.post("/multiroom/preview")
async def multiroom_preview(payload: dict, db: Session = Depends(get_db)) -> dict:
    plan = prepare_zone(payload, db, preview=True)
    protected = [device.device_id for device in plan.devices if is_protected_device(device)]
    current = []
    if payload.get("read_volumes"):
        for device in plan.devices:
            skip = is_protected_device(device)
            current.append({
                "device_id": device.device_id, "name": device.name, "ip_address": device.ip_address,
                "protected": skip, "volume": None if skip else await _read_volume(device),
                "read_skipped": "protected_device" if skip else None,
            })
    return {
        "dry_run": True, "master": plan.master.device_id, "members": [m.device_id for m in plan.members],
        "xml": plan.xml, "preserve_volumes": plan.preserve_volumes, "set_start_volumes": bool(plan.start_volumes),
        "start_volumes": plan.start_volumes, "latency_mode": plan.latency_mode,
        "current_volumes": current, "protected_devices": protected, "blocked": bool(protected),
    }


@router.post("/multiroom/set")
async def multiroom_set(payload: dict, db: Session = Depends(get_db)) -> dict:
    return await _set_checked(payload, db)


async def _set_checked(payload: dict, db: Session, *, scenario_current: Callable[[], bool] | None = None,
                       remote_source: str | None = None) -> dict:
    try:
        return await start_zone(
            payload, db, scenario_current=scenario_current, factory=SoundTouchClient,
            remote_identity_guard=_remote_identity_guard.get(), remote_source=remote_source, trigger="webui",
        )
    except ZoneCreationError as exc:
        if exc.detail["error"] == "SCENARIO_CHANGED" and not exc.detail["reconciliation_required"]:
            raise _scenario_conflict(exc.detail) from None
        raise HTTPException(status_code=502 if exc.detail['reconciliation_required'] else 409,
                            detail=exc.detail) from None


@router.post("/multiroom/clear")
async def multiroom_clear(payload: dict, db: Session = Depends(get_db)) -> dict:
    master = DeviceRepository(db).get_by_device_id(payload.get("master_device_id"))
    if master is None:
        raise HTTPException(status_code=404, detail="master device not found")
    require_memory_checked(master, payload)
    xml = zone_payload(master, [])
    if payload.get("dry_run", True):
        return {"dry_run": True, "target": master.ip_address, "xml": xml, "memory_check": memory_check_plan(master)}
    result = await _clear_zone_transaction(master, db)
    return {**result, "dry_run": False, "target": master.ip_address,
            "cleared": result["verified"] and not result.get("already_clear")}


def _zone_change_ports() -> ZonePorts:
    return zone_change_ports(SoundTouchClient, remote_identity_guard=_remote_identity_guard.get())


async def _clear_zone_transaction(master: Device, db: Session, *, discovered: Zone | None = None) -> dict:
    ports = _zone_change_ports()
    ports.guard(db, master)
    try:
        before, _ = await read_zone(master, ports)
        if discovered is not None and before != discovered:
            raise ZoneChangeError("ZONE_PRECONDITION_CHANGED")
        return await change_zone(db, master, before, ports=ports)
    except ZoneChangeError as exc:
        raise HTTPException(status_code=502 if exc.detail["reconciliation_required"] else 409,
                            detail=exc.detail) from None
    except (HTTPException, OperationRejected):
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"error": "ZONE_STATE_UNAVAILABLE", "cause": type(exc).__name__}) from None


async def _read_device_zone(device: Device) -> tuple[Device, Zone | None, str]:
    if is_protected_device(device):
        return device, None, "protected device: read skipped"
    try:
        client = _IdentityCheckedClient(_client_for(device, purpose="zone_discovery"), device)
        xml = await client.get_xml("/getZone")
        return device, Zone.parse(xml, device_id=device.device_id), ""
    except Exception as exc:
        return device, None, str(exc)


@router.post("/multiroom/clear-all")
async def multiroom_clear_all(payload: dict, db: Session = Depends(get_db)) -> dict:
    """Dissolve every discoverable zone; the user does not need to know its master."""
    dry_run = _preview_mode(payload, supported=True)
    write_masterlog("multiroom_action", action="clear_all")
    known = DeviceRepository(db).list_all()
    devices = [device for device in known if not is_protected_device(device)]
    states = await asyncio.gather(*[_read_device_zone(device) for device in devices])
    by_id = {device.device_id.upper(): device for device in devices}
    observed = {device.device_id.upper(): zone for device, zone, _ in states if zone is not None}
    master_ids = sorted({zone.master for identity, zone in observed.items() if not zone.standalone(identity)})
    results = []
    for master_id in master_ids:
        master = by_id.get(master_id)
        if master is None:
            results.append({"master_device_id": master_id, "ok": False, "error": "master is not configured in BASSWIESN"})
            continue
        if is_protected_device(master):
            results.append({"master_device_id": master_id, "name": master.name, "ok": False, "error": "protected device: clear-all skipped"})
            continue
        try:
            if dry_run:
                results.append({"master_device_id": master_id, "name": master.name, "ok": False, "dry_run": True})
                continue
            # A member may only name its master. Never clear a smaller set
            # than discovery found and report the omitted room as verified.
            coordinator = observed.get(master_id)
            reporters = {key for key, zone in observed.items() if zone.master == master_id}
            if (coordinator is None or coordinator.master != master_id
                    or not reporters <= {master_id, *(key for key, _ in coordinator.members)}):
                raise HTTPException(409, detail=ZoneChangeError("ZONE_CONFLICTING_TOPOLOGY").detail)
            result = await _clear_zone_transaction(master, db, discovered=coordinator)
            results.append({"master_device_id": master_id, "name": master.name, "ok": result["verified"], **result})
        except Exception as exc:
            results.append({"master_device_id": master_id, "name": master.name, "ok": False,
                            "error": exc.detail if isinstance(exc, HTTPException) else type(exc).__name__})
    unreachable = [{"device_id": device.device_id, "name": device.name, "error": error}
                   for device, summary, error in states if summary is None]
    return {"cleared": bool(master_ids) and not unreachable and all(item["ok"] for item in results),
            "already_clear": bool(devices) and not master_ids and not unreachable,
            "zones_found": len(master_ids), "results": results, "unreachable": unreachable,
            "skipped_protected": [device.device_id for device in known if is_protected_device(device)]}


@router.post("/multiroom/remove-device")
async def multiroom_remove_device(payload: dict, db: Session = Depends(get_db)) -> dict:
    """Remove one radio from the live zone only; never delete local device records."""
    _preview_mode(payload)
    if str(payload.get("confirmation") or "") != "REMOVE MEMBER":
        raise HTTPException(status_code=409, detail={"error": "confirmation_required", "confirmation": "REMOVE MEMBER"})
    target = device_or_404(db, str(payload.get("device_id") or ""))
    ports = _zone_change_ports()
    ports.guard(db, target)
    write_masterlog("multiroom_action", action="remove_device", device_id=target.device_id, radio_ip=target.ip_address)
    try:
        target_state, _ = await read_zone(target, ports)
        target_zone = target_state.summary(target.device_id)
    except Exception as exc:
        target_zone = {"active": False, "master_device_id": "", "members": [], "error": str(exc) or exc.__class__.__name__}
    master_id = target_zone["master_device_id"] if target_zone.get("active") else ""
    if target_zone["active"] and master_id == target.device_id:
        raise HTTPException(status_code=409, detail="Das Hauptradio kann nicht einzeln entfernt werden. Nutze 'Alle Gruppen auflösen' oder wähle zuerst ein anderes Hauptradio.")

    if not master_id:
        devices = DeviceRepository(db).list_all()
        for candidate in devices:
            if candidate.device_id == target.device_id:
                continue
            if is_protected_device(candidate):
                continue
            try:
                candidate_state, _ = await read_zone(candidate, ports)
                candidate_zone = candidate_state.summary(candidate.device_id)
            except Exception:
                continue
            if candidate_zone["active"] and _zone_contains_device(candidate_zone, target):
                master_id = candidate_zone["master_device_id"] or candidate.device_id
                break
    if not master_id:
        if target_zone.get("error"):
            raise HTTPException(status_code=503, detail={"error": "Radio ist offline oder /getZone nicht erreichbar. Es wurde nicht aus BASSWIESN entfernt.", "device_id": target.device_id, "message": target_zone["error"]})
        return {"removed": False, "already_standalone": True, "device_id": target.device_id, "device_still_configured": True}

    master = device_or_404(db, master_id)
    ports.guard(db, master)
    try:
        master_zone, _ = await read_zone(master, ports)
        result = await change_zone(db, master, master_zone, ports=ports, remove=target)
    except ZoneChangeError as exc:
        raise HTTPException(status_code=502 if exc.detail["reconciliation_required"] else 409,
                            detail={"removed": False, "device_still_configured": True, **exc.detail}) from None
    except (HTTPException, OperationRejected):
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"removed": False, "error": "ZONE_STATE_UNAVAILABLE", "cause": type(exc).__name__}) from None
    return {**result, "removed": result["verified"], "device_id": target.device_id, "name": target.name,
            "master": master.name, "device_still_configured": True,
            "verify_target": result["verification"][target.device_id],
            "verify_master": result["verification"][master.device_id]}


@router.get("/multiroom/recent-stations")
async def multiroom_recent_stations(db: Session = Depends(get_db)) -> list[dict]:
    rows = CatalogRepository(db).recent_stations()
    return [{"id": row.id, "name": row.name, "stream_url": row.stream_url} for row in rows]


@router.get("/schedules")
async def schedules(db: Session = Depends(get_db)) -> list[dict]:
    rows = MultiroomRepository(db).schedules()
    return [
        {
            "id": row.id,
            "name": row.name,
            "enabled": bool(row.enabled),
            "start_time": row.start_time,
            "end_time": row.end_time,
            "days": row.days,
            "device_ids": split_csv(row.device_ids),
            "station_id": row.station_id,
            "preset_button": row.preset_button,
            "volume": row.volume,
            "multiroom_master_id": row.multiroom_master_id,
            "multiroom_member_ids": split_csv(row.multiroom_member_ids),
            "stop_action": row.stop_action or "stop_standby",
            "dry_run": bool(row.dry_run),
        }
        for row in rows
    ]


def _validate_schedule_end(row: ScheduledAction) -> None:
    reason = schedule_block(row)
    if reason == GROUP_END_UNSUPPORTED:
        raise HTTPException(422, detail={"code": GROUP_END_UNSUPPORTED,
            "error": "Automatic group stop cannot be verified. Remove the end time or choose one radio."})
    if reason:
        raise HTTPException(422, detail={"code": reason, "error": "Choose different start and end times in HH:MM."})


def _schedule_changes(payload: dict) -> dict[str, object]:
    try:
        values = schedule_values(payload)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from None
    if "stop_action" in payload:
        values["stop_action"] = _stop_action(payload["stop_action"])
    return values


def _schedule_devices(row: ScheduledAction) -> list[str]:
    # Check every supplied ID even when a group is incomplete.
    return list(dict.fromkeys([*split_csv(row.device_ids), row.multiroom_master_id or "",
                               *split_csv(row.multiroom_member_ids)]))


@router.post("/schedules")
async def create_schedule(payload: dict, db: Session = Depends(get_db)) -> dict:
    row = ScheduledAction(**_schedule_changes(payload))
    _reject_protected_batch_ids(db, _schedule_devices(row), action="schedule_create")
    _validate_schedule_end(row)
    db.add(row)
    db.commit()
    db.refresh(row)
    write_masterlog("alarm_timer_create", schedule_id=row.id, name=row.name, enabled=bool(row.enabled), start_time=row.start_time, end_time=row.end_time, station_id=row.station_id, preset_button=row.preset_button)
    return {"id": row.id}


def _schedule_or_404(db: Session, schedule_id: int) -> ScheduledAction:
    row = MultiroomRepository(db).schedule(schedule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="schedule not found")
    return row


@router.post("/schedules/{schedule_id}")
async def update_schedule(schedule_id: int, payload: dict, db: Session = Depends(get_db)) -> dict:
    row = _schedule_or_404(db, schedule_id)
    values = _schedule_changes(payload)
    was_enabled, was_once = row.enabled, row.days.strip().lower() == "once"
    for field, value in values.items():
        setattr(row, field, value)
    _reject_protected_batch_ids(db, _schedule_devices(row), action="schedule_update")
    if row.enabled or set(payload) != {"enabled"}:
        _validate_schedule_end(row)
    if (not was_enabled and row.enabled) or (not was_once and (row.days or "").strip().lower() == "once"):
        invalidate_claims(db, row.id)
    db.commit()
    write_masterlog("alarm_timer_update", schedule_id=row.id, name=row.name, enabled=bool(row.enabled), start_time=row.start_time, end_time=row.end_time, station_id=row.station_id, preset_button=row.preset_button)
    return {"id": row.id, "updated": True}


@router.post("/schedules/{schedule_id}/enable")
async def enable_schedule(schedule_id: int, payload: dict, db: Session = Depends(get_db)) -> dict:
    row = _schedule_or_404(db, schedule_id)
    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        raise HTTPException(422, detail="enabled must be boolean")
    if enabled:
        _validate_schedule_end(row)
    if not row.enabled and enabled:
        invalidate_claims(db, row.id)
    row.enabled = int(enabled)
    db.commit()
    write_masterlog("alarm_timer_enabled" if row.enabled else "alarm_timer_disabled", schedule_id=row.id, name=row.name)
    return {"id": row.id, "enabled": bool(row.enabled)}


@router.post("/schedules/{schedule_id}/trigger")
async def trigger_schedule_now(schedule_id: int, payload: dict, db: Session = Depends(get_db)) -> dict:
    from basswiesn.app.services.alarm_engine import trigger_schedule

    row = _schedule_or_404(db, schedule_id)
    _reject_protected_batch_ids(db, _schedule_devices(row), action="schedule_trigger")
    if payload.get("dry_run") is not True:
        _validate_schedule_end(row)
    try:
        return await trigger_schedule(row, db, trigger="manual", force_dry_run=payload.get("dry_run"),
                                      start_zone=_set_checked)
    except station_activation.StartFailure as exc:
        raise station_error_response(exc) from None
    except radio_commands.ControlFailure as exc:
        raise control_error_response(exc) from None


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: int, db: Session = Depends(get_db)) -> dict:
    row = _schedule_or_404(db, schedule_id)
    write_masterlog("alarm_timer_disabled", schedule_id=row.id, name=row.name, deleted=True)
    invalidate_claims(db, row.id)
    db.delete(row)
    db.commit()
    return {"id": schedule_id, "deleted": True}


@router.get("/multiroom/scenarios")
async def multiroom_scenarios(db: Session = Depends(get_db)) -> list[dict]:
    rows = MultiroomRepository(db).scenarios()
    return [{"id": row.id, "name": row.name, "master_device_id": row.master_device_id, "member_device_ids": split_csv(row.member_device_ids), "station_id": row.station_id, "volume": row.volume, "preserve_volumes": bool(getattr(row, "preserve_volumes", False)), "trigger_device_id": row.trigger_device_id, "trigger_button": row.trigger_button, "description": row.description, "preset_type": "BASSWIESN_MULTIROOM_PRESET", "stored_on_radio": False, "requires_basswiesn": True, "activation_contract": "MANUAL_WEBUI", "hardware_button_activation": "NOT_IMPLEMENTED"} for row in rows]


@router.post("/multiroom/scenarios")
async def save_multiroom_scenario(payload: dict, db: Session = Depends(get_db)) -> dict:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="scenario name is required")
    member_ids = list(dict.fromkeys(split_csv(payload.get("member_device_ids") or [])))
    master_id = str(payload.get("master_device_id") or "")
    master = DeviceRepository(db).get_by_device_id(master_id) if master_id else None
    if master_id and master is None:
        raise HTTPException(status_code=404, detail={"error": "unknown multiroom master", "missing_device_ids": [master_id]})
    if master is not None:
        _members_or_404(db, member_ids, master)
    else:
        _known_devices_or_404(db, member_ids, role="member")
    _reject_protected_batch_ids(db, list(dict.fromkeys([str(payload.get("master_device_id") or ""), *member_ids, str(payload.get("trigger_device_id") or "")])), action="multiroom_scenario_save")
    station, volume, preserve, trigger = scene_playback(db, payload)
    row = MultiroomRepository(db).scenario_by_name(name)
    if row is None:
        row = MultiroomScenario(name=name)
        db.add(row)
    row.master_device_id = master_id
    row.member_device_ids = ",".join(member_ids)
    row.station_id = station
    row.volume = volume
    row.preserve_volumes = preserve
    row.trigger_device_id = payload.get("trigger_device_id", "")
    row.trigger_button = trigger
    row.description = payload.get("description", "")
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)
    return {"id": row.id, "name": row.name, "preset_type": "BASSWIESN_MULTIROOM_PRESET", "stored_on_radio": False, "requires_basswiesn": True, "activation_contract": "MANUAL_WEBUI", "hardware_button_activation": "NOT_IMPLEMENTED"}


def _scenario_conflict(detail: dict | None = None) -> HTTPException:
    return HTTPException(409, detail={
        **(detail or {}), "code": "SCENARIO_CHANGED", "status": "BLOCKED",
        "message": "Scene changed or confirmation missing. Preview again.",
        "command_sent": False, "reconciliation_required": False, "automatic_retry": False,
    })


def _scenario_snapshot(db: Session, scenario_id: int) -> tuple[MultiroomScenario, list[Device], Station | None, str]:
    row = MultiroomRepository(db).fresh_scenario(scenario_id)
    if row is None:
        raise HTTPException(status_code=404, detail="scenario not found")
    master = device_or_404(db, row.master_device_id)
    devices = [master, *_members_or_404(db, split_csv(row.member_device_ids), master)]
    station = CatalogRepository(db).station_snapshot(row.station_id) if row.station_id is not None else None
    if row.station_id is not None and station is None:
        raise _scenario_conflict()
    # Creation timestamps distinguish deleted and re-used SQLite row IDs.
    fields = [
        row.id, row.created_at.isoformat(), row.updated_at.isoformat(), row.name, row.description,
        row.master_device_id, row.member_device_ids, row.preserve_volumes, row.volume,
        row.trigger_device_id, row.trigger_button, row.station_id,
        [station.created_at.isoformat(), catalog_revision(station)] if station else None,
        [(device.id, device.name, device_fingerprint(device)) for device in devices],
    ]
    revision = sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()
    return row, devices, station, revision


def _scenario_current(db: Session, scenario_id: int, revision: str) -> bool:
    try:
        return _scenario_snapshot(db, scenario_id)[3] == revision
    except (HTTPException, OperationRejected):
        return False


@router.post("/multiroom/scenarios/{scenario_id}/preview")
async def preview_multiroom_scenario(scenario_id: int, db: Session = Depends(get_db)) -> dict:
    row, devices, station, revision = _scenario_snapshot(db, scenario_id)
    master, *members = devices
    protected = [device.device_id for device in devices if is_protected_device(device)]
    preserve_volumes = bool(row.preserve_volumes)
    current_volumes = []
    if preserve_volumes:
        for device in devices:
            skip = is_protected_device(device)
            current_volumes.append({
                "device_id": device.device_id, "name": device.name,
                "volume": None if skip else await _read_volume(device),
                "read_skipped": "protected_device" if skip else None,
            })
            if not _scenario_current(db, scenario_id, revision):
                raise _scenario_conflict()
    return {
        "id": scenario_id, "revision": revision, "dry_run": True, "scenario": row.name,
        "master_device_id": master.device_id, "member_device_ids": [d.device_id for d in members],
        "preset_type": "BASSWIESN_MULTIROOM_PRESET", "stored_on_radio": False, "requires_basswiesn": True,
        "activation_contract": "MANUAL_WEBUI", "hardware_button_activation": "NOT_IMPLEMENTED",
        "zone_xml": zone_payload(master, members), "station_id": row.station_id,
        "station": station.name if station else "", "stream_url": station.stream_url if station else "",
        "volume": row.volume if preserve_volumes or row.volume is not None else 5,
        "preserve_volumes": preserve_volumes, "current_volumes": current_volumes,
        "protected_devices": protected, "blocked": bool(protected) or not members,
        "trigger": {"device_id": row.trigger_device_id, "button": row.trigger_button, "active": False,
                    "note": "Zuordnung wird nur gespeichert; kein automatischer Hardwaretasten-Consumer ist aktiv."},
        "memory_check": memory_check_plan(master),
    }


@router.post("/multiroom/scenarios/{scenario_id}/activate")
async def activate_multiroom_scenario(
    scenario_id: int, payload: object = Body(default=None), db: Session = Depends(get_db),
) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"confirm", "revision"} or payload["confirm"] is not True:
        raise _scenario_conflict()
    try:
        row, devices, _, revision = _scenario_snapshot(db, scenario_id)
    except (HTTPException, OperationRejected):
        raise _scenario_conflict() from None
    if payload["revision"] != revision or len(devices) < 2:
        raise _scenario_conflict()
    name = row.name
    result = await _set_checked({
        "master_device_id": devices[0].device_id,
        "member_device_ids": [device.device_id for device in devices[1:]],
        "station_id": row.station_id,
        "volume": row.volume if row.volume is not None else 5,
        "preserve_volumes": bool(row.preserve_volumes),
        "latency_mode": "SYNC_TO_ZONE",
        "dry_run": False,
        "memory_checked": True,
    }, db, scenario_current=lambda: _scenario_current(db, scenario_id, revision))
    return {"id": scenario_id, "revision": revision, "scenario": name,
            "preset_type": "BASSWIESN_MULTIROOM_PRESET", "activation_contract": "MANUAL_WEBUI",
            "activated": True, "result": result}


@router.delete("/multiroom/scenarios/{scenario_id}")
async def delete_multiroom_scenario(scenario_id: int, db: Session = Depends(get_db)) -> dict:
    row = MultiroomRepository(db).scenario(scenario_id)
    if row is None:
        raise HTTPException(status_code=404, detail="scenario not found")
    name = row.name
    db.delete(row)
    db.commit()
    write_masterlog("multiroom_scenario_deleted", scenario_id=scenario_id, name=name)
    return {"id": scenario_id, "name": name, "deleted": True, "preset_type": "BASSWIESN_MULTIROOM_PRESET"}


@router.delete("/schedules")
async def clear_schedules(db: Session = Depends(get_db)) -> dict:
    deleted = MultiroomRepository(db).clear_schedules()
    invalidate_claims(db)
    db.commit()
    return {"deleted": deleted}
