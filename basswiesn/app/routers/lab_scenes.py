"""LAB scene maintenance only. Grouping stays with the verified multiroom API."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from basswiesn.app.routers.lab_dependencies import lab_db
from basswiesn.app.services import lab_scenes
from basswiesn.app.services.room_favorites import GroupRef, SavedGroup

router = APIRouter(prefix="/api/lab/scenes", tags=["lab-scenes"])


@router.post("/edit")
def edit_scene(data: lab_scenes.SceneEdit, db: Session = Depends(lab_db)) -> SavedGroup:
    return lab_scenes.edit(db, data)


@router.post("/remove")
def remove_scene(ref: GroupRef, db: Session = Depends(lab_db)) -> GroupRef:
    return lab_scenes.remove(db, ref)
