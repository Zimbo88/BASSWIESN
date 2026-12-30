import xml.etree.ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from basswiesn.app.db import get_db
from basswiesn.app.config import get_settings
from basswiesn.app.core.setup_mode import is_yes_confirmation
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.repositories.device_repository import DeviceRepository
from basswiesn.app.repositories.diagnostics import DiagnosticsRepository
from basswiesn.app.models import (
    ConfigBackup,
    Device,
)
from basswiesn.app.routers.shared import device_or_404
from basswiesn.app.db.repositories import DeviceIdentityRepository
from basswiesn.app.services.device_identity_service import DeviceIdentityService, change_identity, delete_local_device_data
from basswiesn.app.services.maintenance import cleanup_plan, run_cleanup, storage_summary
from basswiesn.app.services.runtime_cleanup import run_runtime_cleanup

router = APIRouter(prefix="/api", tags=["devices"])

WRITE_ENDPOINT_HINTS = {
    "/addStation",
    "/addWirelessProfile",
    "/addGroup",
    "/addZoneSlave",
    "/bookmark",
    "/cancelPairLightswitch",
    "/clearBluetoothPaired",
    "/clearPairedList",
    "/clockDisplay",
    "/criticalError",
    "/enterBluetoothPairing",
    "/enterPairingMode",
    "/factoryDefault",
    "/key",
    "/language",
    "/lowPowerStandby",
    "/marge",
    "/name",
    "/nameSource",
    "/notification",
    "/pairLightswitch",
    "/playNotification",
    "/playbackRequest",
    "/powersaving",
    "/pushCustomerSupportInfoToMarge",
    "/rebroadcastlatencymode",
    "/removeGroup",
    "/removeMusicServiceAccount",
    "/removePreset",
    "/removeStation",
    "/removeZoneSlave",
    "/select",
    "/selectLastSoundTouchSource",
    "/selectLastSource",
    "/selectLastWiFiSource",
    "/selectLocalSource",
    "/selectPreset",
    "/setBCOReset",
    "/setComponentSoftwareVersion",
    "/setMargeAccount",
    "/setMusicServiceAccount",
    "/setMusicServiceOAuthAccount",
    "/setPairedStatus",
    "/setPairingStatus",
    "/setProductSerialNumber",
    "/setProductSoftwareVersion",
    "/setWiFiRadio",
    "/setZone",
    "/setup",
    "/slaveMsg",
    "/standby",
    "/storePreset",
    "/swUpdateAbort",
    "/swUpdateCheck",
    "/swUpdateStart",
    "/systemtimeout",
    "/updateGroup",
    "/userActivity",
    "/userPlayControl",
    "/userRating",
    "/userTrackControl",
}

READ_ENDPOINT_HINTS = {
    "/bass",
    "/bassCapabilities",
    "/bluetoothInfo",
    "/capabilities",
    "/clockTime",
    "/getActiveWirelessProfile",
    "/getBCOReset",
    "/getGroup",
    "/getZone",
    "/genreStations",
    "/info",
    "/introspect",
    "/listMediaServers",
    "/netStats",
    "/networkInfo",
    "/now_playing",
    "/nowPlaying",
    "/nowSelection",
    "/pdo",
    "/presets",
    "/recents",
    "/search",
    "/searchStation",
    "/serviceAvailability",
    "/sourceDiscoveryStatus",
    "/sources",
    "/soundTouchConfigurationStatus",
    "/speaker",
    "/stationInfo",
    "/supportedURLs",
    "/swUpdateQuery",
    "/test",
    "/trackInfo",
    "/volume",
}


def _xml_root(xml: str, envelope: str) -> ET.Element | None:
    try:
        root = parse_xml(xml)
        return root if root.tag == envelope else None
    except (ET.ParseError, LookupError, ValueError):
        return None


def _xml_text(root: ET.Element | None, tag: str) -> str:
    value = root.findtext(f".//{tag}") if root is not None else ""
    return " ".join((value or "").split())


def _captured_ids(root: ET.Element | None) -> set[str]:
    if root is None:
        return set()
    return {value.strip().upper() for key, value in root.attrib.items() if key.lower() == "deviceid"}


def _supported_urls(xml: str, expected: str) -> list[str]:
    root = _xml_root(xml, "supportedURLs")
    if root is None or any(_captured_ids(node) - {expected} for node in root.iter()):
        return []
    return sorted({node.attrib.get("location", "") for node in root.findall(".//URL") if node.attrib.get("location")})


def _latest_backup(db: Session, device_id: str, path_suffix: str) -> ConfigBackup | None:
    return DiagnosticsRepository(db).latest_capture(device_id, path_suffix)


def merge_device_into(db: Session, source: Device, target: Device) -> dict:
    """Merge a temporary/IP based device row into its canonical radio row."""
    return DeviceIdentityService(DeviceIdentityRepository(db)).merge(source, target)


