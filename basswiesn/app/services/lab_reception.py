"""Local tuner and programme catalogue. No device discovery or tuning side effects."""
from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Literal, NamedTuple
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.models import RuntimeState, Station
from basswiesn.app.services.lab_sdr_signal import DAB, Signal, parse_signal, tuning
from basswiesn.app.services.network_security import validate_outbound_http_url

KEY = "lab:reception:v1"
MAX_ID = 2**53 - 1  # A browser must be able to round-trip every plan and station ID.


class Rejected(Exception):
    """Only finite public reason codes cross the LAB boundary."""


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Named(Strict):
    name: str = Field(min_length=1, max_length=60)

    @field_validator("name")
    @classmethod
    def plain(cls, value: str) -> str:
        if not value.isprintable() or not value.strip() or any(c in value for c in "<>") or "://" in value:
            raise ValueError("invalid name")
        return value.strip()


class Tuner(Named):
    slot: int = Field(ge=1, le=4)
    decoder: Literal["rtl_fm", "welle_cli", "external"]


class Programme(Named):
    tuner: int = Field(ge=1, le=4)
    signal: Signal
    station_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("signal", mode="before")
    @classmethod
    def parse(cls, value: object) -> Signal:
        return parse_signal(value)


class Saved(Programme):
    id: int = Field(ge=1)


class Remove(Strict):
    kind: Literal["tuner", "programme"]
    id: int = Field(ge=1)


class Plan(Strict):
    revision: int = Field(default=0, ge=0, le=MAX_ID)
    tuners: list[Tuner] = Field(default_factory=list, max_length=4)
    programmes: list[Saved] = Field(default_factory=list, max_length=24)


def _read(db: Session) -> tuple[str | None, Plan]:
    raw = db.scalar(select(RuntimeState.value).where(RuntimeState.key == KEY))
    if raw is None:
        return None, Plan()
    try:
        if not isinstance(raw, str) or len(raw) > 64_000:
            raise ValueError
        plan = Plan.model_validate_json(raw)
        if plan.model_fields_set != set(Plan.model_fields) or plan.revision < len(plan.tuners) + len(plan.programmes):
            raise ValueError
        # A corrupt plan must not collapse to an editable empty plan or hide
        # programmes whose tuner no longer exists. Stale station links are
        # different: retain them so the user can remove the assignment.
        checked = Plan()
        for tuner in plan.tuners:
            _add_tuner(checked, tuner)
        last = 1
        for row in plan.programmes:
            if not last < row.id <= plan.revision:
                raise ValueError
            _check_programme(checked, row)
            checked.programmes.append(row)
            last = row.id
        return raw, plan
    except (ValueError, Rejected):
        raise Rejected("PLAN_UNREADABLE") from None


class _StationLink(NamedTuple):
    name: str
    fingerprint: str
    endpoint: tuple[str, str, int, str]


def _local_stations(db: Session, ids: set[int] | None = None) -> dict[int, _StationLink]:
    # Never resolve a hostname here. Only direct LAN station references from
    # the existing catalogue qualify, not URLs supplied by a tuner descriptor.
    query = select(Station.id, Station.name, Station.created_at, Station.stream_url,
                   Station.stream_url_resolved, Station.stream_url_original).where(
        Station.provider == "LOCAL_INTERNET_RADIO", Station.is_direct_audio == 1,
        Station.stream_codec.in_(("aac", "mp3")), Station.internal.is_(False),
        Station.lab_only.is_(False), Station.is_hls == 0, Station.id.between(1, MAX_ID),
    ).order_by(Station.id)
    if ids is not None:
        query = query.where(Station.id.in_(ids))
    result: dict[int, _StationLink] = {}
    for row in db.execute(query):
        url = row.stream_url
        if not isinstance(url, str) or any(other and other != url for other in (row.stream_url_resolved, row.stream_url_original)):
            continue
        try:
            parsed = urlsplit(url)
            if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.query
                    or parsed.fragment or parsed.username is not None or not is_safe_radio_host(parsed.hostname)
                    or not validate_outbound_http_url(url).ok):
                continue
        except ValueError:
            continue
        signature = sha256(f"{row.id}:{row.created_at}:{row.name}:{url}".encode()).hexdigest()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        result[row.id] = _StationLink(row.name, signature, (parsed.scheme, parsed.hostname, port, parsed.path or "/"))
    return result


