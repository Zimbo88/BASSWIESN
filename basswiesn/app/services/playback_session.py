"""Project a single poll into stable session, metadata and history identities.

No transport, database writes or independent clock reads belong in this module.
"""
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any

from basswiesn.app.services.playback_observations import first_text
from basswiesn.app.services.playback_restrictions import station_contract_from_location


@dataclass
class PlaybackSession:
    session_id: str
    content_session_id: str
    source_binding_id: str
    source: str
    started_at: str
    current_stream_index: int
    retry_count: int
    play_state: str


def radio_metadata_selection(runtime: dict[str, Any]) -> tuple[str | None, str | None]:
    now_playing = runtime.get("now_playing")
    selected = runtime.get("selected_content_item")
    selection_id = None
    if isinstance(selected, dict):
        location = str(selected.get("location") or "").strip()
        selection_id = station_contract_from_location(location)
        if selection_id is None and location:
            # Preserve identity without storing a possibly credential-bearing
            # provider URL as diagnostics/state.
            selection_id = f"radio-location:{sha256(location.encode('utf-8')).hexdigest()}"
    station_name = None
    if isinstance(now_playing, dict):
        folded = {
            str(key).rsplit("}", 1)[-1].strip().casefold(): value
            for key, value in now_playing.items()
        }
        station_name = first_text(
            folded.get("stationname"), folded.get("itemname")
        ) or None
    return selection_id, station_name


def history_identity_payload(
    stored: dict[str, Any], runtime: dict[str, Any], pending: dict[str, Any],
) -> dict[str, Any]:
    now_playing = runtime.get("now_playing") or stored.get("now_playing") or {}
    selected = runtime.get("selected_content_item") or stored.get("selected_content_item") or {}
    station_name = first_text(
        pending.get("station_name"),
        now_playing.get("stationName"),
        now_playing.get("station_name"),
        now_playing.get("itemName"),
        now_playing.get("sourceTitle"),
    )
    stream_url = first_text(
        pending.get("stream_url"),
        selected.get("location"),
        now_playing.get("streamUrl"),
        now_playing.get("stream_url"),
    )
    source_account = first_text(pending.get("source_account"), selected.get("sourceAccount"))
    content_item_name = first_text(pending.get("content_item_name"), now_playing.get("itemName"), station_name)
    return {
        "station_id": pending.get("station_id"),
        "station_name": station_name,
        "stream_url": stream_url,
        "source_account": source_account,
        "content_item_name": content_item_name,
        "trigger": pending.get("trigger", "live_state"),
        "trigger_type": pending.get("trigger_type", "station"),
        "internal_event": bool(pending.get("internal_event", False)),
    }


def session_fields(
    device_id: str, source: str, play_state: str, *, playing: bool,
    started_at: datetime | None, observed_at: datetime, keepalive: dict[str, Any],
) -> dict[str, Any]:
    # The flat keys represent the last playing session, even during standby.
    # An INVALID_SOURCE episode gets its own binding, not another play.
    if not playing:
        payload = keepalive.get("playback_session", {})
        if source == "INVALID_SOURCE":
            payload = _session_payload(device_id, source, play_state, started_at, observed_at, keepalive)
        return {
            "playback_session_id": keepalive.get("playback_session_id", ""),
            "content_session_id": keepalive.get("content_session_id", ""),
            "source_binding_id": keepalive.get("source_binding_id", ""),
            "playback_session": payload,
        }
    payload = _session_payload(device_id, source, play_state, started_at, observed_at, keepalive)
    return {
        "playback_session_id": payload["session_id"],
        "content_session_id": payload["content_session_id"],
        "source_binding_id": payload["source_binding_id"],
        "playback_session": payload,
    }


def _session_payload(
    device_id: str, source: str, play_state: str, started_at: datetime | None, observed_at: datetime,
    keepalive: dict[str, Any],
) -> dict[str, Any]:
    seed = int((started_at or observed_at).timestamp())
    previous = keepalive.get("playback_session") or {}
    previous_playing = bool(keepalive.get("playing"))
    # A persistent invalid source is still the failed session, not a series
    # of new playbacks beginning at the wall-clock time of each observation.
    continuing = previous_playing or (
        source == "INVALID_SOURCE" and previous.get("source") == source and keepalive.get("last_source") == source
    )
    session_id = str(previous.get("session_id") or keepalive.get("playback_session_id") or "")
    content_session_id = str(previous.get("content_session_id") or keepalive.get("content_session_id") or "")
    source_binding_id = str(previous.get("source_binding_id") or keepalive.get("source_binding_id") or "")
    if not continuing or not session_id:
        session_id = f"playback-{device_id}-{seed}"
    if not continuing or not content_session_id:
        content_session_id = f"content-{device_id}-{seed}"
    if not continuing or not source_binding_id or str(previous.get("source") or "") != source:
        source_binding_id = f"binding-{device_id}-{seed}"
    return asdict(PlaybackSession(
        session_id=session_id,
        content_session_id=content_session_id,
        source_binding_id=source_binding_id,
        source=source,
        started_at=started_at.isoformat() if started_at else "",
        current_stream_index=int(previous.get("current_stream_index") or 0),
        retry_count=0,
        play_state=play_state,
    ))
