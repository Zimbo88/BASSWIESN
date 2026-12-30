from __future__ import annotations

from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.db.settings import find_setting
from basswiesn.app.services.dlna_formats import PREFERENCE


def library_enabled(db: Session | None, *, default: bool) -> bool:
    setting = find_setting(db, "dlna_enabled") if db is not None else None
    return setting.value == "true" if setting else default


def mode_problem(db: Session, *, playback: bool) -> str | None:
    """Easy can play saved selections but cannot add servers or import new tracks."""
    setting = find_setting(db, "ui_mode")
    # A fresh UI defaults to Standard. Never treat a corrupt value as a valid mode.
    mode = setting.value if setting else "standard"
    if mode in ("standard", "lab") or (playback and mode == "easy"):
        return None
    return "DLNA_MODE_REQUIRED" if playback else "DLNA_LIBRARY_MODE_REQUIRED"


def dlna_status(db: Session | None = None) -> dict[str, object]:
    enabled = library_enabled(db, default=get_settings().experimental_dlna)
    return {
        "enabled": enabled,
        "experimental": False,
        "library_modes": ["standard", "lab"],
        "playback_modes": ["easy", "standard", "lab"],
        "hardware_evidence": {
            "model": "SoundTouch 30", "firmware": "27.0.6.46330.5043500",
            "date": "2026-12-30", "scope": "SINGLE_TRACK_START_AND_DISPLAY",
            "audible_starts": 79, "aborted_starts": 5, "rejected_imports": 4,
        },
        "implementation_status": "EXPLICIT_CONTENT_DIRECTORY",
        "ready": enabled,
        # This endpoint has no target. Report the model-specific evidence
        # above without certifying the user's current radio or NAS.
        "hardware_verified": False,
        "background_services_started": False,
        "renderer_discovery": "not_supported",
        "server_discovery": "explicit_ipv4_ssdp",
        "server_connection": "explicit_description_url",
        "content_browse": "implemented",
        "media_relay": "same_origin_audio",
        "relay_formats": list(PREFERENCE),
        "renderer_control": "existing_soundtouch_station_controls",
        "transcoding": "not_implemented",
        "limitations": [
            "Only explicitly selected HTTP ContentDirectory servers, without authentication, are supported.",
            "Direct audio relay and browsing do not prove audible playback on every radio model.",
            "IPv4 server search requires an explicit action. Results are unverified until connected.",
            "No renderer discovery, generic UPnP renderer control, transcoding or background scan.",
        ],
    }


async def discover_renderers(db: Session | None = None) -> dict[str, object]:
    status = dlna_status(db)
    if not status["enabled"]:
        return {**status, "renderers": [], "skipped": True, "reason_code": "FEATURE_DISABLED", "reason": "Media library is disabled."}
    return {**status, "renderers": [], "skipped": True, "reason_code": "EXPLICIT_SERVER_REQUIRED", "reason": "Connect an explicit media-server description URL; no network scan was made."}
