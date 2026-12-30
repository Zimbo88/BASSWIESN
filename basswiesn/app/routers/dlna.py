"""User-selected media servers and bounded same-origin audio relay."""
import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator
from uuid import uuid4, UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.types import Receive, Scope, Send

from basswiesn.app.config import get_settings
from basswiesn.app.db import get_db
from basswiesn.app.db.settings import compare_and_set, count_settings_with_prefix, find_setting, settings_with_prefix
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.models import Setting, Station
from basswiesn.app.services.orion import _orion_base_url
from basswiesn.app.services.dlna_experimental import library_enabled, mode_problem
from basswiesn.app.services import dlna_discovery
from basswiesn.app.services.dlna_audio import inspect_audio
from basswiesn.app.services.dlna_formats import (
    INSPECT, ITEM_PREFIX as ITEM_PREFIX, PREFERENCE, summary,
)
from basswiesn.app.services.dlna_library import (
    BrowseItem, ContentDirectory, DlnaError, Server, check_not_radio, endpoint, playable_resource,
)
from basswiesn.app.services.dlna_metadata import SERVER_PREFIX as SERVER_PREFIX, track_key
from basswiesn.app.services.dlna_relay import ByteRange, MediaReply, RelayLease

router = APIRouter(prefix="/api/dlna", tags=["media"])
relay_router = APIRouter(tags=["media"])

client_factory = ContentDirectory
relay_slots = asyncio.Semaphore(4)


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description_url: str = Field(min_length=1, max_length=2048)
    approve: bool = False


class BrowseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object_id: str = Field(default="0", min_length=1, max_length=1024)
    start: int = Field(default=0, ge=0, le=1000000)
    count: int = Field(default=50, ge=1, le=100)
    expected_update_id: int | None = Field(default=None, ge=0, le=2**32 - 1)


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object_id: str = Field(min_length=1, max_length=1024)
    approve: bool = False
    expected_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    format: str | None = Field(default=None, min_length=1, max_length=12)


class EnabledRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class DiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool = False


@router.post("/library/discover")
async def discover(payload: DiscoveryRequest, db: Session = Depends(get_db)) -> dict[str, object]:
    require_library(db)
    if payload.approve is not True:
        raise HTTPException(409, detail={"code": "APPROVAL_REQUIRED"})
    db.rollback()
    try:
        candidates = await dlna_discovery.search()
    except DlnaError as error:
        raise failure(error) from None
    require_library(db)
    return {"candidates": candidates, "description_fetched": False, "radio_contacted": False,
            "verification": "UNVERIFIED", "discovery_transport": "IPV4_MULTICAST"}


def failure(error: DlnaError) -> HTTPException:
    code = str(error)
    return HTTPException(status_code=409 if code in {"SERVER_IDENTITY_CHANGED", "ITEM_CHANGED"} else 400,
                         detail={"code": code})


def enabled(db: Session) -> bool:
    return library_enabled(db, default=get_settings().experimental_dlna)


def require_mode(db: Session, *, playback: bool = False) -> None:
    problem = mode_problem(db, playback=playback)
    if problem:
        raise HTTPException(409, detail={"code": problem})


def require_library(db: Session, *, playback: bool = False) -> None:
    require_mode(db, playback=playback)
    if not enabled(db):
        raise HTTPException(409, detail={"code": "FEATURE_DISABLED"})


def setting(db: Session, key: str) -> Setting | None:
    return find_setting(db, key)


def put(db: Session, key: str, value: str) -> None:
    row = setting(db, key)
    if row is None:
        row = Setting(key=key, value=value)
        db.add(row)
    else:
        row.value = value


