from typing import Any
from html import escape as html_escape
import asyncio
import json
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from basswiesn.app.db import get_db
from basswiesn.app.db.settings import find_setting
from basswiesn.app.config import get_settings
from basswiesn.app.core.setup_mode import is_yes_confirmation
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.repositories.device_repository import DeviceRepository
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.repositories.diagnostics import DiagnosticsRepository
from basswiesn.app.models import ConfigBackup, Device, Preset, PresetProfile, TelemetryEvent, Setting, utc_now
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services.catalogs import (
    DISPLAY_METADATA_MODES,
    RADIO_LOG_CLI17000_COMMANDS,
    RADIO_LOG_HTTP_ENDPOINTS,
    RADIO_LOG_SSH_PLAN,
    SETTINGS_CATALOG as SETTINGS_CATALOG,
    STOCKHOLM_LANGUAGES,
    TELNET_COMMANDS,
    TIME_ZONES,
)
from basswiesn.app.services.orion import StationDescriptor
from basswiesn.app.routers.station_requests import location_or_409 as _station_location_or_409
from basswiesn.app.services.xml import content_item_xml
from basswiesn.app.services.device_service import device_summary
from basswiesn.app.services.device_state import availability_label, read_device_state
from basswiesn.app.services.diagnostics import build_support_bundle
from basswiesn.app.services.global_support import build_global_support
from basswiesn.app.services.telemetry_analysis import emulation_gaps, telemetry_export_csv, telemetry_export_json, telemetry_report_html, telemetry_summary
from basswiesn.app.services.capabilities import capability_flags
from basswiesn.app.services.provider_registry import provider_rows
from basswiesn.app.services.device_identity_service import DeviceIdentityService
from basswiesn.app.services.stream_compat import analyze_stream_url
from basswiesn.app.services.tls import ensure_tls_files as ensure_tls_files
from basswiesn.app.services.history_read import duration_seconds as _duration_seconds, recent_history
from basswiesn.app.services.history_read import split_csv as _split_csv  # noqa: F401 - legacy callers
from basswiesn.app.services.playback_statistics import playback_statistics
from basswiesn.app.services.history_reports import observed_session, record_client_report
from basswiesn.app.services.offline_mode import external_request_decision, record_dependency
from basswiesn.app.services.network_security import (
    pinned_http_target,
    validate_outbound_http_url,
)
from basswiesn.app.services.protected_devices import is_device_access_protected, require_unprotected_device
from basswiesn.app.services.device_readiness import cached_readiness, probe_readiness
from basswiesn.app.adapters.legacy_cli import send_cli17000 as _send_cli17000
from basswiesn.app.services.support_export import SupportBundleTooLarge, redact_payload, redact_text
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.services.radio_commands import ControlFailure, key_command, power_command
from basswiesn.app.db.repositories import DeviceIdentityRepository
from basswiesn.app.services.artwork import cache_artwork, choose_artwork
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.routers.shared import (
    device_or_404 as _device_or_404,
    enforce_ip_write_guard,
    memory_check_plan as _memory_check_plan,
    control_error_response,
    require_memory_checked as _require_memory_checked,
    setting_plan as _setting_plan,
    summarize_payload as _summarize_payload,
)
from basswiesn.app.services.ssh_persistence import WRITE_COMMAND as SSH_PERSISTENCE_COMMAND
from basswiesn.app.services.ssh_persistence import SshPersistenceError, enable_persistence
from basswiesn.app.services.direct_selection import SelectionError, select_direct
from basswiesn.app.services.display_preview import (
    _battery_metadata as _battery_metadata,
    _build_display_status_label, _direct_metadata_select_xml, _display_clock_label,
    _display_metadata_fields, _display_xml_root, _network_signal_metadata,
    _now_playing_metadata, read_display_sources,
)
from basswiesn.app.services.wireless_diagnostics import WirelessDiagnosticError, wireless_diagnostics
from basswiesn.app.services.manual_radio_commands import ManualCommand, ManualCommandError, execute_manual_command
from basswiesn.app.services.native_station_search import NativeSearchError, search_native
from basswiesn.app.services.factory_reset import FactoryResetError, request_factory_reset
from basswiesn.app.services import setup_inspection
from basswiesn.app.services.setup_inspection import _run_ssh_readonly_command, _xml_text
from basswiesn.app.services.setup_planning import (
    _cloud_route_targets as _cloud_route_targets,
    _guided_setup_steps as _guided_setup_steps,
    _setup_cli17000_commands as _setup_cli17000_commands,
    _setup_cli17000_commands_from_values as _setup_cli17000_commands_from_values,
    _setup_wizard_steps as _setup_wizard_steps,
)
from basswiesn.app.services.setup_rebuild.candidates import candidate_from_device
from basswiesn.app.services.setup_rebuild.cli17000 import factory_reset as cli_factory_reset
from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter
from basswiesn.app.services.settings_contract import (
    IdentityMismatch, SettingNotReported, SettingPlan, device_name, read_bass_capabilities,
    read_setting, read_setting_element, setting_response,
)
from basswiesn.app.services.device_settings_writer import apply_settings, SettingsOperationError, verify_settings_identity

router = APIRouter(prefix="/api", tags=["api"])

_ONLINE_ARTWORK_LOCKS = tuple(asyncio.Lock() for _ in range(32))


@router.get("/devices/status-badges")
async def device_status_badges(db: Session = Depends(get_db)) -> list[dict]:
    """DB-only: opening the dashboard never contacts a radio."""
    return [cached_readiness(db, device.device_id) for device in DeviceRepository(db).list_by_name()]


