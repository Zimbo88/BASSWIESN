"""Resolve imported DLNA callbacks locally for playback, recovery and display."""

from __future__ import annotations

import hashlib
import json
import re

from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.db.settings import find_setting
from basswiesn.app.models import Device, Station
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.services.dlna_formats import INSPECT, ITEM_PREFIX, PREFERENCE, AudioProperties
from basswiesn.app.services.orion import _orion_base_url
from basswiesn.app.services.dlna_experimental import library_enabled, mode_problem

SERVER_PREFIX = "dlna_server:"
HEADER = "DLNA"
# These exact combinations stopped after a successful media GET on a
# SoundTouch 30. A valid header is not evidence that the radio can decode it.
# Do not extrapolate to other rates, other builds or 24-bit ALAC.
_FAILED_PROFILES = {
    ("SoundTouch 30", "27.0.6.46330.5043500", fmt, AudioProperties(codec, rate, 2, 24).signature())
    for fmt, codec, rates in (("flac", "flac", (44100, 48000, 88200)), ("wav", "pcm", (44100, 48000)))
    for rate in rates
}
_CALLBACK = re.compile(r"/dlna/audio/([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})/([a-f0-9]{64})\Z")


def is_dlna_callback(*urls: object) -> bool:
    """Veto live-only work even for a stale import, never grant access by URL."""
    return any(isinstance(url, str) and _CALLBACK.search(url) for url in urls)


def track_key(udn: str, object_id: str, title: str, artist: str, album: str) -> str:
    fields = [udn, object_id, title, artist, album]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def display_text(text: str) -> str:
    # The native renderer bounds each field in bytes, not code points.
    return " ".join(text.split()).encode()[:512].decode("utf-8", "ignore")


def _origin(db: Session) -> str:
    try:
        return _orion_base_url(db)
    except ValueError:
        # Legacy imports still need protection against reclassification if
        # the configured listener disappeared. Never infer it from a station.
        return ""


def _binding(
    db: Session, match: re.Match[str], origin: str,
) -> tuple[Station | None, dict[str, object]] | None:
    server_id, token = match.groups()
    item = find_setting(db, ITEM_PREFIX + server_id + ":" + token)
    if item is None:
        return None
    try:
        record = json.loads(item.value)
        if not isinstance(record, dict):
            return None
        object_id, fmt = record.get("object_id"), record.get("format")
        if not (isinstance(object_id, str) and object_id and hashlib.sha256(object_id.encode()).hexdigest() == token
                and isinstance(fmt, str) and fmt in PREFERENCE):
            return None
        previous = record.get("station_id")
        if "station_id" in record and type(previous) is not int:
            return None
        row = CatalogRepository(db).dlna_import_target(
            origin, match.group(), prior_format=fmt, station_id=previous,
        )
        # A moved custom port can leave a valid ticket but no trusted
        # listener. The recorded ID can then block a start, never permit it.
        return row, record
    except (ValueError, TypeError, RecursionError):
        return None


def managed_dlna_track(db: Session, station: Station) -> bool:
    """An offline library is still a file source, not a radio stream to probe."""
    match = _CALLBACK.search(station.stream_url)
    binding = _binding(db, match, _origin(db)) if match else None
    return binding is not None and binding[0] is station


def _access_problem(db: Session) -> str | None:
    if not library_enabled(db, default=get_settings().experimental_dlna):
        return "DLNA_DISABLED"
    return mode_problem(db, playback=True)


def _saved_credits(db: Session, server_id: str, record: dict[str, object]) -> dict[str, str] | None:
    """None means invalid. An empty dict is a legacy import without structured tags."""
    server = find_setting(db, SERVER_PREFIX + server_id)
    if server is None:
        return None
    try:
        saved = json.loads(server.value)
        if not isinstance(saved, dict):
            return None
        udn, address = saved.get("udn"), saved.get("description_url")
        if not (isinstance(udn, str) and udn and isinstance(address, str) and address):
            return None
        fingerprint = record.get("track_key")
        if "track_key" in record and not (isinstance(fingerprint, str) and re.fullmatch(r"[a-f0-9]{64}", fingerprint)):
            return None
        if not record.keys() & {"title", "artist", "album"}:
            return {}
        object_id = record.get("object_id")
        title, artist, album = record.get("title"), record.get("artist"), record.get("album")
        if not (isinstance(object_id, str) and type(record.get("station_id")) is int
                and isinstance(title, str) and title and isinstance(artist, str) and isinstance(album, str)
                and max(map(len, (udn, object_id, title, artist, album))) <= 1024
                and track_key(udn, object_id, title, artist, album) == fingerprint):
            return None
        return {"track": display_text(title), "artist": display_text(artist), "album": display_text(album)}
    except (ValueError, TypeError, RecursionError):
        return None


def dlna_start_problem(db: Session, station: Station, device: Device) -> str | None:
    """Fail before a radio wakes up for a relay that is already known to be unavailable."""
    url = station.stream_url
    resolved = station.stream_url_resolved or url
    if "/dlna/audio/" not in url and "/dlna/audio/" not in resolved:
        return None
    origin = _origin(db)
    match = _CALLBACK.search(url)
    binding = _binding(db, match, origin) if match else None
    tracked = binding is not None and station.id is not None and binding[1].get("station_id") == station.id
    if not (url.startswith(origin + "/dlna/audio/") or resolved.startswith(origin + "/dlna/audio/")
            or tracked or (binding and binding[0] is station)):
        # A similarly named route on an unrelated media server is not ours.
        return None
    problem = _access_problem(db)
    if problem:
        return problem
    if (not origin or not match or not binding or binding[0] is not station
            or url != origin + match.group() or url != resolved):
        return "DLNA_REIMPORT_REQUIRED"
    record = binding[1]
    profile = record.get("profile")
    if record["format"] in INSPECT and not (isinstance(profile, str) and profile):
        return "DLNA_REIMPORT_REQUIRED"
    if _saved_credits(db, match.group(1), record) is None:
        return "DLNA_REIMPORT_REQUIRED"
    # Use the stored target and the inspected import, never browser-supplied
    # model names, DIDL bitrate declarations, or a filename suffix.
    build = (device.firmware or "").strip().partition(" ")[0]
    if isinstance(profile, str) and (device.model, build, station.stream_format, profile) in _FAILED_PROFILES:
        return "DLNA_AUDIO_PROFILE_UNAVAILABLE"
    return None


def dlna_credits(db: Session, name: str, url: str, resolved: str | None) -> dict[str, str] | None:
    """Read verified DIDL metadata; never guess where an artist's name ends."""
    match = _CALLBACK.search(url)
    if not match or (resolved and resolved != url) or _access_problem(db):
        return None
    origin = _origin(db)
    if not origin or url != origin + match.group():
        return None
    binding = _binding(db, match, origin)
    if not binding or binding[0] is None or binding[0].stream_url != url or binding[0].name != name:
        return None
    return _saved_credits(db, match.group(1), binding[1]) or None
