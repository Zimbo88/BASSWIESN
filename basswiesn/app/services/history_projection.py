"""Request-local history identity projection, never a persistent state cache."""

from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from basswiesn.app.models import PlayHistory
from basswiesn.app.services.playback_identity import PlaybackIdentity, clean_station_name, resolve_playback_identity


@dataclass
class HistorySample:
    """Fields read by playback statistics; also defines the SQL column order."""

    id: int
    started_at: datetime
    ended_at: datetime | None
    device_id: str
    device_name: str
    device_ip: str
    station_id: int | None
    station_name: str
    stream_url: str
    source: str
    source_type: str
    zone_member_ids: str
    trigger: str
    trigger_type: str
    preset_button: int | None
    preset_name: str
    volume: int | None
    success: int
    error_message: str
    internal_event: bool
    last_confirmed_playing_at: datetime | None
    end_reason: str
    station_display_name: str
    source_account: str
    content_item_name: str
    is_internal: bool
    is_confirmed: bool


HistoryRow = PlayHistory | HistorySample


@dataclass(frozen=True)
class HistoryIdentityInput:
    station_id: int | None
    station_name: str
    stream_url: str
    source: str
    source_account: str
    content_item_name: str
    device_id: str
    preset_button: int | None
    internal_event: bool
    is_confirmed: bool

    @classmethod
    def from_row(cls, row: HistoryRow) -> HistoryIdentityInput:
        snapshot_name = getattr(row, "station_display_name", "")
        if not clean_station_name(snapshot_name):
            snapshot_name = getattr(row, "station_name", "")
        return cls(
            station_id=getattr(row, "station_id", None), station_name=snapshot_name,
            stream_url=getattr(row, "stream_url", ""), source=getattr(row, "source", ""),
            source_account=getattr(row, "source_account", ""),
            content_item_name=getattr(row, "content_item_name", "") or getattr(row, "preset_name", ""),
            device_id=getattr(row, "device_id", ""), preset_button=getattr(row, "preset_button", None),
            internal_event=bool(getattr(row, "internal_event", False) or getattr(row, "is_internal", False)),
            is_confirmed=bool(getattr(row, "is_confirmed", True)),
        )

    def resolve(self, db: Session) -> PlaybackIdentity:
        return resolve_playback_identity(db, station_id=self.station_id, station_name=self.station_name,
            stream_url=self.stream_url, source=self.source, source_account=self.source_account,
            content_item_name=self.content_item_name, device_id=self.device_id, preset_button=self.preset_button,
            internal_event=self.internal_event, is_confirmed=self.is_confirmed)


class HistoryIdentityProjection:
    """Own one bounded projection per read request; discard it before any write.

    All identity-relevant inputs form the key. Current station/preset lookups
    are reused only within this projection, never across requests or sessions.
    Time/duration/volume fields remain independently serialized from every row.
    """

    _CAPACITY = 512

    def __init__(self, db: Session) -> None:
        self.db = db
        self._resolved: OrderedDict[HistoryIdentityInput, PlaybackIdentity] = OrderedDict()
        self._recent_misses: deque[int] = deque(maxlen=self._CAPACITY)

    def resolve(self, row: HistoryRow) -> PlaybackIdentity:
        key = HistoryIdentityInput.from_row(row)
        cached = self._resolved.get(key)
        if cached is not None:
            self._resolved.move_to_end(key)
            return cached
        identity = key.resolve(self.db)
        if len(self._resolved) == self._CAPACITY:
            # Admit recurring older stations without letting a scan displace
            # the entire working set. A hash can influence admission only:
            # cached results are always looked up by the full identity above.
            hint = hash(key)
            if hint not in self._recent_misses:
                self._recent_misses.append(hint)
                return identity
            self._recent_misses.remove(hint)
            self._resolved.popitem(last=False)
        self._resolved[key] = identity
        return identity