def saved_server(db: Session, identity: str) -> dict[str, str]:
    try:
        if str(UUID(identity)) != identity:
            raise ValueError()
        row = setting(db, SERVER_PREFIX + identity)
        if row is None:
            raise ValueError()
        record = json.loads(row.value)
        if not isinstance(record, dict) or not all(
            isinstance(record.get(k), str) and record[k] for k in ("description_url", "udn")
        ):
            raise ValueError()
        return record
    except (ValueError, TypeError):
        raise HTTPException(404, detail={"code": "SERVER_NOT_FOUND"}) from None


def check_current(db: Session, identity: str, server: Server, *, playback: bool = False) -> None:
    """Revalidate after a network wait, before saving or serving its result."""
    require_library(db, playback=playback)
    current = saved_server(db, identity)
    if current["udn"] != server.udn or current["description_url"] != server.description_url:
        raise DlnaError("SERVER_IDENTITY_CHANGED")


async def connected(db: Session, identity: str, *, playback: bool = False) -> tuple[ContentDirectory, Server]:
    require_library(db, playback=playback)
    record = saved_server(db, identity)
    # All checks above were reads. Do not retain a SQLite connection during NAS I/O.
    db.rollback()
    client = client_factory()
    server = await client.connect(record["description_url"], expected_udn=record["udn"])
    check_current(db, identity, server, playback=playback)
    db.rollback()
    return client, server


@router.post("/settings")
def settings(payload: EnabledRequest, db: Session = Depends(get_db)) -> dict[str, bool]:
    if payload.enabled:
        require_mode(db)
    put(db, "dlna_enabled", "true" if payload.enabled else "false")
    db.commit()
    return {"enabled": enabled(db), "background_services_started": False}


def _server_list(db: Session) -> list[dict[str, str]]:
    rows = settings_with_prefix(db, SERVER_PREFIX, ordered=True)
    return [dict(json.loads(row.value), id=row.key[len(SERVER_PREFIX):]) for row in rows]


@router.get("/servers")
def servers(db: Session = Depends(get_db)) -> dict[str, object]:
    return {"enabled": enabled(db), "servers": _server_list(db)}


@router.post("/servers")
async def connect(payload: ConnectRequest, db: Session = Depends(get_db)) -> dict[str, str]:
    require_library(db)
    if payload.approve is not True:
        raise HTTPException(409, detail={"code": "APPROVAL_REQUIRED"})
    db.rollback()
    try:
        server = await client_factory().connect(payload.description_url)
    except DlnaError as error:
        raise failure(error) from None
    require_library(db)
    existing = _server_list(db)
    identity = next((row["id"] for row in existing if row["udn"] == server.udn), None)
    if identity is None and len(existing) >= 16:
        raise HTTPException(409, detail={"code": "SERVER_LIMIT"})
    identity = identity or str(uuid4())
    record = {"name": server.name, "udn": server.udn, "description_url": server.description_url}
    put(db, SERVER_PREFIX + identity, json.dumps(record))
    db.commit()
    return {"id": identity, **record}


@router.delete("/servers/{server_id}")
def forget(server_id: str, db: Session = Depends(get_db)) -> dict[str, bool]:
    require_mode(db)
    saved_server(db, server_id)
    db.delete(setting(db, SERVER_PREFIX + server_id))
    for row in settings_with_prefix(db, ITEM_PREFIX + server_id + ":"):
        db.delete(row)
    db.commit()
    return {"removed": True, "radio_contacted": False, "imported_stations_retained": True}


def _audio_options(item: BrowseItem) -> dict[str, dict[str, str | int | None]]:
    if not item["importable"]:
        return {}
    offered = {r["format"] for r in item["resources"]}
    return {fmt: summary(playable_resource(item, imported_format=fmt)) for fmt in PREFERENCE if fmt in offered}


def _item_revision(server: Server, item: BrowseItem) -> str:
    # Object IDs can be reused after a rescan. Bind the browser's choice to
    # visible metadata, not transient stream URLs or a folder-wide UpdateID.
    fields = [server.udn, server.description_url, item["id"], item["title"], item["artist"], item["album"],
              _audio_options(item), sorted({r["mime"] for r in item["resources"]})]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def _track_key(server: Server, item: BrowseItem) -> str:
    # Rescans may recycle object IDs. Allow address and resource URL rotation,
    # but never silently substitute a different artist, album or track.
    return track_key(server.udn, item["id"], item["title"], item["artist"], item["album"])