def reconcile_device_identity(db: Session, device: Device, info_xml: str) -> tuple[Device, dict]:
    return DeviceIdentityService(DeviceIdentityRepository(db)).reconcile(device, info_xml)


def _is_test_device(device: Device) -> bool:
    identifier = (device.device_id or "").upper()
    model = (device.model or "").lower()
    ip = device.ip_address or ""
    prefixes = ("TEST", "UITEST", "PWSETUP", "MRMASTER", "MRMEMBER", "SCHMASTER", "SCHMEMBER")
    return identifier.startswith(prefixes) or "soundtouch test" in model or ip.startswith(("192.0.2.", "127.0.0."))




def _cached_endpoint_xml(db: Session, device: Device, endpoint: str) -> tuple[str, str]:
    if endpoint == "/info" and device.info_xml:
        return device.info_xml, "device.info_xml"
    if endpoint == "/capabilities" and device.capabilities_xml:
        return device.capabilities_xml, "device.capabilities_xml"
    row = _latest_backup(db, device.device_id, f"http{endpoint}")
    if row is None:
        return "", ""
    return row.content, row.path


def _device_live_summary(db: Session, device: Device) -> dict:
    info_xml, info_source = _cached_endpoint_xml(db, device, "/info")
    supported_xml, supported_source = _cached_endpoint_xml(db, device, "/supportedURLs")
    expected = device.device_id.strip().upper()
    info = _xml_root(info_xml, "info")
    reported = _captured_ids(info)
    if reported == {expected} and expected:
        status = "MATCH"
    elif reported - {"", expected}:
        status = "MISMATCH"
    else:
        status = "UNKNOWN"
    # Missing/malformed info is not agreement. Keep local room labels when
    # the capture cannot be tied to the room, including stale DHCP bindings.
    radio_id = next(iter(reported)) if len(reported) == 1 else ""
    if status != "MATCH":
        info = None
    urls = _supported_urls(supported_xml, expected) if status != "MISMATCH" else []
    write_candidates = sorted(url for url in urls if url in WRITE_ENDPOINT_HINTS)
    read_candidates = sorted(url for url in urls if url in READ_ENDPOINT_HINTS)
    unknown_candidates = sorted(set(urls) - set(write_candidates) - set(read_candidates))
    return {
        "device_id": device.device_id,
        "radio_device_id": radio_id,
        "device_id_matches_radio": status == "MATCH",
        "identity_status": status,
        "name": _xml_text(info, "name") or device.name,
        "model": _xml_text(info, "type") or device.model,
        "ip_address": device.ip_address,
        "firmware": _xml_text(info, "softwareVersion") or device.firmware,
        "marge_url": _xml_text(info, "margeURL"),
        "captures": {
            "info": info_source,
            "supportedURLs": supported_source,
            "http_capture_count": DiagnosticsRepository(db).http_capture_count(device.device_id),
            "cli17000_readonly": bool(_latest_backup(db, device.device_id, "cli17000.txt")),
        },
        "endpoint_counts": {
            "total": len(urls),
            "read_or_probe": len(read_candidates),
            "write_or_control": len(write_candidates),
            "unclassified": len(unknown_candidates),
        },
        "endpoints": {
            "read_or_probe": read_candidates,
            "write_or_control": write_candidates,
            "unclassified": unknown_candidates,
        },
        "write_policy": "SupportedURL presence means capability evidence only. basswiesn still requires backup/preflight/confirmation before executing writes.",
    }


