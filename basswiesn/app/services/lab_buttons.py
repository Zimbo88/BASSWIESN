"""Optional shortcuts on the LAB web keypad. No receiver events or physical slots.

The same key XML can originate from a capture or software client. Never use
accessory history as authorization, and never send a synthetic press/release.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, RuntimeState, Station, utc_now
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.lab_workbench import text
from basswiesn.app.services.room_favorites import Version, groups
from basswiesn.app.services.station_reserve import catalog_revision

Gesture = Annotated[str, Field(pattern=r"^[1-6](\+[1-6])?$")]
Action = Literal["station", "scene", "night"]
NIGHT_LIMIT = 10


class Binding(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    choice: Version
    enabled: bool


class Pad(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    stamp: str = Field(pattern=r"^[a-f0-9]{32}$")
    assignments: dict[Gesture, Binding] = Field(default_factory=dict, max_length=21)


class Choice(BaseModel):
    ref: Version
    action: Action
    label: str
    id: int | None = None
    scene_revision: Version | None = None


class View(BaseModel):
    device_id: str
    revision: Version
    choices: list[Choice]
    assignments: dict[Gesture, Binding]
    night_limit: int = NIGHT_LIMIT
    catalogue_limited: bool


def _hash(*parts: object) -> str:
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def _key(device: Device) -> str:
    return "lab:buttons:v1:" + _hash(device.device_id)


def _valid(gesture: str) -> bool:
    # One browser key held, or two distinct keys pressed together. No
    # ambiguous aliases such as 2+1 for 1+2.
    return len(gesture) == 1 or gesture[0] < gesture[-1]


def _choices(db: Session, device: Device) -> tuple[list[Choice], bool]:
    result = [Choice(ref=_hash("night", NIGHT_LIMIT), action="night", label="")]
    for group in groups(db):
        if device.device_id in [group.master_device_id, *group.member_device_ids]:
            result.append(Choice(ref=_hash("scene", group.revision), id=group.id,
                                 action="scene", label=text(group.name), scene_revision=group.revision))
    rows = db.scalars(select(Station).where(
        Station.internal.is_(False), Station.lab_only.is_(False), Station.purpose == "",
        Station.provider.in_(("LOCAL_INTERNET_RADIO", "RADIO_BROWSER")), Station.stream_url != "",
    ).order_by(Station.name, Station.id).limit(501).execution_options(populate_existing=True)).all()
    for row in rows[:500]:
        # If a catalogue entry is edited or an ID reused, the old shortcut
        # remains unavailable until the user deliberately reassigns it.
        result.append(Choice(ref=_hash("station", catalog_revision(row)), id=row.id,
                             action="station", label=text(row.name)))
    return result, len(rows) > 500


@dataclass
class Current:
    db: Session
    device: Device
    pad: Pad
    prior: str | None
    view: View

    def resolve(self, key: str) -> Choice:
        item = self.pad.assignments.get(key)
        if not item or not item.enabled:
            raise ValueError("BUTTON_DISABLED")
        return self._choice(item.choice)

    def _choice(self, ref: str) -> Choice:
        choice = next((v for v in self.view.choices if v.ref == ref), None)
        if choice is None:
            raise ValueError("BUTTON_TARGET_CHANGED")
        return choice

    def edit(self, key: str, choice: str | None, enabled: bool) -> None:
        if not _valid(key):
            raise ValueError("BUTTON_KEYS")
        if choice is None:
            if enabled or key not in self.pad.assignments:
                raise ValueError("BUTTON_UNBOUND")
            del self.pad.assignments[key]
        else:
            self._choice(choice)
            self.pad.assignments[key] = Binding(choice=choice, enabled=enabled)

    def commit(self) -> None:
        # Also rotate on dispatch, before any I/O. A duplicated confirmation
        # or a lost HTTP response must not start a second station selection.
        self.pad.stamp = uuid4().hex
        payload = self.pad.model_dump_json()
        key = _key(self.device)
        try:
            if self.prior is None:
                self.db.add(RuntimeState(key=key, value=payload))
            else:
                count = self.db.query(RuntimeState).filter_by(key=key, value=self.prior).update(
                    {"value": payload, "updated_at": utc_now()}, synchronize_session=False)
                if count != 1:
                    self.db.rollback()
                    raise ValueError("BUTTON_CHANGED")
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise ValueError("BUTTON_CHANGED") from None


def current(db: Session, device: Device, revision: str | None = None) -> Current:
    raw = db.scalar(select(RuntimeState.value).where(RuntimeState.key == _key(device)))
    if raw is not None and len(raw) > 8192:
        raise ValueError("BUTTON_INVALID")
    pad = Pad.model_validate_json(raw) if raw is not None else Pad(stamp="0" * 32)
    if any(not _valid(key) for key in pad.assignments):
        raise ValueError("BUTTON_INVALID")
    actual = _hash(device_fingerprint(device), raw)
    if revision is not None and actual != revision:
        raise ValueError("BUTTON_CHANGED")
    choices, limited = _choices(db, device)
    return Current(db, device, pad, raw, View(
        device_id=device.device_id, revision=actual, assignments=pad.assignments,
        choices=choices, catalogue_limited=limited,
    ))
