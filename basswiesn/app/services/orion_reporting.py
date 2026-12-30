"""Orion report validation and NowPlaying projection shared by public and private providers."""

from __future__ import annotations

import json
from collections.abc import AsyncIterable, Callable
from datetime import tzinfo
from typing import Protocol

from sqlalchemy.orm import Session

from basswiesn.app.core.rejections import InvalidInput, PayloadTooLarge
from basswiesn.app.models import Device, MetadataState, Setting, Station
from basswiesn.app.services.airplay_bridge.display_session import (
    display_metadata as bridge_display_metadata,
    is_bridge_station,
)
from basswiesn.app.services.clock_metadata import (
    clock_metadata_timezone,
    load_clock_metadata_preference,
    remember_clock_projection,
)
from basswiesn.app.services.dlna_metadata import HEADER as DLNA_HEADER, display_text, dlna_credits
from basswiesn.app.services.metadata_engine import (
    ClockMetadataMode,
    MetadataSnapshot,
    clock_display_projection,
)
from basswiesn.app.services.station_metadata import (
    cached_metadata,
    display_fields,
    has_display_preference,
    load_display_preference,
)


class _ClockProjection(Protocol):
    def __call__(
        self, snapshot: MetadataSnapshot, *, mode: ClockMetadataMode, timezone: tzinfo,
    ) -> str | None: ...


class _Interval(Protocol):
    def __call__(self, db: Session, key: str, default: int, *, minimum: int) -> int: ...


def provider_interval(db: Session, key: str, default: int, *, minimum: int) -> int:
    row = db.query(Setting).filter(Setting.key == key).one_or_none()
    try:
        value = int(row.value) if row is not None else default
    except (TypeError, ValueError):
        value = default
    return max(minimum, min((1 << 32) - 1, value))


def _validated_report_fields(decoded: dict[str, object]) -> dict[str, str | int]:
    text_fields = (
        "timeStamp",
        "eventType",
        "reason",
        "absolutePlayPoint",
        "reasonSubCode",
    )
    int32_fields = ("timeIntoTrack", "playbackDelay")
    result: dict[str, str | int] = {}
    for key in text_fields:
        if key not in decoded:
            continue
        text = decoded[key]
        if not isinstance(text, str):
            raise InvalidInput(f"BMX.Report {key} must be a string")
        result[key] = text
    for key in int32_fields:
        if key not in decoded:
            continue
        value = decoded[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not -(1 << 31) <= value < (1 << 31)
        ):
            raise InvalidInput(f"BMX.Report {key} must be int32")
        result[key] = value
    return result


async def parse_bmx_report(chunks: AsyncIterable[bytes]) -> dict[str, str | int]:
    """Validate the confirmed report body before any provider side effects."""
    raw = bytearray()
    async for chunk in chunks:
        if len(raw) + len(chunk) > 64 * 1024:
            raise PayloadTooLarge("report payload is too large")
        raw.extend(chunk)
    if raw.strip():
        try:
            decoded = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InvalidInput("invalid BMX.Report JSON") from exc
        if not isinstance(decoded, dict):
            raise InvalidInput("BMX.Report must be a JSON object")
    else:
        # Firmware messages are optional-field protobufs; the empty object is
        # valid and keeps compatibility with probes that send an empty body.
        decoded = {}
    return _validated_report_fields(decoded)


def _report_station(
    db: Session, device: Device | None, station_id: str, persist_projection: bool,
    private_station: Station | None, public_station: Callable[[Session, str], Station | None] | None,
) -> Station | None:
    if private_station is not None:
        # A private callback identifies an owned row, not a public provider
        # key. Neither a missing session nor stale text may cross namespaces.
        if (persist_projection or device is None or str(private_station.id) != station_id
                or not is_bridge_station(private_station) or private_station not in db):
            raise ValueError("AIRPLAY_PRIVATE_STATION_MISMATCH")
        return private_station
    elif public_station is not None:
        return public_station(db, station_id)
    else:
        # The private listener must never fall back to a public station lookup.
        raise ValueError("AIRPLAY_PRIVATE_STATION_MISMATCH")