@router.post("/devices/{device_id}/migrate-id")
async def migrate_device_id(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    new_device_id = str(payload.get("new_device_id") or "").strip()
    if not new_device_id:
        raise HTTPException(status_code=400, detail="new_device_id is required")
    device = device_or_404(db, device_id)
    if device.device_id == new_device_id:
        return {"changed": False, "device_id": device.device_id, "note": "already migrated"}
    expected = "YES"
    if not is_yes_confirmation(payload.get("confirmation")):
        raise HTTPException(status_code=409, detail={"error": "migration confirmation required", "expected": expected})
    identities = DeviceIdentityRepository(db)
    target = identities.get_by_device_id(new_device_id)
    if target is not None and target.id != device.id:
        raise HTTPException(status_code=409, detail="target device_id already exists")

    counts = identities.rename_references(device.device_id, new_device_id)
    old_device_id = device.device_id
    change_identity(db, device, new_device_id)
    db.commit()
    return {"changed": True, "old_device_id": old_device_id, "new_device_id": new_device_id, "updated_rows": counts}


@router.get("/devices/{device_id}/live-summary")
def device_live_summary(device_id: str, db: Session = Depends(get_db)) -> dict:
    return _device_live_summary(db, device_or_404(db, device_id))


@router.get("/devices/live-comparison")
def device_live_comparison(
    device_ids: list[str] | None = Query(default=None),
    captured_only: bool = True,
    db: Session = Depends(get_db),
) -> dict:
    devices = DeviceRepository(db).list_by_name()
    if device_ids:
        selected = set(device_ids)
        devices = [device for device in devices if device.device_id in selected]
    summaries = [_device_live_summary(db, device) for device in devices]
    if captured_only:
        summaries = [
            item for item in summaries
            if item["captures"]["http_capture_count"] or item["captures"]["cli17000_readonly"]
        ]
    all_read = [set(item["endpoints"]["read_or_probe"]) for item in summaries]
    all_write = [set(item["endpoints"]["write_or_control"]) for item in summaries]
    common_read = sorted(set.intersection(*all_read)) if all_read else []
    common_write = sorted(set.intersection(*all_write)) if all_write else []
    return {
        "devices": summaries,
        "comparison": {
            "common_read_or_probe": common_read,
            "common_write_or_control": common_write,
            "different_endpoint_sets": len({tuple(item["endpoints"]["read_or_probe"] + item["endpoints"]["write_or_control"]) for item in summaries}) > 1,
            "device_id_mismatches": [item for item in summaries if item["identity_status"] == "MISMATCH"],
            "unconfirmed_device_ids": [item["device_id"] for item in summaries if item["identity_status"] == "UNKNOWN"],
        },
        "policy": "This endpoint compares observed support and stored captures. It does not perform radio writes.",
    }


@router.get("/maintenance/cleanup-preview")
def cleanup_preview(db: Session = Depends(get_db)) -> dict:
    test_devices = [row for row in DeviceRepository(db).list_all() if _is_test_device(row)]
    return {
        "test_devices": [{"device_id": row.device_id, "name": row.name, "ip_address": row.ip_address} for row in test_devices],
        **DiagnosticsRepository(db).log_counts(),
    }


@router.get("/maintenance/storage")
def maintenance_storage(db: Session = Depends(get_db)) -> dict:
    # Counting large diagnostic tables must not stall in-flight radio IO.
    return storage_summary(db)


@router.post("/maintenance/cleanup/dry-run")
def maintenance_cleanup_dry_run(db: Session = Depends(get_db)) -> dict:
    result = cleanup_plan(db)
    settings = get_settings()
    result["filesystem"] = run_runtime_cleanup(
        settings.data_dir,
        max_bytes_by_area={
            "logs": max(1, settings.masterlog_max_mb) * 1024 * 1024 * max(1, getattr(settings, "masterlog_backup_count", 5)),
            "diagnostics": max(1, settings.diagnostic_max_size_mb) * 1024 * 1024,
            "support": max(1, getattr(settings, "support_bundle_max_mb", 50)) * 1024 * 1024,
        },
        dry_run=True,
    )
    return result


@router.post("/maintenance/cleanup/run")
def maintenance_cleanup_run(db: Session = Depends(get_db)) -> dict:
    result = run_cleanup(db)
    settings = get_settings()
    result["filesystem"] = run_runtime_cleanup(
        settings.data_dir,
        max_bytes_by_area={
            "logs": max(1, settings.masterlog_max_mb) * 1024 * 1024 * max(1, getattr(settings, "masterlog_backup_count", 5)),
            "diagnostics": max(1, settings.diagnostic_max_size_mb) * 1024 * 1024,
            "support": max(1, getattr(settings, "support_bundle_max_mb", 50)) * 1024 * 1024,
        },
        dry_run=False,
    )
    return result


@router.post("/maintenance/clear-test-devices")
async def clear_test_devices(payload: dict, db: Session = Depends(get_db)) -> dict:
    if not is_yes_confirmation(payload.get("confirmation")):
        raise HTTPException(status_code=409, detail="confirmation YES required")
    rows = [row for row in DeviceRepository(db).list_all() if _is_test_device(row)]
    removed = [row.device_id for row in rows]
    for row in rows:
        delete_local_device_data(db, row)
    db.commit()
    return {"removed_count": len(removed), "removed_device_ids": removed}


@router.post("/maintenance/reconcile-devices")
async def reconcile_devices(payload: dict, db: Session = Depends(get_db)) -> dict:
    if not is_yes_confirmation(payload.get("confirmation")):
        raise HTTPException(status_code=409, detail="confirmation YES required")
    changes = []
    for row in DeviceRepository(db).list_by_id():
        if row not in db:
            continue
        canonical, result = reconcile_device_identity(db, row, row.info_xml)
        if result.get("merged") or result.get("migrated"):
            changes.append(result)
    db.commit()
    return {"change_count": len(changes), "changes": changes}


@router.post("/maintenance/clear-logs")
async def clear_logs(payload: dict, db: Session = Depends(get_db)) -> dict:
    if not is_yes_confirmation(payload.get("confirmation")):
        raise HTTPException(status_code=409, detail="confirmation YES required")
    counts = DiagnosticsRepository(db).clear_logs()
    db.commit()
    return {**counts, "backups_preserved": True}