@router.post("/devices/{device_id}/diagnostics/readiness")
async def device_readiness_probe(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    if payload.get("confirm_read_only") is not True:
        raise HTTPException(status_code=400, detail={"error": "explicit_read_only_confirmation_required"})
    return await probe_readiness(_device_or_404(db, device_id), db,
                                client_factory=SoundTouchClient, ssh_runner=_run_ssh_readonly_command)


@router.get("/devices/ui-capabilities")
async def device_ui_capabilities(db: Session = Depends(get_db)) -> list[dict]:
    result = []
    for device in DeviceRepository(db).list_by_name():
        flags, known = capability_flags(device.capabilities_xml)
        result.append({"device_id": device.device_id, "features": flags, "has_capability_data": known})
    return result


@router.get("/devices/{device_id}/state")
async def device_state(device_id: str, db: Session = Depends(get_db)) -> dict:
    return await read_device_state(_device_or_404(db, device_id), db)


@router.get("/devices/{device_id}/provider-status")
async def device_provider_status(device_id: str, db: Session = Depends(get_db)) -> dict:
    state = await read_device_state(_device_or_404(db, device_id), db)
    runtime = state["runtime_state"]
    sources = runtime.get("provider_state") or []
    parsed_providers = runtime.get("providers") or {}
    providers = []
    for service in provider_rows():
        name = service["name"]
        parsed = parsed_providers.get(name, {})
        available = parsed.get("available")
        visible = bool(parsed.get("source_observed")) if sources else None
        providers.append({
            "name": name,
            "provider_id": service["provider_id"],
            "registered": visible,
            "visible_in_sources": visible,
            "available": available,
            "ready": parsed.get("ready"),
            "availability": availability_label(available),
            "source_status": parsed.get("source_status", ""),
            "source_available": parsed.get("source_available"),
            "service_status": parsed.get("service_status", ""),
            "service_available": parsed.get("service_available"),
            "oauth_dummy_injected": service["auth_model"] == "oauth" and any(
                item.get("credential_present") for item in sources if item.get("source") == name
            ),
            "auth_model": service["auth_model"],
            "can_add": service["can_add"],
            "can_remove": service["can_remove"],
        })
    return {"device_id": device_id, "providers": providers, "runtime_state": runtime}


@router.get("/diagnostics/telemetry/summary")
def diagnostics_telemetry_summary(range: str = "24h", db: Session = Depends(get_db)) -> dict:
    return telemetry_summary(db, range)


@router.get("/diagnostics/telemetry/export")
def diagnostics_telemetry_export(format: str = "json", range: str = "24h", db: Session = Depends(get_db)) -> Response:
    if format == "csv":
        return Response(telemetry_export_csv(db, range), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="basswiesn-telemetry.csv"'})
    return Response(telemetry_export_json(db, range), media_type="application/json", headers={"Content-Disposition": 'attachment; filename="basswiesn-telemetry.json"'})


@router.get("/diagnostics/telemetry/report", response_class=HTMLResponse)
def diagnostics_telemetry_report(range: str = "24h", db: Session = Depends(get_db)) -> str:
    return telemetry_report_html(db, range)


@router.get("/diagnostics/emulation-gaps")
async def diagnostics_emulation_gaps(db: Session = Depends(get_db)) -> dict:
    return emulation_gaps(db)


# Compatibility aliases; new code uses the dedicated runtime health service.
from basswiesn.app.services.listener_health import http_service_status as _http_service_status  # noqa: F401
from basswiesn.app.services.runtime_health import (
    manifest_candidates as _manifest_candidates,
    validate_manifest_data as _validate_manifest_data,  # noqa: F401 - compatibility alias
    release_healthcheck as _release_healthcheck,  # noqa: F401 - compatibility alias
)


def _manifest_status(*, required: bool | None = None) -> dict:
    from basswiesn.app.services import runtime_health
    return runtime_health.manifest_status(required=required, candidates=_manifest_candidates())


@router.get("/support-bundle")
def global_support_bundle(db: Session = Depends(get_db)) -> StreamingResponse:
    try:
        bundle = build_global_support(db, manifest=_manifest_status())
    except SupportBundleTooLarge as exc:
        raise HTTPException(status_code=413, detail="support bundle exceeds the configured size limit") from exc
    return StreamingResponse(bundle, media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="support_bundle.zip"'})


@router.get("/devices/{device_id}/support-bundle")
async def support_bundle(device_id: str, db: Session = Depends(get_db)) -> StreamingResponse:
    device = _device_or_404(db, device_id)
    try:
        bundle = await build_support_bundle(device, db)
    except SupportBundleTooLarge as exc:
        raise HTTPException(status_code=413, detail="support bundle exceeds the configured size limit") from exc
    filename = f"basswiesn-support-{re.sub(r'[^A-Za-z0-9_.-]', '_', device.device_id)}.zip"
    return StreamingResponse(bundle, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/diagnostics/support-bundle")
async def diagnostics_support_bundle(device_id: str = "", db: Session = Depends(get_db)) -> StreamingResponse:
    devices = DeviceRepository(db)
    device = devices.get_by_device_id(device_id) if device_id else devices.most_recent()
    if device is None:
        raise HTTPException(status_code=404, detail="no device available for support bundle")
    return await support_bundle(device.device_id, db)


# Keep the old internal read helpers usable for callers injecting a read-only
# runner. Setup itself imports its services directly, never this router.
async def _read_ssh_hosts(ip_address: str, username: str = "root") -> dict[str, Any]:
    return await setup_inspection._read_ssh_hosts(ip_address, username, runner=_run_ssh_readonly_command)


async def _read_ssh_setup_override(ip_address: str, username: str = "root") -> dict[str, Any]:
    return await setup_inspection._read_ssh_setup_override(ip_address, username, runner=_run_ssh_readonly_command)


async def _capture_radio_logs(device: Device, db: Session, reason: str = "manual", include_cli: bool = True) -> dict:
    client = SoundTouchClient(device.ip_address)
    captured: list[dict] = []
    failed: list[dict] = []
    for endpoint in RADIO_LOG_HTTP_ENDPOINTS:
        try:
            payload = await client.get_xml(endpoint)
        except Exception as exc:
            failed.append({"source": "http", "endpoint": endpoint, "error": str(exc)})
            continue
        event = TelemetryEvent(
            device_id=device.device_id,
            event_type=f"radio_log_http:{reason}",
            endpoint=endpoint,
            payload=payload,
            parsed_summary=_summarize_payload(payload),
        )
        db.add(event)
        db.add(ConfigBackup(device_id=device.device_id, path=f"radio-log/{reason}/http{endpoint}", content=payload))
        captured.append({"source": "http", "endpoint": endpoint, "bytes": len(payload)})
        if endpoint == "/info":
            device.info_xml = payload
        elif endpoint in {"/supportedURLs", "/capabilities"} and not device.capabilities_xml:
            device.capabilities_xml = payload
    if include_cli:
        try:
            cli_output = await _send_cli17000(device.ip_address, RADIO_LOG_CLI17000_COMMANDS, timeout=5.0)
        except Exception as exc:
            failed.append({"source": "cli17000", "endpoint": "commands", "error": str(exc), "commands": RADIO_LOG_CLI17000_COMMANDS})
        else:
            event = TelemetryEvent(
                device_id=device.device_id,
                event_type=f"radio_log_cli17000:{reason}",
                endpoint="cli17000",
                payload=cli_output,
                parsed_summary=_summarize_payload(cli_output),
            )
            db.add(event)
            db.add(ConfigBackup(device_id=device.device_id, path=f"radio-log/{reason}/cli17000.txt", content=cli_output))
            captured.append({"source": "cli17000", "endpoint": "commands", "bytes": len(cli_output), "commands": RADIO_LOG_CLI17000_COMMANDS})
    if captured:
        device.last_seen = utc_now()
    return {"reason": reason, "captured": captured, "failed": failed, "ssh_readonly_plan": RADIO_LOG_SSH_PLAN}


def _validate_device_name(name: object) -> str:
    try:
        return device_name(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _device_summary(device: Device) -> dict:
    return device_summary(device)


PERSISTENT_SSH_PLAN = [
    "Firmware remote_services_enabled returns true when /etc/remote_services, /mnt/nv/remote_services or /tmp/remote_services exists.",
    "Temporary SSH bootstrap uses /tmp/remote_services plus /etc/init.d/sshd start.",
    "Persistent SSH marker is /mnt/nv/remote_services; this survives reboot on the device persistence partition.",
    "Mathias toolkit also has an rc.local fallback that touches /tmp/remote_services and starts sshd at boot; basswiesn keeps that as manual lab information only.",
    "Before enabling: verify live /info against the exact stored hardware profile and read the fixed marker state over existing SSH.",
    "Persist a hashed START snapshot and intent, recheck preconditions, then write once and independently read back. Reboot persistence remains unverified; no reboot is performed.",
]


def _persistent_ssh_command() -> str:
    return SSH_PERSISTENCE_COMMAND


def _safe_source_token(value: object, default: str = "TUNEIN") -> str:
    token = str(value or default).strip().upper()
    if not re.fullmatch(r"[A-Z0-9_:-]{1,64}", token):
        raise HTTPException(status_code=400, detail="invalid source token")
    return token


def _safe_source_account(value: object) -> str:
    account = str(value or "").strip()
    if len(account) > 128 or any(ch in account for ch in "<>\"&"):
        raise HTTPException(status_code=400, detail="invalid source account")
    return account


def _search_station_xml(source: object, source_account: object, query: object) -> str:
    query_text = str(query or "").strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="search query is required")
    if len(query_text) > 120:
        raise HTTPException(status_code=400, detail="search query is too long")
    source_text = _safe_source_token(source)
    account = _safe_source_account(source_account)
    account_attr = f' sourceAccount="{html_escape(account, quote=True)}"' if account else ""
    return f'<search source="{source_text}"{account_attr}>{html_escape(query_text)}</search>'


def _add_station_xml(source: object, source_account: object, token: object, name: object) -> str:
    token_text = str(token or "").strip()
    station_name = str(name or "").strip()
    if not token_text or len(token_text) > 256 or any(ch in token_text for ch in "<>\"&"):
        raise HTTPException(status_code=400, detail="valid station token is required")
    if not station_name or len(station_name) > 128:
        raise HTTPException(status_code=400, detail="station name is required")
    source_text = _safe_source_token(source)
    account = _safe_source_account(source_account)
    account_attr = f' sourceAccount="{html_escape(account, quote=True)}"' if account else ""
    return f'<addStation source="{source_text}"{account_attr} token="{html_escape(token_text, quote=True)}"><name>{html_escape(station_name)}</name></addStation>'


def _parse_search_station_results(xml: str) -> dict:
    root = _display_xml_root(xml)
    if root is None:
        return {"songs": [], "artists": [], "stations": [], "raw_summary": _summarize_payload(xml)}
    result: dict[str, list[dict]] = {"songs": [], "artists": [], "stations": []}
    for group in result:
        for node in root.findall(f".//{group}/searchResult"):
            result[group].append({
                "source": node.attrib.get("source", root.attrib.get("source", "")),
                "sourceAccount": node.attrib.get("sourceAccount", root.attrib.get("sourceAccount", "")),
                "token": node.attrib.get("token", ""),
                "name": node.findtext("name", ""),
                "artist": node.findtext("artist", ""),
                "album": node.findtext("album", ""),
                "logo": node.findtext("logo", ""),
                "description": node.findtext("description", ""),
            })
    result["raw_summary"] = _summarize_payload(xml)
    return result


def _parse_bass_capabilities(xml: str, *, identity: str | None = None) -> dict:
    return {**read_bass_capabilities(xml, identity), "raw_summary": _summarize_payload(xml)}


def _parse_zone_summary(xml: str) -> dict:
    root = _display_xml_root(xml)
    if root is None:
        return {"master": "", "members": [], "raw_summary": _summarize_payload(xml)}
    members = []
    for node in root.findall(".//member"):
        members.append({"deviceID": (node.text or "").strip(), "ipaddress": node.attrib.get("ipaddress", "")})
    return {"master": root.attrib.get("master", ""), "members": members, "raw_summary": _summarize_payload(xml)}


def _name_source_plan_xml(source: object, name: object, source_account: object = "", raw_xml: object = "") -> str:
    custom = str(raw_xml or "").strip()
    if custom:
        if "<nameSource" not in custom or len(custom) > 1000:
            raise HTTPException(status_code=400, detail="custom nameSource XML must contain <nameSource and be short")
        return custom
    source_text = _safe_source_token(source)
    account = _safe_source_account(source_account)
    display_name = str(name or "").strip()
    if not display_name or len(display_name) > 63 or any(ch in display_name for ch in "<>\"&"):
        raise HTTPException(status_code=400, detail="source label is required and must be XML-safe")
    account_attr = f' sourceAccount="{html_escape(account, quote=True)}"' if account else ""
    return f'<nameSource source="{source_text}"{account_attr}><name>{html_escape(display_name)}</name></nameSource>'

def _setting_payload(setting: str, value: object) -> tuple[str, str]:
    plan = _setting_plan(setting, value)
    return plan.path, plan.xml


def _setting_value(setting: str, xml_text: str) -> object:
    return read_setting(setting, xml_text)


async def _apply_settings_transaction(db: Session, device: Device, plans: list[SettingPlan],
                                      payload: dict, art_mode: str | None = None) -> dict:
    previous = payload.get("expected_previous")
    previous_keys = {p.setting for p in plans} | ({"station_art_mode"} if art_mode is not None else set())
    if previous is not None and (not isinstance(previous, dict) or set(previous) - previous_keys):
        raise HTTPException(status_code=400, detail="expected_previous must map requested settings")
    try:
        return await apply_settings(db, device, plans, client_factory=SoundTouchClient,
                                    guard=enforce_ip_write_guard, expected_previous=previous, art_mode=art_mode)
    except SettingsOperationError as exc:
        raise HTTPException(status_code=409, detail=exc.result) from None


@router.post("/devices/{device_id}/rename")
async def rename_device(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    plan = _setting_plan("name", payload.get("name"))
    preview = {"dry_run": True, "device_id": device.device_id, "target": device.ip_address,
               "path": plan.path, "xml": plan.xml}
    if payload.get("dry_run", True):
        return preview
    result = await _apply_settings_transaction(db, device, [plan], payload)
    change = next(iter(result["changed"]), {})
    return {**preview, **result, "dry_run": False, "verified": plan.expected,
            "response": change.get("response", ""), "transport_uncertain": change.get("transport_uncertain", False),
            "persistence": change.get("persistence", {"updated": False, "reason": "Already current; reboot persistence not tested"})}


@router.get("/devices/{device_id}/settings")
async def device_settings(device_id: str, probe: bool = False, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    specs = [
        {"key": "volume", "label": "Volume", "kind": "range", "min": 0, "max": 100, "path": "/volume"},
        {"key": "bass", "label": "Bass", "kind": "range", "min": -9, "max": 0, "path": "/bass"},
        {"key": "clockDisplay", "label": "Clock display", "kind": "choice", "values": ["true", "false"], "path": "/clockDisplay"},
        {"key": "clockConfig", "label": "Timezone / time format", "kind": "clockConfig", "values": TIME_ZONES, "path": "/clockDisplay"},
        {"key": "language", "label": "Language", "kind": "choice", "values": [item["code"] for item in STOCKHOLM_LANGUAGES], "path": "/language"},
        {"key": "systemtimeout", "label": "System timeout", "kind": "number", "path": "/systemtimeout"},
        {"key": "auto_standby_minutes", "label": "Auto standby minutes", "kind": "number", "path": "/systemtimeout"},
        {"key": "powersaving", "label": "Power saving", "kind": "choice", "values": ["true", "false"], "path": "/systemtimeout"},
        {"key": "rebroadcastlatencymode", "label": "Rebroadcast latency", "kind": "choice", "values": ["SYNC_TO_ZONE", "SYNC_TO_ROOM"], "path": "/rebroadcastlatencymode"},
    ]
    current: dict[str, object] = {}
    raw: dict[str, str] = {}
    now_playing: dict[str, object] = {}
    if probe:
        require_unprotected_device(device, action="settings_read", requester="settings_probe")
        target = (device.id, device.device_id, device.ip_address)
        client = SoundTouchClient(device.ip_address, device_id=device.device_id,
                                  request_purpose="settings_read", trigger="explicit_settings_probe")
        info_xml = await client.get_xml("/info")
        try:
            info = setting_response(info_xml, device.device_id)
        except (ValueError, LookupError, ET.ParseError):
            raise HTTPException(status_code=409, detail="IDENTITY_MISMATCH: settings probe stopped") from None
        if info.tag != "info" or info.get("deviceID", "").strip().upper() != device.device_id.strip().upper():
            raise HTTPException(status_code=409, detail="IDENTITY_MISMATCH: settings probe stopped")
        raw["name"] = info_xml
        current["name"] = info.findtext("name", "")
        # Several UI fields share one device endpoint. Read each path once.
        by_path: dict[str, str] = {}
        failed_paths: dict[str, Exception] = {}
        for spec in specs:
            try:
                if spec["path"] in failed_paths:
                    raise failed_paths[spec["path"]]
                if spec["path"] not in by_path:
                    try:
                        by_path[spec["path"]] = await client.get_xml(spec["path"])
                    except Exception as exc:
                        # One unavailable route must not cause a timeout for
                        # each field mapped to it. Do not manufacture defaults.
                        failed_paths[spec["path"]] = exc
                        raise
                raw[spec["key"]] = by_path[spec["path"]]
                observed = setting_response(by_path[spec["path"]], device.device_id)
                current[spec["key"]] = read_setting_element(spec["key"], observed)
            except IdentityMismatch:
                raise HTTPException(status_code=409, detail="IDENTITY_MISMATCH: settings probe stopped") from None
            except SettingNotReported:
                # This setting and a different, valid field share an endpoint.
                current[spec["key"]] = None
                spec.update(availability="NOT_REPORTED", writable=False)
            except Exception as exc:
                current[spec["key"]] = f"ERROR: {type(exc).__name__}"
        try:
            # The settings view does not own the active station or its preset.
            # A partial now-playing read must not overwrite a newer player poll.
            now_xml = await client.get_xml("/now_playing")
            setting_response(now_xml, device.device_id)
            raw["now_playing"] = now_xml
            now_playing = _now_playing_metadata(now_xml)
            current["source"] = now_playing.get("source") or ""
            current["playback_state"] = now_playing.get("playback_state") or ""
        except IdentityMismatch:
            raise HTTPException(status_code=409, detail="IDENTITY_MISMATCH: settings probe stopped") from None
        except Exception as exc:
            raw["now_playing"] = f"ERROR: {type(exc).__name__}"
        art_setting = find_setting(db, f"station_art_mode:{device.device_id}")
        current["station_art_mode"] = art_setting.value if art_setting else "radio_symbol"
        db.commit()
        # A concurrent rediscovery can move the device during the final
        # read. Do not label old measurements with the refreshed address.
        if DeviceRepository(db).current_polling_target(*target) is None:
            raise HTTPException(status_code=409, detail="IDENTITY_MISMATCH: settings target changed")
    return {"device_id": device.device_id, "ip_address": device.ip_address, "radio_ip": device.ip_address, "firmware": device.firmware, "settings": specs, "current": current, "raw": raw, "now_playing": now_playing}


@router.post("/devices/{device_id}/settings/{setting}")
async def set_device_setting(device_id: str, setting: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    if setting == "name":
        raise HTTPException(status_code=400, detail="use the rename route")
    plan = _setting_plan(setting, payload.get("value"))
    preview = {"dry_run": True, "device_id": device.device_id, "target": device.ip_address,
               "path": plan.path, "xml": plan.xml, "memory_check": _memory_check_plan(device)}
    if payload.get("dry_run", True):
        return preview
    if setting == "bass":
        # A browser's earlier range sample cannot authorise a later change.
        if payload.get("dry_run") is not False:
            raise HTTPException(status_code=400, detail="Expected Boolean dry_run")
        enforce_ip_write_guard(db, device)
        probe = await _bass_probe(device, include_actual=True)
        limits = probe["capabilities"]
        if probe["actual"] is None or not limits["bassMin"] <= plan.expected <= limits["bassMax"]:
            raise HTTPException(status_code=409, detail="BASS_RANGE_UNCONFIRMED")
        if payload.get("expected_previous") is None:
            payload = {**payload, "expected_previous": {"bass": probe["actual"]}}
    result = await _apply_settings_transaction(db, device, [plan], payload)
    change = next(iter(result["changed"]), {})
    return {**preview, **result, "dry_run": False, "response": change.get("response", ""),
            "verified": change.get("after", plan.expected),
            "transport_uncertain": change.get("transport_uncertain", False)}


@router.post("/devices/{device_id}/settings-apply")
async def apply_changed_device_settings(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    """Validate the entire batch, then delegate all writes and readbacks."""
    device = _device_or_404(db, device_id)
    requested = payload.get("values", {})
    if not isinstance(requested, dict):
        raise HTTPException(status_code=400, detail="values must be an object")
    allowed = {"name", "volume", "bass", "clockDisplay", "clockConfig", "language", "powersaving",
               "rebroadcastlatencymode", "station_art_mode"}
    unknown = sorted(set(requested) - allowed)
    if unknown:
        raise HTTPException(status_code=400, detail=f"unsupported settings: {', '.join(unknown)}")
    plans = []
    art_mode = None
    for setting, value in requested.items():
        if setting == "station_art_mode":
            if value not in ("radio_symbol", "station_logo", "no_station_logo"):
                raise HTTPException(status_code=400, detail="station_art_mode must be radio_symbol, station_logo or no_station_logo")
            art_mode = value
        else:
            plans.append(_setting_plan(setting, value))
    clock = next((p for p in plans if p.setting == "clockConfig"), None)
    enabled = next((p for p in plans if p.setting == "clockDisplay"), None)
    if clock and enabled and "userEnable" in clock.expected and clock.expected["userEnable"] != str(enabled.expected).lower():
        raise HTTPException(status_code=400, detail="conflicting clock display settings")
    if payload.get("dry_run", False):
        return {"dry_run": True, "device_id": device.device_id,
                "plans": [{"setting": p.setting, "path": p.path, "xml": p.xml} for p in plans],
                "station_art_mode": art_mode}
    return await _apply_settings_transaction(db, device, plans, payload, art_mode)


def _now_playing_has_audio(xml: str, preset: Preset | None = None) -> bool:
    try:
        root = parse_xml(xml or "")
    except (ET.ParseError, ValueError, LookupError):
        return False
    if (root.attrib.get("source") or "").upper() == "STANDBY":
        return False
    play_status = " ".join((root.findtext(path, "") or "") for path in ("playStatus", "playbackStatus")).strip().upper()
    if play_status in {"PLAY_STATE", "PLAYING", "PLAY"}:
        return True
    if play_status:
        return False
    content = root.find(".//ContentItem")
    location = content.attrib.get("location", "") if content is not None else ""
    return bool(preset and preset.location and location and location == preset.location)


@router.post("/devices/{device_id}/station/search-native")
async def native_station_search(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    if type(payload.get("dry_run", True)) is not bool:
        raise HTTPException(status_code=400, detail="dry_run must be a JSON boolean")
    xml = _search_station_xml(payload.get("source") or "TUNEIN", payload.get("sourceAccount"), payload.get("query"))
    if payload.get("dry_run", True):
        return {"dry_run": True, "device_id": device.device_id, "target": device.ip_address, "path": "/searchStation", "xml": xml, "note": "Native radio search; confirmed XML shape, real execution depends on configured service/account."}
    try:
        response = await search_native(db, device, xml, client_factory=SoundTouchClient,
                                       guard=enforce_ip_write_guard)
    except NativeSearchError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code,
            "automatic_retry": False, "message": "Native query not confirmed; no automatic retry."}) from None
    return {"dry_run": False, "device_id": device.device_id, "target": device.ip_address, "path": "/searchStation", "xml": xml, "results": _parse_search_station_results(response), "response": response}


@router.post("/devices/{device_id}/station/add-native")
async def native_station_add(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    xml = _add_station_xml(payload.get("source") or "TUNEIN", payload.get("sourceAccount"), payload.get("token"), payload.get("name"))
    try:
        command = ManualCommand.station(xml)
    except (ValueError, ET.ParseError):
        raise HTTPException(status_code=400, detail="Invalid native station request") from None
    return await _manual_command_response(db, device, command, payload)


async def _manual_command_response(db: Session, device: Device, command: ManualCommand, payload: dict):
    if type(payload.get("dry_run", True)) is not bool:
        raise HTTPException(status_code=400, detail="dry_run must be a JSON boolean")
    if payload.get("dry_run", True):
        return {**command.preview(), "device_id": device.device_id, "target": device.ip_address}
    if not _lab_mode_enabled(db):
        raise HTTPException(status_code=403, detail="This unverified radio operation requires LAB mode")
    if not is_yes_confirmation(payload.get("confirmation")) or payload.get("acknowledge_manual_recovery") is not True:
        raise HTTPException(status_code=409, detail="Explicit YES and manual-recovery acknowledgement required")
    operation_id = payload.get("operation_id")
    if not isinstance(operation_id, str) or not re.fullmatch(r"[a-f0-9]{32}", operation_id):
        raise HTTPException(status_code=400, detail="An explicit unique operation_id (32 lowercase hex characters) is required")
    enforce_ip_write_guard(db, device)
    try:
        result = await execute_manual_command(db, device, command, client_factory=SoundTouchClient,
            guard=enforce_ip_write_guard, operation_id=operation_id)
    except ManualCommandError as exc:
        raise HTTPException(status_code=502 if exc.detail["reconciliation_required"] else 409, detail=exc.detail) from None
    return JSONResponse(result, status_code=202)


@router.post("/devices/{device_id}/sources/name-plan")
async def source_name_plan(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    xml = _name_source_plan_xml(payload.get("source") or "AUX", payload.get("name"), payload.get("sourceAccount"), payload.get("xml"))
    return {"dry_run": True, "execution_enabled": False, "device_id": device.device_id, "target": device.ip_address, "path": "/nameSource", "xml": xml, "note": "Only planned because local sources confirm /nameSource exists but not enough model-safe write behavior. Execute manually only after real capture confirms payload."}


@router.post("/devices/{device_id}/bass-capabilities")
async def bass_capabilities_probe(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    if any(type(payload.get(field, False)) is not bool for field in ("dry_run", "include_actual")):
        raise HTTPException(status_code=400, detail="Expected Boolean flags")
    if payload.get("dry_run", True):
        return {"dry_run": True, "device_id": device.device_id, "target": device.ip_address, "path": "/bassCapabilities", "note": "Read-only GET; use result to clamp bass slider per model."}
    return await _bass_probe(device, include_actual=payload.get("include_actual", False))


async def _bass_probe(device: Device, *, include_actual: bool) -> dict:
    require_unprotected_device(device, action="settings_read", requester="bass_capabilities")
    client = SoundTouchClient(device.ip_address, device_id=device.device_id,
                              request_purpose="settings_read", trigger="explicit_bass_probe")
    identity = device.device_id.strip().upper()
    try:
        info = await client.get_xml("/info")
        observed = setting_response(info, identity)
        if observed.tag != "info" or not identity or observed.get("deviceID", "").strip().upper() != identity:
            raise ValueError
        xml = await client.get_xml("/bassCapabilities")
        limits = _parse_bass_capabilities(xml, identity=identity)
        actual = None
        if include_actual and limits["bassAvailable"] and None not in (limits["bassMin"], limits["bassMax"]):
            verify_settings_identity(device, info)
            settings = await client.get_xml("/bass")
            # Some devices omit deviceID on /bass, so bracket that read with /info.
            actual = read_setting_element("bass", setting_response(settings, identity))
            if not limits["bassMin"] <= actual <= limits["bassMax"]:
                raise ValueError
            verify_settings_identity(device, await client.get_xml("/info"))
    except (ValueError, LookupError, TypeError, ET.ParseError, OSError, httpx.HTTPError):
        raise HTTPException(status_code=409, detail="BASS_STATE_UNCONFIRMED") from None
    return {"dry_run": False, "device_id": device.device_id, "target": device.ip_address,
            "path": "/bassCapabilities", "capabilities": limits, "xml": xml, "actual": actual}


@router.get("/devices/{device_id}/wireless-profiles")
async def wireless_profiles(device_id: str, survey: bool = False, db: Session = Depends(get_db)) -> dict:
    if survey:
        # GET must not mutate a radio, including for authenticated sessions.
        raise HTTPException(status_code=409, detail={"code": "EXPLICIT_SURVEY_REQUIRED",
            "message": "Use POST /api/devices/{device_id}/wireless-survey with explicit YES confirmation."})
    device = _device_or_404(db, device_id)
    try:
        return await wireless_diagnostics(db, device, survey=False, client_factory=SoundTouchClient, guard=enforce_ip_write_guard)
    except WirelessDiagnosticError as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from None


@router.post("/devices/{device_id}/wireless-survey")
async def wireless_survey(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    if type(payload.get("dry_run", True)) is not bool:
        raise HTTPException(status_code=400, detail="dry_run must be a JSON boolean")
    if payload.get("dry_run", True):
        return {"dry_run": True, "device_id": device.device_id, "path": "/performWirelessSiteSurvey",
                "http_method": "POST", "confirmation_required": "YES", "completion_verified": False}
    if not is_yes_confirmation(payload.get("confirmation")):
        raise HTTPException(status_code=409, detail="Wireless survey confirmation required")
    if not _lab_mode_enabled(db):
        raise HTTPException(status_code=403, detail="Wireless survey completion is unverified; LAB mode required")
    try:
        result = await wireless_diagnostics(db, device, survey=True, client_factory=SoundTouchClient, guard=enforce_ip_write_guard)
    except WirelessDiagnosticError as exc:
        raise HTTPException(status_code=502 if exc.detail["reconciliation_required"] else 409, detail=exc.detail) from None
    return JSONResponse(result, status_code=202)


@router.post("/devices/{device_id}/wireless-profiles")
async def add_wireless_profile(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    try:
        command = ManualCommand.wireless(payload)
    except (ValueError, UnicodeError):
        raise HTTPException(status_code=400, detail="Invalid SSID, password or wireless security contract") from None
    return await _manual_command_response(db, device, command, payload)


@router.post("/devices/{device_id}/zone/status")
async def zone_status_probe(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    if payload.get("dry_run", True):
        return {"dry_run": True, "device_id": device.device_id, "target": device.ip_address, "path": "/getZone", "note": "Read-only current multiroom zone status."}
    xml = await SoundTouchClient(device.ip_address).get_xml("/getZone")
    return {"dry_run": False, "device_id": device.device_id, "target": device.ip_address, "path": "/getZone", "zone": _parse_zone_summary(xml), "xml": xml}



@router.get("/play-history")
async def play_history(limit: int = 100, include_internal: bool = False, db: Session = Depends(get_db)) -> list[dict]:
    return await run_in_threadpool(recent_history, db, limit=limit, include_internal=include_internal)


@router.post("/play-history/start")
async def start_play_history(payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, payload.get("device_id", ""))
    # Keep the URL, but browser-provided PLAY_STATE/timestamps are assertions,
    # not radio readback. Only the existing backend observation is authoritative.
    row = observed_session(db, device)
    if row is None:
        return {"pending": True, "opened": False, "playback_verified": False,
                "reason": "awaiting_confirmed_play_state"}
    return {"id": row.id, "started_at": row.started_at.isoformat(), "opened": True,
            "playback_verified": True, "state_observed_at": row.last_confirmed_playing_at.isoformat()}


@router.post("/play-history/{history_id}/stop")
async def stop_play_history(history_id: int, db: Session = Depends(get_db)) -> dict:
    row = CatalogRepository(db).history_entry(history_id)
    if row is None:
        raise HTTPException(status_code=404, detail="play history entry not found")
    if row.ended_at is None or not readable_times(row):
        raise HTTPException(status_code=409, detail={"code": "HISTORY_OBSERVATION_REQUIRED"})
    return {"id": row.id, "ended_at": row.ended_at.isoformat(), "duration_seconds": _duration_seconds(row)}


@router.post("/play-history/event")
async def record_play_history_event(payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, payload.get("device_id", ""))
    try:
        row = record_client_report(db, device, payload)
    except ValueError:
        raise HTTPException(400, detail={"code": "HISTORY_REPORT_INVALID"}) from None
    write_masterlog("playback_client_report", history_id=row.id, device_id=device.device_id,
                    playback_verified=False)
    return {"id": row.id, "trigger": row.trigger, "timestamp": row.started_at.isoformat(),
            "recorded": True, "playback_verified": False}


@router.get("/stats/playback")
async def playback_stats(db: Session = Depends(get_db), timezone: str | None = Query(default=None, max_length=80)) -> dict:
    from basswiesn.app.services.clock_metadata import clock_metadata_timezone
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        zone = ZoneInfo(timezone) if timezone is not None else clock_metadata_timezone(db)
    except (ValueError, ZoneInfoNotFoundError):
        raise HTTPException(422, detail={"code": "INVALID_TIMEZONE"})
    # Keep a lifetime scan off the server event loop. This request owns
    # the session exclusively until the worker returns.
    return await run_in_threadpool(playback_statistics, db, utc_now(), zone)


@router.get("/stations/search-online")
async def search_online_stations(q: str, limit: int = 20, db: Session = Depends(get_db)) -> list[dict]:
    if not q.strip():
        return []
    decision = external_request_decision(
        db,
        service="radio_browser",
        url_or_host="all.api.radio-browser.info",
        reason="optionale Online-Sendersuche",
        required=False,
    )
    record_dependency(db, decision)
    if not decision.allowed:
        write_masterlog("radio_browser_search_blocked_by_offline_mode", mode=decision.mode, host=decision.target_host)
        raise HTTPException(status_code=409, detail={"error": "Strict Offline Mode blockiert die optionale Online-Sendersuche.", "offline": decision.to_dict()})
    hosts = (
        "de1.api.radio-browser.info",
        "de2.api.radio-browser.info",
        "at1.api.radio-browser.info",
        "nl1.api.radio-browser.info",
        "all.api.radio-browser.info",
    )
    requested_limit = min(limit, 50)
    params = {"hidebroken": "true", "limit": min(max(requested_limit * 3, requested_limit), 50), "order": "votes", "reverse": "true"}
    write_masterlog("radio_browser_search_start", query=q, limit=requested_limit, upstream_limit=params["limit"])
    stations = None
    failures = []
    async with httpx.AsyncClient(timeout=5.0, follow_redirects=False, trust_env=False) as client:
        for host in hosts:
            target_url = f"https://{host}/json/stations/byname/{quote(q)}"
            validation = validate_outbound_http_url(target_url)
            if not validation.ok:
                failures.append({"host": host, "error": validation.reason, "status_code": None})
                write_masterlog("radio_browser_host_blocked", host=host, reason=validation.reason)
                continue
            pinned_url, pinned_headers, extensions = pinned_http_target(
                target_url, validation
            )
            try:
                response = await client.get(
                    pinned_url,
                    params=params,
                    headers={**pinned_headers, "User-Agent": "basswiesn/1.0"},
                    extensions=extensions,
                )
                response.raise_for_status()
                stations = response.json()
                write_masterlog("radio_browser_host_success", host=host, status_code=response.status_code)
                break
            except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPStatusError) as exc:
                status_code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                if status_code is not None and status_code < 500:
                    raise HTTPException(status_code=status_code, detail="Online-Sendersuche aktuell nicht erreichbar. Bitte später erneut versuchen.") from exc
                failures.append({"host": host, "error": str(exc), "status_code": status_code})
                write_masterlog("radio_browser_host_failed", host=host, error=str(exc), status_code=status_code)
    if stations is None:
        write_masterlog("radio_browser_search_failed", failures=failures)
        raise HTTPException(status_code=503, detail="Online-Sendersuche aktuell nicht erreichbar. Bitte später erneut versuchen.")
    rows = []
    for item in stations:
        original = item.get("url") or item.get("url_resolved") or ""
        resolved = item.get("url_resolved") or item.get("url") or ""
        selected = original or resolved
        if not selected:
            continue
        hls_mime = "application/vnd.apple.mpegurl" if item.get("hls") else ""
        analysis = analyze_stream_url(original, mime=hls_mime, resolved_url=resolved, bitrate=item.get("bitrate"))
        write_masterlog("stream_type_detected", stream_url_original=analysis.stream_url_original, stream_url_resolved=analysis.stream_url_resolved, codec=analysis.stream_codec, mime=analysis.stream_mime, is_hls=analysis.is_hls, is_direct_audio=analysis.is_direct_audio, compatibility_score=analysis.compatibility_score, compatibility_warning=analysis.compatibility_warning)
        rows.append({
            "name": item.get("name", ""),
            "stream_url": selected,
            "stream_url_original": analysis.stream_url_original,
            "stream_url_resolved": analysis.stream_url_resolved,
            "stream_format": analysis.stream_format,
            "stream_mime": analysis.stream_mime,
            "stream_codec": analysis.stream_codec,
            "stream_bitrate": analysis.stream_bitrate,
            "bitrate": item.get("bitrate") or analysis.stream_bitrate,
            "compatibility_score": analysis.compatibility_score,
            "compatibility_warning": analysis.compatibility_warning,
            "is_hls": analysis.is_hls,
            "is_direct_audio": analysis.is_direct_audio,
            "image_url": item.get("favicon", ""),
            "country": item.get("country", ""),
            "tags": item.get("tags", ""),
            "media": _radio_browser_media_summary(selected),
        })
    rows.sort(key=lambda item: (-int(item.get("compatibility_score") or 0), item["stream_url"]))
    return rows[:requested_limit]


@router.get("/stations/online-artwork")
async def online_station_artwork(url: str, db: Session = Depends(get_db)) -> RedirectResponse:
    """Fetch a Radio Browser logo through the guarded raster cache.

    Search results are controlled by an external catalogue.  Returning their
    favicon URL directly to the WebUI would let the browser bypass the central
    protected/private-target policy.  This same-origin endpoint validates and
    DNS-pins the target before a bounded fetch and never exposes failed URLs to
    the browser.
    """

    candidate = str(url or "").strip()
    if not candidate or len(candidate) > 4096:
        raise HTTPException(status_code=404, detail="station artwork not available")
    validation = validate_outbound_http_url(candidate, public_only=True)
    if not validation.ok:
        raise HTTPException(status_code=404, detail="station artwork not available")
    decision = external_request_decision(
        db,
        service="station_artwork",
        url_or_host=candidate,
        reason="optional online station logo",
        required=False,
    )
    if not decision.allowed:
        raise HTTPException(status_code=404, detail="station artwork not available")
    lock = _ONLINE_ARTWORK_LOCKS[sum(candidate.encode("utf-8")) % len(_ONLINE_ARTWORK_LOCKS)]
    async with lock:
        result = await cache_artwork(
            db,
            choose_artwork(station_logo_url=candidate),
            media_dir=get_settings().data_dir / "media",
            provider_id="RADIO_BROWSER",
        )
    if result.status == "FAILED" or not result.cache_key:
        raise HTTPException(status_code=404, detail="station artwork not available")
    return RedirectResponse(
        f"/api/artwork-cache/{result.cache_key}",
        status_code=307,
        headers={"Cache-Control": "private, max-age=3600"},
    )


def _radio_browser_media_summary(url: str) -> dict:
    analysis = analyze_stream_url(url)
    if analysis.stream_format == "mp3":
        return {"status": "confirmed", "type": "direct_mp3", **analysis.to_dict()}
    if analysis.stream_format in {"aac", "ogg"}:
        return {"status": "candidate", "type": analysis.stream_format, **analysis.to_dict()}
    if analysis.is_hls:
        return {"status": "candidate", "type": "hls", **analysis.to_dict()}
    value = (url or "").lower().split("?", 1)[0]
    if value.startswith("http://"):
        return {"status": "candidate", "type": "http_live_radio", **analysis.to_dict()}
    return {"status": "candidate", "type": "https_live_radio", **analysis.to_dict()}


def _radio_browser_stream_rank(url: str) -> tuple[int, str]:
    return (-analyze_stream_url(url).compatibility_score, url)



@router.post("/devices/{device_id}/probe-info")
async def probe_device_info(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    endpoints = ["/info", "/capabilities", "/networkInfo", "/supportedURLs"]
    if payload.get("dry_run", True):
        return {"dry_run": True, "device_id": device.device_id, "target": device.ip_address, "endpoints": endpoints}
    write_masterlog("device_probe", device_id=device.device_id, radio_ip=device.ip_address)
    require_unprotected_device(device, action="settings_read", requester="device_probe")
    client = SoundTouchClient(device.ip_address, device_id=device.device_id)
    results = {}
    for endpoint in endpoints:
        try:
            results[endpoint] = await client.get_xml(endpoint)
        except Exception as exc:
            results[endpoint] = f"ERROR: {exc}"
    if results.get("/info") and not results["/info"].startswith("ERROR"):
        device.info_xml = results["/info"]
        device.name = _xml_text(device.info_xml, "name") or device.name
        device.model = _xml_text(device.info_xml, "type") or device.model
        device.firmware = _xml_text(device.info_xml, ".//softwareVersion") or device.firmware
        device, identity = DeviceIdentityService(DeviceIdentityRepository(db)).reconcile(
            device, device.info_xml
        )
        # A diagnostic attempt is not a lifesign for a particular radio.
        info = _display_xml_root(device.info_xml)
        if (info is not None and info.tag == "info" and info.get("deviceID", "").strip()
                and info.get("deviceID", "").strip().upper() == device.device_id.strip().upper()):
            device.last_seen = utc_now()
    else:
        identity = {"merged": False, "canonical_id": device.device_id}
    if results.get("/capabilities") and not results["/capabilities"].startswith("ERROR"):
        device.capabilities_xml = results["/capabilities"]
    db.commit()
    write_masterlog(
        "device_probe_complete",
        device_id=device.device_id,
        failed_endpoints=sum(1 for value in results.values() if str(value).startswith("ERROR")),
    )
    return {"dry_run": False, "device": _device_summary(device), "identity": identity, "results": results}


@router.get("/devices/{device_id}/host-config")
async def device_host_config(device_id: str, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    return {
        "device_id": device.device_id,
        "ip_address": device.ip_address,
        "non_ssh": {
            "info_cached": device.info_xml,
            "capabilities_cached": device.capabilities_xml,
            "target_cloud_host": "content.api.bose.io",
            "target_cloud_port": 1516,
            "expected_bmx_registry": "http://content.api.bose.io:1516/bmx/registry/v1/services",
        },
        "ssh_plan": {
            "read_hosts": "cat /etc/hosts; hostname; cat /mnt/nv/BoseApp-Persistence/1/SystemConfigurationDB.xml 2>/dev/null || true",
            "read_bose_urls": "getpdo CurrentSystemConfiguration 2>/dev/null || true; envswitch boseurls get 2>/dev/null || true",
            "note": "SSH-Ausführung ist absichtlich noch nicht automatisch aktiv. Erst Live-Testphase.",
        },
    }


@router.post("/devices/{device_id}/power/{action}")
async def device_power_action(device_id: str, action: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    try:
        result = await power_command(device_id, action, payload, db, client=SoundTouchClient)
    except ControlFailure as exc:
        raise control_error_response(exc) from None
    if result.get("status") == "PENDING_READBACK":
        return JSONResponse(result, status_code=202)
    return result


def _lab_mode_enabled(db: Session) -> bool:
    row = find_setting(db, "ui_mode")
    return bool(row and row.value == "lab")


@router.post("/lab/devices/{device_id}/factory-reset")
async def lab_factory_reset(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    """Profile-bound, backed-up GUI factory reset for the explicit LAB path."""

    # Never silently ignore a caller's request to preserve Wi-Fi here.
    # Routing-only rehearsal is a distinct operation with its own confirmation.
    if payload.keys() - {"dry_run", "acknowledged", "confirmation"}:
        raise HTTPException(status_code=422, detail="Unsupported factory reset options")
    if type(payload.get("dry_run", True)) is not bool:
        raise HTTPException(status_code=400, detail="dry_run must be a JSON boolean")
    if not _lab_mode_enabled(db):
        raise HTTPException(status_code=403, detail="Factory Reset Radio is available only while LAB mode is active.")
    device = _device_or_404(db, device_id)
    if is_device_access_protected(device.ip_address, device.device_id):
        raise HTTPException(status_code=403, detail="Protected devices cannot be selected for factory reset.")
    candidate = candidate_from_device(device, db)
    if candidate is None:
        raise HTTPException(status_code=409, detail="No confirmed model/build profile is available for this radio.")
    preview = {
        "dry_run": True,
        "device": {
            "device_id": candidate.device_id,
            "ip_address": candidate.ip_address,
            "name": candidate.name,
            "model": candidate.model,
            "firmware": candidate.firmware,
            "product_id": candidate.product_id,
            "variant": candidate.variant,
            "platform": candidate.platform,
        },
        "profile": candidate.profile_key,
        "eligible": candidate.eligible,
        "blocking_reason": candidate.blocking_reason,
        "confirmation_required": "FACTORY RESET RADIO",
        "backup_required": True,
        "operation": "sys factorydefault",
        "expected_statuses": [
            "FACTORY RESET SENT",
            "WAITING FOR DEVICE RESTART",
            "DEVICE NO LONGER REACHABLE / RESET EXPECTED",
        ],
        "warning": "This erases radio configuration. Redacted backups cannot restore account/session secrets. Manual re-enrollment may be required.",
        "readback_required": "MANUAL: send/disconnect is not proof of factory state",
        "standalone_required": True,
    }
    if payload.get("dry_run", True):
        return preview
    if not candidate.eligible:
        raise HTTPException(status_code=409, detail={"error": "FACTORY_RESET_PROFILE_BLOCKED", "reason": candidate.blocking_reason})
    if payload.get("acknowledged") is not True:
        raise HTTPException(status_code=400, detail="You must acknowledge that this resets the radio.")
    if str(payload.get("confirmation") or "").strip() != "FACTORY RESET RADIO":
        raise HTTPException(status_code=400, detail="confirmation required: FACTORY RESET RADIO")
    enforce_ip_write_guard(db, device)

    try:
        result = await request_factory_reset(
            db, device, candidate, adapter=RadioSetupAdapter(), send=cli_factory_reset,
            client_factory=SoundTouchClient, guard=enforce_ip_write_guard,
        )
    except FactoryResetError as exc:
        raise HTTPException(status_code=502, detail=exc.detail) from None
    return {**preview, **result, "dry_run": False, "eligible": True}


@router.post("/devices/{device_id}/recovery/{action}")
async def device_recovery_action(device_id: str, action: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    if action == "persistent_ssh" and type(payload.get("dry_run", True)) is not bool:
        raise HTTPException(status_code=422, detail="dry_run must be a JSON boolean")
    if action in {"factory_default", "factory_reset_fix_plan", "nuclear_reset_plan"}:
        raise HTTPException(
            status_code=410,
            detail={
                "error": "FACTORY_RESET_RETIRED",
                "message": "BASSWIESN 2.0 führt keinen Factory Reset aus und erzeugt keinen Löschbefehl.",
                "recovery": "Nutze die begrenzte Diagnose- und Recovery-Leiter; ein Werksreset gehört nicht dazu.",
            },
        )
    if action == "persistent_ssh" and not payload.get("dry_run", True):
        enforce_ip_write_guard(db, device)
    confirmation = payload.get("confirmation", "")
    safe_startup_volume = int(payload.get("safe_startup_volume", 30))
    if safe_startup_volume < 0 or safe_startup_volume > 100:
        raise HTTPException(status_code=400, detail="safe_startup_volume must be 0..100")
    if action == "persistent_ssh":
        required = "YES"
        command = _persistent_ssh_command()
        if payload.get("dry_run", True):
            return {
                "dry_run": True,
                "device_id": device.device_id,
                "target": device.ip_address,
                "confirmation_required": required,
                "plan": PERSISTENT_SSH_PLAN,
                "ssh_command": command,
                "rc_local_fallback_manual_only": "cat > /mnt/nv/rc.local; touch /tmp/remote_services; /etc/init.d/sshd start; chmod 755 /mnt/nv/rc.local; sync",
                "source_evidence": ["firmware /usr/bin/remote_services_enabled", "firmware /etc/init.d/sshd", "firmware /etc/udev/scripts/mount.sh", "Mathias toolkit Install-PersistentSSH"],
            }
        if not is_yes_confirmation(confirmation):
            raise HTTPException(status_code=400, detail=f"confirmation required: {required}")
        username = str(payload.get("username") or "root")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", username):
            raise HTTPException(status_code=400, detail="invalid SSH username")
        try:
            return await enable_persistence(
                db, device, username=username, client_factory=SoundTouchClient,
                ssh_runner=_run_ssh_readonly_command, guard=enforce_ip_write_guard,
                expected_previous=payload.get("expected_previous"),
            )
        except SshPersistenceError as exc:
            raise HTTPException(status_code=409, detail=exc.result) from None
    raise HTTPException(status_code=400, detail="unsupported recovery action")


@router.post("/devices/{device_id}/display/metadata-preview")
async def display_metadata_preview(device_id: str, payload: dict, request: Request, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    mode = str(payload.get("mode") or "station_clock_wifi")
    _display_metadata_fields(mode)
    include_date = bool(payload.get("include_date", True))
    probe = payload.get("probe", False)
    if type(probe) is not bool:
        raise HTTPException(400, detail="probe must be a JSON boolean")
    source_xml = await read_display_sources(device, probe=probe, client=SoundTouchClient)
    clock = _display_clock_label(include_date)
    now = _now_playing_metadata(source_xml.get("/now_playing", ""))
    network = _network_signal_metadata(source_xml.get("/networkInfo", ""))
    battery = {"supported": False, "status": "removed", "label": "Batterieabfrage deaktiviert"}
    status_label = _build_display_status_label(mode, now, network, battery, include_date, clock=clock)
    station_id = payload.get("station_id")
    direct_xml = ""
    direct_path = "/select"
    if station_id:
        station = CatalogRepository(db).station(int(station_id))
        if station is None:
            raise HTTPException(status_code=404, detail="station not found")
        location = _station_location_or_409(StationDescriptor(station.name, station.stream_url, station.image_url, station.provider_station_id), db, request)
        direct_xml = _direct_metadata_select_xml(station.name, status_label, location, station.image_url)
    stream_url = str(payload.get("stream_url") or "").strip()
    if stream_url and not direct_xml:
        direct_xml = _direct_metadata_select_xml(str(payload.get("base_label") or now.get("label") or "Basswiesn"), status_label, stream_url, str(payload.get("image_url") or ""))
    return {
        "device_id": device.device_id,
        "target": device.ip_address,
        "mode": mode,
        "probe": probe,
        "sources": {key: ("ok" if value and not value.startswith("ERROR") else value or "not probed") for key, value in source_xml.items()},
        "parsed": {"now_playing": now, "network": network, "battery": battery, "clock": clock},
        "display_state": {
            "preferences": {"is_clock_displayed": "clock" in _display_metadata_fields(mode)},
            "clock": {"label": clock, "maximum_update_rate": "once per minute"},
            "metadata": now,
            "battery_overlay": {**battery, "update_rule": "removed from regular runtime"},
            "network_overlay": {**network, "update_rule": "redraw only when connection, SSID or signal changes"},
            "power_state": "",
        },
        "status_label": status_label,
        "direct_without_overlay": {
            "possible": bool(direct_xml),
            "path": direct_path,
            "xml": direct_xml,
            "rule": "/select starts playback and carries normal station metadata only. It is not used to fake clock or WiFi overlays.",
        },
        "overlay_fallback": {
            "possible": False,
                "cli17000_command": f'vm btesttext "{status_label.replace(chr(34), chr(39))}"',
            "rule": "vm btesttext is debug-only and disabled for productive overlays because repeated CLI wake/redraw activity is unreliable.",
        },
        "native_protocol_status": {"OledUI": "architecture confirmed; field numbers not byte-exact enough for writes", "ClockDisplay": "local HTTP clockConfig is implemented; arbitrary OledUI protobuf injection remains disabled"},
        "evidence": ["/now_playing stationName/itemName/track/artist drives normal metadata", "/networkInfo WiFi interface signal gives EXCELLENT/GOOD/FAIR/POOR", "Batterie-Metadaten werden im regulären Lauf nicht aktiv abgefragt", "vm btesttext is a CLI17000 debug path, not the normal metadata path"],
    }


@router.post("/devices/{device_id}/display/direct-select")
async def display_direct_select(device_id: str, payload: dict, request: Request, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    dry_run = payload.get("dry_run", True)
    if type(dry_run) is not bool:
        raise HTTPException(status_code=400, detail="dry_run must be a JSON boolean")
    # Preview is pure/cached. The live service owns and identifies all actual
    # reads; metadata preview must not create a transport ahead of that gate.
    preview = await display_metadata_preview(device_id, {**payload, "probe": False}, request, db)
    xml = preview["direct_without_overlay"].get("xml", "")
    if not xml:
        raise HTTPException(status_code=400, detail="station_id or stream_url required for direct metadata select")
    if dry_run:
        return {"dry_run": True, "device_id": device.device_id, "target": device.ip_address, "path": "/select", "xml": xml, "status_label": preview["status_label"], "note": preview["direct_without_overlay"]["rule"]}
    try:
        result = await select_direct(db, device, xml, client_factory=SoundTouchClient,
                                     guard=enforce_ip_write_guard, expected_previous=payload.get("expected_previous"))
    except SelectionError as exc:
        raise HTTPException(status_code=409, detail=exc.result) from None
    result["status_label"] = preview["status_label"]
    if result["status"] == "PENDING_READBACK":
        return JSONResponse(result, status_code=202)
    return result


@router.post("/devices/{device_id}/key")
async def send_key_command(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    return await _execute_key_command(device_id, payload, db)


async def _execute_key_command(device_id: str, payload: dict, db: Session, *, participants=None) -> dict:
    """HTTP-compatible adapter; participant scope is supplied by server code only."""
    try:
        return await key_command(device_id, payload, db, participants=participants, client=SoundTouchClient)
    except ControlFailure as exc:
        raise control_error_response(exc) from None

@router.post("/devices/{device_id}/display/settings")
async def save_device_display_settings(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    mode = str(payload.get("mode") or "station_clock")
    if mode not in {item["key"] for item in DISPLAY_METADATA_MODES}:
        raise HTTPException(status_code=400, detail="unsupported display metadata mode")
    _display_metadata_fields(mode)
    for key, value in {f"display_mode_{device.device_id}": mode}.items():
        row = find_setting(db, key)
        if row is None:
            row = Setting(key=key)
            db.add(row)
        row.value = value
    db.commit()
    selected = next(item for item in DISPLAY_METADATA_MODES if item["key"] == mode)
    return {"device_id": device.device_id, "mode": selected, "battery_polling_removed": True, "note": "Display plan saved. Direct mode uses /select ContentItem metadata; regular battery polling is disabled."}


@router.post("/devices/{device_id}/display-recovery/plan")
async def display_recovery_plan(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    mode = str(payload.get("mode") or "pixel_wash")
    if mode not in {"pixel_wash", "inverse_scroll", "black_white_cycle"}:
        raise HTTPException(status_code=400, detail="unsupported recovery mode")
    minutes = max(1, min(60, int(payload.get("minutes") or 10)))
    temp_dir = f"/tmp/basswiesn-display-recovery-{device.device_id}"
    return {
        "dry_run": True,
        "device_id": device.device_id,
        "target": device.ip_address,
        "mode": mode,
        "minutes": minutes,
        "writes_radio": False,
        "preferred_runtime": "HTTP /key + display text/runtime hooks where available; avoid persistent files",
        "temp_dir": temp_dir,
        "cleanup_plan": [
            f"rm -rf {temp_dir}",
            "find /tmp -maxdepth 1 -name 'basswiesn-display-recovery-*' -type d -exec rm -rf {} \\;",
            "sync",
        ],
        "memory_rule": "No 30 MB persistent recovery assets on the radio. If a future method must transfer data, write only to /tmp and delete it at stop.",
    }


@router.post("/devices/{device_id}/telnet/plan")
async def device_telnet_plan(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    from basswiesn.app.services.telnet_device_control import REBOOT_CONFIRMATION, telnet_capabilities

    command_key = payload.get("command_key", "")
    selected = next((item for item in TELNET_COMMANDS if item["key"] == command_key), None)
    if selected is None:
        raise HTTPException(status_code=400, detail="validated command_key is required")
    if selected["key"] != "sys_reboot":
        return {
            "dry_run": True,
            "execution_enabled": False,
            "device_id": device.device_id,
            "target": device.ip_address,
            "port": 17000,
            "command_key": selected["key"],
            "mode": selected["mode"],
            "note": "BASSWIESN plant Telnet nur fuer feste, profilbasierte Aktionen. Freie Kommandos werden nicht ausgefuehrt.",
        }
    capabilities = telnet_capabilities(db, device)
    return {
        "dry_run": True,
        "execution_enabled": bool(capabilities.get("supported")),
        "device_id": device.device_id,
        "target": device.ip_address,
        "port": capabilities.get("command_port", 17000),
        "command_key": selected["key"],
        "mode": selected["mode"],
        "confirmation": REBOOT_CONFIRMATION,
        "capabilities": capabilities,
        "note": "Telnet-Reboot ist nur manuell, profilbasiert und mit persistierendem Job erlaubt.",
    }


@router.put("/devices/{device_id}/maintenance-reboot")
async def configure_maintenance_reboot(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    settings = get_settings()
    interval = int(payload.get("interval_hours", device.maintenance_reboot_interval_hours or settings.maintenance_reboot_default_interval_hours))
    if not settings.maintenance_reboot_min_interval_hours <= interval <= settings.maintenance_reboot_max_interval_hours:
        raise HTTPException(status_code=422, detail={"error": "interval_out_of_range", "minimum": settings.maintenance_reboot_min_interval_hours, "maximum": settings.maintenance_reboot_max_interval_hours})
    enabled = bool(payload.get("enabled", False))
    if enabled:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "automatic_radio_reboot_disabled",
                "message": "Automatische Radio-Reboots sind deaktiviert. Ein Reboot ist nur manuell im LAB erlaubt.",
            },
        )
    device.maintenance_reboot_enabled = False
    device.maintenance_reboot_interval_hours = interval
    device.maintenance_next_run_at = None
    device.maintenance_phase = "idle"
    db.commit()
    return {"device_id": device.device_id, "enabled": False, "automatic_reboot": False, "manual_lab_only": True, "interval_hours": interval, "next_run_at": None}


@router.post("/devices/{device_id}/maintenance-reboot/run")
async def run_safe_maintenance_reboot(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = _device_or_404(db, device_id)
    lab = find_setting(db, "lab_mode")
    if not get_settings().lab_mode and (lab is None or str(lab.value).strip().lower() != "true"):
        raise HTTPException(status_code=403, detail={"error": "experimental_lab_only", "message": "Radio-Reboot ist nur im aktivierten LAB-Modus erlaubt."})
    if str(payload.get("confirmation") or "").strip() != "REBOOT RADIO":
        raise HTTPException(status_code=409, detail={"error": "confirmation_required", "confirmation": "REBOOT RADIO"})
    enforce_ip_write_guard(db, device)
    from basswiesn.app.services.maintenance_reboot import run_maintenance_reboot
    result = await run_maintenance_reboot(device, db, trigger="manual_lab")
    if not result.get("ok") and result.get("code") == "DEVICE_UNREACHABLE":
        return JSONResponse(status_code=503, content={**result, "device_id": device.device_id, "ip_address": device.ip_address})
    return result


@router.get("/devices/{device_id}/action-journal")
async def device_action_journal(device_id: str, limit: int = 100, db: Session = Depends(get_db)) -> list[dict]:
    _device_or_404(db, device_id)
    rows = DiagnosticsRepository(db).journal(device_id, limit)
    def safe_json(value: str) -> object:
        try:
            parsed = json.loads(value or "{}")
        except (TypeError, ValueError):
            parsed = {"unparsed": str(value or "")}
        return redact_payload(parsed, anonymize_ips=False)
    return [{"ts": row.ts.isoformat(), "job_id": row.job_id, "device_id": row.device_id, "ip_address": row.ip_address, "action": row.action, "trigger": row.trigger, "phase": row.phase, "requested_state": safe_json(getattr(row, "requested_state", "{}")), "backup_ref": redact_text(getattr(row, "backup_ref", ""), anonymize_ips=False), "before_state": safe_json(row.before_state), "result": redact_text(row.result, anonymize_ips=False), "readback": safe_json(getattr(row, "readback", "{}")), "rollback_ref": redact_text(getattr(row, "rollback_ref", ""), anonymize_ips=False), "after_state": safe_json(row.after_state), "duration_ms": row.duration_ms, "error_category": redact_text(row.error_category, anonymize_ips=False), "verified": row.verified} for row in rows]


@router.get("/preset-profiles")
async def preset_profiles(db: Session = Depends(get_db)) -> list[dict]:
    rows = CatalogRepository(db).profiles()
    return [{"id": row.id, "name": row.name, "description": row.description, "slots": json.loads(row.slots_json or "[]"), "updated_at": row.updated_at.isoformat()} for row in rows]


@router.post("/preset-profiles")
async def create_preset_profile(payload: dict, db: Session = Depends(get_db)) -> dict:
    name = str(payload.get("name", "")).strip()
    if not name:
        raise HTTPException(status_code=400, detail="profile name is required")
    slots = payload.get("slots") or []
    if len(slots) > 6:
        raise HTTPException(status_code=400, detail="preset profile supports max 6 slots")
    normalized = []
    for idx, slot in enumerate(slots, start=1):
        normalized.append({"button": int(slot.get("button") or idx), "station_id": int(slot["station_id"]) if slot.get("station_id") else None, "label": slot.get("label", "")})
    row = CatalogRepository(db).profile_by_name(name)
    if row is None:
        row = PresetProfile(name=name)
        db.add(row)
    row.description = payload.get("description", "")
    row.slots_json = json.dumps(normalized)
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)
    return {"id": row.id, "name": row.name, "slots": normalized}


@router.post("/preset-profiles/{profile_id}/apply/{device_id}")
async def apply_preset_profile(profile_id: int, device_id: str, payload: dict, request: Request, db: Session = Depends(get_db)) -> dict:
    dry_run = payload.get("dry_run", True)
    if type(dry_run) is not bool or (not dry_run and payload.get("memory_checked") is not True):
        raise HTTPException(status_code=409, detail="explicit boolean preview/write and memory confirmation required")
    profile = CatalogRepository(db).profile(profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="preset profile not found")
    device = _device_or_404(db, device_id)
    _require_memory_checked(device, payload)
    if not dry_run:
        enforce_ip_write_guard(db, device)
    slots = json.loads(profile.slots_json or "[]")
    preview = []
    prepared = {}
    for slot in slots:
        station_id = slot.get("station_id")
        if not station_id:
            continue
        button = slot.get("button")
        if type(button) is not int or button not in range(1, 7) or button in prepared:
            raise HTTPException(status_code=409, detail="preset profile contains invalid or duplicate slots")
        station = CatalogRepository(db).station(station_id)
        if station is None:
            raise HTTPException(status_code=409, detail="preset profile refers to a missing station")
        descriptor = StationDescriptor(station.name, station.stream_url, station.image_url, station.provider_station_id)
        location = _station_location_or_409(descriptor, db, request)
        preview.append({"button": button, "station_id": station.id, "station_name": station.name, "location": location})
        prepared[button] = {"button": button, "station_id": station.id,
            "source": "LOCAL_INTERNET_RADIO", "source_account": "", "location": location,
            "content_item_xml": content_item_xml(station, location)}
    if not dry_run:
        from functools import partial
        from basswiesn.app.services.preset_bindings import preset_write_ports
        from basswiesn.app.services.radio_client_factory import radio_client_for
        from basswiesn.app.services.preset_writer import apply_prepared_presets, PresetSelectionConflict, PresetWriteFailure
        try:
            ports = preset_write_ports(client=partial(radio_client_for, factory=SoundTouchClient))
            radio_rows = await apply_prepared_presets(device, prepared, db,
                ports=ports, backup_label=f"preset-profile/{profile.id}")
        except PresetWriteFailure as exc:
            raise HTTPException(status_code=409 if isinstance(exc, PresetSelectionConflict) else 502, detail=exc.detail) from exc
        return {"dry_run": False, "verified": True, "profile_id": profile.id, "device_id": device_id, "slots": preview, "radio_slots": radio_rows, "memory_check": _memory_check_plan(device)}
    return {"dry_run": True, "profile_id": profile.id, "device_id": device_id, "slots": preview, "memory_check": _memory_check_plan(device)}
