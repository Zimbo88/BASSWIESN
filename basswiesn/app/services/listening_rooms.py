"""Date the last observation, never the last database write or page load."""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, PlaybackHealthState, PlaybackState, PlayHistory, RuntimeState, Station
from basswiesn.app.services.lab_workbench import text
from basswiesn.app.services.playback_state import INACTIVE_SOURCES, is_confirmed_playing
from basswiesn.app.services.protected_devices import is_protected_device
from basswiesn.app.services.room_transfer_preview import LOCAL, PLAYING, STOPPED, confirmed_session, observe_saved, station_evidence


def room_observations(
    db: Session, devices: Mapping[str, Device], runtime: Mapping[str, RuntimeState],
    history: Sequence[PlayHistory], now: datetime, stale_after: int,
) -> tuple[dict[str, dict[str, str | None]], set[int]]:
    """Batch playback, health and station reads; keep each device's own protection check."""
    addresses = Counter(d.ip_address for d in devices.values())
    rooms = {key: device for key, device in devices.items() if key and device.ip_address
             and addresses[device.ip_address] == 1 and not is_protected_device(device)}
    if not rooms:
        return {}, set()
    # Use two rows at most: ambiguous sessions are not a basis for a title.
    opened: defaultdict[str, list[PlayHistory]] = defaultdict(list)
    for entry in history:
        if entry.device_id in rooms and entry.ended_at is None and len(opened[entry.device_id]) < 2:
            opened[entry.device_id].append(entry)
    station_ids = {matches[0].station_id for matches in opened.values() if len(matches) == 1 and matches[0].station_id}
    stations = {s.id: s for s in db.scalars(select(Station).where(Station.id.in_(station_ids)))} if station_ids else {}
    ids = list(rooms)
    states = {s.device_id: s for s in db.scalars(select(PlaybackState).where(PlaybackState.device_id.in_(ids)))}
    health = {h.device_id: h for h in db.scalars(select(PlaybackHealthState).where(PlaybackHealthState.device_id.in_(ids)))}
    result: dict[str, dict[str, str | None]] = {}
    active: set[int] = set()
    for key, device in rooms.items():
        seen = observe_saved(device, now, states.get(key), runtime.get(key), health.get(key))
        card: dict[str, str | None] = {"device_id": key, "state": "UNKNOWN", "observed_at": None}
        result[key] = card
        if isinstance(seen, str):
            if seen == "STALE":
                card["state"] = "STALE"
            continue
        card["observed_at"] = seen.at.isoformat()
        if (now - seen.at).total_seconds() > max(1, stale_after):
            card["state"] = "STALE"
        elif seen.source == "STANDBY" and seen.status in STOPPED:
            card["state"] = "STANDBY"
        elif seen.source in INACTIVE_SOURCES or seen.source == "UNKNOWN":
            continue
        elif seen.status in {"PAUSED", "PAUSE_STATE"}:
            card["state"] = "PAUSED"
        elif seen.status in STOPPED:
            card["state"] = "STOPPED"
        elif seen.status in PLAYING:
            if not is_confirmed_playing(
                reachable=device.reachable, current_source=seen.source,
                playback_state="PLAY_STATE" if seen.status == "PLAYING" else seen.status,
                state_observed_at=seen.at, now=now, stale_after_seconds=stale_after,
            ):
                continue
            rows = opened[key]
            if seen.source != LOCAL:
                card["state"] = "PLAYING"
                if len(rows) == 1 and confirmed_session(rows[0], seen, now):
                    active.add(rows[0].id)
                continue
            station = stations.get(rows[0].station_id) if len(rows) == 1 and rows[0].station_id else None
            if station and station_evidence(station, seen, rows, now) == "LOCAL_RADIO":
                # Never borrow metadata from another poll, station or provider.
                active.add(rows[0].id)
                name = text(station.name)
                card.update(state="PLAYING", station_name=name)
                if seen.location:
                    for field, value in (("artist", seen.artist), ("track", seen.track)):
                        label = text(value)
                        if label and label.casefold() != name.casefold():
                            card[field] = label
    return result, active
