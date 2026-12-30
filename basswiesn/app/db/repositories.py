"""SQLAlchemy repositories for SoundTouch device persistence."""

from dataclasses import dataclass
from datetime import datetime
import sqlite3
from typing import Any

from sqlalchemy import String, cast
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Query, Session
from sqlalchemy.sql.selectable import Exists

from basswiesn.app.db import Base
from basswiesn.app.db.models import (
    ConfigBackup,
    Device,
    MultiroomScenario,
    PlayHistory,
    Preset,
    ReferenceSetup,
    RuntimeState,
    ScheduledAction,
    SetupPlan,
    TelemetryEvent,
)


@dataclass(frozen=True)
class EndpointRevision:
    """Fields whose change invalidates a delayed connectivity observation."""

    row_id: int
    identity: str
    address: str
    discovery_method: str
    reachable: bool
    failure_count: int
    last_failed_at: datetime | None
    runtime_key: str
    runtime_updated_at: datetime | None


def sqlite_stamps(value: datetime) -> tuple[str, ...]:
    # SQLite's CURRENT_TIMESTAMP has no fractional part, older imports may
    # use milliseconds, and SQLAlchemy writes six digits. Only omit trailing
    # zeroes; strftime('%f') would also equate genuinely different revisions.
    raw = value.replace(tzinfo=None)
    digits = f"{value.microsecond:06d}"
    # Native UTC binds are stored without the offset. Imported ISO values
    # can carry an explicit UTC suffix or a different, exact signed offset.
    suffixes = ("", "Z", "+00:00") if not value.utcoffset() else (value.isoformat(timespec="seconds")[19:],)
    return tuple(
        raw.isoformat(sep=separator, timespec="seconds") + ("." + digits[:n] if n else "") + suffix
        for separator in (" ", "T")
        for n in range(len(digits.rstrip("0")), 7)
        for suffix in suffixes
    )


def sqlite_text_error(exc: OperationalError) -> bool:
    # CPython sqlite3 reports invalid TEXT on fetch as OperationalError,
    # just like genuine I/O and locking errors which must still propagate.
    return isinstance(exc.orig, sqlite3.OperationalError) and str(exc.orig).startswith("Could not decode to UTF-8 column ")


@dataclass(frozen=True)
class UnreadableDevice:
    """Only for read-only directory views. Never a transport target."""

    device_id: str


class DeviceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_device_id(self, device_id: str) -> Device | None:
        return self.session.query(Device).filter(Device.device_id == device_id).one_or_none()

    def list_by_name(self) -> list[Device]:
        return self.session.query(Device).order_by(Device.name).all()

    def directory_entry(self, device_id: str) -> Device | UnreadableDevice | None:
        try:
            return self.get_by_device_id(device_id)
        except OperationalError as exc:
            if not sqlite_text_error(exc):
                raise
        except (ValueError, TypeError):
            # A malformed SQLite DateTime fails during ORM conversion.
            pass
        return UnreadableDevice(device_id)

    def directory(self) -> list[Device | UnreadableDevice]:
        try:
            return list(self.list_by_name())
        except OperationalError as exc:
            if not sqlite_text_error(exc):
                raise
        except (ValueError, TypeError):
            pass
        # Only pay for per-room isolation on a failed batch read. Never
        # derive a substitute identifier from a name, address or position.
        keys = self.session.query(Device.device_id).order_by(Device.name).all()
        return [entry for key, in keys if (entry := self.directory_entry(key)) is not None]

    def list_by_name_and_device_id(self) -> list[Device]:
        return self.session.query(Device).order_by(Device.name, Device.device_id).all()

    def polling_targets(self) -> list[tuple[int, str, str]]:
        rows = (self.session.query(Device.id, Device.device_id, Device.ip_address)
                .filter(Device.ip_address != "").order_by(Device.name, Device.id))
        return [(row.id, row.device_id, row.ip_address) for row in rows]

    def current_polling_target(self, row_id: int, identity: str, address: str) -> Device | None:
        return (self.session.query(Device).populate_existing()
                .filter_by(id=row_id, device_id=identity, ip_address=address).one_or_none())

    def list_inventory(self, limit: int) -> list[Device]:
        return self.session.query(Device).order_by(Device.name, Device.id).limit(limit).all()

    def list_all(self) -> list[Device]:
        return self.session.query(Device).all()

    def list_by_id(self) -> list[Device]:
        return self.session.query(Device).order_by(Device.id).all()

    def list_by_last_seen(self) -> list[Device]:
        return self.session.query(Device).order_by(Device.last_seen.desc()).all()

    def most_recent(self) -> Device | None:
        return self.session.query(Device).order_by(Device.last_seen.desc()).first()

    def get_latest_by_ip(self, ip_address: str) -> Device | None:
        return (
            self.session.query(Device)
            .filter(Device.ip_address == ip_address)
            .order_by(Device.last_seen.desc())
            .first()
        )

    def add(self, device: Device) -> Device:
        self.session.add(device)
        return device

    def _matching_endpoint(self, before: EndpointRevision) -> Query[Device]:
        """A delayed reply must not clear a newer failure or a reassigned address."""
        revision = self.session.query(RuntimeState.updated_at).filter_by(key=before.runtime_key).scalar_subquery()
        runtime = before.runtime_updated_at
        failure = before.last_failed_at
        unchanged = revision.is_(None) if runtime is None else revision == runtime
        last_failure = Device.last_failed_at == failure
        if self.session.get_bind().dialect.name == "sqlite":
            if runtime is not None:
                unchanged = cast(revision, String).in_(sqlite_stamps(runtime))
            if failure is not None:
                last_failure = cast(Device.last_failed_at, String).in_(sqlite_stamps(failure))
        return self.session.query(Device).filter(unchanged, last_failure).filter_by(
            id=before.row_id, device_id=before.identity, ip_address=before.address,
            discovery_method=before.discovery_method, reachable=before.reachable,
            failure_count=before.failure_count,
        )

    def endpoint_is_current(self, before: EndpointRevision) -> bool:
        return self._matching_endpoint(before).with_entities(Device.id).first() is not None

    def endpoint_condition(self, before: EndpointRevision) -> Exists:
        """Correlate a delayed result in the write itself, not just in a pre-read."""
        return self._matching_endpoint(before).exists()

    def reserve_endpoint(self, before: EndpointRevision, *, identity_fault: bool = False) -> bool:
        # SQLite has no SELECT FOR UPDATE. Reserve its writer only *after*
        # all network work so validation also covers the following ORM
        # changes to the device, history, telemetry and runtime rows.
        if identity_fault:
            return self.reserve_binding(before.row_id, before.identity, before.address)
        return self._matching_endpoint(before).update(
            {Device.failure_count: Device.failure_count}, synchronize_session=False,
        ) == 1

    def reserve_binding(self, row_id: int, identity: str, address: str) -> bool:
        """Guard non-playback projections without claiming a particular playback session."""
        return self.session.query(Device).filter_by(
            id=row_id, device_id=identity, ip_address=address,
        ).update({Device.failure_count: Device.failure_count}, synchronize_session=False) == 1

    def recover_endpoint(self, before: EndpointRevision, observed_at: datetime | None) -> bool:
        # Heartbeat history still needs the prior last_seen to close old
        # sessions. It supplies the new timestamp after projection instead.
        matched = self._matching_endpoint(before).update({
            Device.reachable: True, Device.last_seen: observed_at if observed_at is not None else Device.last_seen,
            Device.failure_count: 0, Device.last_failed_at: None, Device.offline_reason: "",
        }, synchronize_session="fetch")
        return matched == 1

    def commit(self) -> None:
        self.session.commit()


class DeviceIdentityRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_device_id(self, device_id: str) -> Device | None:
        return DeviceRepository(self.session).get_by_device_id(device_id)

    def merge(self, source: Device, target: Device) -> dict[str, Any]:
        """Merge an IP-based device row and all known references into target."""

        if source.id == target.id:
            return {"merged": False}
        old, new = source.device_id, target.device_id
        preset_count = 0
        for preset in self.session.query(Preset).filter(Preset.device_id == old).all():
            existing = (
                self.session.query(Preset)
                .filter(Preset.device_id == new, Preset.button == preset.button)
                .one_or_none()
            )
            if existing is None:
                preset.device_id = new
            else:
                if not existing.station_id and preset.station_id:
                    existing.station_id = preset.station_id
                    existing.source = preset.source
                    existing.source_account = preset.source_account
                    existing.location = preset.location
                    existing.content_item_xml = preset.content_item_xml
                self.session.delete(preset)
            preset_count += 1
        counts = self._move_references(old, new, preset_count, merge=True)
        for field in ("name", "model", "ip_address", "firmware", "capabilities_xml", "info_xml"):
            value = getattr(source, field)
            if value and not getattr(target, field):
                setattr(target, field, value)
        if source.last_seen and (not target.last_seen or source.last_seen > target.last_seen):
            target.last_seen = source.last_seen
        self.session.delete(source)
        return {
            "merged": True,
            "old_device_id": old,
            "new_device_id": new,
            "updated_rows": counts,
        }

    def rename_references(self, old: str, new: str) -> dict[str, int]:
        """Only for an explicit rename after rejecting an occupied target."""
        presets = self._update_text_ids(Preset, "device_id", old, new)
        return self._move_references(old, new, presets, merge=False)

    def _move_references(self, old: str, new: str, presets: int, *, merge: bool) -> dict[str, int]:
        # Both routes must cover the same foreign references. Presets need
        # separate collision handling when both device records already exist.
        return {
            "presets": presets,
            "setup_plans": self._update_text_ids(SetupPlan, "device_id", old, new),
            "play_history": self._update_text_ids(PlayHistory, "device_id", old, new),
            "telemetry_events": self._update_text_ids(TelemetryEvent, "device_id", old, new),
            "config_backups": self._update_text_ids(ConfigBackup, "device_id", old, new),
            "reference_setups": self._update_text_ids(ReferenceSetup, "source_device_id", old, new),
            "multiroom_master": self._update_text_ids(MultiroomScenario, "master_device_id", old, new),
            "multiroom_trigger": self._update_text_ids(MultiroomScenario, "trigger_device_id", old, new),
            "scheduled_multiroom_master": self._update_text_ids(ScheduledAction, "multiroom_master_id", old, new),
            "play_history_zone_master": self._update_text_ids(PlayHistory, "zone_master_id", old, new),
            "multiroom_members": self._update_csv_ids(MultiroomScenario, "member_device_ids", old, new, merge),
            "scheduled_devices": self._update_csv_ids(ScheduledAction, "device_ids", old, new, merge),
            "scheduled_multiroom_members": self._update_csv_ids(ScheduledAction, "multiroom_member_ids", old, new, merge),
            "play_history_zone_members": self._update_csv_ids(PlayHistory, "zone_member_ids", old, new, merge),
        }

    def _update_text_ids(self, model: type[Base], column_name: str, old: str, new: str) -> int:
        rows = self.session.query(model).filter(getattr(model, column_name) == old).all()
        for row in rows:
            setattr(row, column_name, new)
        return len(rows)

    def _update_csv_ids(self, model: type[Base], column_name: str, old: str, new: str, merge: bool) -> int:
        changed = 0
        for row in self.session.query(model).all():
            parts = [part.strip() for part in (getattr(row, column_name) or "").split(",") if part.strip()]
            replaced: list[str] = []
            did_change = False
            for part in parts:
                candidate = new if part == old else part
                did_change = did_change or part == old
                # Legacy renames preserve each occurrence of the old ID. Only
                # a merge collapses repeated references to the destination.
                if (part == old and not merge) or candidate not in replaced:
                    replaced.append(candidate)
            if did_change:
                setattr(row, column_name, ",".join(replaced))
                changed += 1
        return changed
