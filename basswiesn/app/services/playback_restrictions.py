"""Map explicit station identities to recorded provider timeouts, never commands."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from sqlalchemy.orm import Session

from basswiesn.app.models import MetadataState, RestrictionState, Station
from basswiesn.app.services.orion import StationDescriptor, decode_orion_data, station_contract_key
from basswiesn.app.services.provider_health_observation import _as_utc


def _station_contract_from_db_id(db: Session, value: Any) -> str | None:
    # A missing, boolean or malformed ID must not turn into a station name
    # or hit a neighbouring integer row by conversion (True, 1.5 -> 1).
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value or len(value) > 512:
            return None
    try:
        station_id = int(value)
    except ValueError:
        return str(value)
    if not 0 < station_id <= 2**63 - 1:
        return None
    station = db.query(Station).filter(Station.id == station_id).one_or_none()
    if station is None:
        return None
    return station_contract_key(
        StationDescriptor(
            station.name,
            station.stream_url,
            station.image_url,
            station.provider_station_id,
            stream_url_resolved=station.stream_url_resolved,
            stream_format=station.stream_format,
            stream_mime=station.stream_mime,
            compatibility_warning=station.compatibility_warning,
        )
    )


def station_contract_from_location(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    marker = "/station/"
    if marker in parsed.path and (
        "/now-playing/" in parsed.path or "/reporting/" in parsed.path
    ):
        return unquote(parsed.path.rsplit(marker, 1)[-1]).strip() or None
    encoded = parse_qs(parsed.query).get("data", [""])[0]
    if not encoded:
        return None
    try:
        decoded = decode_orion_data(encoded)
    except Exception:
        return None
    if not isinstance(decoded, dict):
        return None
    return station_contract_key(
        StationDescriptor(
            name=str(decoded.get("name") or "Custom Station"),
            stream_url=str(decoded.get("streamUrl") or ""),
            image_url=str(decoded.get("imageUrl") or ""),
            tunein_id=str(decoded.get("tuneinId") or ""),
            stream_url_resolved=str(decoded.get("streamUrlResolved") or ""),
            stream_format=str(decoded.get("streamFormat") or ""),
            stream_mime=str(decoded.get("streamMime") or ""),
            compatibility_warning=str(decoded.get("compatibilityWarning") or ""),
        )
    )


def restriction_selection_identities(
    db: Session,
    device_id: str,
    runtime: dict[str, Any],
    stored: dict[str, Any],
) -> list[tuple[str, str]]:
    """Return ordered, explicit station identities for this readback."""

    candidates: list[tuple[str, str | None]] = []
    pending = stored.get("playback_pending")
    if isinstance(pending, dict):
        candidates.append(
            ("playback_pending.station_id", _station_contract_from_db_id(db, pending.get("station_id")))
        )
    selected = runtime.get("selected_content_item")
    if isinstance(selected, dict):
        candidates.append(
            ("radio_content_item.location", station_contract_from_location(selected.get("location")))
        )
    metadata = (
        db.query(MetadataState)
        .filter(MetadataState.device_id == device_id)
        .one_or_none()
    )
    if metadata is not None:
        candidates.append(("metadata.station_id", str(metadata.station_id or "").strip() or None))
    candidates.append(
        (
            "runtime.current_station_id",
            str(stored.get("current_station_id") or "").strip() or None,
        )
    )

    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for origin, candidate in candidates:
        normalized = str(candidate or "").strip()
        if not normalized or normalized.casefold() in seen:
            continue
        seen.add(normalized.casefold())
        result.append((origin, normalized))
    return result


def restriction_observation(
    db: Session,
    device_id: str,
    source: str,
    now: datetime,
    *,
    selection_identities: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Return current persisted restriction evidence without inventing a timeout.

    Selection-scoped provider rows are matched only through an explicit
    station identity.  A legacy unscoped row may still match the source, but
    row count is never used as an identity guess.  This helper never turns the
    timeout into a playback-control action.
    """

    rows = (
        db.query(RestrictionState)
        .filter(RestrictionState.device_id == device_id)
        .order_by(RestrictionState.received_at.desc(), RestrictionState.updated_at.desc(), RestrictionState.id.desc())
        .all()
    )
    source_key = str(source or "").strip().upper()
    # The DB enforces case-sensitive uniqueness but the radio match is
    # case-insensitive. Preserve the newest observation in each bucket.
    normalized_rows: dict[str, RestrictionState] = {}
    for candidate in rows:
        normalized_rows.setdefault(str(candidate.source_key or "").strip().casefold(), candidate)
    row = None
    identity_origin = None
    identity_value = None
    for origin, selection_id in selection_identities or []:
        scoped = f"{source_key}:{selection_id}".casefold()
        if scoped in normalized_rows:
            row = normalized_rows[scoped]
            identity_origin = origin
            identity_value = selection_id
            break
    if row is None:
        row = normalized_rows.get(source_key.casefold())
        if row is not None:
            identity_origin = "legacy_unscoped_source"
    if row is None:
        return {
            "state": "UNKNOWN",
            "inactivity_timeout_s": None,
            "effective_until": None,
            "origin": "ABSENT",
            "source_key": None,
            "selection_identity": None,
            "identity_source": None,
            "candidate_count": len(selection_identities or []),
        }

    timeout = row.inactivity_timeout_s
    enabled = bool(row.timer_enabled and timeout is not None and int(timeout) > 0)
    effective_until = _as_utc(row.effective_until)
    timer_started_at = _as_utc(row.timer_started_at)
    received_at = _as_utc(row.received_at)
    if not enabled:
        state = "DISABLED"
    elif timer_started_at is None:
        state = "PENDING_PLAY"
    elif effective_until is None:
        state = "ACTIVE_DEADLINE_UNREPRESENTABLE"
    elif now >= effective_until:
        state = "EXPIRED"
    else:
        state = "ACTIVE"
    return {
        "state": state,
        "inactivity_timeout_s": int(timeout) if timeout is not None else None,
        "effective_until": effective_until.isoformat() if effective_until else None,
        "timer_started_at": timer_started_at.isoformat() if timer_started_at else None,
        "origin": row.origin,
        "received_at": received_at.isoformat() if received_at else None,
        "source_key": row.source_key,
        "selection_identity": identity_value,
        "identity_source": identity_origin,
        "candidate_count": len(selection_identities or []),
    }
