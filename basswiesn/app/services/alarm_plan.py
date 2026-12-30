"""Classic schedule inputs and calendar semantics, shared by API and worker."""
from datetime import datetime
import re

from basswiesn.app.core.rejections import InvalidInput
from basswiesn.app.core.room_ids import split_csv
from basswiesn.app.models import ScheduledAction
from basswiesn.app.services.zone_request import zone_integer


GROUP_END_UNSUPPORTED = "MULTIROOM_END_UNSUPPORTED"
INVALID_WINDOW = "SCHEDULE_TIME_INVALID"
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WEEKDAYS = {alias: i for i, day in enumerate(_WEEK) for alias in (day, day[:3])}


def selected_days(days: str) -> set[int]:
    key = (days or "").strip().lower()
    if key in {"daily", "once"}:
        return set(range(7))
    if key == "weekdays":
        return set(range(5))
    if key == "weekend":
        return {5, 6}
    choices = {item.strip() for item in key.split(",")}
    if not choices <= _WEEKDAYS.keys():
        return set()
    return {_WEEKDAYS[item] for item in choices}


def day_matches(days: str, now: datetime) -> bool:
    return now.weekday() in selected_days(days)


def schedule_block(row: ScheduledAction) -> str | None:
    """Apply the same rules to a saved legacy plan as to a new live request."""
    if row.dry_run != 0 or not row.end_time:
        return None
    if row.multiroom_master_id and row.multiroom_member_ids:
        # Group topology is not independent proof of member playback.
        return GROUP_END_UNSUPPORTED
    # Dispatch handles start first. Equal times would leave a recurring
    # radio on indefinitely. A smaller end time means the following day.
    if row.start_time == row.end_time or not all(
        isinstance(value, str) and _TIME.fullmatch(value) for value in (row.start_time, row.end_time)
    ):
        return INVALID_WINDOW
    return None


def schedule_values(payload: dict[str, object]) -> dict[str, object]:
    """Normalize once, before a mutable ORM instance is touched.

    Legacy clients send decimal strings, CSV room lists and empty optional
    fields. List items must not inject more IDs when saved as CSV.
    """
    values: dict[str, object] = {}
    if "enabled" in payload:
        enabled = payload["enabled"]
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be boolean")
        values["enabled"] = int(enabled)
    if "dry_run" in payload:
        # Only the literal JSON false can opt out of preview.
        values["dry_run"] = int(payload["dry_run"] is not False)
    for field in ("name", "days", "start_time", "end_time", "multiroom_master_id"):
        if field not in payload:
            continue
        value = payload[field]
        if not isinstance(value, str):
            raise ValueError(f"{field} must be a string")
        if field == "days" and not selected_days(value):
            raise ValueError("choose a valid repetition or weekday")
        if field in {"start_time", "end_time"} and value and not _TIME.fullmatch(value):
            raise ValueError(f"{field} must use HH:MM")
        if field == "multiroom_master_id" and ("," in value or value != value.strip()):
            raise ValueError("select a single master")
        values[field] = value
    for field in ("device_ids", "multiroom_member_ids"):
        if field not in payload:
            continue
        ids = payload[field]
        if not isinstance(ids, str) and not (
            isinstance(ids, list) and all(isinstance(item, str) and "," not in item and item.strip() for item in ids)
        ):
            raise ValueError(f"invalid {field}")
        values[field] = ",".join(split_csv(ids))
    for field, low, high in (("volume", 0, 100), ("preset_button", 1, 6), ("station_id", 1, (1 << 63) - 1)):
        if field not in payload:
            continue
        raw = payload[field]
        try:
            values[field] = None if raw in (None, "") else zone_integer(raw, field, low, high)
        except InvalidInput as exc:
            raise ValueError(str(exc.detail)) from None
    return values
