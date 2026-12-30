"""LAB-only convenience tools; opening the workbench never probes hardware."""
from datetime import UTC, datetime
from ipaddress import IPv6Address, ip_address
from io import BytesIO
import hashlib
import json
import re
from typing import Annotated, Self
from urllib.parse import quote, urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import (
    BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, StrictBool, ValidationError, model_validator,
)
import qrcode
from qrcode.image.svg import SvgPathImage
from sqlalchemy.orm import Session

from basswiesn.app.repositories.device_repository import DeviceRepository
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.repositories.runtime_state import RuntimeRepository
from basswiesn.app.models import Device, PlayHistory, RuntimeState
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.routers import station_requests
from basswiesn.app.routers.lab_dependencies import RoomID, lab_db, target
from basswiesn.app.services import lab_workbench as workbench
from basswiesn.app.services.protected_devices import is_device_access_protected
from basswiesn.app.services.room_transfer_preview import RoomTransferPreview, room_transfer_preview


router = APIRouter(prefix="/api/lab/workbench", tags=["lab-workbench"])
PREFIX = "lab:workbench:snapshot:"


def snapshot_prefix(identity):
    return PREFIX + hashlib.sha256(identity.encode()).hexdigest() + ":"


class CaptureBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(default="", max_length=60)


class ReplayCeiling(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ceiling: int = Field(ge=0, le=1)


class ReplayBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approve: StrictBool
    return_to_radio: StrictBool = False
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    # Existing clients send 1 (or omit the field). Do not coerce True or 1.0.
    safe_volume: Annotated[int, Field(ge=1, le=1)] | ReplayCeiling = 1


class QRBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str = Field(max_length=240)


class RoomTransferBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_device_id: RoomID
    target_device_id: RoomID

    @model_validator(mode="wrap")
    @classmethod
    def private_errors(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        # Default validation details can echo identities or unexpected fields.
        try:
            return handler(value)
        except ValidationError:
            raise HTTPException(422, detail={"code": "INVALID_ROOM_PAIR"}) from None


def _room_address(device: Device) -> str:
    try:
        address = ip_address(device.ip_address.strip())
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_ROOM_PAIR"}) from None
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(address)


@router.post("/room-transfer-preview")
def preview_rooms(
    body: RoomTransferBody, response: Response, db: Session = Depends(lab_db)
) -> RoomTransferPreview:
    response.headers["Cache-Control"] = "no-store"
    with db.no_autoflush:
        try:
            source = target(db, body.source_device_id)
            destination = target(db, body.target_device_id)
        except HTTPException as error:
            # The normal protection detail contains addresses and policy lists.
            if error.status_code == 403:
                raise HTTPException(403, detail={"code": "ROOM_PROTECTED"}) from None
            raise
        if (
            source.device_id != body.source_device_id or destination.device_id != body.target_device_id
            or source.device_id.upper() == destination.device_id.upper()
            or _room_address(source) == _room_address(destination)
        ):
            raise HTTPException(422, detail={"code": "INVALID_ROOM_PAIR"})
        return room_transfer_preview(db, source, destination)


@router.get("/devices")
def devices(db: Session = Depends(lab_db)):
    rows = DeviceRepository(db).list_inventory(200)
    return {"devices": [{"id": r.device_id, "name": workbench.text(r.name), "model": workbench.text(r.model)}
                        for r in rows if not is_device_access_protected(r.ip_address, r.device_id)],
            "radio_contacted": False}


@router.get("/formats")
def formats(db: Session = Depends(lab_db)):
    return workbench.format_inventory(db)


@router.get("/devices/{device_id}/overview")
def overview(device_id: str, hours: int = Query(default=24, ge=1, le=168), db: Session = Depends(lab_db)):
    device = target(db, device_id)
    now = datetime.now(UTC)
    snapshot = workbench.cached_snapshot(db, device, now=now)
    timeline = workbench.timeline(db, device_id, now, hours)
    return {"snapshot": snapshot, "diagnosis": workbench.diagnose(snapshot, timeline=timeline),
            "display": workbench.display_diagnosis(db, device, metadata_state=snapshot["metadata"]["state"],
                                                  source=snapshot["metadata"].get("source"), now=now),
            "timeline": timeline,
            "recent": workbench.recent_stations(db, device_id, now)}


@router.post("/devices/{device_id}/recent/{history_id}/play")
async def replay(device_id: str, history_id: int, body: ReplayBody, request: Request, db: Session = Depends(lab_db)):
    target(db, device_id)
    if not body.approve:
        raise HTTPException(409, detail={"code": "CONFIRMATION_REQUIRED"})
    row = workbench.history_query(db, device_id).filter(PlayHistory.id == history_id).one_or_none()
    if row and (not readable_times(row) or workbench.aware(row.started_at) > datetime.now(UTC)):
        row = None
    station = CatalogRepository(db).station_snapshot(row.station_id) if row and row.station_id else None
    if not station or station.internal or not station.stream_url or station.provider != "LOCAL_INTERNET_RADIO":
        raise HTTPException(409, detail={"code": "STATION_UNAVAILABLE"})
    if workbench.station_revision(station) != body.revision:
        raise HTTPException(409, detail={"code": "STATION_CHANGED"})
    # Delegate to the established identity, policy, audio-lock, safety-volume
    # and readback path. Never replay an expiring URL from the history row.

    # Always forward a maximum, even for an old browser. Only the transaction
    # under the device lock can establish whether the radio is already quieter.
    maximum = body.safe_volume.ceiling if isinstance(body.safe_volume, ReplayCeiling) else 1
    if body.return_to_radio:
        if workbench.last_radio_id(db, device_id, datetime.now(UTC)) != history_id:
            raise HTTPException(409, detail={"code": "SOURCE_MEMORY_CHANGED"})

        return await station_requests.start(
            device_id, station.id, {"safe_volume": {"ceiling": maximum}, "trigger": "lab_source_memory"},
            request, db, return_history_id=history_id,
        )
    return await station_requests.start(device_id, station.id,
        {"safe_volume": {"ceiling": maximum}, "trigger": "lab_recent"}, request, db)


@router.get("/devices/{device_id}/listening.csv")
def listening(device_id: str, days: int = Query(default=7, ge=1, le=365), db: Session = Depends(lab_db)):
    target(db, device_id)
    content, truncated = workbench.listening_csv(db, device_id, now=datetime.now(UTC), days=days)
    return Response("\ufeff" + content, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="basswiesn-listening.csv"',
        "Cache-Control": "no-store", "X-BASSWIESN-Truncated": str(truncated).lower()})


@router.post("/devices/{device_id}/qr")
def remote_qr(device_id: str, body: QRBody, db: Session = Depends(lab_db)):
    target(db, device_id)
    try:
        origin = urlsplit(body.origin)
        valid = (origin.scheme in {"http", "https"} and origin.hostname and origin.port != 0
                 and not origin.username and not origin.password and not origin.query and not origin.fragment
                 and origin.path in {"", "/"} and not re.search(r"[\s\\<>\"']", body.origin))
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(422, detail={"code": "INVALID_ORIGIN"})
    # User-supplied server origin is only encoded, never resolved or fetched.
    # The UI uses its own location.origin, so proxy prefixes are not supported.
    url = f"{origin.scheme}://{origin.netloc}/remote/{quote(device_id, safe='')}"
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    output = BytesIO()
    qr.make_image(image_factory=SvgPathImage).save(output)
    return {"url": url, "svg": output.getvalue().decode(), "radio_contacted": False,
            "contains_device_id": True, "contains_credentials": False}


@router.get("/devices/{device_id}/snapshots")
def snapshots(device_id: str, db: Session = Depends(lab_db)):
    target(db, device_id)
    rows = RuntimeRepository(db).latest(snapshot_prefix(device_id), limit=10)
    items = []
    for row in rows:
        try:
            record = json.loads(row.value)
            label, captured = workbench.text(record["label"], 60), record["snapshot"]["captured_at"]
        except (ValueError, KeyError, TypeError):
            label, captured = "", workbench.iso(row.updated_at)
        items.append({"id": row.key.rsplit(":", 1)[1], "label": label, "captured_at": captured})
    return {"items": items, "limit": 10}


@router.post("/devices/{device_id}/snapshots")
def capture(device_id: str, body: CaptureBody, db: Session = Depends(lab_db)):
    device = target(db, device_id)
    snapshots = RuntimeRepository(db)
    snapshots.lock_snapshot_quota()
    prefix = snapshot_prefix(device_id)
    if snapshots.count(prefix) >= 10 or snapshots.count(PREFIX) >= 200:
        raise HTTPException(409, detail={"code": "SNAPSHOT_LIMIT"})
    identity = uuid4().hex
    snapshot = workbench.cached_snapshot(db, device)
    serialized = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    record = {"label": workbench.text(body.label, 60), "snapshot": snapshot,
              "sha256": hashlib.sha256(serialized.encode()).hexdigest()}
    db.add(RuntimeState(key=prefix + identity, value=json.dumps(record, ensure_ascii=False)))
    db.commit()
    return {"id": identity, **record}


def saved_row(db, device_id, snapshot_id):
    target(db, device_id)
    if not re.fullmatch(r"[a-f0-9]{32}", snapshot_id):
        raise HTTPException(404, detail={"code": "SNAPSHOT_NOT_FOUND"})
    row = RuntimeRepository(db).find(snapshot_prefix(device_id) + snapshot_id)
    if row is None:
        raise HTTPException(404, detail={"code": "SNAPSHOT_NOT_FOUND"})
    return row


def saved(db, device_id, snapshot_id):
    row = saved_row(db, device_id, snapshot_id)
    try:
        record = json.loads(row.value)
        serialized = json.dumps(record["snapshot"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if hashlib.sha256(serialized.encode()).hexdigest() != record["sha256"]:
            raise ValueError("hash mismatch")
    except (ValueError, KeyError, TypeError):
        raise HTTPException(409, detail={"code": "SNAPSHOT_INTEGRITY"}) from None
    return row, record


@router.get("/devices/{device_id}/snapshots/{snapshot_id}/compare")
def compare(device_id: str, snapshot_id: str, db: Session = Depends(lab_db)):
    _, record = saved(db, device_id, snapshot_id)
    current = workbench.cached_snapshot(db, target(db, device_id))
    return {"before_at": record["snapshot"]["captured_at"], "after_at": current["captured_at"],
            **workbench.compare_snapshots(record["snapshot"], current)}


@router.get("/devices/{device_id}/snapshots/{snapshot_id}/download")
def download(device_id: str, snapshot_id: str, db: Session = Depends(lab_db)):
    _, record = saved(db, device_id, snapshot_id)
    # Labels may be personal. Exports omit them and all device addresses/IDs.
    return Response(json.dumps({"snapshot": record["snapshot"], "sha256": record["sha256"]}, ensure_ascii=False, indent=2),
                    media_type="application/json", headers={"Content-Disposition": 'attachment; filename="basswiesn-cached-state.json"',
                                                            "Cache-Control": "no-store"})


@router.delete("/devices/{device_id}/snapshots/{snapshot_id}")
def remove(device_id: str, snapshot_id: str, db: Session = Depends(lab_db)):
    # A corrupt local snapshot must still be removable by explicit selection;
    # it must not consume a retention slot forever.
    row = saved_row(db, device_id, snapshot_id)
    db.delete(row)
    db.commit()
    return {"deleted": True, "radio_contacted": False}
