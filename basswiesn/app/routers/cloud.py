import time
import json
from datetime import UTC, datetime, timedelta
import xml.etree.ElementTree as ET
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from basswiesn.app.core.errors import rejection_status
from basswiesn.app.core.rejections import InvalidInput, PayloadTooLarge
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.core.request_context import diagnostic_host, route_template
from basswiesn.app.db import get_db
from basswiesn.app.core.protocol_identity import account_from_info
from basswiesn.app.repositories.device_repository import DeviceRepository
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.repositories.observations import ObservationRepository
from basswiesn.app.models import Device, Preset, Station
from basswiesn.app.services.cloud_accounts import (
    account_device_xml,
    account_full_xml,
    account_source_rows_xml,
    marge_full_xml,
    marge_recents_xml,
    provider_settings_xml,
    sourceproviders_xml,
)
from basswiesn.app.services.cloud_presets import (
    content_presets_xml as _content_presets_xml,
    marge_presets_xml,
    preset_etag as _preset_etag,
)
from basswiesn.app.services.cloud_groups import group_operation, GroupError, Action as GroupAction
from basswiesn.app.repositories.research_state_repository import (
    LOCAL_PROVIDER_ID,
    ResearchStateRepository,
    redact_url,
    resolve_request_device,
)
from basswiesn.app.services.diagnostics import log_request, redact_support_text
from basswiesn.app.services.health_models import ProviderSignals, reduce_provider_health
from basswiesn.app.services.clock_metadata import remember_clock_projection
from basswiesn.app.services.metadata_engine import (
    MetadataProvenance,
    MetadataSnapshot,
    clock_display_projection,
)
from basswiesn.app.services.restrictions import parse_restrictions
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.config import get_settings
from basswiesn.app.services.dlna_metadata import HEADER as DLNA_HEADER, dlna_credits
from basswiesn.app.services.orion import OrionLocationError, StationDescriptor, decode_orion_data, playback_response, station_contract_key
from basswiesn.app.services.stream_compat import analyze_stream_url
from basswiesn.app.services.airplay_bridge.display_session import is_bridge_station
from basswiesn.app.services.orion_reporting import (
    now_playing_payload,
    parse_bmx_report as _parse_bmx_report,
    provider_interval as _provider_interval,
)
from basswiesn.app.services.xml import sources_xml
from basswiesn.app.services.station_selection import peer_selection
from basswiesn.app.services.station_reserve import claim_offer
from basswiesn.app.services.bmx_catalog import bmx_registry_payload, orion_descriptor
from basswiesn.app.services.provider_registry import provider, provider_rows, normalize_source_name
from basswiesn.app.services.playback_safety_gate import (
    PlaybackSafetyGateError,
    is_private_timed_airplay_reference,
    wait_for_provider_release,
)

router = APIRouter(tags=["cloud"])

STREAMING_MEDIA_TYPE = "application/vnd.bose.streaming-v1.2+xml"
MAX_RECENT_BODY_BYTES = 64 * 1024
GROUPS: dict[str, dict] = {}


def _log_callback(db: Session, request: Request, service: str, *, status_code: int = 200) -> None:
    # Raw XML bodies, unlike our route templates, may contain credentials or
    # opaque station descriptors. Protocol state belongs to its owner, not to
    # an unstructured second copy in HTTP diagnostics.
    log_request(db, direction="in", service=service, method=request.method, path=route_template(request.scope),
                host=diagnostic_host(request.headers.get("host", "")), status_code=status_code)


async def _provider_label(request: Request) -> str:
    # Older firmware sends account data, not just a source name. Accept only
    # the name of a known service; do not reflect a user, address or token.
    fields = ("source", "sourceName", "service", "src")
    raw = bytearray()
    async for block in request.stream():
        if len(raw) + len(block) > 16_384:
            return "UNKNOWN"
        raw.extend(block)
    try:
        if raw.lstrip().startswith(b"{"):
            record = json.loads(raw)
            values = [record[k] for k in fields if k in record] if isinstance(record, dict) else []
        else:
            root = parse_xml(bytes(raw))
            values = [root.attrib[k] for k in fields if k in root.attrib]
            values.extend(child.text for child in root if child.tag in fields)
    except (ET.ParseError, LookupError, ValueError, RecursionError):
        return "UNKNOWN"
    if not values or not all(isinstance(value, str) for value in values):
        return "UNKNOWN"
    labels = {normalize_source_name(value, fallback="") for value in values}
    if len(labels) != 1:
        return "UNKNOWN"
    source = labels.pop()
    return source if provider(source)["provider_id"] else "UNKNOWN"


async def _credential_response(request: Request, credential_type: str) -> JSONResponse:
    # HTTP 200 acknowledges the legacy callback only. No account was linked
    # and this server cannot infer the speaker's own session from the request.
    source = await _provider_label(request)
    return JSONResponse({
        "status": "unsupported",
        "source": source,
        "credentialType": credential_type,
        "authModel": provider(source)["auth_model"],
        "loggedInState": None,
        "displayName": "",
        "accountLinked": False,
        "authenticationVerified": False,
        "retryAllowed": False,
    }, headers={"Cache-Control": "no-store"})


@router.get("/")
async def cloud_root(request: Request, db: Session = Depends(get_db)) -> Response:
    _log_callback(db, request, "cloud")
    return Response("<status>OK</status>", media_type="application/xml")


