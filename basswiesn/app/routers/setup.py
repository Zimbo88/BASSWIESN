"""Compatibility previews only. Every live setup write belongs to setup_rebuild."""
from __future__ import annotations

import json
from typing import Any, NoReturn
from urllib.parse import urlparse
import zlib

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings, is_safe_radio_host
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.db import get_db
from basswiesn.app.db.settings import find_setting
from basswiesn.app.db.repositories import DeviceRepository
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.services.setup_rebuild.repository import SetupRepository
from basswiesn.app.models import Device, SetupPlan, utc_now
from basswiesn.app.routers.shared import device_or_404, enforce_ip_write_guard
from basswiesn.app.services import legacy_setup_jobs as jobs
from basswiesn.app.services import legacy_setup_preview as preview
from basswiesn.app.services import setup_inspection, setup_planning
from basswiesn.app.services.device_service import device_summary
from basswiesn.app.services.legacy_setup_jobs import SETUP_JOB_STEPS as SETUP_JOB_STEPS
from basswiesn.app.services.orion import OrionLocationError, StationDescriptor, station_location
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.xml import content_item_xml

router = APIRouter(prefix="/api", tags=["setup"])


def _legacy_setup_retired() -> NoReturn:
    """Disable the pre-rebuild write runtime and point to the new engine."""

    raise HTTPException(
        status_code=410,
        detail={
            "error": "legacy_setup_retired",
            "message": "Der alte Setup-Runtimepfad ist deaktiviert.",
            "replacement": "/api/setup/rebuild",
        },
    )


def _port(payload: dict[str, Any]) -> int:
    raw = payload.get("port")
    if raw is None or raw == "":
        return int(get_settings().cloud_port)
    if type(raw) in (str, int) and str(raw).isascii() and str(raw).isdigit() and len(str(raw)) <= 5:
        value = int(raw)
        if 1 <= value <= 65535:
            return value
    raise HTTPException(400, detail="Invalid cloud port")


def _saved_lan_host(db: Session | None = None) -> str:
    owns_session = db is None
    session = db or app_db.SessionLocal()
    try:
        row = find_setting(session, "lan_host")
        return (row.value if row else "").strip()
    finally:
        if owns_session:
            session.close()


def _setup_target_host(payload: dict[str, Any], request: Request) -> str:
    settings = get_settings()
    requested = str(payload.get("host") or "").strip()
    if requested:
        return setup_planning._validated_setup_host(requested)
    saved_host = _saved_lan_host()
    if saved_host:
        return setup_planning._validated_setup_host(saved_host)
    if settings.lan_host_configured:
        return setup_planning._validated_setup_host(settings.lan_host)
    if settings.local_base_url_configured:
        configured_host = urlparse(settings.local_base_url).hostname or ""
        if configured_host:
            return setup_planning._validated_setup_host(configured_host)
    browser_host = request.url.hostname or ""
    if is_safe_radio_host(browser_host):
        return setup_planning._validated_setup_host(browser_host)
    return setup_planning._validated_setup_host(setup_planning._outbound_lan_ip())


def _require_setup_write_allowed(device: Device, db: Session | None = None) -> None:
    if db is not None:
        enforce_ip_write_guard(db, device)
        return
    allowed = get_settings().setup_write_radio_ips
    if not allowed or device.ip_address not in allowed:
        raise HTTPException(
            status_code=403,
            detail={"error": "radio is not allowed for live setup writes", "radio_ip": device.ip_address, "configured_allowlist": list(allowed)},
        )


def _setup_device_status(device: Device) -> dict[str, Any]:
    """Return the retired batch-setup snapshot without network side effects.

    This compatibility endpoint used to probe ports 22 and 17000 for every
    stored device. A passive browser request must never open radio transports;
    explicit Setup 2.0 preflight routes perform guarded probes instead.
    """

    probe_message = "not probed; use an explicit Setup 2.0 preflight"
    return {
        "device_id": device.device_id,
        "name": device.name,
        "ip": device.ip_address,
        "model": device.model,
        "configured_for": device_summary(device).get("configured_for", "unknown"),
        "ssh_ready": False,
        "ssh_status": "not_probed",
        "ssh_message": probe_message,
        "port_17000_available": False,
        "port_17000_status": "not_probed",
        "port_17000_message": probe_message,
        "remote_services_needed": None,
        "ready_status": "not_probed",
        "network_probe": False,
        "retired": True,
    }


