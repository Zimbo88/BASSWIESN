from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from basswiesn.app.db.settings import read_settings
from basswiesn.app.models import Preset, Station
from basswiesn.app.services.catalogs import STOCKHOLM_LANGUAGES
from basswiesn.app.services.settings_contract import SettingPlan, plan_setting
from basswiesn.app.services.xml import summarize_payload as summarize_payload
from basswiesn.app.services.write_guard import (
    device_or_404 as device_or_404,
    enforce_ip_write_guard as enforce_ip_write_guard,
    memory_check_plan as memory_check_plan,
    parse_start_volume as parse_start_volume,
    require_memory_checked as require_memory_checked,
)

if TYPE_CHECKING:
    from basswiesn.app.services.radio_commands import ControlFailure
    from basswiesn.app.services.station_activation import StartFailure


def language_codes() -> set[str]:
    return {item["code"] for item in STOCKHOLM_LANGUAGES}


def preset_slot_dict(row: Preset, station: Station | None = None) -> dict[str, Any]:
    return {
        "button": row.button,
        "station_id": row.station_id,
        "station_name": station.name if station else "",
        "stream_url": station.stream_url if station else "",
        "image_url": station.image_url if station else "",
        "source": row.source,
        "location": row.location,
        "content_item_xml": row.content_item_xml,
    }


def setting_plan(setting: str, value: object) -> SettingPlan:
    try:
        return plan_setting(setting, value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def setting_rows(db: Session) -> dict[str, str]:
    return read_settings(db)


def control_error_response(exc: "ControlFailure") -> HTTPException:
    status = {"INVALID": 400, "RETIRED": 410, "BLOCKED": 409, "UNVERIFIED": 502}
    return HTTPException(status_code=status[exc.reason], detail=exc.detail)


def station_error_response(exc: "StartFailure") -> HTTPException:
    """Keep the original error contract for WebUI and manually triggered timers."""
    status = {"INVALID": 400, "NOT_FOUND": 404, "BLOCKED": 409, "FAILED": 502}
    return HTTPException(status_code=status[exc.reason], detail=exc.detail)