@router.get("/about", response_class=HTMLResponse)
async def cloud_about() -> str:
    version = get_settings().version
    display_version = version if str(version).startswith("v") else f"v{version}"
    return f"""<!doctype html><html lang="de"><head><meta name="viewport" content="width=device-width"><title>BASSWIESN Cloud · 1516</title><style>body{{font-family:system-ui;background:#11151d;color:#eef3f8;max-width:850px;margin:40px auto;padding:20px}}a{{color:#ff5bbd}}section{{background:#1b2230;border:1px solid #37445a;border-radius:16px;padding:20px;margin:16px 0}}code{{color:#8fe3ca}}</style></head><body><h1>BASSWIESN Cloud · Port 1516</h1><p>Dieser Dienst ersetzt die für lokale SoundTouch-Funktionen benötigten Marge-, BMX- und Orion-Antworten. Radios greifen direkt auf diesen Port zu.</p><section><h2>Wichtige Bereiche</h2><p><a href="/bmx/registry/v1/services">BMX Registry</a> · <a href="/streaming/sourceproviders">Source Provider</a> · <a href="/docs">API-Dokumentation</a></p></section><section><h2>Was hier passiert</h2><p>Account-Zuordnung, Quellenregistrierung, Preset-Synchronisation und Internetradio-Station-Descriptor. Die normale Bedienung erfolgt weiterhin über Port 1328.</p></section><p>Version {display_version}</p></body></html>"""


@router.get("/streaming/sourceproviders")
async def streaming_sourceproviders(request: Request, db: Session = Depends(get_db)) -> Response:
    body = sourceproviders_xml()
    headers = {"ETag": '"basswiesn-sourceproviders-v1"'}
    _log_callback(db, request, "streaming")
    return Response(body, media_type=STREAMING_MEDIA_TYPE, headers=headers)