def describe(db: Session) -> dict[str, Any]:
    _, plan = _read(db)
    sources = _local_stations(db)
    programmes = []
    for row in plan.programmes:
        station = sources.get(row.station_id) if row.station_id is not None else None
        mapping = "UNASSIGNED" if row.station_id is None else (
            "LINKED" if station and station.fingerprint == row.fingerprint else "CHANGED")
        mode, hz = tuning(row.signal)
        programmes.append({
            **row.model_dump(exclude={"fingerprint"}), "mapping": mapping, "hz": hz, "mode": mode,
            "station_name": station.name if station and mapping == "LINKED" else None,
        })
    return {
        "revision": plan.revision, "tuners": [item.model_dump() for item in plan.tuners],
        "programmes": programmes,
        "stations": [{"id": key, "name": link.name, "fingerprint": link.fingerprint}
                     for key, link in sources.items()],
        "receiver_active": False, "hardware_access": False, "radio_contacted": False,
    }


def _add_tuner(plan: Plan, action: Tuner) -> None:
    if any(t.slot == action.slot or t.name.casefold() == action.name.casefold() for t in plan.tuners):
        raise Rejected("TUNER_EXISTS")
    plan.tuners.append(action)


def _check_programme(plan: Plan, entry: Programme) -> None:
    if len(plan.programmes) >= 24:
        raise Rejected("PROGRAMME_LIMIT")
    tuner = next((item for item in plan.tuners if item.slot == entry.tuner), None)
    if tuner is None:
        raise Rejected("NO_TUNER")
    digital = isinstance(entry.signal, DAB)
    if (tuner.decoder == "rtl_fm" and digital) or (tuner.decoder == "welle_cli" and not digital):
        raise Rejected("DECODER_MISMATCH")
    if (entry.station_id is None) != (entry.fingerprint is None):
        raise Rejected("STATION_CHANGED")
    for row in plan.programmes:
        if row.name.casefold() == entry.name.casefold():
            raise Rejected("NAME_EXISTS")
        if entry.station_id is not None and row.station_id == entry.station_id:
            raise Rejected("STATION_ASSIGNED")
        if row.tuner == entry.tuner and tuning(row.signal) == tuning(entry.signal):
            # Multiple DAB services may share a multiplex without being the
            # same programme. Actual simultaneous decoding remains untested.
            if not digital or row.signal == entry.signal:
                raise Rejected("PROGRAMME_EXISTS")


def _check_station(db: Session, plan: Plan, entry: Programme) -> None:
    if entry.station_id is None:
        return
    others = {p.station_id for p in plan.programmes if p.station_id is not None and p.station_id != entry.station_id}
    sources = _local_stations(db, others | {entry.station_id})
    station = sources.get(entry.station_id)
    if not station or station.fingerprint != entry.fingerprint:
        raise Rejected("STATION_CHANGED")
    if any(sources[key].endpoint == station.endpoint for key in others if key in sources):
        raise Rejected("STATION_ASSIGNED")


def _assign(db: Session, plan: Plan, entry: Programme) -> None:
    _check_programme(plan, entry)
    _check_station(db, plan, entry)
    plan.programmes.append(Saved(id=plan.revision + 1, **entry.model_dump()))


def _remove(plan: Plan, action: Remove) -> None:
    if action.kind == "tuner":
        if any(row.tuner == action.id for row in plan.programmes):
            raise Rejected("TUNER_ASSIGNED")
        if not any(tuner.slot == action.id for tuner in plan.tuners):
            raise Rejected("NO_TUNER")
        plan.tuners = [tuner for tuner in plan.tuners if tuner.slot != action.id]
    else:
        if not any(row.id == action.id for row in plan.programmes):
            raise Rejected("PROGRAMME_MISSING")
        plan.programmes = [row for row in plan.programmes if row.id != action.id]


def change(db: Session, revision: int, action: Tuner | Programme | Remove) -> None:
    raw, plan = _read(db)
    if type(revision) is not int or revision != plan.revision or revision >= MAX_ID:
        raise Rejected("PLAN_CHANGED")
    if isinstance(action, Tuner):
        _add_tuner(plan, action)
    elif isinstance(action, Remove):
        _remove(plan, action)
    else:
        _assign(db, plan, action)
    plan.revision += 1
    value = plan.model_dump_json()
    now = datetime.now(UTC)
    try:
        if raw is None:
            db.add(RuntimeState(key=KEY, value=value, updated_at=now))
        else:
            changed = db.query(RuntimeState).filter(RuntimeState.key == KEY, RuntimeState.value == raw).update(
                {"value": value, "updated_at": now}, synchronize_session=False)
            if changed != 1:
                raise Rejected("PLAN_CHANGED")
        if isinstance(action, Programme):
            # The plan update holds SQLite's writer lock. Recheck the few
            # linked station rows now, not a possibly cached ORM instance.
            _check_station(db, plan, action)
        db.commit()
    except Rejected:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise Rejected("PLAN_CHANGED") from None
