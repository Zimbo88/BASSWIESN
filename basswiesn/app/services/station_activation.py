"""Prepare a station selection for the existing verified playback transaction.

The web adapter can supply a request-bound Orion address. Scheduled starts
must use the configured server and never masquerade as an HTTP request.
Only the server can supply a participant list or an expected listener state.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, Literal, Protocol

from sqlalchemy.orm import Session

from basswiesn.app.models import Device, Station
from basswiesn.app.services import station_reserve
from basswiesn.app.services.device_policy import DeviceInteractionPolicy, policy_for_device
from basswiesn.app.services.device_settings_writer import XmlClient
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.dlna_metadata import dlna_start_problem
from basswiesn.app.services.logo_validation import validate_logo_reference
from basswiesn.app.services.orion import OrionLocationError, StationDescriptor, station_location
from basswiesn.app.services.provider_registry import normalize_source_name
from basswiesn.app.services.radio_client_factory import radio_client_for
from basswiesn.app.services.room_favorites import check_slot
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from basswiesn.app.services.station_artwork import (
    station_art_mode as station_art_mode,
    station_logo_enabled as station_logo_enabled,
)
from basswiesn.app.services.station_playback import (
    STATION_READBACK_ATTEMPTS, STATION_READBACK_INTERVAL_SECONDS,
    StationPlaybackError, play_station,
)
from basswiesn.app.services.stream_tuning import StationTuning
from basswiesn.app.services.write_guard import device_or_404, enforce_ip_write_guard, parse_start_volume
from basswiesn.app.services.xml import content_item_xml


class StationClient(Protocol):
    def __call__(
        self, device: Device, *, purpose: str, trigger: str, policy: DeviceInteractionPolicy,
    ) -> XmlClient: ...


class StartFailure(Exception):
    def __init__(
        self, reason: Literal["INVALID", "NOT_FOUND", "BLOCKED", "FAILED"],
        detail: str | dict[str, Any],
    ) -> None:
        # Timer history and logs must not embed raw provider/transport details.
        super().__init__(f"STATION_{reason}")
        self.reason = reason
        self.detail = detail


def device_content_item_xml(
    db: Session, device_id: str, station: Station, location: str, source: str = "LOCAL_INTERNET_RADIO",
) -> str:
    # Omission lets firmware choose its native glyph. An explicit empty
    # containerArt instead requests a text-only display.
    mode = station_art_mode(db, device_id)
    return content_item_xml(
        station, location,
        include_container_art=mode == "station_logo" and validate_logo_reference(station.image_url)["valid"],
        source=normalize_source_name(source),
        empty_container_art=mode == "no_station_logo",
    )


def device_station_descriptor(db: Session, device_id: str, station: Station) -> StationDescriptor:
    return StationDescriptor(
        name=station.name,
        stream_url=station.stream_url,
        image_url=station.image_url if station_logo_enabled(db, device_id) else "",
        tunein_id=station.provider_station_id,
        stream_url_resolved=station.stream_url_resolved,
        stream_format=station.stream_format or station.stream_codec,
        stream_mime=station.stream_mime,
        compatibility_warning=station.compatibility_warning,
    )


def preview_requested(payload: dict[str, Any], *, default: bool) -> bool:
    value = payload.get("dry_run", default)
    if type(value) is not bool:
        raise StartFailure("INVALID", "dry_run must be a JSON boolean")
    return value


async def _prepare_stream(
    db: Session, device: Device, station: Station, payload: dict[str, Any], *,
    preview: bool, grouped: bool,
) -> tuple[Station, station_reserve.StreamOffer | None]:
    tuned = "stream_tuning" in payload
    if not (tuned or "reserve" in payload or "offer_both" in payload):
        return station, None
    if (("reserve" in payload) == tuned
            or ("offer_both" in payload and (tuned or payload["offer_both"] is not True))
            or grouped or payload.get("internal_event") or payload.get("target_volume") is not None
            or payload.get("trigger") != "webui" or payload.get("trigger_type") != "station"):
        raise StartFailure("BLOCKED", {"code": "RESERVE_UNAVAILABLE"})
    enforce_ip_write_guard(db, device)
    if not preview and load_audio_safety(db, device.device_id).locked:
        raise StartFailure("BLOCKED", {"code": "audio_safety_locked"})
    expected = device_fingerprint(device)
    offer = None
    try:
        if tuned:
            offer = await station_reserve.prepare_tuning(db, station, payload["stream_tuning"], preview=preview)
        elif payload.get("offer_both"):
            offer = await station_reserve.prepare_offer(db, station, payload["reserve"], preview=preview)
        else:
            station = await station_reserve.choose(db, station, payload["reserve"], preview=preview)
        db.refresh(device)
        if expected != device_fingerprint(device):
            raise station_reserve.ReserveUnavailable
    except station_reserve.ReserveUnavailable:
        raise StartFailure("BLOCKED", {"code": "TUNING_UNAVAILABLE" if tuned else "RESERVE_UNAVAILABLE"}) from None
    return station, offer


async def start_station(
    db: Session, device_id: str, station_id: int, payload: dict[str, Any], *,
    resolve: Callable[[StationDescriptor], str] | None = None,
    client: StationClient = radio_client_for,
    participants: Sequence[Device] | None = None,
    scenario_current: Callable[[], bool] | None = None,
    return_history_id: int | None = None, recall_revision: str | None = None,
    expected_unmuted: tuple[Selection, int] | None = None,
    attempts: int = STATION_READBACK_ATTEMPTS, interval: float = STATION_READBACK_INTERVAL_SECONDS,
) -> dict[str, Any]:
    preview = preview_requested(payload, default=False)
    safe_volume, ceiling = parse_start_volume(
        db, payload.get("safe_volume"), maximum=5,
        allow_ceiling=participants is None and not payload.get("internal_event"),
    )
    target_volume = payload.get("target_volume")
    if target_volume is not None and (type(target_volume) is not int or not 0 <= target_volume <= 100):
        raise StartFailure("INVALID", "target_volume must be a JSON integer in 0..100")
    if payload.get("safe_volume") is not None and target_volume is not None:
        raise StartFailure("INVALID", "Choose safe_volume or target_volume, not both")
    device = device_or_404(db, device_id)
    station = db.query(Station).filter_by(id=station_id).one_or_none()
    if station is None:
        raise StartFailure("NOT_FOUND", "station not found")
    # A scene and a standalone shortcut both need a final revision check
    # after the station snapshots, immediately before the first command.
    if scenario_current is not None and (participants is None or "room_slot" in payload):
        raise StartFailure("INVALID", "scene requires a separate group selection")
    favorite_current = check_slot(db, device_id, station, payload) if "room_slot" in payload else scenario_current
    station, offer = await _prepare_stream(
        db, device, station, payload, preview=preview, grouped=participants is not None,
    )
    problem = dlna_start_problem(db, station, device)
    if problem:
        raise StartFailure("BLOCKED", {
            "code": problem, "device_id": device_id, "station_id": station.id, "status": "BLOCKED",
            "reconciliation_required": False, "radio_contacted": False,
        })
    descriptor = device_station_descriptor(db, device_id, station)
    if offer is not None:
        descriptor = replace(descriptor, stream_offer=offer.nonce)
    try:
        location = resolve(descriptor) if resolve is not None else station_location(descriptor, db=db)
    except OrionLocationError as exc:
        raise StartFailure("BLOCKED", {"error": str(exc), "hint": "BASSWIESN Host IP setzen"}) from exc
    xml = device_content_item_xml(db, device_id, station, location)
    if preview:
        if "stream_tuning" in payload:
            return {"dry_run": True, "device_id": device_id, "path": "/select", "xml": xml,
                    "stream_fields": StationTuning.model_validate(payload["stream_tuning"]).fields()}
        return {"dry_run": True, "device_id": device_id, "target": device.ip_address, "path": "/select", "xml": xml}
    try:
        return await play_station(
            db, device, station, xml,
            client_factory=lambda item: client(item, purpose="play_station",
                trigger=str(payload.get("trigger") or "api"), policy=policy_for_device(item, db)),
            guard=enforce_ip_write_guard, safe_volume=safe_volume, volume_ceiling=ceiling,
            target_volume=target_volume, participants=participants,
            trigger=str(payload.get("trigger") or "stream")[:64],
            trigger_type=str(payload.get("trigger_type") or "station")[:64],
            internal_event=bool(payload.get("internal_event", False)),
            stream_offer=offer, return_history_id=return_history_id, recall_revision=recall_revision,
            favorite_current=favorite_current, expected_unmuted=expected_unmuted,
            attempts=attempts, interval=interval,
        )
    except StationPlaybackError as exc:
        raise StartFailure("BLOCKED" if exc.detail["status"] == "BLOCKED" else "FAILED", exc.detail) from None


async def start_scheduled(
    db: Session, device_id: str, station_id: int, level: int, *,
    expected_unmuted: tuple[Selection, int] | None = None,
) -> dict[str, Any]:
    """Timers cannot request a group, reserve stream, host override or hidden LAB options."""
    return await start_station(
        db, device_id, station_id, {
            "target_volume": level, "trigger": "scheduler", "trigger_type": "timer",
            "dry_run": False, "memory_checked": True,
        },
        expected_unmuted=expected_unmuted, client=radio_client_for,
    )