@router.post("/servers/{server_id}/browse")
async def browse(server_id: str, payload: BrowseRequest, db: Session = Depends(get_db)) -> dict[str, object]:
    try:
        client, server = await connected(db, server_id)
        result = await client.browse(server, payload.object_id, start=payload.start, count=payload.count)
        check_current(db, server_id, server)
        if payload.expected_update_id is not None and result["update_id"] != payload.expected_update_id:
            raise DlnaError("ITEM_CHANGED")
    except DlnaError as error:
        raise failure(error) from None
    public = []
    for track in result["items"]:
        item = {key: value for key, value in track.items() if key not in {"resources", "artwork_url"}}
        options = _audio_options(track)
        item["available_formats"] = list(options)
        item["audio_by_format"] = options
        if track["importable"]:
            item["audio"] = next(iter(options.values()))
            item["revision"] = _item_revision(server, track)
        elif track["kind"] == "item":
            item["reason"] = next((r["reason"] for r in track["resources"] if r.get("reason")), "UNSUPPORTED_FORMAT")
        # Never create automatic browser-to-NAS requests from a catalog view.
        item["artwork_available"] = bool(track["artwork_url"])
        item["formats"] = sorted({r["format"] or r["mime"] for r in track["resources"]})
        public.append(item)
    return {**result, "items": public}


def _station_name(item: BrowseItem) -> str:
    return (item["artist"] + " – " if item["artist"] else "") + item["title"]


def _import_target(
    db: Session, prior: Setting | None, object_id: str, origin: str, path: str,
) -> Station | None:
    try:
        record = json.loads(prior.value) if prior else {}
        if not isinstance(record, dict) or (prior and record.get("object_id") != object_id):
            raise ValueError("invalid DLNA item record")
        previous_id = record.get("station_id")
        if "station_id" in record and (type(previous_id) is not int or previous_id <= 0):
            raise ValueError("invalid DLNA station reference")
        return CatalogRepository(db).dlna_import_target(
            origin, path, prior_format=record.get("format"), station_id=previous_id,
        )
    except ValueError:
        db.rollback()
        raise HTTPException(409, detail={"code": "ITEM_CHANGED"}) from None


