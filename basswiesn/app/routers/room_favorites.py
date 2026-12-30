"""LAB preferences and on-demand comparison. Ordinary zone APIs own all writes."""

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.routers.lab_dependencies import lab_db
from basswiesn.app.services import room_favorites as favorites
from basswiesn.app.services.zone_start import zone_change_ports

router = APIRouter(prefix="/api/lab/room-favorites", tags=["room-favorites"])


@router.get("/slots/{device_id}")
def list_slots(
    device_id: favorites.Identity, response: Response, db: Session = Depends(lab_db)
) -> favorites.Bank:
    response.headers["Cache-Control"] = "no-store"
    return favorites.bank(db, device_id)


@router.post("/slots/{device_id}")
def edit_slot(
    device_id: favorites.Identity, edit: favorites.SlotEdit, db: Session = Depends(lab_db)
) -> favorites.Bank:
    return favorites.edit_slot(db, device_id, edit)


@router.get("/groups")
def list_groups(response: Response, db: Session = Depends(lab_db)) -> list[favorites.SavedGroup]:
    response.headers["Cache-Control"] = "no-store"
    return favorites.groups(db)


@router.post("/groups")
def save_group(data: favorites.GroupInput, db: Session = Depends(lab_db)) -> favorites.SavedGroup:
    return favorites.save_group(db, data)


@router.post("/groups/status")
async def group_status(
    ref: favorites.GroupRef, response: Response, db: Session = Depends(lab_db)
) -> favorites.GroupStatus:
    response.headers["Cache-Control"] = "no-store"
    return await favorites.group_status(db, ref, zone_change_ports(SoundTouchClient))