def now_playing_payload(
    db: Session,
    device: Device | None,
    station_id: str,
    *,
    persist_projection: bool,
    private_station: Station | None,
    public_station: Callable[[Session, str], Station | None] | None = None,
    project_clock: _ClockProjection = clock_display_projection,
    remember_clock: Callable[[Session, str, str, str], None] = remember_clock_projection,
    read_interval: _Interval = provider_interval,
) -> dict[str, object]:
    """Build one mutable NowPlaying projection for GET and ReportResponse.

    Phase-12/13 research confirms that ``BMX.ReportResponse._embedded`` may
    carry ``bmx_nowplaying``.  Some 27.0.6 radios fetch the linked resource
    only once and consume subsequent live metadata through reporting, so both
    transports must expose the exact same projection.
    """

    # Firmware 27.0.6 has a 5 s lower scheduling branch, but the recovered
    # contract recommends supplying at least six seconds.  Sending exactly
    # five was accepted for the initial projection on real hardware yet did
    # not schedule a follow-up GET.  Six keeps us above the confirmed floor
    # without accelerating metadata traffic beyond the firmware policy.
    interval = read_interval(
        db, "bmx_metadata_interval_seconds", 6, minimum=5
    )
    metadata_row = (
        db.query(MetadataState)
        .filter(MetadataState.device_id == device.device_id)
        .one_or_none()
        if device is not None
        else None
    )
    station = _report_station(db, device, station_id, persist_projection, private_station, public_station)
    bridge_metadata = (bridge_display_metadata(db, device, station)
                       if device is not None and station is not None else None)
    credits = (dlna_credits(db, station.name, station.stream_url, station.stream_url_resolved)
               if station is not None and private_station is None else None)
    structured = credits if credits is not None else bridge_metadata
    # A late now-playing poll for a newly selected station must never expose
    # the previous selection's track/artist/album/artwork.
    current_metadata = (
        metadata_row
        if structured is None and metadata_row is not None and metadata_row.station_id == station_id
        else None
    )
    raw_track = (
        current_metadata.track
        if current_metadata is not None and current_metadata.track
        else station.name
        if station is not None
        else ""
    )
    displayed_artist = (current_metadata.artist or "") if current_metadata is not None else ""
    displayed_album = (current_metadata.album or "") if current_metadata is not None else ""
    if structured is not None:
        raw_track = structured.get("track") or (station.name if station is not None else "")
        displayed_artist = structured.get("artist") or ""
        displayed_album = structured.get("album") or ""
    display_configured = False
    display_has_song = bool(structured and structured.get("track"))
    custom_display = False
    native_display = False
    if device is not None and station is not None:
        display_preference = load_display_preference(db, device.device_id)
        display_configured = (display_preference.mode == "PATCH" or display_preference.needs_metadata
                              or has_display_preference(db, device.device_id))
        if display_configured:
            live_metadata: dict[str, object] = (
                dict(structured) if structured is not None else cached_metadata(db, station.stream_url)
            )
            custom_display = display_preference.mode == "CUSTOM"
            native_display = display_preference.mode == "PATCH"
            custom_clock = custom_display and "clock" in (display_preference.fields or ())
            clock_text = project_clock(
                MetadataSnapshot(), mode=ClockMetadataMode.MISSING_TITLE,
                timezone=clock_metadata_timezone(db),
            ) if custom_clock else ""
            fields = display_fields(display_preference, DLNA_HEADER if credits else station.name,
                                    live_metadata, clock_text=clock_text or "",
                                    allow_partial_track=structured is not None)
            raw_track, displayed_artist = fields["track"], fields["artist"]
            # These ICY observations do not establish an album field. Never
            # combine a new song with an old radio-echo album.
            displayed_album = (structured.get("album") or "") if structured is not None else ""
            display_has_song = display_preference.mode == "TRACK_ARTIST" and bool(
                live_metadata.get("track") and (structured is not None or live_metadata.get("artist")))
            if custom_clock:
                interval = max(interval, 60)
            if persist_projection and custom_display and current_metadata is not None:
                current_metadata.display_projection = raw_track or None
                db.flush()
    displayed_track = raw_track
    if device is not None:
        preference = load_clock_metadata_preference(db, device.device_id)
        if not (custom_display or native_display) and preference.enabled and preference.mode != ClockMetadataMode.OFF:
            displayed_track = project_clock(
                MetadataSnapshot(
                    # A station-name fallback stays visible when no song
                    # metadata exists; it is not stored as a real song title.
                    track=(raw_track if preference.mode == ClockMetadataMode.APPEND or display_has_song
                           else None if display_configured
                           else current_metadata.track if current_metadata is not None else None),
                    artist=displayed_artist,
                ),
                mode=preference.mode,
                timezone=clock_metadata_timezone(db),
            ) or ""
            # Reuse the existing metadata/reporting transport. No clock-only
            # task, selection, volume change or additional radio poll.
            interval = max(interval, preference.interval_seconds)
            if persist_projection and displayed_track != raw_track:
                remember_clock(db, device.device_id, station_id, displayed_track)
            if persist_projection and current_metadata is not None:
                current_metadata.display_projection = displayed_track or None
                db.flush()
    return {
        "track": display_text(displayed_track) if credits else displayed_track,
        "album": displayed_album,
        "artist": display_text(displayed_artist) if credits else displayed_artist,
        "askAgainAfter": interval,
        "imageUrl": "" if structured is not None else (
            current_metadata.artwork_url
            if current_metadata is not None and current_metadata.artwork_url
            else station.image_url
            if station is not None
            else ""
        ),
        "_links": {},
    }