@router.get("/setup/devices")
async def setup_devices(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [_setup_device_status(device) for device in DeviceRepository(db).list_by_name()]


@router.post("/setup/jobs/start")
async def start_setup_job(payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    if payload.get("dry_run", True) is not True:
        _legacy_setup_retired()
    supplied = payload.get("device_ids")
    if not isinstance(supplied, list):
        raise HTTPException(status_code=400, detail="device_ids is required")
    device_ids = [str(item).strip() for item in supplied if str(item).strip()]
    if not device_ids:
        raise HTTPException(status_code=400, detail="device_ids is required")
    devices = [device_or_404(db, identity) for identity in device_ids]
    for device in devices:
        require_unprotected_device(device, action="setup_preview", requester="legacy_setup")
    _setup_target_host(payload, request)
    _port(payload)
    owner = getattr(request.app.state, "setup_previews", None)
    if not isinstance(owner, jobs.PreviewOwner) or owner.closed:
        raise HTTPException(503, detail={"code": "SETUP_PREVIEW_UNAVAILABLE"})
    try:
        return jobs.start(devices, owner=owner)
    except jobs.PreviewUnavailable as exc:
        raise HTTPException(503, detail={"code": "SETUP_PREVIEW_UNAVAILABLE"}) from exc


@router.get("/setup/jobs/latest")
async def latest_setup_job() -> dict[str, Any]:
    job = jobs.load()
    if not job:
        raise HTTPException(status_code=404, detail="no setup job")
    if jobs.stale_success(job):
        raise HTTPException(status_code=404, detail="no active setup job")
    return job


@router.get("/setup/jobs/{job_id}")
async def get_setup_job(job_id: str) -> dict[str, Any]:
    job = jobs.load(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="setup job not found")
    return job


@router.post("/setup/jobs/{job_id}/cancel")
async def cancel_setup_job(job_id: str) -> dict[str, Any]:
    job = jobs.cancel(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="setup job not found")
    return job


@router.get("/ssh/remote-services-file")
async def download_remote_services_file() -> Response:
    return Response(
        content=b"",
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="remote_services"'},
    )


def _local_account_id(device_id: str) -> str:
    return str(1_000_000 + (zlib.crc32(device_id.encode("utf-8")) % 9_000_000))


@router.get("/setup/wizard/server-info")
def setup_wizard_server_info(request: Request) -> dict[str, Any]:
    # FastAPI dispatches the whole synchronous handler to a worker. Even the
    # saved address and the final diagnostic log can block on local storage.
    settings = get_settings()
    hint = preview.host_hint(settings, _saved_lan_host(), request.url.hostname or "")
    recommended_host = hint["recommended_host"]
    host_safe = hint["host_safe"]
    host_warning = None if host_safe else "Bitte LAN-IP des BASSWIESN Hosts eintragen; localhost, Docker-IPs und öffentliche Hosts sind für Radios nicht erreichbar."
    cloud_port = settings.cloud_port
    web_port = settings.web_port
    debug_port = settings.debug_port
    url_host = recommended_host if host_safe else ""
    cloud_open, cloud_message = setup_inspection._tcp_port_open("127.0.0.1", cloud_port, timeout=0.5)
    debug_open, debug_message = setup_inspection._tcp_port_open("127.0.0.1", debug_port, timeout=0.5)
    external_cloud_open, external_cloud_message = (
        setup_inspection._tcp_port_open(url_host, cloud_port, timeout=0.5) if url_host else (False, "no safe LAN host")
    )
    web_url = f"http://{url_host}:{web_port}" if url_host else ""
    cloud_base_url = f"http://{url_host}:{cloud_port}" if url_host else ""
    debug_base_url = f"http://{url_host}:{debug_port}" if url_host else ""
    result = {
        **hint, "host_warning": host_warning,
        "web_url": web_url,
        "cloud_base_url": cloud_base_url,
        "debug_base_url": debug_base_url,
        "cloud_port": cloud_port,
        "debug_port": debug_port,
        "strategy": "cli17000_cloud_route",
        "fallback_strategy": "ssh_config_hosts_plan",
        "steps": setup_planning._setup_wizard_steps(),
        "local_services": {
            "cloud": {"ok": cloud_open, "message": cloud_message, "url": f"http://127.0.0.1:{cloud_port}/bmx/registry/v1/services"},
            "cloud_from_lan_host": {"ok": external_cloud_open, "message": external_cloud_message,
                                    "url": f"{cloud_base_url}/bmx/registry/v1/services" if cloud_base_url else ""},
            "debug": {"ok": debug_open, "message": debug_message, "url": f"http://127.0.0.1:{debug_port}/health"},
        },
        "source_basis": [
            "BASSWIESN wizard pattern: server-info, access check, backup, redirect, reboot, verify",
            "Local SoundTouch validation: CLI 17000 can set bmxRegistryUrl, margeServerUrl, statsServerUrl and boseurls",
            "OverrideSdkPrivateCfg.xml is firmware-dependent and must not be mandatory",
        ],
    }
    write_masterlog(
        "server_info",
        recommended_host=recommended_host,
        suggested_scan_cidr=result["suggested_scan_cidr"],
        cloud_ok=cloud_open,
        debug_ok=debug_open,
        cloud_error=None if cloud_open else cloud_message,
        debug_error=None if debug_open else debug_message,
    )
    return result


@router.post("/setup/wizard/service-status")
async def record_browser_service_status(payload: dict[str, Any]) -> dict[str, Any]:
    service = str(payload.get("service") or "").strip().lower()
    if service not in {"cloud", "debug"}:
        raise HTTPException(status_code=400, detail="service must be cloud or debug")
    online = bool(payload.get("online"))
    reason = str(payload.get("reason") or "")[:300]
    write_masterlog(
        "service_status_check",
        service=service,
        online=online,
        error_reason=None if online else reason or "request failed",
    )
    return {"ok": True}


@router.post("/setup/wizard/preflight/{device_id}")
async def setup_wizard_preflight(device_id: str, payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    write_masterlog("setup_start", endpoint="setup_wizard_preflight", device_id=device_id)
    device = device_or_404(db, device_id)
    host = _setup_target_host(payload, request)
    port = _port(payload)
    try:
        timeout = float(payload.get("timeout") or 1.2)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, detail="Invalid preflight timeout") from None
    return await preview.preflight(
        db, device, host, port, timeout=timeout, probe=payload.get("probe_current", True) is True,
        capture=payload.get("capture_backup") is True, reboot=payload.get("reboot", True) is True,
    )


@router.post("/setup/wizard/apply/{device_id}")
async def setup_wizard_apply(device_id: str, payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    if payload.get("dry_run", True) is not True:
        _legacy_setup_retired()
    preflight = await setup_wizard_preflight(device_id, {**payload, "capture_backup": False}, request, db)
    return {
        "dry_run": True, "mode": "guided_setup", "preflight": preflight,
        "apply_endpoint": f"/api/setup/wizard/apply/{device_id}",
        "note": "Preview only. Use /api/setup/rebuild for setup.",
    }


@router.post("/setup/account/{device_id}")
async def setup_local_account(device_id: str, payload: dict[str, Any], db: Session = Depends(get_db)) -> dict[str, Any]:
    device = device_or_404(db, device_id)
    account_id = str(payload.get("account_id") or _local_account_id(device.device_id))
    if not account_id.isdigit() or not (1 <= len(account_id) <= 10):
        raise HTTPException(status_code=400, detail="account_id must be numeric")
    if payload.get("dry_run", False) is True:
        return {"dry_run": True, "device_id": device.device_id, "account_id": account_id, "method": "minimal /setMargeAccount", "confirmation_required": "YES"}
    _legacy_setup_retired()


@router.post("/setup/activation-playback/{device_id}")
async def retry_setup_activation_playback(device_id: str, payload: dict[str, Any], db: Session = Depends(get_db)) -> dict[str, Any]:
    device = device_or_404(db, device_id)
    if payload.get("dry_run", True) is not True:
        _legacy_setup_retired()
    # Do not seed stations, play audio or mark first activation from a preview.
    station = CatalogRepository(db).activation_preview()
    return {
        "dry_run": True, "device_id": device.device_id, "station_id": station.id if station else None,
        "duration_seconds": 30, "message": "Preview only. Use Setup 2.0 for a guarded audio test.",
    }


@router.post("/setup/cloud-route/{device_id}")
async def setup_cloud_route(device_id: str, payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    device = device_or_404(db, device_id)
    host = _setup_target_host(payload, request)
    port = _port(payload)
    route = await preview.route_preview(device, host, port, probe=payload.get("probe_current", True) is True)
    write_masterlog(
        "setup_route_preview", device_id=device.device_id, radio_ip=device.ip_address,
        target_host=host, changed=sum(1 for row in route.diff if row["changed"]),
    )
    return {
        **route.dry_apply(reboot=payload.get("reboot") is True), "basswiesn_host": host, "cloud_port": port,
        "host_file_visibility": "Read-only SSH is needed to verify the /etc/hosts redirect.",
        "note": "Preview only. Use /api/setup/rebuild for setup.",
    }


@router.post("/setup/cloud-route/{device_id}/apply")
async def apply_setup_cloud_route(device_id: str, payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    if payload.get("dry_run") is not True:
        _legacy_setup_retired()
    device = device_or_404(db, device_id)
    route = await preview.route_preview(
        device, _setup_target_host(payload, request), _port(payload), probe=payload.get("probe_current", True) is True,
    )
    return route.dry_apply(reboot=payload.get("reboot") is True)


@router.post("/setup/cloud-route/{device_id}/verify")
async def verify_setup_cloud_route(device_id: str, payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    write_masterlog("setup_verify_start", device_id=device_id)
    device = device_or_404(db, device_id)
    result = await preview.verify(device, _setup_target_host(payload, request), _port(payload))
    write_masterlog("setup_verify_complete", device_id=device.device_id, status=result["status"])
    return result


@router.post("/setup/cloud-route/{device_id}/rollback")
async def rollback_setup_cloud_route(device_id: str, payload: dict[str, Any], db: Session = Depends(get_db)) -> dict[str, Any]:
    _legacy_setup_retired()


@router.post("/devices/{device_id}/factory-fix")
async def factory_fix(device_id: str, payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Existing clients must not fall through to a factory repair."""
    _legacy_setup_retired()


@router.post("/devices/{device_id}/setup/live-test")
async def setup_live_test(device_id: str, payload: dict[str, Any], request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    device = device_or_404(db, device_id)
    # Validate the target even for a preview, but never contact it here.
    setup_planning._validated_setup_host(payload.get("host") or request.url.hostname)
    _port(payload)
    dry_run = bool(payload.get("dry_run", True))
    result: dict[str, Any] = {"dry_run": dry_run, "device_id": device.device_id, "radio_ip": device.ip_address, "steps": []}
    if dry_run:
        station_id = payload.get("station_id")
        result["steps"] = [
            {"name": "capture before", "ok": True, "dry_run": True, "plan": "Would capture HTTP/XML and CLI17000 readouts."},
            {"name": "verify setup", "ok": True, "dry_run": True, "plan": "Would compare cloud route and read /info, /sources, /presets, /now_playing, /getZone."},
            {"name": "preset status", "ok": True, "dry_run": True, "plan": "Would compare local preset slots with radio /presets."},
        ]
        if station_id:
            station = CatalogRepository(db).station(int(station_id))
            if station is None:
                result["steps"].append({"name": "play test station", "ok": False, "error": "station not found"})
            else:
                descriptor = StationDescriptor(station.name, station.stream_url, station.image_url, station.provider_station_id)
                try:
                    location = station_location(descriptor, db=db, request_host=request.headers.get("host", ""))
                except OrionLocationError as exc:
                    raise HTTPException(status_code=409, detail={"error": str(exc), "hint": "BASSWIESN Host IP setzen"}) from exc
                result["steps"].append({"name": "play test station", "ok": True, "dry_run": True, "path": "/select", "xml": content_item_xml(station, location)})
        result["steps"].append({"name": "capture after", "ok": True, "dry_run": True, "plan": "Would capture post-test logs."})
        result["status"] = "ready" if all(step.get("ok") for step in result["steps"]) else "needs-attention"
        return result
    _legacy_setup_retired()


@router.get("/setup/plans/{device_id}")
async def setup_plan(device_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    device = device_or_404(db, device_id)
    plan = SetupRepository().latest_plan(db, device_id)
    steps = json.loads(plan.steps_json) if plan else setup_planning._guided_setup_steps(device)
    return {"device": device_summary(device), "plan_id": plan.id if plan else None, "steps": steps}


@router.post("/setup/plans/{device_id}")
async def save_setup_plan(device_id: str, payload: dict[str, Any], db: Session = Depends(get_db)) -> dict[str, Any]:
    # Persisting a user-visible plan is a compatibility operation, not a
    # hardware setup runtime. Execution still belongs exclusively to
    # /api/setup/rebuild.
    device = device_or_404(db, device_id)
    plan = SetupRepository().latest_plan(db, device_id)
    if plan is None:
        plan = SetupPlan(device_id=device_id, name=payload.get("name") or f"Setup {device.name or device.device_id}")
        db.add(plan)
    plan.steps_json = json.dumps(payload.get("steps") or setup_planning._guided_setup_steps(device))
    plan.status = payload.get("status", plan.status)
    plan.updated_at = utc_now()
    db.commit()
    db.refresh(plan)
    return {"id": plan.id, "device_id": plan.device_id, "status": plan.status}
