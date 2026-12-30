"""One-pass statistics over a history cursor, with bounded open-session evidence."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta
from operator import itemgetter
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.models import Device, PlayHistory, RuntimeState
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services import listening_stats
from basswiesn.app.services.history_projection import (
    HistoryIdentityInput, HistoryIdentityProjection, HistoryRow, HistorySample,
)
from basswiesn.app.services.history_read import classify_trigger, split_csv, user_playback_attempt
from basswiesn.app.services.listening_rooms import room_observations
from basswiesn.app.services.listening_stats import ListeningPeriods, PlaybackOutcomes, overlap_seconds
from basswiesn.app.services.playback_identity import PlaybackIdentity

HISTORY_BATCH = 256

# Adjacent plays often refer to the same selection. Compare the raw columns
# before repeating Unicode normalization and constructing the projection key.
# Include both sides of each fallback in HistoryIdentityInput.from_row.
_identity_columns = itemgetter(
    *(part.name for part in fields(HistoryIdentityInput)), "station_display_name", "preset_name", "is_internal",
)


@dataclass(slots=True)
class Count:
    plays: int = 0
    seconds: int = 0

    def add(self, seconds: int) -> None:
        self.plays += 1
        self.seconds += seconds

    def fields(self) -> dict[str, int]:
        return {"plays": self.plays, "seconds": self.seconds}


class Calendar:
    """A session starts once. Only its elapsed time crosses a local New Year."""

    def __init__(self, now: datetime, zone: ZoneInfo) -> None:
        self.zone = zone
        today = now.astimezone(zone).date()
        dates = {
            "today": today, "week": today - timedelta(days=today.weekday()),
            "month": today.replace(day=1), "year": today.replace(month=1, day=1),
            "decade": today.replace(year=(today.year // 10) * 10, month=1, day=1),
        }
        self.boundaries = {name: datetime.combine(day, datetime.min.time(), tzinfo=zone).astimezone(UTC)
                           for name, day in dates.items()}
        self.earliest = min(self.boundaries.values())
        self.seconds = dict.fromkeys([*dates, "lifetime"], 0)
        self.years: defaultdict[int, Count] = defaultdict(Count)

    def add(self, start: datetime, end: datetime, seconds: int) -> None:
        year = start.astimezone(self.zone).year
        bucket = self.years[year]
        bucket.plays += 1
        if not seconds:
            return
        remaining = seconds
        for year in range(year + 1, end.astimezone(self.zone).year + 1):
            carry = overlap_seconds(start, end, datetime(year, 1, 1, tzinfo=self.zone).astimezone(UTC))
            if not carry:
                break
            bucket.seconds += remaining - carry
            bucket = self.years[year]
            remaining = carry
        bucket.seconds += remaining
        self.seconds["lifetime"] += seconds
        if end <= self.earliest:
            return
        for period, boundary in self.boundaries.items():
            # Only a boundary strictly inside the session needs a new
            # overlap calculation. Do not equate local days with 24 hours.
            if start >= boundary:
                self.seconds[period] += seconds
            elif end > boundary:
                self.seconds[period] += overlap_seconds(start, end, boundary)

    def yearly(self) -> list[dict[str, int]]:
        return [{"year": year, **self.years[year].fields()} for year in sorted(self.years, reverse=True)[:20]]


@dataclass(slots=True)
class Room:
    identity: str
    current: Device | None
    usage: Count = field(default_factory=Count)
    name: str = ""
    snapshot: str = ""
    last_ip: str = ""
    last_volume: int | None = None
    first: str = ""
    last: str = ""
    last_source: str = ""
    names: set[str] = field(default_factory=set)
    ips: set[str] = field(default_factory=set)

    def add(self, row: HistoryRow, name: str, station: str, started: str, seconds: int) -> None:
        self.usage.add(seconds)
        # Removed devices have no inventory name. Keep the latest nonempty
        # snapshot instead of replacing it on every older session.
        if name and not self.name:
            self.name = name
        if row.device_name:
            self.snapshot = self.snapshot or row.device_name
            self.names.add(row.device_name)
        if row.device_ip:
            self.last_ip = self.last_ip or row.device_ip
            self.ips.add(row.device_ip)
        # Newest first: a measured zero is different from no measurement.
        if self.last_volume is None and row.volume is not None:
            self.last_volume = row.volume
        if not self.first or started < self.first:
            self.first = started
        if started > self.last:
            self.last, self.last_source = started, station

    def totals(self, failures: int) -> dict[str, object]:
        return {
            "device_id": self.identity, "device_name": self.name, "current_device_name": self.name,
            "device_name_snapshot": self.snapshot,
            "device_ip": (self.current.ip_address if self.current else "") or self.last_ip,
            **self.usage.fields(), "first_usage": self.first, "last_played_at": self.last,
            "last_source": self.last_source, "failures": failures, "volume_last": self.last_volume,
            "avg_session_seconds": self.usage.seconds // self.usage.plays if self.usage.plays else 0,
        }

    def history(self) -> dict[str, object]:
        return {
            "device_id": self.identity, "current_name": self.name,
            "current_ip": self.current.ip_address if self.current else "",
            "known_names": sorted(self.names), "known_ips": sorted(self.ips),
            "linked": self.current is not None, "first_seen": self.first, "last_seen": self.last,
        }


@dataclass(slots=True)
class Ranking:
    labels: dict[str, object]
    count: Count = field(default_factory=Count)
    last: str = ""

    def add(self, started: str, seconds: int) -> None:
        self.count.add(seconds)
        self.last = max(self.last, started)

    def result(self) -> dict[str, object]:
        return {**self.labels, **self.count.fields(), "last_played_at": self.last}


def _station(identity: PlaybackIdentity) -> dict[str, object]:
    return {
        "station": identity.station_display_name, "station_display_name": identity.station_display_name,
        "identity_source": identity.identity_source, "identity_confidence": identity.identity_confidence,
    }


class PlaybackReport:
    def __init__(self, db: Session, now: datetime, zone: ZoneInfo) -> None:
        self.db = db
        self.devices = {d.device_id: d for d in db.scalars(select(Device))}
        self.calendar = Calendar(now, zone)
        self.outcomes = PlaybackOutcomes(midnight=self.calendar.boundaries["today"], now=now)
        self.periods = ListeningPeriods(now=now, timezone_name=zone.key)
        self.identities = HistoryIdentityProjection(db)
        self._previous: tuple[tuple[object, ...], PlaybackIdentity] | None = None
        self.tolerance = get_settings().playback_keepalive_interval_seconds + 60
        self.rows = 0
        self.usage: dict[str, Room] = {}
        self.stations: dict[str, Ranking] = {}
        self.presets: dict[int, Ranking] = {}
        self.triggers: defaultdict[str, Count] = defaultdict(Count)
        self.opened: defaultdict[str, list[PlayHistory]] = defaultdict(list)
        self.candidates: dict[int, dict[str, object]] = {}

    def _identity(self, row: HistoryRow) -> PlaybackIdentity:
        # Inspect only already-loaded values. An expired/deferred field must
        # be read by the authoritative ORM projection, never treated as blank.
        try:
            selection = _identity_columns(vars(row))
        except KeyError:
            return self.identities.resolve(row)
        if self._previous is None or self._previous[0] != selection:
            self._previous = selection, self.identities.resolve(row)
        return self._previous[1]

    def add(self, row: HistoryRow) -> None:
        # Even a filtered open row makes another session ambiguous. Keep
        # evidence of the conflict, not every open row in a damaged history.
        if row.device_id in self.devices and row.ended_at is None and len(self.opened[row.device_id]) < 2:
            # Only these bounded candidates need the full room-evidence interface.
            entry = PlayHistory(**vars(row)) if isinstance(row, HistorySample) else row
            self.opened[row.device_id].append(entry)
        if not readable_times(row):
            return
        self.rows += 1
        if not user_playback_attempt(row):
            return
        trigger = row.trigger_type or classify_trigger(row.trigger)
        if not self.outcomes.observe(row, timer=trigger == "timer"):
            return
        start, end = listening_stats.observed_interval(row, now=self.outcomes.now, tolerance=self.tolerance)
        seconds = max(0, int((end - start).total_seconds()))
        identity = self._identity(row)
        station = identity.station_display_name
        key = row.device_id or "unknown"
        if key not in self.usage:
            self.usage[key] = Room(key, self.devices.get(key))
        room = self.usage[key]
        name = room.current.name if room.current else (row.device_name or "")
        started = start.astimezone(UTC).isoformat()
        self.calendar.add(start, end, seconds)
        self.periods.add(row, start, end, device_name=name, station_name=station)
        room.add(row, name, station, started, seconds)
        self.triggers[trigger].add(seconds)
        if station not in self.stations:
            self.stations[station] = Ranking({**_station(identity), "station_id": identity.station_id,
                                               "stream_host": identity.stream_host})
        self.stations[station].add(started, seconds)
        if slot := row.preset_button:
            if slot not in self.presets:
                self.presets[slot] = Ranking({"preset_button": slot, "preset_name": row.preset_name or f"Preset {slot}"})
            self.presets[slot].add(started, seconds)
        if row.ended_at is None and len(self.opened.get(row.device_id, ())) == 1:
            self.candidates[row.id] = {
                "device_id": key, "device_name": name, "device_name_snapshot": row.device_name or "",
                **_station(identity), "seconds": seconds, "volume": row.volume,
                "zone_member_ids": split_csv(row.zone_member_ids), "status": "playing",
            }

    def result(self) -> dict[str, object]:
        runtime = {s.key.removeprefix("device:").removesuffix(":runtime_state"): s for s in self.db.scalars(
            select(RuntimeState).where(RuntimeState.key.like("device:%:runtime_state")))}
        observations, active = room_observations(
            self.db, self.devices, runtime, [row for rows in self.opened.values() for row in rows],
            self.outcomes.now, get_settings().playback_state_stale_after_seconds,
        )
        history = sorted(self.usage.values(), key=lambda room: room.last, reverse=True)
        rooms = sorted(self.usage.values(), key=lambda room: room.usage.seconds, reverse=True)
        # An unsuccessful start belongs in the failure report but is not
        # evidence of a listening session, last source or last volume.
        for key in self.outcomes.failures:
            if key not in self.usage:
                device = self.devices.get(key)
                rooms.append(Room(key, device, name=device.name if device else ""))
        stations = sorted(self.stations.values(), key=lambda rank: rank.count.seconds, reverse=True)
        slots = sorted(self.presets.values(), key=lambda rank: rank.count.plays, reverse=True)
        triggers = sorted(self.triggers.items(), key=lambda item: item[1].plays, reverse=True)
        timer = self.triggers.get("timer", Count())
        return {
            "listening": self.periods.result(), "timezone": self.calendar.zone.key,
            "today": {"starts": self.outcomes.starts, "stops": self.outcomes.stops, "errors": self.outcomes.errors},
            "lifetime": {"total_plays": self.outcomes.plays, "total_seconds": self.calendar.seconds["lifetime"],
                         "internal_events_excluded": self.rows - self.outcomes.plays},
            "aggregate": {f"{key}_hours": round(value / 3600, 2) for key, value in self.calendar.seconds.items()},
            "yearly": self.calendar.yearly(),
            "device_history": {"linked": [r.history() for r in history if r.current is not None],
                               "removed": [r.history() for r in history if r.current is None]},
            "active": [value for key, value in self.candidates.items() if key in active],
            "room_observations": list(observations.values()),
            "by_device": [r.totals(self.outcomes.failures.get(r.identity, 0)) for r in rooms],
            "by_station": [r.result() for r in stations],
            "top_presets": [r.result() for r in slots],
            "top_triggers": [{"trigger_type": key, **count.fields()} for key, count in triggers],
            "timer": self.outcomes.timer_stats(timer.plays, timer.seconds),
            "server": _server(self.db, self.outcomes.now),
        }


def _server(db: Session, now: datetime) -> dict[str, object]:
    server_rows = {row.key: row.value for row in db.query(RuntimeState).filter(RuntimeState.key.like("server:%")).all()}
    last_boot = server_rows.get("server:last_boot", "")
    current_uptime = 0
    if last_boot:
        try:
            boot_dt = datetime.fromisoformat(last_boot)
            if boot_dt.tzinfo is None:
                boot_dt = boot_dt.replace(tzinfo=UTC)
            current_uptime = max(0, int((now - boot_dt).total_seconds()))
        except ValueError:
            current_uptime = 0
    total_runtime = int(server_rows.get("server:total_runtime_seconds") or 0) + current_uptime
    return {
        "first_boot": server_rows.get("server:first_boot", ""),
        "last_boot": last_boot,
        "restart_count": int(server_rows.get("server:restart_count") or 0),
        "current_uptime_seconds": current_uptime,
        "total_runtime_seconds": total_runtime,
        "total_runtime_hours": round(total_runtime / 3600, 2),
    }


def playback_statistics(db: Session, now: datetime, zone: ZoneInfo) -> dict[str, object]:
    report = PlaybackReport(db, now, zone)
    # A single indexed cursor, not offset paging. Retain the newest values
    # for equal timestamps deterministically, even at a batch boundary.
    order = PlayHistory.started_at.desc(), PlayHistory.id.desc()
    if any(key[0] is PlayHistory for key in db.identity_map.keys()):
        # A caller may already hold history objects with unflushed edits.
        # Preserve its view of those rows without flushing the session.
        query = select(PlayHistory).order_by(*order)
        with db.scalars(query.execution_options(yield_per=HISTORY_BATCH)) as history:
            for row in history:
                report.add(row)
    else:
        # Avoid creating and tracking an ORM instance for every past play.
        columns = (getattr(PlayHistory, part.name) for part in fields(HistorySample))
        samples = select(*columns).order_by(*order).execution_options(yield_per=HISTORY_BATCH)
        with db.execute(samples) as cursor:
            for values in cursor:
                report.add(HistorySample(*values))
    return report.result()
