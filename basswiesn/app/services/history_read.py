"""History read model: keep asserted events separate from verified radio samples."""
from __future__ import annotations

from itertools import islice

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.core.room_ids import split_csv as split_csv
from basswiesn.app.models import Device, PlayHistory
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services.history_projection import HistoryIdentityProjection, HistoryRow
from basswiesn.app.services.playback_identity import clean_station_name
from basswiesn.app.services.playback_state import conservative_duration_seconds


def classify_trigger(trigger: object) -> str:
    value = str(trigger or "manual").lower()
    if value.startswith("preset"):
        return "preset"
    if value in {"scheduler", "timer"} or "timer" in value:
        return "timer"
    if value.startswith("multiroom"):
        return "multiroom"
    return "manual"


def _is_user_playback_row(row: PlayHistory, *, allow_unresolved_active: bool = False) -> bool:
    return bool(getattr(row, "success", 1)) and user_playback_attempt(
        row, allow_unresolved_active=allow_unresolved_active,
    )


def user_playback_attempt(row: HistoryRow, *, allow_unresolved_active: bool = False) -> bool:
    if bool(getattr(row, "internal_event", False)):
        return False
    if bool(getattr(row, "is_internal", False)):
        return False
    if not bool(getattr(row, "is_confirmed", True)):
        return False
    source = str(getattr(row, "source", "") or "").strip().lower()
    source_type = str(getattr(row, "source_type", "") or source).strip().lower()
    trigger = str(getattr(row, "trigger", "") or "").strip().lower()
    trigger_type = str(getattr(row, "trigger_type", "") or classify_trigger(trigger)).strip().lower()
    internal_values = {
        "standby",
        "keepalive_internal",
        "maintenance_internal",
        "setup_activation",
        "six_hour_refresh",
        "background_probe",
        "background_maintenance",
    }
    if source in internal_values or source_type in internal_values or trigger in internal_values or trigger_type in internal_values:
        return False
    if source == "standby" or trigger in {"stop", "pause", "stop_pause"}:
        return False
    if trigger_type not in {"manual", "preset", "station", "timer", "multiroom"}:
        return False
    # This predicate only needs evidence of a selection. The display
    # projection still resolves the preferred name independently.
    if (
        getattr(row, "station_id", None)
        or getattr(row, "preset_button", None)
        or str(getattr(row, "stream_url", "") or "").strip()
        or clean_station_name(getattr(row, "station_display_name", ""))
        or clean_station_name(getattr(row, "station_name", ""))
    ):
        return True
    return bool(
        allow_unresolved_active
        and (
            clean_station_name(getattr(row, "device_name", ""))
            or str(getattr(row, "device_ip", "") or "").strip()
            or getattr(row, "last_confirmed_playing_at", None)
            or int(getattr(row, "confirmed_duration_seconds", 0) or 0) > 0
        )
    )


def duration_seconds(row: PlayHistory) -> int:
    return conservative_duration_seconds(row, poll_tolerance_seconds=get_settings().playback_keepalive_interval_seconds + 60)


def _iso_or_empty(value: object) -> str:
    if value is None:
        return ""
    return str(value.isoformat()) if hasattr(value, "isoformat") else str(value)


def _history_text(value: object, fallback: str = "") -> str:
    return str(value) if value is not None else fallback


def recent_history(db: Session, *, limit: int, include_internal: bool) -> list[dict[str, object]]:
    max_limit = max(0, min(limit, 500))
    if not max_limit:
        return []
    query = select(PlayHistory).order_by(PlayHistory.started_at.desc(), PlayHistory.id.desc())
    if not include_internal:
        # A burst of internal probes must not crowd older plays off the
        # visible page. Skip obvious non-plays in SQL, then stop as soon
        # as the full playback predicate accepts the requested count.
        query = query.where(PlayHistory.success != 0, PlayHistory.is_confirmed.is_(True),
                            PlayHistory.is_internal.is_not(True), PlayHistory.internal_event.is_not(True))
    # Apply the visible limit after skipping damaged rows, even in the
    # internal view. Never serialize the raw value or claim it was NULL.
    with db.scalars(query.execution_options(yield_per=min(max_limit, 128))) as cursor:
        eligible = (row for row in cursor if readable_times(row)
                    and (include_internal or _is_user_playback_row(row, allow_unresolved_active=True)))
        rows = list(islice(eligible, max_limit))
    device_ips = {row.device_id: row.ip_address for row in db.query(Device.device_id, Device.ip_address)}
    result: list[dict[str, object]] = []
    identities = HistoryIdentityProjection(db)
    for row in rows:
        identity = identities.resolve(row)
        result.append({
            "id": row.id,
            "started_at": _iso_or_empty(row.started_at),
            "ended_at": _iso_or_empty(row.ended_at) or None,
            "duration_seconds": duration_seconds(row),
            "device_id": _history_text(row.device_id),
            "device_name": _history_text(row.device_name),
            "device_ip": _history_text(getattr(row, "device_ip", "")) or device_ips.get(row.device_id or "", ""),
            "ip_address": _history_text(getattr(row, "device_ip", "")) or device_ips.get(row.device_id or "", ""),
            "station_id": identity.station_id,
            "station_name": _history_text(row.station_name),
            "station_display_name": identity.station_display_name,
            "stream_url": _history_text(row.stream_url),
            "source": _history_text(row.source),
            "source_type": _history_text(getattr(row, "source_type", ""), _history_text(row.source)),
            "source_display_name": identity.source_display_name,
            "identity_source": identity.identity_source,
            "identity_confidence": identity.identity_confidence,
            "stream_host": identity.stream_host,
            "is_internal": identity.is_internal,
            "is_confirmed": identity.is_confirmed,
            "zone_master_id": _history_text(row.zone_master_id),
            "zone_member_ids": split_csv(row.zone_member_ids),
            "trigger": _history_text(row.trigger),
            "trigger_type": _history_text(getattr(row, "trigger_type", ""), classify_trigger(row.trigger)),
            "preset_button": getattr(row, "preset_button", None),
            "preset_name": _history_text(getattr(row, "preset_name", "")),
            "volume": getattr(row, "volume", None),
            "success": bool(getattr(row, "success", 1)),
            "error_message": _history_text(getattr(row, "error_message", "")),
            "internal_event": bool(getattr(row, "internal_event", False)),
            "last_confirmed_playing_at": _iso_or_empty(getattr(row, "last_confirmed_playing_at", None)) or None,
            "end_reason": _history_text(getattr(row, "end_reason", "")),
        })
    return result
