"""LAB: isolate stored catalog data from explicitly requested native queries."""
import asyncio
from typing import Annotated, Self
from xml.etree.ElementTree import ParseError

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, ValidationError, model_validator
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.routers.lab_dependencies import RoomID, lab_db, target
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable
from basswiesn.app.services.native_browse import BrowseError, BrowseRequest, LivePage, browse
from basswiesn.app.services.native_album import AlbumRequest, AlbumResult, album_action
from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.library_favorites import LibraryError, Track, Tracks, lookup, set_favorite
from basswiesn.app.services.native_media import CatalogPage, parse_catalog

router = APIRouter(prefix="/api/lab/native-media", tags=["native-media"])


class LiveQuery(BrowseRequest):
    @model_validator(mode="wrap")
    @classmethod
    def private_errors(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        try:
            return handler(value)
        except ValidationError:
            raise HTTPException(422, detail={"code": "INVALID_BROWSE_REQUEST"}) from None


@router.post("/{device_id}/browse")
async def browse_library(device_id: RoomID, body: LiveQuery, response: Response,
                         db: Session = Depends(lab_db)) -> LivePage:
    response.headers["Cache-Control"] = "no-store"
    with immediate_policy_reads():
        try:
            device = target(db, device_id)
            if not is_safe_radio_host(device.ip_address) or device.device_id != device_id:
                raise IdentityMismatch("identity changed")
            async with asyncio.timeout(12):
                return await browse(db, device, body, factory=SoundTouchClient, guard=enforce_ip_write_guard)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
        except BrowseError as exc:
            status = 422 if str(exc) == "INVALID_BROWSE_REQUEST" else 409
            raise HTTPException(status, detail={"code": str(exc)}) from None
        except (DeviceBusy, DeviceLockUnavailable):
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except (ValueError, LookupError, ParseError) as exc:
            if isinstance(exc, IdentityMismatch) or str(exc) == "IDENTITY_MISMATCH":
                raise HTTPException(409, detail={"code": "IDENTITY_MISMATCH"}) from None
            raise HTTPException(502, detail={"code": "INVALID_CATALOG"}) from None
        except Exception:
            raise HTTPException(502, detail={"code": "BROWSE_UNAVAILABLE"}) from None


@router.post("/{device_id}/album")
async def album_command(device_id: RoomID, body: AlbumRequest, response: Response,
                        db: Session = Depends(lab_db)) -> AlbumResult:
    response.headers["Cache-Control"] = "no-store"
    with immediate_policy_reads():
        try:
            device = target(db, device_id)
            if not is_safe_radio_host(device.ip_address) or device.device_id != device_id:
                raise IdentityMismatch("identity changed")
            return await album_action(db, device, body, factory=SoundTouchClient, guard=enforce_ip_write_guard)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, detail={"code": "DEVICE_ACCESS_DENIED"}) from None
        except BrowseError as exc:
            raise HTTPException(409, detail={"code": str(exc)}) from None
        except (DeviceBusy, DeviceLockUnavailable):
            raise HTTPException(409, detail={"code": "RADIO_BUSY"}) from None
        except TimeoutError:
            raise HTTPException(504, detail={"code": "ALBUM_TIMEOUT"}) from None
        except IdentityMismatch:
            raise HTTPException(409, detail={"code": "IDENTITY_MISMATCH"}) from None
        except Exception:
            raise HTTPException(502, detail={"code": "ALBUM_UNAVAILABLE"}) from None


class CatalogInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    xml: str = Field(min_length=1, max_length=65536)

    @model_validator(mode="wrap")
    @classmethod
    def private_errors(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        # A validation detail must not reflect account names or opaque item tokens.
        try:
            return handler(value)
        except ValidationError:
            raise HTTPException(422, detail={"code": "INVALID_CATALOG"}) from None


@router.post("/catalog", dependencies=[Depends(lab_db)])
def catalog(body: CatalogInput, response: Response) -> CatalogPage:
    response.headers["Cache-Control"] = "no-store"
    try:
        return parse_catalog(body.xml)
    except ValueError:
        raise HTTPException(422, detail={"code": "INVALID_CATALOG"}) from None


class LibraryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f]*$")
    favorites_only: bool = False
    after: int = Field(default=0, ge=0, le=2**53 - 1)


class Favorite(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    favorite: bool


@router.post("/library")
def library(body: LibraryQuery, response: Response, db: Session = Depends(lab_db)) -> Tracks:
    response.headers["Cache-Control"] = "no-store"
    try:
        return lookup(db, body.query, body.favorites_only, body.after)
    except LibraryError as exc:
        raise HTTPException(409, detail={"code": str(exc)}) from None


@router.post("/library/{item_id}/favorite")
def favorite(item_id: Annotated[int, Path(ge=1, le=2**53 - 1)], body: Favorite, response: Response,
             db: Session = Depends(lab_db)) -> Track:
    response.headers["Cache-Control"] = "no-store"
    try:
        result = set_favorite(db, item_id, body.revision, body.favorite)
        db.commit()
        return result
    except LibraryError as exc:
        db.rollback()
        raise HTTPException(409, detail={"code": str(exc)}) from None
