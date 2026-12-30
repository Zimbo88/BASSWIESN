"""Persist optional recovery observations only for the still-current playback."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
import json
from typing import Any

from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from basswiesn.app.db.repositories import DeviceRepository, EndpointRevision, sqlite_stamps
from basswiesn.app.models import Device, RuntimeState, Station, utc_now
from basswiesn.app.services.device_state import conflicted_discovery_method
from basswiesn.app.services.stream_compat import StreamAnalysis


class RecoverySuperseded(Exception):
    """The result no longer belongs to the station or the device being observed."""


@dataclass(slots=True)
class RecoveryStore:
    db: Session
    revision: EndpointRevision
    stop_event: asyncio.Event | None

    def check(self) -> None:
        if (self.stop_event is not None and self.stop_event.is_set()
                or not DeviceRepository(self.db).endpoint_is_current(self.revision)):
            raise RecoverySuperseded

    def _write(self, update: Callable[[], int]) -> None:
        # The coordinator records the outcome via a separate session. A
        # failed UPDATE must release SQLite's writer *before* that happens.
        try:
            if update() != 1:
                raise RecoverySuperseded
            self.db.commit()
        except RecoverySuperseded:
            self.db.rollback()
            raise
        except Exception as exc:
            self.db.rollback()
            # SQL exceptions can include the entire serialized snapshot.
            raise RuntimeError(f"RECOVERY_STORE_FAILED: {type(exc).__name__}") from None

    def conflict(self) -> None:
        # A concurrent station choice is not proof of device identity.
        # Invalidate only the address/identity that produced this reply.
        before = self.revision
        self._write(lambda: self.db.query(Device).filter_by(
            id=before.row_id, device_id=before.identity, ip_address=before.address,
            discovery_method=before.discovery_method,
        ).update({
            Device.identity_verified: False,
            Device.discovery_method: conflicted_discovery_method(before.discovery_method),
        }, synchronize_session="fetch"))

    def save_snapshot(self, snapshot: dict[str, Any]) -> None:
        # One conditional UPDATE: even a second process changing the selection
        # after check() cannot have its runtime row recreated or overwritten.
        updated_at = utc_now()
        target = DeviceRepository(self.db).endpoint_condition(self.revision)
        self._write(lambda: self.db.query(RuntimeState).filter(
            RuntimeState.key == self.revision.runtime_key, target,
        ).update({
            RuntimeState.value: json.dumps(snapshot, ensure_ascii=False),
            RuntimeState.updated_at: updated_at,
        }, synchronize_session=False))
        self.revision = replace(self.revision, runtime_updated_at=updated_at)

    def save_analysis(self, station: Station, analysis: StreamAnalysis) -> None:
        # Stations are shared across rooms. Guard the fields we replace,
        # not just the URL: a concurrent refresh can resolve the same URL.
        target = DeviceRepository(self.db).endpoint_condition(self.revision)
        fields: dict[str, object] = {
            "stream_url_resolved": analysis.stream_url_resolved or "",
            "stream_format": analysis.stream_format,
            "stream_mime": analysis.stream_mime,
            "stream_codec": analysis.stream_codec,
            "compatibility_score": analysis.compatibility_score,
            "compatibility_warning": analysis.compatibility_warning,
            "is_hls": analysis.is_hls,
            "is_direct_audio": analysis.is_direct_audio,
        }
        original = {key: getattr(station, key) for key in fields}
        created = Station.created_at == station.created_at
        if self.db.get_bind().dialect.name == "sqlite":
            created = cast(Station.created_at, String).in_(sqlite_stamps(station.created_at))
        self._write(lambda: self.db.query(Station).filter(target, created).filter_by(
            id=station.id, stream_url=station.stream_url,
            stream_url_original=station.stream_url_original, **original,
        ).update({getattr(Station, key): value for key, value in fields.items()}, synchronize_session=False))