@router.post("/servers/{server_id}/items")
async def import_item(server_id: str, payload: ImportRequest, db: Session = Depends(get_db)) -> dict[str, object]:
    if payload.approve is not True:
        raise HTTPException(409, detail={"code": "APPROVAL_REQUIRED"})
    try:
        client, server = await connected(db, server_id)
        item = (await client.browse(server, payload.object_id, count=1, metadata=True))["items"][0]
        check_current(db, server_id, server)
        if payload.expected_revision is not None and payload.expected_revision != _item_revision(server, item):
            raise DlnaError("ITEM_CHANGED")
        resource = playable_resource(item, imported_format=payload.format)
        properties = None
        if resource["format"] in INSPECT:
            def revalidate() -> None:
                db.rollback()
                check_current(db, server_id, server)
                db.rollback()

            db.rollback()
            lease = await _acquire_relay_slot()
            try:
                revalidate()
                properties = await inspect_audio(client, server, resource, revalidate)
                revalidate()
            finally:
                await lease.close()
    except DlnaError as error:
        raise failure(error) from None
    token = hashlib.sha256(payload.object_id.encode()).hexdigest()
    key = ITEM_PREFIX + server_id + ":" + token
    prior = setting(db, key)
    if prior is None and count_settings_with_prefix(db, ITEM_PREFIX) >= 1000:
        raise HTTPException(409, detail={"code": "ITEM_LIMIT"})
    # Radios need an absolute cloud URL. Resolve the same LAN origin as
    # scheduled playback, never persist a browser-supplied Host header.
    try:
        origin = _orion_base_url(db)
    except ValueError:  # No safe host or a malformed configured URL.
        raise HTTPException(409, detail={"code": "HOST_NOT_CONFIGURED"}) from None
    path = f"/dlna/audio/{server_id}/{token}"
    row = _import_target(db, prior, payload.object_id, origin, path)
    url = origin + path
    if row is None:
        row = Station(name=item["title"], stream_url=url)
        db.add(row)
    row.name = _station_name(item)
    row.stream_url = url
    row.stream_url_resolved = url
    row.stream_format = resource["format"]
    row.stream_codec = properties.codec if properties else resource.get("codec", resource["format"])
    row.stream_mime = resource["mime"]
    row.is_direct_audio = 1
    row.provider = "LOCAL_INTERNET_RADIO"
    try:
        db.flush()
        # A concurrent import may have committed between lookup and flush.
        # Never blindly upsert its mapping and leave our extra station behind.
        value = json.dumps({"object_id": payload.object_id, "format": resource["format"],
                            "track_key": _track_key(server, item), "station_id": row.id,
                            "title": item["title"], "artist": item["artist"], "album": item["album"],
                            **({"profile": properties.signature()} if properties else {})})
        if prior is None:
            db.add(Setting(key=key, value=value))
        elif not compare_and_set(db, key, prior.value, value):
            db.rollback()
            raise HTTPException(409, detail={"code": "ITEM_CHANGED"})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, detail={"code": "ITEM_CHANGED"}) from None
    db.refresh(row)
    return {"station_id": row.id, "name": row.name, "format": resource["format"],
            "radio_contacted": False, "presets_changed": False, "playback_verified": False}


