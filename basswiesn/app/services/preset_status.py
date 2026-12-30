"""On-demand preset diagnostics. Cached status never creates an external transport."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from typing import Protocol

from sqlalchemy import func
from sqlalchemy.orm import Session

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import ConfigBackup, Device, Preset, PresetMutation, RuntimeState, Station, utc_now
from basswiesn.app.services.device_state import (
    load_runtime_state, merge_provider_maps, parse_service_availability_xml, parse_sources_xml,
)
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.network_security import validate_outbound_http_url
from basswiesn.app.services.offline_mode import external_request_decision
from basswiesn.app.services.preset_checks import Readback, Record, evaluate_slot
from basswiesn.app.services.preset_contract import preset_summaries_from_xml
from basswiesn.app.services.preset_observation import validated_preset_count
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.provider_health_observation import playback_binding_started_at
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.station_activation import station_art_mode


class PresetReader(Protocol):
    async def get_xml(self, path: str) -> str: ...


ReaderFactory = Callable[[Device], PresetReader]


class StreamProbe(Protocol):
    def __call__(self, url: str, /, *, public_only: bool = False) -> Awaitable[Record]: ...


def latest_mutations(db: Session, identity: str) -> dict[int, PresetMutation]:
    """One bounded result set, independent of how many revisions a button has."""
    ranked = db.query(
        PresetMutation.id.label("pk"),
        func.row_number().over(
            partition_by=PresetMutation.button, order_by=(PresetMutation.revision.desc(), PresetMutation.id.desc()),
        ).label("position"),
    ).filter(PresetMutation.device_id == identity).subquery()
    rows = db.query(PresetMutation).join(ranked, ranked.c.pk == PresetMutation.id).filter(ranked.c.position == 1)
    return {row.button: row for row in rows}


def _check_claims(root: ET.Element, identity: str) -> None:
    # As in device_state, absent IDs are different from explicitly empty or
    # conflicting IDs. Unlike provider-only reads, a conflict invalidates the
    # *entire* observation, not just this endpoint's availability flag.
    for node in root.iter():
        for key, value in node.attrib.items():
            if key.lower() == "deviceid" and value.strip().upper() != identity.upper():
                raise IdentityMismatch("preset observation belongs to another radio")


def _unwrap_legacy(xml: str, root: ET.Element) -> str:
    # The read-only checker also accepts the existing single-wrapper fixture.
    # Never relax the write comparator or change the stored bytes.
    if "<wrapper" not in xml:
        return xml
    for slot in root.findall("preset"):
        if len(slot) != 1 or slot[0].tag != "wrapper":
            continue
        wrapper = slot[0]
        if (len(wrapper) != 1 or wrapper[0].tag != "ContentItem" or (wrapper.text or "").strip()
                or (wrapper.tail or "").strip()):
            raise ValueError("ambiguous preset wrapper")
        slot[0] = wrapper[0]
    return ET.tostring(root, encoding="unicode")


def _rows(xml: str, identity: str) -> tuple[dict[int, Record], bool]:
    if not isinstance(xml, str) or len(xml.encode()) > 131072:
        raise ValueError("invalid preset XML")
    root = parse_xml(xml)
    _check_claims(root, identity)
    normalized = _unwrap_legacy(xml, root)
    count = validated_preset_count(normalized, identity)
    rows = {item["button"]: item for item in preset_summaries_from_xml(normalized)}
    if len(rows) != count:
        raise ValueError("incomplete preset projection")
    return rows, "deviceID" in root.attrib


async def _provider_xml(reader: PresetReader, path: str, identity: str) -> str:
    try:
        xml = await reader.get_xml(path)
        root = parse_xml(xml)
    except IdentityMismatch:
        raise
    except Exception:
        return ""
    _check_claims(root, identity)
    return xml


async def _providers(reader: PresetReader, identity: str) -> dict[str, Record]:
    # The two provider endpoints are independent and model-dependent. A missing
    # observation must not resurrect an earlier green report from runtime state.
    observed_at = utc_now().isoformat()
    _, sources = parse_sources_xml(
        await _provider_xml(reader, "/sources", identity), observed_at, expected_device_id=identity,
    )
    _, availability = parse_service_availability_xml(
        await _provider_xml(reader, "/serviceAvailability", identity), observed_at, expected_device_id=identity,
    )
    return merge_provider_maps(sources, availability)


async def _refresh(db: Session, device: Device, client: ReaderFactory) -> Readback:
    require_unprotected_device(device, action="preset_status", requester="preset_checker",
                               method="GET", endpoint="/presets")
    identity = device.device_id
    if not identity.strip() or not device.ip_address:
        return Readback(True, {}, None, {}, "RADIO_TARGET_MISSING")
    try:
        reader = client(device)
        xml = await reader.get_xml("/presets")
        rows, identified = _rows(xml, identity)
        providers = await _providers(reader, identity)
        # Older radios omit deviceID on /presets. On this path only, confirm
        # the live address before publishing or replacing the usable snapshot.
        if not identified:
            bound_xml(await reader.get_xml("/info"), identity, "info")
    except IdentityMismatch:
        return Readback(True, {}, None, {}, "RADIO_IDENTITY_MISMATCH")
    except Exception as exc:
        return Readback(True, {}, None, {}, f"RADIO_READ_FAILED ({type(exc).__name__})")
    require_unprotected_device(device, action="preset_status", requester="preset_checker",
                               method="GET", endpoint="/presets")
    snapshot = ConfigBackup(device_id=identity, path="/presets", content=xml)
    db.add(snapshot)
    db.commit()
    db.refresh(snapshot)
    return Readback(True, rows, snapshot.created_at.isoformat(), providers)


def _cached(db: Session, identity: str) -> Readback:
    snapshot = db.query(ConfigBackup).filter_by(device_id=identity, path="/presets").order_by(
        ConfigBackup.created_at.desc(), ConfigBackup.id.desc(),
    ).first()
    _, runtime = load_runtime_state(db, identity)
    if not isinstance(runtime, dict):
        runtime = {}
    providers = runtime.get("providers")
    providers = {k: v for k, v in providers.items() if isinstance(v, dict)} if isinstance(providers, dict) else {}
    binding = playback_binding_started_at(runtime)
    if snapshot is None:
        return Readback(False, {}, None, providers, "Radio noch nicht ausdrücklich gelesen", binding)
    try:
        rows, _ = _rows(snapshot.content, identity)
    except (ValueError, ET.ParseError, LookupError, RecursionError):
        return Readback(False, {}, None, providers, "Gespeicherte Presets sind nicht verlässlich lesbar", binding)
    return Readback(False, rows, snapshot.created_at.isoformat(), providers, binding=binding)


async def _probe_station(db: Session, station: Station, stream_probe: StreamProbe) -> Record:
    # Mirror Orion's local descriptor, never a URL supplied by /presets.
    configured = (station.stream_url or "").strip()
    effective = (station.stream_url_resolved or configured).strip()
    if not configured or not effective:
        return {}
    for target in dict.fromkeys((configured, effective)):
        decision = external_request_decision(
            db, service="preset_checker", url_or_host=target,
            reason="explicit preset stream check", required=True, stream_target=True, manual_action=True,
        )
        if not decision.allowed:
            return {"status": "UNKNOWN", "reachable": None, "reason": "blocked by Strict Offline Mode"}
    if effective != configured:
        # A distinct resolution can come from an imported backup. Both hosts
        # and every redirect must be public, even if direct LAN streams are allowed.
        if not validate_outbound_http_url(configured, public_only=True).ok:
            return {"status": "UNKNOWN", "reachable": None, "reason": "public stream origin not confirmed"}
        result = await stream_probe(effective, public_only=True)
    else:
        result = await stream_probe(configured)
    if result.get("reason_code") == "TIMEOUT" or (
        effective != configured and (result.get("protected") or result.get("reason_code") == "TARGET_UNVERIFIED")
    ):
        return {**result, "status": "UNKNOWN", "reachable": None}
    return result


async def _probe_stations(db: Session, stations: dict[int, Station], stream_probe: StreamProbe) -> dict[int, Record]:
    results: dict[int, Record] = {}
    for station in stations.values():
        try:
            results[station.id] = await _probe_station(db, station, stream_probe)
        except Exception:
            results[station.id] = {"status": "UNKNOWN", "reachable": None, "reason": "stream probe failed"}
    return results


def _sync_state(db: Session, identity: str) -> object:
    sync = db.query(RuntimeState).filter_by(key=f"preset_sync:{identity}").one_or_none()
    try:
        return json.loads(sync.value) if sync is not None else {}
    except (TypeError, ValueError):
        return {"status": "unbekannt", "last_error": "gespeicherter Sync-Status unlesbar"}


async def inspect_presets(
    db: Session, device: Device, *, probe: bool, client: ReaderFactory, stream_probe: StreamProbe,
) -> Record:
    """Only explicit True authorizes out-of-process I/O, including direct Python calls."""
    identity = device.device_id
    readback = await _refresh(db, device, client) if probe is True else _cached(db, identity)
    presets = db.query(Preset).filter_by(device_id=identity).filter(Preset.button.between(1, 6))
    local = {row.button: row for row in presets}
    station_ids = {row.station_id for row in local.values() if row.station_id}
    stations = {s.id: s for s in db.query(Station).filter(Station.id.in_(station_ids))} if station_ids else {}
    probes = await _probe_stations(db, stations, stream_probe) if readback.live and not readback.error else {}
    mutations = latest_mutations(db, identity)
    art_mode = station_art_mode(db, identity)
    checked_at = utc_now()
    slots = []
    for button in range(1, 7):
        row = local.get(button)
        station = stations.get(row.station_id) if row and row.station_id else None
        slots.append(evaluate_slot(
            button, readback, checked_at, row=row, station=station, stream=probes.get(station.id, {}) if station else {},
            mutation=mutations.get(button), art_mode=art_mode,
        ))
    return {
        "device_id": identity, "radio_ip": device.ip_address, "radio_error": readback.error,
        "slots": slots, "radio_xml": "", "sync_state": _sync_state(db, identity),
        "probe_performed": readback.live, "verification_scope": "READ_ONLY_CONFIGURATION_AND_REACHABILITY",
        "audio_playback_verified": False, "physical_button_verified": False,
        "radio_snapshot_source": "/presets" if readback.observed_at else "", "radio_observed_at": readback.observed_at,
    }
