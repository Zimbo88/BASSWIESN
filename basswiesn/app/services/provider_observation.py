"""Only cached, time-bound, radio-originated Spotify observations.

A native Spotify source, a service declaration and player activity answer
three different questions. None proves visibility in the Spotify app.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterable
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, ProviderHealthState, RuntimeState
from basswiesn.app.repositories.research_state_repository import load_evidence
from basswiesn.app.services.device_state import _provider_name, runtime_state_key
from basswiesn.app.services.lab_workbench import text
from basswiesn.app.services.media_mp3 import MP3Error, mp3_frames
from basswiesn.app.services.protected_devices import is_device_access_protected
from basswiesn.app.services.provider_health_observation import (
    _parse_timestamp,
    current_provider_sample,
    playback_binding_started_at,
)


class Signal(BaseModel):
    observed_at: datetime | None = None
    freshness: Literal["RECENT", "STALE", "MISSING"] = "MISSING"
    value: bool | None = None


class SpotifyRoom(BaseModel):
    name: str
    source_available: Signal
    service_available: Signal
    spotify_selected: Signal
    spotify_playing: Signal


class SpotifyObservation(BaseModel):
    as_of: datetime
    origin: Literal["DATABASE_ONLY"] = "DATABASE_ONLY"
    rooms: list[SpotifyRoom]
    radio_contacted: Literal[False] = False
    connect_discovery_verified: Literal[False] = False
    account_verified: Literal[False] = False
    audible_output_verified: Literal[False] = False


class SampleQuality(BaseModel):
    origin: Literal["USER_FILE_ONLY"] = "USER_FILE_ONLY"
    codec: Literal["MPEG-1 Layer III"] = "MPEG-1 Layer III"
    frames: int
    sample_rate_hz: int
    channels: int
    duration_ms: int
    mean_kbps: float
    min_header_kbps: int
    max_header_kbps: int


async def sample_quality(blocks: AsyncIterable[bytes]) -> SampleQuality:
    """Measure a fully parsed excerpt, never infer provider, plan or fidelity."""
    frames = size = rate = channels = 0
    rates: set[int] = set()
    async for frame in mp3_frames(blocks):
        size += len(frame.data)
        frames += 1
        rate, channels = frame.sample_rate, frame.channels
        rates.add(frame.bitrate_kbps)
    if frames < 10:
        raise MP3Error
    # MPEG-1 Layer III encodes 1152 samples per channel and frame. Counting
    # actual frame bytes includes padding and weights VBR by audio duration.
    seconds = frames * 1152 / rate
    return SampleQuality(
        frames=frames,
        sample_rate_hz=rate,
        channels=channels,
        duration_ms=round(seconds * 1000),
        mean_kbps=round(size * 8 / seconds / 1000, 2),
        min_header_kbps=min(rates),
        max_header_kbps=max(rates),
    )


def _sample(value: object, stamp: object, now: datetime, boundary: datetime | None) -> Signal:
    at = _parse_timestamp(stamp)
    if at is None or at > now:
        return Signal()
    if not current_provider_sample(at, now, boundary):
        # Don't retain a positive or negative verdict across a source change.
        return Signal(observed_at=at, freshness="STALE")
    return Signal(observed_at=at, freshness="RECENT", value=value if isinstance(value, bool) else None)


def _provider_samples(
    stored: dict[str, Any],
    health: ProviderHealthState | None,
    now: datetime,
    boundary: datetime | None,
) -> tuple[Signal, Signal]:
    providers = stored.get("providers")
    candidates = [
        item
        for key, item in (providers.items() if isinstance(providers, dict) else ())
        if isinstance(key, str) and _provider_name(key) == "SPOTIFY"
    ]
    snapshots = []
    if len(candidates) == 1 and isinstance(candidates[0], dict):
        snapshots.append(candidates[0])
    if health is not None and health.provider_id == "SPOTIFY" and health.source == "SPOTIFY":
        # A manual status read persists one scoped assessment, not the
        # complete runtime snapshot. A later keepalive's aggregate health
        # and update time are not equivalent to another /sources poll.
        try:
            evidence = [
                e
                for e in load_evidence(health.evidence_json)
                if e.get("type") == "AUTHORITATIVE_RADIO_PROVIDER_READBACK"
            ]
        except RecursionError:
            evidence = []
        if len(evidence) == 1:
            snapshots.append({**evidence[0], "last_seen": health.updated_at})

    def latest(kind: str) -> Signal:
        newest = Signal()
        for item in snapshots:
            if item.get(f"{kind}_observed") is not True:
                continue
            field = (
                f"{kind}_seen_at" if "source_seen_at" in item or "service_seen_at" in item else "last_seen"
            )
            sample = _sample(item.get(f"{kind}_available"), item.get(field), now, boundary)
            if sample.observed_at is None:
                continue
            if newest.observed_at is None or sample.observed_at > newest.observed_at:
                newest = sample
            elif sample.observed_at == newest.observed_at and sample.value != newest.value:
                newest.value = None
        return newest

    return latest("source"), latest("service")


def _player_samples(
    stored: dict[str, Any],
    now: datetime,
    boundary: datetime | None,
) -> tuple[Signal, Signal]:
    poll = stored.get("playback_keepalive")
    source = stored.get("current_source")
    if not isinstance(poll, dict) or not isinstance(source, str) or not source.strip():
        return Signal(), Signal()
    end_points = poll.get("last_read_endpoints")
    previous = poll.get("last_source")
    item = stored.get("selected_content_item") or {}
    if (
        not isinstance(end_points, list)
        or "/now_playing" not in end_points
        or not isinstance(previous, str)
        or _provider_name(previous) != _provider_name(source)
        or not isinstance(item, dict)
        or (
            "source" in item
            and (
                not isinstance(item["source"], str)
                or _provider_name(item["source"]) != _provider_name(source)
            )
        )
        or poll.get("consecutive_failures") != 0
        or poll.get("last_keepalive_at") != poll.get("last_heartbeat_at")
        or _provider_name(source) in {"INVALID_SOURCE", "UNKNOWN"}
    ):
        return Signal(), Signal()
    selected = _provider_name(source) == "SPOTIFY"
    state = stored.get("playback_state")
    playing: bool | None = None
    if not selected or (state in ("PAUSE_STATE", "STOP_STATE") and poll.get("playing") is False):
        playing = False
    elif state == "PLAY_STATE" and poll.get("playing") is True:
        playing = True
    at = poll.get("last_heartbeat_at")
    return _sample(selected, at, now, boundary), _sample(playing, at, now, boundary)


def spotify_observation(db: Session, now: datetime) -> SpotifyObservation:
    devices = [
        device
        for device in db.query(Device).order_by(Device.name, Device.id).limit(200)
        if not is_device_access_protected(device.ip_address, device.device_id)
    ]
    identities = [device.device_id for device in devices]
    keys = [runtime_state_key(identity) for identity in identities]
    runtime = {row.key: row.value for row in db.query(RuntimeState).filter(RuntimeState.key.in_(keys))}
    health = {
        h.device_id: h
        for h in db.query(ProviderHealthState).filter(
            ProviderHealthState.device_id.in_(identities),
            ProviderHealthState.provider_id == "SPOTIFY",
        )
    }
    rooms = []
    for device in devices:
        raw = runtime.get(runtime_state_key(device.device_id)) or "{}"
        try:
            stored = json.loads(raw) if len(raw) <= 1_048_576 else {}
        except (ValueError, RecursionError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        boundary = playback_binding_started_at(stored)
        source, service = _provider_samples(stored, health.get(device.device_id), now, boundary)
        selected, playing = _player_samples(stored, now, boundary)
        rooms.append(
            SpotifyRoom(
                name=text(device.name, 80),
                source_available=source,
                service_available=service,
                spotify_selected=selected,
                spotify_playing=playing,
            )
        )
    return SpotifyObservation(as_of=now, rooms=rooms)