def _mapping(db: Session, server_id: str, token: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise HTTPException(404, detail={"code": "ITEM_NOT_FOUND"})
    key = ITEM_PREFIX + server_id + ":" + token
    row = setting(db, key)
    if row is not None:
        try:
            record = json.loads(row.value)
            if (isinstance(record, dict) and isinstance(record.get("object_id"), str)
                    and hashlib.sha256(record["object_id"].encode()).hexdigest() == token
                    and record.get("format") in PREFERENCE
                    and (record["format"] not in INSPECT or isinstance(record.get("profile"), str))):
                return {k: record[k] for k in ("object_id", "format", "track_key", "profile") if k in record}
        except (ValueError, TypeError):
            pass
    raise HTTPException(404, detail={"code": "ITEM_NOT_FOUND"})


def _verify_track(
    db: Session, server: Server, item: BrowseItem, record: dict[str, str], path: str,
) -> None:
    if "track_key" in record:
        if record["track_key"] != _track_key(server, item):
            raise DlnaError("ITEM_CHANGED")
        return
    # Older imports have no album fingerprint. The saved station's artist
    # and title are the best available evidence until an explicit reimport.
    try:
        row = CatalogRepository(db).dlna_import_target(
            _orion_base_url(db), path, prior_format=record["format"], station_id=None,
        )
    except ValueError:
        raise DlnaError("ITEM_CHANGED") from None
    if row is None or row.name != _station_name(item):
        raise DlnaError("ITEM_CHANGED")


def _request_range(request: Request) -> tuple[ByteRange | None, dict[str, str]]:
    headers = {"Accept-Encoding": "identity"}
    try:
        ranges = request.headers.getlist("range")
        if len(ranges) > 1:
            raise ValueError()
        seek = ByteRange.parse(ranges[0]) if ranges else None
        if seek:
            headers["Range"] = seek.header()
    except ValueError:
        raise HTTPException(416) from None
    return seek, headers


class _AudioResponse(StreamingResponse):
    """Own the NAS connection even if the player leaves before the first byte."""

    def __init__(
        self, content: AsyncIterator[bytes], *, lease: RelayLease, status_code: int,
        media_type: str, headers: dict[str, str],
    ) -> None:
        super().__init__(content, status_code=status_code, media_type=media_type, headers=headers)
        self._lease = lease

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Starlette's regular background callback is skipped when send fails.
            await self._lease.close()


async def _acquire_relay_slot() -> RelayLease:
    slots = relay_slots
    try:
        async with asyncio.timeout(1):
            await slots.acquire()
    except TimeoutError:
        raise HTTPException(429, detail={"code": "RELAY_BUSY"}) from None
    return RelayLease(slots)


@relay_router.api_route("/dlna/audio/{server_id}/{token}", methods=["HEAD"])
@relay_router.get("/dlna/audio/{server_id}/{token}")
async def audio(server_id: str, token: str, request: Request, db: Session = Depends(get_db)) -> StreamingResponse:
    require_library(db, playback=True)
    saved_server(db, server_id)
    record = _mapping(db, server_id, token)
    db.rollback()
    seek, headers = _request_range(request)
    lease = await _acquire_relay_slot()

    def revalidate(server: Server) -> None:
        check_current(db, server_id, server, playback=True)
        if _mapping(db, server_id, token) != record:
            raise DlnaError("ITEM_CHANGED")
        db.rollback()

    try:
        client, server = await connected(db, server_id, playback=True)
        item = (await client.browse(server, record["object_id"], count=1, metadata=True))["items"][0]
        resource = playable_resource(item, imported_format=record["format"])
        _verify_track(db, server, item, record, f"/dlna/audio/{server_id}/{token}")
        revalidate(server)
        expected_codec = ""
        if resource["format"] in INSPECT:
            properties = await inspect_audio(client, server, resource, lambda: revalidate(server))
            expected_codec = properties.codec
            if record["profile"] != properties.signature():
                raise DlnaError("ITEM_CHANGED")
            revalidate(server)
        address = endpoint(resource["url"], origin=server.description_url)
        check_not_radio(address)
        # Rygel 45 sometimes ends a parallel, ordinary GET at 64 KiB with
        # that shorter Content-Length. Seekable resources can prove the end.
        full_range = request.method == "GET" and seek is None and resource.get("byte_seek") == "1"
        if full_range:
            seek = ByteRange(0, None)
            headers["Range"] = seek.header()
        http = lease.http = client.http()
        response = lease.response = await http.send(http.build_request(request.method, address, headers=headers), stream=True)
        client.verify_peer(response, address)
        probe = request.method == "HEAD" and MediaReply.needs_probe(response)
        if probe:
            # Ask for the smallest possible range, not a second full stream.
            await response.aclose()
            revalidate(server)
            check_not_radio(address)
            http.cookies.clear()
            headers.setdefault("Range", "bytes=0-0")
            response = lease.response = await http.send(http.build_request("GET", address, headers=headers), stream=True)
            client.verify_peer(response, address)
        full_probe = probe and seek is None
        reply = MediaReply.validate(response, resource["format"], ByteRange(0, 0) if full_probe else seek,
                                    expected_codec=expected_codec)
        revalidate(server)
        if response.status_code == 416:
            raise HTTPException(416, headers=reply.headers)
        if request.method == "HEAD":
            await lease.close()
            return StreamingResponse(iter(()), status_code=200 if full_probe else response.status_code,
                                     media_type=resource["mime"],
                                     headers=reply.full_headers() if full_probe else reply.headers)
        if full_range:
            reply = reply.as_complete_object()
        return _AudioResponse(reply.chunks(response), status_code=200 if full_range else response.status_code,
                              media_type=resource["mime"], headers=reply.headers, lease=lease)
    except (DlnaError, httpx.HTTPError, TimeoutError):
        await lease.close()
        raise HTTPException(502, detail={"code": "MEDIA_UNAVAILABLE"}) from None
    except BaseException:
        await lease.close()
        raise
