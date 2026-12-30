"""The device's art preference, shared by station starts and preset downloads."""

from collections.abc import Collection
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.models import Setting

ArtMode = Literal["radio_symbol", "station_logo", "no_station_logo"]


def _mode(value: str) -> ArtMode:
    if value == "station_logo":
        return "station_logo"
    if value == "no_station_logo":
        return "no_station_logo"
    return "radio_symbol"


def station_art_modes(db: Session, device_ids: Collection[str]) -> dict[str, ArtMode]:
    if not device_ids:
        return {}
    keys = {f"station_art_mode:{device_id}": device_id for device_id in device_ids}
    modes: dict[str, ArtMode] = dict.fromkeys(device_ids, "radio_symbol")
    for row in db.scalars(select(Setting).where(Setting.key.in_(keys.keys()))):
        modes[keys[row.key]] = _mode(row.value)
    return modes


def station_art_mode(db: Session, device_id: str) -> ArtMode:
    return station_art_modes(db, [device_id])[device_id]


def station_logo_enabled(db: Session, device_id: str) -> bool:
    return station_art_mode(db, device_id) == "station_logo"
