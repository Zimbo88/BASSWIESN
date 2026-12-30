"""Local listening history and separately consented, time-stamped track observations.

PlayHistory records sessions, not songs. Never label an entire historical session
with the current station metadata or treat a track observation as listening time.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from hashlib import sha256
import re
import secrets
from typing import Any, Literal, cast
import unicodedata
from xml.etree.ElementTree import Element
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine, delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session, load_only

from basswiesn.app.db.database import immediate_sqlite_engine
from basswiesn.app.models import Device, MetadataState, PlaybackHealthState, RuntimeState, Setting
from basswiesn.app.services.clock_metadata import clock_metadata_timezone, is_clock_projection_echo
from basswiesn.app.services.firmware_lab import player_selection, playback_reading, radio_item_name
from basswiesn.app.services.lab_listening import ListeningWindow, intervals
from basswiesn.app.repositories.runtime_state import store_archive
from basswiesn.app.services.lab_workbench import text
from basswiesn.app.services.listening_stats import aware
from basswiesn.app.services.metadata_engine import MetadataProvenance, MetadataSnapshot
from basswiesn.app.services.playback_identity import clean_station_name
from basswiesn.app.services.playback_restrictions import station_contract_from_location
from basswiesn.app.services.protected_devices import immediate_policy_reads, is_device_access_protected

Data = dict[str, Any]
Period = Literal["day", "week", "month", "all"]
RecordingAction = Literal["enable", "enable_passive", "disable", "clear"]
PAGE_SIZE = 25
MAX_TRACKS = 300
MAX_BYTES = 512 * 1024
MAX_ROWS = 20_000
WINDOW = 62 * 86400
PREFIX = "lab:diary:v1:"
RADIO_SOURCES = frozenset({"LOCAL_INTERNET_RADIO", "INTERNET_RADIO", "TUNEIN", "RADIO_BROWSER"})


class _Track(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    at: int = Field(ge=0)
    last: int = Field(ge=0)
    station: str = Field(max_length=128)
    source: str = Field(max_length=64)
    title: str = Field(max_length=128)
    artist: str = Field(max_length=128)
    album: str = Field(max_length=128)


class _Archive(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    consent_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    since: int | None = Field(default=None, ge=0)
    # Earlier consent covered explicit LAB measurements only. Never expand
    # that scope when loading a saved archive or an older browser client.
    passive_since: int | None = Field(default=None, ge=0)
    tracks: list[_Track] = Field(default_factory=list, max_length=MAX_TRACKS)


def _key(device_id: str) -> str:
    return PREFIX + sha256(device_id.encode()).hexdigest()


def _trim(archive: _Archive, cutoff: int) -> bool:
    remaining = [item for item in archive.tracks[:MAX_TRACKS] if item.last >= cutoff]
    changed = len(remaining) != len(archive.tracks)
    for item in remaining:
        if item.at < cutoff:
            # Only the last sighting remains evidence. The retention boundary
            # is not an observation and the older timestamp must age out too.
            item.at = item.last
            changed = True
    archive.tracks = remaining
    return changed


def expire(raw: str, now: int) -> str | None:
    """Keep consent independent of whether any current sightings remain."""
    if len(raw.encode()) > MAX_BYTES:
        return None
    archive = _Archive.model_validate_json(raw)
    if not _trim(archive, now - WINDOW):
        return None
    return archive.model_dump_json(exclude_none=True)


def _fold(value: str) -> str:
    return unicodedata.normalize("NFC", value.strip()).casefold()


def _safe(value: object, limit: int = 128) -> str:
    if not isinstance(value, str) or not value:
        return ""
    return text(value, limit)


def _source(value: object) -> str:
    label = _safe(value, 64)
    return label if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]*", label) else ""


def _labels(names: dict[str, str]) -> dict[str, str]:
    # Assign labels before filtering, so the same room keeps its number even
    # when only one station matches. Reserve real names such as "Desk · 1".
    counts = Counter(map(_fold, names.values()))
    reserved = set(counts)
    serial: Counter[str] = Counter()
    result = {}
    for identity, name in names.items():
        group = _fold(name)
        candidate = name
        if counts[group] > 1:
            while _fold(candidate) in reserved:
                serial[group] += 1
                candidate = f"{name} · {serial[group]}"
            reserved.add(_fold(candidate))
        result[identity] = candidate
    return result


def _rooms(db: Session, requested: str, *, reporting: bool = False) -> dict[str, str]:
    stmt = select(Device.device_id, Device.name, Device.model, Device.ip_address).order_by(Device.id)
    if requested and not reporting:
        stmt = stmt.where(Device.device_id == requested)
    rows = db.execute(stmt.limit(65)).all()
    if len(rows) > 64:
        if requested and reporting:
            return _rooms(db, requested)
        raise ValueError("DIARY_SELECT_ROOM")
    names = {identity: _safe(name) or _safe(model) or "—" for identity, name, model, address in rows
             if identity and not is_device_access_protected(address, identity)}
    if requested and requested not in names:
        raise ValueError("DIARY_ROOM_UNAVAILABLE")
    if reporting:
        names = _labels(names)
    return {requested: names[requested]} if requested else names


def _consent_revision(device_id: str, room: str, archive: _Archive | None) -> str:
    # Track arrivals must not invalidate an open consent panel. A second
    # opt-in, even within the same second, is a different authorization.
    # Bind the room label shown in the panel too: a moved or renamed radio
    # may keep its hardware ID but no longer be the intended room.
    scope = "invalid" if archive is None else f"{archive.consent_id}:{archive.since}:{archive.passive_since}"
    return sha256(f"{_key(device_id)}:{scope}:{room}".encode()).hexdigest()


def _decode(raw: str | None) -> _Archive:
    if raw is None:
        return _Archive()
    if len(raw.encode()) > MAX_BYTES:
        raise ValueError("DIARY_ARCHIVE_INVALID")
    try:
        return _Archive.model_validate_json(raw)
    except ValidationError:
        raise ValueError("DIARY_ARCHIVE_INVALID") from None


def _read(db: Session, device_id: str) -> tuple[str | None, _Archive]:
    raw = db.scalar(select(RuntimeState.value).where(RuntimeState.key == _key(device_id)))
    return raw, _decode(raw)


def _write(db: Session, device_id: str, prior: str | None, archive: _Archive, now: datetime) -> bool:
    _trim(archive, int(now.timestamp()) - WINDOW)
    packed = archive.model_dump_json(exclude_none=True)
    if len(packed.encode()) > MAX_BYTES:
        # Bound actual UTF-8 bytes as well as item count; drop oldest observations only.
        archive.tracks = archive.tracks[:MAX_TRACKS // 2]
        packed = archive.model_dump_json(exclude_none=True)
    if len(packed.encode()) > MAX_BYTES:
        raise ValueError("DIARY_ARCHIVE_INVALID")
    return store_archive(db, device_id, key=_key(device_id), prior=prior, value=packed, now=now)


def recording(db: Session, device_id: str, action: RecordingAction, now: datetime,
              consent_revision: str | None = None) -> None:
    """Local configuration only; caller owns the transaction."""
    if not device_id:
        raise ValueError("DIARY_ROOM_UNAVAILABLE")
    reporting = consent_revision is not None
    room = _rooms(db, device_id, reporting=reporting)[device_id]

    def verify_target() -> None:
        # A concurrent rename can commit after the initial SELECT. Check
        # the displayed label again while holding the SQLite writer slot;
        # the route rolls back the entire change on a mismatch.
        if (db.scalar(select(Setting.value).where(Setting.key == "ui_mode")) != "lab"
                or _rooms(db, device_id, reporting=reporting)[device_id] != room):
            raise ValueError("DIARY_CHANGED")

    prior = db.scalar(select(RuntimeState.value).where(RuntimeState.key == _key(device_id)))
    try:
        archive = _decode(prior)
    except ValueError:
        if action != "clear":
            raise
        archive = None
    if consent_revision is not None and consent_revision != _consent_revision(device_id, room, archive):
        raise ValueError("DIARY_CHANGED")
    if action == "clear":
        if prior is not None:
            deleted = db.execute(delete(RuntimeState).where(
                RuntimeState.key == _key(device_id), RuntimeState.value == prior,
            ).execution_options(synchronize_session=False))
            if cast(CursorResult[Any], deleted).rowcount != 1:
                raise ValueError("DIARY_CHANGED")
            verify_target()
        return
    if archive is None:
        raise ValueError("DIARY_ARCHIVE_INVALID")
    if action == "enable_passive" and archive.passive_since is None:
        if archive.since is None:
            raise ValueError("DIARY_NOT_ENABLED")
        archive.passive_since = int(now.timestamp())
    elif action == "enable" and (archive.since is None or archive.passive_since is not None):
        archive.since = int(now.timestamp())
        archive.passive_since = None
    elif action == "disable" and archive.since is not None:
        archive.since = None
        archive.passive_since = None
    else:
        return
    archive.consent_id = secrets.token_hex(16)
    if not _write(db, device_id, prior, archive, now):
        raise ValueError("DIARY_CHANGED")
    verify_target()


def _track(observation: Data, current: int) -> _Track | None:
    at = observation.get("observed_at")
    if type(at) is not int or not 0 <= current - at <= 60 or observation.get("playing") is not True:
        return None
    title = _safe(observation.get("title"))
    station = _safe(observation.get("station"))
    if not title or _fold(title) == _fold(station) or re.fullmatch(r"\d{1,2}:\d{2}", title):
        return None
    return _Track(at=at, last=at, station=station, source=_source(observation.get("source")),
                  title=title, artist=_safe(observation.get("artist")), album=_safe(observation.get("album")))


def _track_fields(node: Element) -> dict[str, str] | None:
    """A display can show partial or ambiguous metadata; an archive entry cannot."""
    if playback_reading(node).values.get("isAdvertisement"):
        return None
    fields: dict[str, str] = {}
    for child in node:
        tag = child.tag.rsplit("}", 1)[-1].casefold()
        if tag not in {"track", "title", "artist", "album", "stationname"}:
            continue
        tag = "track" if tag == "title" else tag
        if tag in fields or len(child):
            return None
        fields[tag] = (child.text or "").strip()
    names = node.findall("ContentItem/itemName")
    if not fields.get("track") or len(names) > 1 or (names and len(names[0])):
        return None
    fields["station"] = fields.get("stationname") or radio_item_name(node) or ""
    return fields


def _matches_readback(db: Session, device_id: str, xml: str, observation: Data) -> bool:
    selection, node = player_selection(xml, device_id)
    if (selection.source != observation.get("source") or selection.play_status != "PLAY_STATE"
            or selection.source in {"STANDBY", "INVALID_SOURCE"}):
        return False
    fields = _track_fields(node)
    if not fields or any(
        " ".join(fields.get(key, "").split()) != (observation.get(label) or "")
        for key, label in (("track", "title"), ("artist", "artist"), ("album", "album"), ("station", "station"))
    ):
        return False
    if selection.source == "LOCAL_INTERNET_RADIO":
        # Match the monitor's station contract. A time suffix on its own
        # is not evidence that the radio is echoing our display clock.
        station_id = station_contract_from_location(selection.location)
        if is_clock_projection_echo(db, device_id, station_id, fields["track"]):
            return False
    return True


def record_observation(
    db: Session, device_id: str, *, observation: Data | None = None, now: datetime | None = None,
    passive: bool = False, xml: str | None = None,
) -> bool:
    """Accept an identity-verified LAB readback only. No polling, network or commit here."""
    if not device_id or not observation or observation.get("device_id", device_id) != device_id:
        return False
    if db.scalar(select(Setting.value).where(Setting.key == "ui_mode")) != "lab":
        return False
    now = aware(now or datetime.now(UTC))
    item = _track(observation, int(now.timestamp()))
    if item is None:
        return False
    try:
        prior, archive = _read(db, device_id)
        if prior is None or archive.since is None or item.at < archive.since:
            return False
        if passive and (archive.passive_since is None or item.at <= archive.passive_since):
            return False
        _rooms(db, device_id)
        if xml is not None and not _matches_readback(db, device_id, xml, observation):
            return False
    except ValueError:
        return False
    if archive.tracks:
        latest = archive.tracks[0]
        if item.at <= latest.last:
            return False
        if (item.at - latest.last <= 90 and all(
            getattr(latest, name) == getattr(item, name) for name in ("source", "station", "title", "artist", "album")
        )):
            # Coalesce repeated readbacks. Never turn this span into a song duration.
            # Even a short gap can cross local midnight. Keep both real
            # endpoints instead of rounding the last sighting down.
            latest.last = item.at
            _write(db, device_id, prior, archive, now)
            return False
    archive.tracks.insert(0, item)
    return _write(db, device_id, prior, archive, now)


def record_heartbeat(
    owner: Session, device_id: str, *, xml: str, observed_at: datetime, station_id: str | None,
    snapshot: MetadataSnapshot,
) -> None:
    """Best-effort copy of confirmed observations only. Never use the poll transaction."""
    now = datetime.now(UTC)
    if (not isinstance(snapshot, MetadataSnapshot) or not snapshot.track or snapshot.stale
            or snapshot.provenance != MetadataProvenance.RADIO or snapshot.updated_at != observed_at
            or snapshot.station_id != station_id or not 0 <= (now - observed_at).total_seconds() <= 60):
        return
    engine = owner.get_bind()
    if not isinstance(engine, Engine) or engine.dialect.name != "sqlite":
        return
    # No wait for somebody else's DB transaction. A lost diary sample is
    # preferable to delaying a radio, reviving a cleared log or a stale write.
    with immediate_policy_reads(), Session(immediate_sqlite_engine(engine, readonly=False)) as db:
        if db.scalar(select(Setting.value).where(Setting.key == "ui_mode")) != "lab":
            return
        # A manual-only or disabled archive should not even reserve a writer
        # slot. Consent is checked again inside the isolated transaction.
        _, consent = _read(db, device_id)
        if consent.passive_since is None or int(observed_at.timestamp()) <= consent.passive_since:
            return
        selection, node = player_selection(xml, device_id)
        if (selection.source != snapshot.source or selection.play_status != "PLAY_STATE"
                or selection.source in {"STANDBY", "INVALID_SOURCE"}):
            return
        # Published metadata can be coalesced or carry values from the previous
        # track. Never fill gaps using cached station, artist or album data.
        fields = _track_fields(node)
        if not fields or any(
            fields.get(key, "") != (value or "") for key, value in (
                ("track", snapshot.track), ("artist", snapshot.artist),
                ("album", snapshot.album), ("stationname", snapshot.station_name),
            )
        ):
            return
        station = fields["station"]
        if selection.source == "LOCAL_INTERNET_RADIO" and not (station and station_id):
            return
        db.rollback()
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        # Also exclude a concurrent stop, fallback-only keepalive commit, or
        # stalled playback despite a syntactically valid PLAY_STATE response.
        if not db.scalar(select(PlaybackHealthState.id).where(
            PlaybackHealthState.device_id == device_id, PlaybackHealthState.state == "PLAYING",
            PlaybackHealthState.source_valid.is_(True), PlaybackHealthState.observed_at == observed_at,
        )):
            return
        record_observation(db, device_id, now=now, passive=True, observation={
            "device_id": device_id, "playing": True, "observed_at": int(observed_at.timestamp()),
            "source": selection.source, "title": fields["track"], "station": station,
            "artist": fields.get("artist"), "album": fields.get("album"),
        })
        db.commit()


def _window(now: datetime, zone: ZoneInfo, period: Period, offset: int) -> list[int]:
    today = now.astimezone(zone).date()
    cutoff = int(now.timestamp()) - WINDOW
    if period == "day":
        first = today - timedelta(days=offset)
        days = 1
    elif period == "week":
        first = today - timedelta(days=today.weekday() + 7 * offset)
        days = 7
    elif period == "month":
        first = today.replace(day=1)
        for _ in range(offset):
            first = (first - timedelta(days=1)).replace(day=1)
        days = ((first + timedelta(days=32)).replace(day=1) - first).days
    elif period == "all" and not offset:
        first = datetime.fromtimestamp(cutoff, zone).date()
        days = (today - first).days + 1
    else:
        raise ValueError("DIARY_PERIOD")
    bounds = [int(datetime.combine(first + timedelta(days=i), time.min, tzinfo=zone).timestamp())
              for i in range(days + 1)]
    if bounds[-1] <= cutoff:
        raise ValueError("DIARY_PERIOD")
    if period == "day":
        bounds = [*range(bounds[0], bounds[-1], 3600), bounds[-1]]
    return [max(cutoff, bounds[0]), *(at for at in bounds[1:] if at > cutoff)]


def _align(points: list[Data], windows: list[tuple[int, int, int, str, str]]) -> None:
    """Same room only. Require one matching interval, not merely the nearest start."""
    windows.sort()
    starts = [w[0] for w in windows]
    ends = sorted(w[1] for w in windows)
    for point in points:
        if point["kind"] != "track" or not point["station"] or not point["source"]:
            continue
        first, last = point["first_seen"], point["last_seen"]
        # Half-open sessions: a sample at the exact end does not match.
        n = bisect_right(starts, last)
        if n - bisect_right(ends, first) != 1:
            continue
        # Use the original windows for ambiguity, the displayed (clipped)
        # interval for the actual association and its visible end timestamp.
        begin, _, finish, station, source = windows[n - 1]
        if (begin <= first and last < finish and source == point["source"]
                and _fold(station) == _fold(point["station"])):
            point["session_started"] = begin
            point["session_ended"] = finish


def _sources(
    db: Session, rooms: dict[str, str],
) -> Iterator[tuple[str, str, str | None, MetadataState | None]]:
    # Only use the already approved identities. Bound each read to eight
    # archives: a full 64-room report must not retain 32 MiB of raw JSON.
    identities = list(rooms)
    for pos in range(0, len(identities), 8):
        batch = identities[pos:pos + 8]
        archives = {key: value for key, value in db.execute(
            select(RuntimeState.key, RuntimeState.value).where(
                RuntimeState.key.in_([_key(identity) for identity in batch])
            )
        )}
        snapshots = {row.device_id: row for row in db.scalars(
            select(MetadataState).where(MetadataState.device_id.in_(batch)).options(load_only(
                MetadataState.device_id, MetadataState.track, MetadataState.station_name, MetadataState.source,
                MetadataState.artist, MetadataState.album, MetadataState.updated_at,
                MetadataState.provenance, MetadataState.stale,
            ))
        )}
        for identity in batch:
            yield identity, rooms[identity], archives.pop(_key(identity), None), snapshots.get(identity)


def _tracks(
    meta: MetadataState | None, room: str, archive: _Archive, now: datetime, start: int, end: int,
) -> Iterator[Data]:
    # MetadataState is ONE mutable snapshot. Do not copy it into history on
    # a page view, or infer how long a particular song was playing.
    current = int(now.timestamp())
    if (meta and meta.updated_at and not meta.stale and meta.track
            and meta.provenance in {"PROVIDER", "RADIO", "STREAM"}):
        at = int(aware(meta.updated_at).timestamp())
        if (start <= at < end and 0 <= current - at <= 300 and not any(
            item.at <= at <= item.last + 90 and item.title == _safe(meta.track)
            and item.station == _safe(meta.station_name) for item in archive.tracks
        )):
            yield {"kind": "snapshot", "radio": room, "station": _safe(meta.station_name),
                   "source": _source(meta.source), "title": _safe(meta.track), "artist": _safe(meta.artist),
                   "album": _safe(meta.album), "metadata_at": at}
    seen: set[int] = set()
    for item in archive.tracks:
        # Only the endpoints are retained. Never manufacture an observation
        # at a period boundary or infer continuous play between the two.
        if item.last < item.at or item.last > current or not _safe(item.title):
            continue
        visible = [at for at in (item.at, item.last) if start <= at < end]
        if not visible or any(at in seen for at in visible):
            continue
        seen.update(visible)
        yield {"kind": "track", "radio": room, "station": _safe(item.station), "source": _source(item.source),
               "title": _safe(item.title), "artist": _safe(item.artist), "album": _safe(item.album),
               "metadata_at": visible[-1], "first_seen": item.at if item.at >= current - WINDOW else item.last,
               "last_seen": item.last}


def _track_stats(entries: list[Data]) -> Data:
    # One coalesced entry per radio, not an extra vote per poll or snapshot.
    artists: Counter[str] = Counter()
    tracks: Counter[tuple[str, str]] = Counter()
    artist_names: dict[str, str] = {}
    titles: dict[str, str] = {}
    for entry in entries:
        if entry["kind"] != "track":
            continue
        artist, title = _fold(entry["artist"]), _fold(entry["title"])
        artist_names.setdefault(artist, entry["artist"])
        titles.setdefault(title, entry["title"])
        tracks[title, artist] += 1
        if artist:
            artists[artist] += 1
    return {
        "track_observations": tracks.total(),
        "by_artist": [{"name": artist_names[key], "count": n} for key, n in artists.most_common(12)],
        "by_title": [{"name": titles[key], "artist": artist_names[artist], "count": n}
                     for (key, artist), n in tracks.most_common(12)],
    }


def _concurrency(changes: Counter[int]) -> dict[str, int]:
    """Count each elapsed second once, even during three-way overlaps."""
    previous = active = unique = overlap = peak = 0
    for at in sorted(changes):
        # All starts and stops at this instant share one delta. Adjacent
        # half-open sessions never create a momentary extra radio.
        if active:
            unique += at - previous
        if active >= 2:
            overlap += at - previous
        active += changes[at]
        peak = max(peak, active)
        previous = at
    return {"unique_seconds": unique, "overlap_seconds": overlap, "peak_radios": peak}


class _DiarySummary:
    """Aggregate every matching interval, materialise only possible page rows."""

    def __init__(self, bounds: list[int], end: int, page: int, station: str, search: str, fleet: bool) -> None:
        self.bounds = bounds
        self.timeline = [{"at": at, "seconds": 0} for at in bounds[:-1] if at <= end]
        self.station = station
        self.needle = _fold(search)
        self.page_limit = (page + 1) * PAGE_SIZE
        self.fleet = fleet
        self.count = self.seconds = 0
        self.entries: list[Data] = []
        self.stations: set[str] = set()
        self.by_room: Counter[str] = Counter()
        self.by_station: Counter[str] = Counter()
        self.by_source: Counter[str] = Counter()
        self.changes: Counter[int] = Counter()
        self.station_history: dict[str, Data] = {}

    def _matches(self, room: str, station: str, source: str, *metadata: str) -> bool:
        # Offer every station in the dropdown, even under an active filter.
        if station:
            self.stations.add(station)
        if self.station and station != self.station:
            return False
        return not self.needle or any(self.needle in _fold(label) for label in (room, station, source, *metadata))

    def _count_row(self) -> None:
        self.count += 1
        if self.count > MAX_ROWS:
            raise ValueError("DIARY_NARROW")

    def _excerpt(self, name: str, source: str) -> Data | None:
        # Offline is evidence about monitoring the room, not a station outage.
        if not name or source.upper() not in RADIO_SOURCES:
            return None
        return self.station_history.setdefault(_fold(name), {
            "name": name, "sessions": 0, "seconds": 0, "longest_seconds": 0, "offline_ends": 0,
        })

    def _elapsed(self, left: int, right: int) -> None:
        if self.fleet:
            # intervals() already clips sessions to the next start on this
            # device. Count radios, not labels, across local timeline bins.
            self.changes[left] += 1
            self.changes[right] -= 1
        index = bisect_right(self.bounds, left) - 1
        while left < right:
            until = min(right, self.bounds[index + 1])
            self.timeline[index]["seconds"] += until - left
            index += 1
            left = until

    def _listen(self, station: str, source: str, seconds: int, reason: str, excerpt: Data | None) -> None:
        if station:
            self.by_station[station] += seconds
        if source:
            self.by_source[source] += seconds
        if excerpt is not None:
            excerpt["sessions"] += 1
            excerpt["seconds"] += seconds
            excerpt["longest_seconds"] = max(excerpt["longest_seconds"], seconds)
            excerpt["offline_ends"] += int(reason == "offline")

    def add_room(self, room: str, rows: Iterator[ListeningWindow], points: list[Data]) -> None:
        # Cache only within this room. Never keep listening labels between requests.
        @lru_cache(maxsize=128)
        def label(display: str, name: str) -> str:
            return _safe(clean_station_name(display) or clean_station_name(name))

        source_label = lru_cache(maxsize=32)(_source)
        matches = lru_cache(maxsize=128)(self._matches)
        excerpt = lru_cache(maxsize=128)(self._excerpt)
        windows: list[tuple[int, int, int, str, str]] = []
        align = any(p["kind"] == "track" and p["station"] and p["source"] for p in points)
        remaining = self.page_limit
        elapsed = 0
        for begin, finish, raw_end, display, name, raw_source, reason in rows:
            station = label(display, name)
            source = source_label(raw_source)
            if align:
                # Include filtered and superseded intervals: overlap still
                # makes a track association ambiguous outside the visible page.
                windows.append((begin, raw_end, finish, station, source))
            if begin >= finish or not matches(room, station, source):
                continue
            self._count_row()
            seconds = finish - begin
            elapsed += seconds
            self._elapsed(begin, finish)
            self._listen(station, source, seconds, reason, excerpt(station, source))
            # Each room arrives newest first. Even before merging other
            # rooms and tracks, any later match is already past this page.
            if remaining > 0:
                remaining -= 1
                self.entries.append({"kind": "session", "radio": room, "station": station, "source": source,
                                     "started": begin, "ended": finish, "seconds": seconds})
        self.seconds += elapsed
        if elapsed:
            self.by_room[room] += elapsed
        if windows:
            _align(points, windows)
        self._add_points(room, points)

    def _add_points(self, room: str, points: list[Data]) -> None:
        for point in points:
            if self._matches(room, point["station"], point["source"], point["title"], point["artist"], point["album"]):
                self._count_row()
                self.entries.append(point)

    def totals(self) -> Data:
        counts = {"radio": self.by_room, "station": self.by_station, "source": self.by_source}
        return {
            "station_history": sorted(self.station_history.values(), key=lambda row: (
                -row["offline_ends"], -row["seconds"], _fold(row["name"]),
            ))[:12],
            **({"concurrency": _concurrency(self.changes)} if self.changes else {}),
            **_track_stats(self.entries),
            **{"by_" + field: [{"name": k, "seconds": n} for k, n in rows.most_common(12)]
               for field, rows in counts.items()},
        }


def report(db: Session, *, now: datetime, device_id: str = "", period: Period = "day", offset: int = 0,
           page: int = 0, search: str = "", station: str = "") -> Data:
    now = aware(now)
    zone = clock_metadata_timezone(db)
    bounds = _window(now, zone, period, offset)
    start, end = bounds[0], min(bounds[-1], int(now.timestamp()))
    summary = _DiarySummary(bounds, end, page, station, search, not device_id)
    recorded = False
    passive = False
    corrupted = False
    revision = None
    rooms = _rooms(db, device_id, reporting=True)
    for identity, room, raw, meta in _sources(db, rooms):
        try:
            archive = _decode(raw)
        except ValueError:
            corrupted = True
            archive = _Archive()
        if device_id:
            revision = _consent_revision(identity, room, None if corrupted else archive)
            recorded = archive.since is not None
            passive = recorded and archive.passive_since is not None
        points = list(_tracks(meta, room, archive, now, start, min(bounds[-1], int(now.timestamp()) + 1)))
        rows = intervals(db, identity, start=start, end=end, now=now, limit=MAX_ROWS, visible_ends_only=True)
        summary.add_room(room, rows, points)
    entries = summary.entries
    entries.sort(key=lambda item: int(item["started"] if "started" in item else item["metadata_at"]), reverse=True)
    page = min(page, max(0, summary.count - 1) // PAGE_SIZE)
    return {
        "origin": "PLAY_HISTORY", "timezone": zone.key, "start": start, "end": end,
        "period": period, "offset": offset, "generated_at": int(now.timestamp()), "estimated": True,
        "audible_output_verified": False, "count": summary.count, "seconds": summary.seconds,
        "can_go_back": period != "all" and bounds[0] > int(now.timestamp()) - WINDOW,
        "page": page, "page_size": PAGE_SIZE, "entries": entries[page * PAGE_SIZE:(page + 1) * PAGE_SIZE],
        "timeline": summary.timeline, "stations": sorted(summary.stations, key=lambda s: (_fold(s), s))[:200],
        "recording": recorded,
        "archive_invalid": corrupted, "track_limit": MAX_TRACKS, "passive": passive,
        "consent_revision": revision, "room_label": rooms.get(device_id),
        **summary.totals(),
    }