@router.get("/streaming/provider-discovery")
@router.get("/bmx/registry/v1/introspect")
async def provider_discovery(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    services = [{key: value for key, value in service.items() if key != "credential"} for service in provider_rows()]
    _log_callback(db, request, "cloud")
    return JSONResponse({"services": services})


@router.post("/streaming/support/power_on")
async def streaming_power_on(request: Request, db: Session = Depends(get_db)) -> Response:
    _log_callback(db, request, "streaming")
    return Response("<status>OK</status>", media_type=STREAMING_MEDIA_TYPE)


@router.get("/streaming/device/{device_id}/streaming_token")
async def streaming_token(device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    token = f"st-local-token-{device_id}"
    auth = f"Bearer {token}"
    body = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><bearertoken value="{auth}"></bearertoken>'
    _log_callback(db, request, "streaming")
    return Response(body, media_type=STREAMING_MEDIA_TYPE, headers={"Authorization": auth})


@router.get("/v1/blacklist/{device_id}")
@router.post("/v1/blacklist/{device_id}")
async def device_blacklist(device_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    _log_callback(db, request, "blacklist")
    return JSONResponse({"device_id": device_id, "blacklist": [], "status": "ok"})


@router.get("/streaming/account/{account_id}/full")
async def streaming_account_full(account_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = account_full_xml(account_id, db)
    headers = {"ETag": _preset_etag(body)}
    _log_callback(db, request, "streaming")
    return Response(body, media_type=STREAMING_MEDIA_TYPE, headers=headers)


@router.get("/streaming/account/{account_id}/provider_settings")
async def streaming_provider_settings(account_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = provider_settings_xml(account_id)
    _log_callback(db, request, "streaming")
    return Response(body, media_type=STREAMING_MEDIA_TYPE, headers={"Cache-Control": "no-store"})


@router.api_route("/serviceSettings", methods=["GET"])
@router.api_route("/serviceSettings", methods=["POST"])
@router.api_route("/getServiceSettings", methods=["GET"])
@router.api_route("/getServiceSettings", methods=["POST"])
async def service_settings(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    _log_callback(db, request, "cloud")
    return JSONResponse({
        "status": "unknown", "quality": None, "region": None, "premium": None,
        "retryAllowed": False, "retryDelay": None,
    }, headers={"Cache-Control": "no-store"})


@router.get("/stationInfo")
async def station_info(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    station = peer_selection(db, request)
    body = {
        "stationId": str(station.id) if station else "basswiesn_radio",
        "name": station.name if station else "BassWiesn Radio",
        "description": "Local Internet Radio",
        # Device callbacks must not receive private or signed artwork URLs.
        "logo": "",
        "genre": "Mixed",
    }
    _log_callback(db, request, "cloud")
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@router.post("/setMusicServiceAccount")
async def set_music_service_account(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    _log_callback(db, request, "credentials")
    return await _credential_response(request, "Credentials")


@router.post("/setMusicServiceOAuthAccount")
async def set_music_service_oauth_account(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    _log_callback(db, request, "oauth")
    return await _credential_response(request, "OAuthCredentials")


@router.get("/group")
async def group_state(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    if request.app.state.admin_settings.admin_auth_mode == "required":
        return await _scoped_group(request, db, "state")
    _log_callback(db, request, "group")
    return JSONResponse({"groups": list(GROUPS.values()), "clockSyncAssist": "lab", "leaderFailover": "state-only"})


@router.post("/group/create")
async def group_create(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    if request.app.state.admin_settings.admin_auth_mode == "required":
        return await _scoped_group(request, db, "create")
    payload = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    group_id = str(payload.get("group_id") or payload.get("id") or f"group-{int(time.time())}")
    group = {
        "group_id": group_id,
        "leader": payload.get("leader") or payload.get("master") or "",
        "members": payload.get("members") or [],
        "source": payload.get("source") or "",
        "created_at": datetime.now(UTC).isoformat(),
        "status": "active",
    }
    GROUPS[group_id] = group
    _log_callback(db, request, "group")
    return JSONResponse({"ok": True, "group": group})


@router.post("/group/update")
async def group_update(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    if request.app.state.admin_settings.admin_auth_mode == "required":
        return await _scoped_group(request, db, "update")
    payload = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    group_id = str(payload.get("group_id") or payload.get("id") or "")
    group = GROUPS.setdefault(group_id or f"group-{int(time.time())}", {"group_id": group_id or f"group-{int(time.time())}", "created_at": datetime.now(UTC).isoformat()})
    for key in ("leader", "members", "source", "status"):
        if key in payload:
            group[key] = payload[key]
    group["updated_at"] = datetime.now(UTC).isoformat()
    GROUPS[group["group_id"]] = group
    _log_callback(db, request, "group")
    return JSONResponse({"ok": True, "group": group})


@router.post("/group/delete")
async def group_delete(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    if request.app.state.admin_settings.admin_auth_mode == "required":
        return await _scoped_group(request, db, "delete")
    payload = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    group_id = str(payload.get("group_id") or payload.get("id") or "")
    removed = GROUPS.pop(group_id, None) if group_id else None
    _log_callback(db, request, "group")
    return JSONResponse({"ok": True, "deleted": bool(removed), "group_id": group_id})


async def _scoped_group(request: Request, db: Session, action: GroupAction) -> JSONResponse:
    peer = getattr(request.state, "device_ingress_peer", "")
    if not isinstance(peer, str) or not peer:
        raise GroupError("GROUP_IDENTITY_DENIED", 403)
    payload = None
    if action != "state":
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise GroupError("GROUP_SCHEMA_INVALID")
        try:
            payload = await request.json()
        except (ValueError, UnicodeError):
            raise GroupError("GROUP_SCHEMA_INVALID") from None
    result = group_operation(db, peer=peer, action=action, payload=payload)
    _log_callback(db, request, "group")
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/streaming/account/{account_id}/device/", status_code=201)
async def streaming_add_device(account_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """Accept the AddDevice callback used by `/setMargeAccount`.

    A factory-reset speaker refuses to persist its Marge account when this
    callback returns 404.  The response shape and 201 status follow the native
    streaming-v1.2 service.
    """
    raw = (await request.body()).decode("utf-8", errors="replace")
    try:
        incoming = parse_xml(raw)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail="invalid device XML") from exc
    device_id = incoming.attrib.get("deviceid", "").strip()
    if not device_id:
        raise HTTPException(status_code=400, detail="deviceid is required")
    name = incoming.findtext("name", "").strip()
    device = DeviceRepository(db).get_by_device_id(device_id)
    if device is not None:
        if name:
            device.name = name
        try:
            info = parse_xml(device.info_xml or f'<info deviceID="{escape(device_id, quote=True)}"/>')
            account_node = info.find("margeAccountUUID")
            if account_node is None:
                account_node = ET.SubElement(info, "margeAccountUUID")
            account_node.text = account_id
            device.info_xml = ET.tostring(info, encoding="unicode")
        except ET.ParseError:
            pass
        db.commit()
    remote_ip = request.client.host if request.client else ""
    now = "2026-06-20T00:00:00.000+00:00"
    body = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<device deviceid="{escape(device_id, quote=True)}">'
        f'<createdOn>{now}</createdOn><ipaddress>{escape(remote_ip)}</ipaddress>'
        f'<name>{escape(name)}</name><updatedOn>{now}</updatedOn></device>'
    )
    location = f"/streaming/account/{account_id}/device/{device_id}"
    _log_callback(db, request, "streaming", status_code=201)
    return Response(body, status_code=201, media_type=STREAMING_MEDIA_TYPE, headers={"Location": location})


@router.get("/streaming/account/{account_id}/device/{device_id}")
async def streaming_get_device(account_id: str, device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = account_device_xml(db, account_id, device_id)
    _log_callback(db, request, "streaming")
    return Response(body, media_type=STREAMING_MEDIA_TYPE)


@router.put("/streaming/account/{account_id}/device/{device_id}")
async def streaming_put_device(account_id: str, device_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    _log_callback(db, request, "streaming")
    return JSONResponse({"status": "ok", "action": "accepted", "account": account_id, "device": device_id})


@router.delete("/streaming/account/{account_id}/device/{device_id}")
async def streaming_delete_device(account_id: str, device_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    _log_callback(db, request, "streaming")
    return JSONResponse({"status": "ok", "action": "noop", "account": account_id, "device": device_id})


@router.post("/streaming/account/{account_id}/device/{device_id}/heartbeat")
@router.post("/streaming/account/{account_id}/device/{device_id}/keepalive")
async def streaming_device_keepalive(account_id: str, device_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    _log_callback(db, request, "streaming")
    return JSONResponse({"status": "ok", "action": "keepalive", "account": account_id, "device": device_id})


@router.get("/streaming/account/{account_id}/sources")
async def streaming_account_sources(account_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><sources>' + account_source_rows_xml() + "</sources>"
    etag = _preset_etag(body)
    _log_callback(db, request, "streaming")
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(body, media_type=STREAMING_MEDIA_TYPE, headers={"ETag": etag})


@router.get("/streaming/account/{account_id}/device/{device_id}/presets")
async def streaming_device_presets(account_id: str, device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = marge_presets_xml(db, device_id)
    etag = _preset_etag(body)
    _log_callback(db, request, "streaming")
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(body, media_type=STREAMING_MEDIA_TYPE, headers={"ETag": etag})


@router.get("/streaming/account/{account_id}/device/{device_id}/recents")
async def streaming_device_recents(account_id: str, device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = marge_recents_xml()
    etag = _preset_etag(body)
    _log_callback(db, request, "streaming")
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(body, media_type=STREAMING_MEDIA_TYPE, headers={"ETag": etag})


@router.post(
    "/streaming/account/{account_id}/device/{device_id}/recent",
    status_code=201,
    response_class=Response,
)
async def streaming_device_recent(account_id: str, device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """Acknowledge one Marge recent using BoseApp's confirmed wire contract.

    The analyzed BoseApp builds require HTTP 201 and parse a
    singular ``recent`` document here.  BASSWIESN previously returned HTTP 200
    plus the plural collection ``recents``; real 27.0.6 radios consequently
    selected the AddRecent failure callback even though playback continued.

    The firmware schemas make every recent field optional, while durable ID
    and retention semantics are not established.  Preserve the safely parsed
    device document as the acknowledgement instead of inventing an ID or
    claiming persistence that did not happen.
    """

    # Legacy listeners do not prebuffer bodies behind DeviceIngress. Enforce
    # this route's own limit while reading, not after request.body() buffers it.
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_RECENT_BODY_BYTES:
            raise HTTPException(status_code=413, detail="recent payload is too large")
        raw.extend(chunk)
    try:
        recent = parse_xml(bytes(raw))
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail="invalid recent XML") from exc
    local_name = str(recent.tag).rsplit("}", 1)[-1]
    if local_name != "recent":
        raise HTTPException(status_code=400, detail="recent XML root is required")
    body = ET.tostring(recent, encoding="unicode")
    _log_callback(db, request, "streaming", status_code=201)
    return Response(
        body,
        status_code=201,
        media_type=STREAMING_MEDIA_TYPE,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/streaming/account/{account_id}/presets/all")
async def streaming_account_presets(account_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    # An account collection must never fall back to another household/account's
    # most recently seen radio, even when this account has no cached device.
    device = next((item for item in DeviceRepository(db).list_by_last_seen()
                   if account_from_info(item.info_xml or "") == account_id), None)
    body = marge_presets_xml(db, device.device_id) if device else '<?xml version="1.0" encoding="UTF-8"?><presets/>'
    etag = _preset_etag(body)
    _log_callback(db, request, "streaming")
    return Response(body, media_type="application/vnd.bose.streaming-v1.1+xml", headers={"ETag": etag})


@router.post("/core02/svc-bmx-adapter-orion/prod/orion/token")
async def orion_token(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    token = f"orion-local-token-{int(time.time())}"
    _log_callback(db, request, "orion")
    return JSONResponse(
        {
            "_embedded": {"bmx_account": {"displayName": "basswiesn", "username": ""}},
            "access_token": token,
            "refresh_token": token,
            "token_type": "Bearer",
        }
    )


@router.get("/bmx/registry/v1/services")
async def bmx_registry(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    body = bmx_registry_payload()
    _log_callback(db, request, "cloud")
    return JSONResponse(body)


@router.get("/bmx/registry/v1/servicesAvailability")
@router.get("/bmx/registry/servicesAvailability")
async def bmx_services_availability(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    body = {"services": [{"canAdd": service["can_add"], "canRemove": service["can_remove"], "service": service["name"]} for service in provider_rows() if service["visible"]]}
    _log_callback(db, request, "cloud")
    return JSONResponse(body)


@router.get("/core02/svc-bmx-adapter-orion/prod/orion")
async def orion_service(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    body = orion_descriptor()
    _log_callback(db, request, "cloud")
    return JSONResponse(body)


async def _unsupported_provider_contract(
    request: Request,
    db: Session,
    *,
    provider_id: str,
    contract: str,
) -> JSONResponse:
    """Reject an old experimental provider surface without fake success."""

    device = resolve_request_device(db, request)
    ResearchStateRepository(db).record_event(
        device_id=device.device_id if device else None,
        domain="PROVIDER",
        code="PROVIDER_CONTRACT_UNSUPPORTED",
        severity="WARNING",
        message="An experimental provider contract was rejected without changing playback.",
        evidence={
            "provider_id": provider_id,
            "contract": contract,
            "method": request.method,
            "path": route_template(request.scope),
            "playback_action": "NONE",
        },
    )
    db.commit()
    _log_callback(db, request, f"bmx-{provider_id.lower()}-unsupported", status_code=501)
    return JSONResponse(
        {
            "type": "https://basswiesn.local/problems/provider-contract-unsupported",
            "title": "Provider contract unsupported",
            "status": 501,
            "detail": (
                f"{provider_id} {contract} is not backed by a confirmed product "
                f"contract and is disabled in BASSWIESN {get_settings().version}."
            ),
            "provider": provider_id,
            "contract": contract,
        },
        status_code=501,
        media_type="application/problem+json",
    )


def _station_by_contract_key(db: Session, station_id: str) -> Station | None:
    from basswiesn.app.services.orion import station_by_contract_key
    station = station_by_contract_key(db, station_id)
    # Check the resolved row, not the shape of the key: a public provider ID
    # can equal a private numeric PK, and older MP3 bridge rows use this route.
    # Treating the row as absent would still permit a matching radio echo.
    if station is not None and is_bridge_station(station) and any(
        is_private_timed_airplay_reference(url)
        for url in (station.stream_url, station.stream_url_original, station.stream_url_resolved)
    ):
        raise HTTPException(status_code=403, detail="private AirPlay station is not available on the ordinary provider")
    return station


def _persist_orion_station_contract(
    db: Session,
    request: Request,
    descriptor: StationDescriptor,
    response: dict,
    credits: dict[str, str] | None = None,
) -> None:
    """Persist an inbound selection contract without any radio action."""

    device = resolve_request_device(db, request)
    if device is None:
        return
    observed = datetime.now(UTC)
    repository = ResearchStateRepository(db)
    contract_key = station_contract_key(descriptor)
    source_key = f"{LOCAL_PROVIDER_ID}:{contract_key}"
    repository.upsert_restrictions(
        device.device_id,
        source_key,
        parse_restrictions(response, received_at=observed, source="BMX.Station"),
    )
    existing = ObservationRepository(db).metadata(device.device_id)
    same_selection = bool(
        existing is not None
        and existing.station_id == contract_key
        and existing.provider == LOCAL_PROVIDER_ID
        and existing.source == LOCAL_PROVIDER_ID
    )
    repository.upsert_metadata(
        device.device_id,
        MetadataSnapshot(
            station_name=DLNA_HEADER if credits else descriptor.name,
            station_id=contract_key,
            track=credits["track"] if credits else existing.track if same_selection else None,
            artist=credits["artist"] if credits else existing.artist if same_selection else None,
            album=credits["album"] if credits else existing.album if same_selection else None,
            image_url=descriptor.image_url or (
                existing.artwork_url if same_selection else None
            ),
            provider=LOCAL_PROVIDER_ID,
            source=LOCAL_PROVIDER_ID,
            updated_at=observed,
            provenance=MetadataProvenance.PROVIDER,
            confidence=100,
            stale=False,
        ),
    )
    reporting_url = response.get("_links", {}).get("bmx_reporting", {}).get("href", "")
    if reporting_url:
        repository.observe_reporting_contract(
            device.device_id,
            LOCAL_PROVIDER_ID,
            report_url=reporting_url,
            observed_at=observed,
        )
    repository.upsert_provider_health(
        device.device_id,
        LOCAL_PROVIDER_ID,
        reduce_provider_health(
            ProviderSignals(
                source_visible=True,
                service_available=True,
                account_available=True,
                auth_valid=True,
                last_success=observed,
                evidence=[{"source": "local_bmx_station_response"}],
            ),
            since=observed,
        ),
        source=LOCAL_PROVIDER_ID,
        availability="AVAILABLE",
        association="AVAILABLE",
    )
    from basswiesn.app.services.live_radio_reconnect import observe_contract
    observe_contract(db, request, device, descriptor)
    db.commit()
    runtime = getattr(request.app.state, "research_runtime", None)
    if runtime is not None:
        # One absolute per-device stale deadline; no provider/radio polling.
        runtime.schedule_metadata_staleness(device.device_id)


@router.get("/core02/svc-bmx-adapter-orion/prod/orion/station")
async def orion_station(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    from basswiesn.app.services.live_radio_reconnect import is_lab_audio, observe_contract

    data = request.query_params.get("data", "")
    try:
        decoded = decode_orion_data(data)
    except OrionLocationError as exc:
        write_masterlog(
            "orion_station_descriptor_rejected",
            reason=str(exc),
            encoded_length=len(data),
        )
        raise HTTPException(status_code=400, detail="invalid Orion station descriptor") from exc
    descriptor = StationDescriptor(
        name=decoded.get("name", "Custom Station"),
        stream_url=decoded.get("streamUrl", ""),
        image_url=decoded.get("imageUrl", ""),
        tunein_id=decoded.get("tuneinId", ""),
        stream_url_resolved=decoded.get("streamUrlResolved", ""),
        stream_format=decoded.get("streamFormat", ""),
        stream_mime=decoded.get("streamMime", ""),
        compatibility_warning=decoded.get("compatibilityWarning", ""),
    )
    if any(is_private_timed_airplay_reference(url) for url in (descriptor.stream_url, descriptor.stream_url_resolved)):
        # A timed request is served only by the separately owned LAB callback.
        # In particular the ordinary provider's absent gate cannot authorize it.
        raise HTTPException(status_code=403, detail="private AirPlay station is not available on the ordinary provider")
    analysis = analyze_stream_url(descriptor.stream_url, descriptor.stream_mime, resolved_url=descriptor.stream_url_resolved)
    request_device = resolve_request_device(db, request)
    if request_device is not None:
        try:
            gate = await wait_for_provider_release(db, request_device.device_id)
            if gate.get("required"):
                write_masterlog(
                    "playback_provider_safety_released",
                    device_id=request_device.device_id,
                    radio_ip=request_device.ip_address,
                    volume_readback=gate.get("volume_readback"),
                )
        except PlaybackSafetyGateError as exc:
            write_masterlog(
                "playback_provider_safety_blocked",
                device_id=request_device.device_id,
                radio_ip=request_device.ip_address,
                error=str(exc)[:300],
            )
            # Only this branch proves that *our* safety gate withheld the URL.
            # A radio reporting BMX_HTTP_ERROR alone does not establish that.
            try:
                blocked = ObservationRepository(db).event_after(
                    request_device.device_id,
                    "PROVIDER_AUDIO_WITHHELD",
                    datetime.now(UTC) - timedelta(seconds=30),
                )
                if not blocked:
                    ResearchStateRepository(db).record_event(
                        device_id=request_device.device_id, domain="PLAYBACK", severity="WARNING",
                        code="PROVIDER_AUDIO_WITHHELD", evidence={"http": 503, "audio_url_sent": False},
                        message="Audiostart nicht freigegeben. Startlautstärke und Stummschaltung prüfen.",
                    )
                    db.commit()
            except SQLAlchemyError:
                db.rollback()
            raise HTTPException(
                status_code=503,
                detail="audio URL withheld: safe playback not confirmed; review audio safety in Setup",
                headers={"Cache-Control": "no-store"},
            ) from exc
    if is_lab_audio(descriptor.stream_url, descriptor.stream_url_resolved):
        # A relay ticket belongs in the radio's response only, not a station
        # record, a retry, an alternate stream or a diagnostic URL. Preserve
        # the ordinary playback safety gate above and the relay's peer check.
        if request_device is None or "streamOffer" in decoded:
            raise HTTPException(403, detail="unavailable LAB stream")
        try:
            observe_contract(db, request, request_device, descriptor)
            db.commit()
        except Exception as exc:
            db.rollback()
            write_masterlog("lab_interruption_unconfirmed", error_type=type(exc).__name__)
            raise HTTPException(503, detail="LAB interruption unavailable") from None
        response = playback_response(descriptor, base_url=str(request.base_url).rstrip("/"))
        _log_callback(db, request, "orion")
        write_masterlog("orion_audio_contract_served", temporary_lab_audio=True, stream_candidates=1)
        return JSONResponse(response, headers={"Cache-Control": "no-store"})
    if analysis.compatibility_warning:
        write_masterlog(
            "stream_compatibility_warning",
            station_id=descriptor.tunein_id,
            stream_url_original=redact_url(analysis.stream_url_original),
            stream_url_resolved=redact_url(analysis.stream_url_resolved),
            stream_format=analysis.stream_format,
            stream_mime=analysis.stream_mime,
            compatibility_score=analysis.compatibility_score,
            compatibility_warning=analysis.compatibility_warning,
        )
    choice = None
    if "streamOffer" in decoded:
        choice = claim_offer(db, request, request_device, decoded["streamOffer"])
    response = playback_response(descriptor, base_url=str(request.base_url).rstrip("/"),
                                 alternate_url=choice.alternate if choice else None,
                                 tuning=choice.tuning if choice else None)
    try:
        credits = dlna_credits(db, descriptor.name, descriptor.stream_url, descriptor.stream_url_resolved)
        if credits:
            # Change only the visible label, never the ID used by both callbacks.
            response["name"] = DLNA_HEADER
        _persist_orion_station_contract(db, request, descriptor, response, credits)
    except Exception as exc:
        # Provider playback must remain available if diagnostics persistence is
        # temporarily unavailable.  No device operation is attempted here.
        db.rollback()
        write_masterlog(
            "research_state_persistence_failed",
            domain="provider_contract",
            error=type(exc).__name__,
        )
    _log_callback(db, request, "orion")
    write_masterlog(
        "orion_audio_contract_served",
        station_id=descriptor.tunein_id,
        station_name=descriptor.name,
        stream_url=redact_url(analysis.stream_url_resolved or analysis.stream_url_original),
        stream_candidates=len(response.get("audio", {}).get("streams", [])),
    )
    return JSONResponse(response, headers={"Cache-Control": "no-store"})


@router.get("/bmx/orion/now-playing")
@router.get("/bmx/orion/now-playing/station/{station_id}")
async def now_playing(
    request: Request,
    station_id: str = "custom",
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Serve mutable metadata without touching playback selection."""

    device = resolve_request_device(db, request)
    body = _orion_now_playing_payload(db, device, station_id)
    _log_callback(db, request, "orion-metadata")
    return JSONResponse(body)


def _orion_now_playing_payload(
    db: Session,
    device: Device | None,
    station_id: str,
    *,
    persist_projection: bool = True,
    private_station: Station | None = None,
) -> dict:
    return now_playing_payload(
        db, device, station_id,
        persist_projection=persist_projection,
        private_station=private_station,
        public_station=_station_by_contract_key,
        project_clock=clock_display_projection,
        remember_clock=remember_clock_projection,
        read_interval=_provider_interval,
    )


@router.post("/bmx/orion/reporting")
@router.post("/bmx/orion/reporting/station/{station_id}")
async def reporting(
    request: Request,
    station_id: str = "custom",
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Accept one BMX.Report and return the confirmed ReportResponse schema."""

    return await _accept_reporting_contract(
        request,
        db,
        station_id=station_id,
        provider_id=LOCAL_PROVIDER_ID,
        service="orion-reporting",
    )


async def _accept_reporting_contract(
    request: Request,
    db: Session,
    *,
    station_id: str,
    provider_id: str,
    service: str,
) -> JSONResponse:
    """Shared confirmed POST contract for every advertised local adapter."""

    # This router can run standalone without the main application's handlers.
    try:
        report_fields = await _parse_bmx_report(request.stream())
    except (InvalidInput, PayloadTooLarge) as exc:
        raise HTTPException(rejection_status(exc), detail=exc.detail,
                            headers={"X-BASSWIESN-Error": exc.code}) from exc
    try:
        return _persist_reporting_response(request, db, station_id=station_id,
            provider_id=provider_id, service=service, report_fields=report_fields)
    except SQLAlchemyError as exc:
        # A busy diagnostics database must not turn an accepted radio report
        # into a provider error/deselect. Preserve the current radio metadata
        # by omitting the embedded projection, and expose storage degradation
        # honestly. Never replay a radio action or claim durable persistence.
        db.rollback()
        write_masterlog("reporting_persistence_failed", provider_id=provider_id,
                        error_type=type(exc).__name__, persistence="UNAVAILABLE")
        return JSONResponse({"nextReportIn": 6,
            "_links": {"bmx_reporting": {"href": str(request.url.replace(query=""))}},
            "_embedded": {}}, headers={"X-BASSWIESN-Reporting-Storage": "unavailable"})


def _persist_reporting_response(request: Request, db: Session, *, station_id: str,
                                provider_id: str, service: str, report_fields: dict) -> JSONResponse:
    # Neither timed alias may replace a normal reporting lease with a
    # private callback URL. The projection independently rechecks after commit.
    if provider_id == LOCAL_PROVIDER_ID and (station_id.isdigit() or station_id.startswith("airplay-timed-")):
        _station_by_contract_key(db, station_id)
    # The local provider uses the confirmed timed-report loop as its reliable
    # runtime-metadata transport.  Portable firmware 27.0.6 consumes the
    # initial bmx_nowplaying link but does not issue follow-up GETs from the
    # returned askAgainAfter hint.  A timed ReportResponse can carry the same
    # projection without selecting a source or touching the stream.  Six
    # seconds stays above the recovered metadata scheduling boundary and is a
    # deliberately local server policy, not a guessed Bose default.
    interval = _provider_interval(
        db, "bmx_reporting_interval_seconds", 6, minimum=1
    )
    observed = datetime.now(UTC)
    next_due = observed + timedelta(seconds=interval)
    device = resolve_request_device(db, request)
    repository = ResearchStateRepository(db)
    if device is not None:
        retain_receipt = repository.record_reporting_success(
            device.device_id,
            provider_id,
            next_due_at=next_due,
            report_url=str(request.url),
            evidence={
                "station_id": station_id,
                "fields": report_fields,
                "transport": "HTTP_POST",
                "http_status": 200,
            },
            observed_at=observed,
        )
    else:
        retain_receipt = repository.record_unattributed_report(station_id, report_fields, observed)
    db.commit()
    if retain_receipt:
        log_request(
            db,
            direction="in",
            service=service,
            method=request.method,
            path=route_template(request.scope),
            host=diagnostic_host(request.headers.get("host", "")),
            status_code=200,
            body=redact_support_text(json.dumps(report_fields, ensure_ascii=False)),
        )
        write_masterlog(
            "reporting_ack",
            provider_id=provider_id,
            station_id=station_id,
            nextReportIn=interval,
            device_id=device.device_id if device is not None else "",
        )
    link = str(request.url.replace(query=""))
    if report_fields.get("eventType") == "STOP":
        # The old request log lacked a device identity, requiring timestamp
        # correlation to attribute FINISH events. Log bounded enum evidence,
        # not arbitrary provider bodies or header/credential values.
        write_masterlog("playback_stop_reported",
            device_id=device.device_id if device is not None else "",
            provider_id=provider_id,
            reason="FINISH" if report_fields.get("reason") == "FINISH" else "OTHER_OR_UNSPECIFIED",
            time_into_track_seconds=report_fields.get("timeIntoTrack"),
            automatic_action="NONE")
    embedded = {}
    if provider_id == LOCAL_PROVIDER_ID and device is not None:
        embedded["bmx_nowplaying"] = _orion_now_playing_payload(
            db, device, station_id
        )
        # The clock projection may update its diagnostic display field.
        db.commit()
        collector = getattr(request.app.state, "station_metadata_collector", None)
        if collector is not None:
            try:
                collector.schedule(db, device, _station_by_contract_key(db, station_id),
                    peer=request.client.host if request.client else "", event_type=report_fields.get("eventType", ""))
            except Exception as exc:
                # A display-only task must never fail an accepted report.
                db.rollback()
                write_masterlog("station_metadata_schedule_failed", error_type=type(exc).__name__)
        reconnect = getattr(request.app.state, "live_radio_reconnect", None)
        if reconnect is not None:
            try:
                from basswiesn.app.services.live_radio_reconnect import observe_report
                generation = observe_report(db, request, device, station_id, report_fields)
                db.commit()
                if generation:
                    reconnect.schedule(device.device_id, generation)
            except Exception as exc:
                db.rollback()
                write_masterlog("live_radio_reconnect_scheduling_failed", error_type=type(exc).__name__)
    return JSONResponse(
        {
            "nextReportIn": interval,
            "_links": {"bmx_reporting": {"href": link}},
            "_embedded": embedded,
        }
    )


def _bmx_station_payload(station_id: str, source: str) -> dict:
    return {
        "status": "ok",
        "source": source,
        "stationId": station_id,
        "playback": {"streamUrl": "", "contentType": "audio/mpeg"},
        "nowPlaying": {"title": station_id, "artist": "", "album": ""},
    }


@router.get("/bmx/tunein/v1/playback/station/{station_id}")
@router.get("/bmx/tunein/v1/now-playing/station/{station_id}")
@router.post("/bmx/tunein/v1/reporting/station/{station_id}")
@router.get("/bmx/tunein/v1/favorite/{station_id}")
@router.post("/bmx/tunein/v1/favorite/{station_id}")
async def bmx_tunein_station(station_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    return await _unsupported_provider_contract(
        request,
        db,
        provider_id="TUNEIN",
        contract=f"station:{station_id}",
    )


@router.api_route("/bmx/tunein/v1/token", methods=["GET"])
@router.api_route("/bmx/tunein/v1/token", methods=["POST"])
async def bmx_tunein_token(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    return await _unsupported_provider_contract(
        request, db, provider_id="TUNEIN", contract="token"
    )


@router.get("/bmx/tunein/v1/navigate")
@router.get("/bmx/tunein/v1/navigate/{path:path}")
async def bmx_tunein_navigate(request: Request, path: str = "", db: Session = Depends(get_db)) -> JSONResponse:
    return await _unsupported_provider_contract(
        request, db, provider_id="TUNEIN", contract=f"navigate:{path}"
    )


@router.get("/bmx/radiobrowser/v1/playback/station/{uuid}")
@router.get("/bmx/radiobrowser/v1/now-playing/station/{uuid}")
@router.post("/bmx/radiobrowser/v1/reporting/station/{uuid}")
async def bmx_radiobrowser_station(uuid: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    return await _unsupported_provider_contract(
        request,
        db,
        provider_id="RADIO_BROWSER",
        contract=f"station:{uuid}",
    )


@router.api_route("/bmx/resolve", methods=["GET"])
@router.api_route("/bmx/resolve", methods=["POST"])
async def bmx_resolve(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    return await _unsupported_provider_contract(
        request, db, provider_id="BMX", contract="resolve"
    )


@router.get("/v1/systems/devices/{device_id}/presets")
async def marge_presets(device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = _content_presets_xml(db, device_id)
    _log_callback(db, request, "marge")
    return Response(body, media_type="application/xml")


@router.get("/v1/systems/devices/{device_id}/sources")
async def marge_sources(device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    _log_callback(db, request, "marge")
    return Response(sources_xml(), media_type="application/xml")


@router.get("/v1/systems/devices/{device_id}")
async def marge_full(device_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    body = marge_full_xml(db, device_id)
    _log_callback(db, request, "marge")
    return Response(body, media_type="application/xml")


@router.put("/streaming/account/{account_id}/device/{device_id}/preset/{button}")
@router.put("/streaming/account/{account_id}/device/{device_id}/presets/{button}")
@router.post("/streaming/account/{account_id}/device/{device_id}/presets/{button}")
async def put_preset(account_id: str, device_id: str, button: int, request: Request, db: Session = Depends(get_db)) -> Response:
    body = (await request.body()).decode("utf-8", errors="replace")
    from basswiesn.app.models import ConfigBackup

    active_mutation = CatalogRepository(db).pending_callback(device_id, button, deletion=False)
    if active_mutation is not None:
        # This callback is radio evidence for the transaction already in
        # progress.  Committing it here would bypass RADIO_READBACK/VERIFIED.
        db.add(ConfigBackup(
            device_id=device_id,
            path=f"preset-inbound-staged/{active_mutation.mutation_id}.xml",
            content=body,
        ))
        db.commit()
        _log_callback(db, request, "marge")
        response_body = marge_presets_xml(db, device_id)
        return Response(response_body, media_type=STREAMING_MEDIA_TYPE, headers={"ETag": _preset_etag(response_body)})
    preset = CatalogRepository(db).preset(device_id, button)
    if preset is None:
        preset = Preset(device_id=device_id, button=button)
        db.add(preset)
    try:
        root = parse_xml(body)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail="invalid preset XML") from exc
    preset.source = normalize_source_name(root.findtext("sourceid", "") or preset.source)
    preset.source_account = root.findtext("username", "") or preset.source_account
    preset.location = root.findtext("location", "") or preset.location
    name = root.findtext("name", "") or root.findtext("username", "")
    art = root.findtext("containerArt", "")
    item_type = root.findtext("contentItemType", "") or "stationurl"
    preset.content_item_xml = (
        f'<ContentItem source="{escape(preset.source, quote=True)}" type="{escape(item_type, quote=True)}" '
        f'location="{escape(preset.location, quote=True)}" sourceAccount="" isPresetable="true">'
        f"<itemName>{escape(name)}</itemName><containerArt>{escape(art)}</containerArt></ContentItem>"
    )
    db.commit()
    _log_callback(db, request, "marge")
    response_body = marge_presets_xml(db, device_id)
    return Response(response_body, media_type=STREAMING_MEDIA_TYPE, headers={"ETag": _preset_etag(response_body)})


@router.delete("/streaming/account/{account_id}/device/{device_id}/preset/{button}")
@router.delete("/streaming/account/{account_id}/device/{device_id}/presets/{button}")
async def remove_preset(
    account_id: str,
    device_id: str,
    button: int,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    """Handle the confirmed Marge preset-removal callback fail-closed.

    An active BASSWIESN mutation owns its local commit.  In that case the
    callback is evidence only; ``_content_presets_xml`` omits the staged
    tombstone while the radio completes /removePreset.  A radio-originated
    callback without an active mutation is itself the authoritative request
    and may update the local mirror.
    """

    if button < 1 or button > 6:
        raise HTTPException(status_code=400, detail="preset button must be between 1 and 6")
    from basswiesn.app.models import ConfigBackup

    active_mutation = CatalogRepository(db).pending_callback(device_id, button, deletion=True)
    if active_mutation is not None:
        db.add(ConfigBackup(
            device_id=device_id,
            path=f"preset-inbound-staged/{active_mutation.mutation_id}.delete",
            content=json.dumps({"account_id": account_id, "button": button}, sort_keys=True),
        ))
    else:
        preset = CatalogRepository(db).preset(device_id, button)
        if preset is not None:
            db.delete(preset)
    db.commit()
    _log_callback(db, request, "marge")
    response_body = marge_presets_xml(db, device_id)
    return Response(
        response_body,
        media_type=STREAMING_MEDIA_TYPE,
        headers={"ETag": _preset_etag(response_body)},
    )


@router.get("/api/cloud/stations")
async def cloud_stations(db: Session = Depends(get_db)) -> list[dict]:
    stations = CatalogRepository(db).stations(include_internal=True)
    return [{"id": s.id, "name": s.name, "stream_url": s.stream_url} for s in stations]


def _accepts_xml(request: Request, path: str) -> bool:
    accept = request.headers.get("accept", "").lower()
    return "xml" in accept or path.lower().endswith((".xml", "/serviceavailability"))


@router.api_route("/{path:path}", methods=["GET"])
@router.api_route("/{path:path}", methods=["POST"])
@router.api_route("/{path:path}", methods=["PUT"])
@router.api_route("/{path:path}", methods=["DELETE"])
@router.api_route("/{path:path}", methods=["HEAD"])
@router.api_route("/{path:path}", methods=["OPTIONS"])
async def cloud_catch_all(path: str, request: Request, db: Session = Depends(get_db)) -> Response:
    url_path = "/" + path
    if url_path in {"/favicon.ico", "/robots.txt"}:
        return Response(status_code=204)
    # Unknown contracts have no safe field schema. Even innocuous-looking
    # path segments or a base64 query can contain an entire signed URL.
    logged_path = route_template(request.scope)
    metadata = {
        "event": "unknown_cloud_request",
        "method": request.method,
        "path": logged_path,
    }
    unsupported_status = 501 if request.method in {"POST", "PUT", "DELETE"} else 404
    log_request(
        db,
        direction="in",
        service="cloud-catchall",
        method=request.method,
        path=logged_path,
        status_code=204 if request.method == "OPTIONS" else unsupported_status,
        body=json_dumps_safe(metadata),
    )
    write_masterlog("unknown_cloud_request", method=request.method, path=logged_path)
    request_device = resolve_request_device(db, request)
    ResearchStateRepository(db).record_event(
        device_id=request_device.device_id if request_device else None,
        domain="PROVIDER",
        code="UNSUPPORTED_CLOUD_CONTRACT",
        severity="WARNING",
        message="An unknown cloud contract was rejected without changing state.",
        evidence={
            "method": request.method,
            "path": logged_path,
            "status_code": unsupported_status,
        },
    )
    db.commit()
    if request.method == "HEAD":
        return Response(status_code=404)
    if request.method == "OPTIONS":
        return Response(status_code=204, headers={"Allow": "GET,POST,PUT,DELETE,HEAD,OPTIONS", "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,HEAD,OPTIONS"})
    problem = {
        "type": "https://basswiesn.local/problems/unsupported-cloud-contract",
        "title": "Unsupported cloud contract",
        "status": unsupported_status,
        "detail": "BASSWIESN does not implement this cloud request and did not change state.",
        "method": request.method,
        "path": url_path,
    }
    return JSONResponse(problem, status_code=unsupported_status, media_type="application/problem+json")


def json_dumps_safe(value: dict) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
