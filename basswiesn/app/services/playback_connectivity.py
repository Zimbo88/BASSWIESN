"""Conservative LAB hints from one radio's stored observations, never a live check."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from typing import Literal, NotRequired, TypedDict

from basswiesn.app.models import Device
from basswiesn.app.services.playback_observations import parse_iso


OBSERVATION_TTL = 600
PROVIDER_WINDOW = 30
_WINDOW = timedelta(seconds=OBSERVATION_TTL)
_Row = Mapping[str, object]
_Control = Literal["REACHABLE", "FAILED", "STALE", "UNKNOWN"]
_Identity = Literal["VERIFIED", "UNCONFIRMED", "UNKNOWN"]
_Focus = Literal["CONTROL_FAILED", "IDENTITY_UNCONFIRMED", "PROVIDER_UNAVAILABLE", "STREAM_ONLY", "UNKNOWN"]


class Connectivity(TypedDict):
    focus: _Focus
    control: _Control
    address: Literal["CHANGED", "UNKNOWN"]
    identity: _Identity
    inbound_after_failure: bool
    channel_change: Literal["NOT_ESTABLISHED"]


class CachedObservations(TypedDict):
    captured_at: NotRequired[str]
    device: _Row
    playback: _Row | None
    health: _Row | None
    providers: Sequence[_Row]
    reporting: Sequence[_Row]


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _recent(at: datetime | None, now: datetime | None) -> bool:
    return at is not None and now is not None and timedelta(0) <= now - at <= _WINDOW


def runtime_playback_at(payload: _Row, updated: datetime, now: datetime) -> datetime | None:
    """Rediscovery and backoff also write this row. Only date a matching poll."""
    heartbeat = payload.get("playback_keepalive")
    if not isinstance(heartbeat, dict) or payload.get("playback_pending"):
        return None
    at = parse_iso(heartbeat.get("last_heartbeat_at"))
    failed_at = parse_iso(heartbeat.get("last_failed_at"))
    if (not at or not at <= _utc(updated) <= now or heartbeat.get("last_error")
            or (failed_at and failed_at >= at)
            or heartbeat.get("consecutive_failures") or heartbeat.get("paused")
            or heartbeat.get("last_source") != payload.get("current_source")):
        return None
    if heartbeat.get("playing") is not (payload.get("playback_state") in ("PLAYING", "PLAY_STATE")):
        return None
    return at


def endpoint_hints(
    device: Device, keepalive: object, updated: datetime | None, now: datetime,
) -> dict[str, bool]:
    """Reduce the stored rediscovery receipt before exporting the snapshot."""
    verified = device.identity_verified is True and device.discovery_method != "setup_ssdp_info_failed"
    hints = {
        "identity_verified": verified,
        "failure_since_seen": bool(device.last_failed_at and device.last_seen
                                   and _utc(device.last_failed_at) >= _utc(device.last_seen)),
        "address_changed": False,
    }
    if not verified or not isinstance(keepalive, dict) or not updated:
        return hints
    at = parse_iso(keepalive.get("last_rediscovery_at"))
    if (keepalive.get("rediscovery_status") != "ip_changed" or not at or not _recent(at, now)
            or not at <= _utc(updated) <= now):
        return hints
    old, new = keepalive.get("rediscovered_from_ip"), keepalive.get("rediscovered_to_ip")
    if not isinstance(old, str) or not isinstance(new, str) or new != device.ip_address:
        return hints
    try:
        hints["address_changed"] = IPv4Address(old) != IPv4Address(new)
    except ValueError:
        pass
    return hints


def _control(device: _Row, now: datetime | None) -> _Control:
    at = parse_iso(device.get("observed_at"))
    if not at or not now or at > now:
        return "UNKNOWN"
    if not _recent(at, now):
        return "STALE"
    if device.get("cached_reachable") is False:
        return "FAILED"
    if device.get("cached_reachable") is True and not device.get("failure_since_seen"):
        return "REACHABLE"
    return "UNKNOWN"


def _service_focus(cache: CachedObservations, now: datetime | None) -> _Focus:
    playing = cache["playback"]
    playing_at = parse_iso(playing.get("observed_at")) if playing else None
    if not playing or not playing_at or not _recent(playing_at, now):
        return "UNKNOWN"
    source = playing.get("source")
    if not isinstance(source, str) or source in {"", "UNKNOWN", "INVALID_SOURCE", "STANDBY"}:
        return "UNKNOWN"
    if playing.get("status") not in ("PLAYING", "PLAY_STATE", "BUFFERING", "BUFFERING_STATE"):
        return "UNKNOWN"
    # A provider slot is not a selection. Multiple accounts sharing the
    # same source, an incomplete result or missing evidence are ambiguous.
    matching = [row for row in cache["providers"] if row.get("source") == source]
    if len(matching) != 1 or len(cache["providers"]) >= PROVIDER_WINDOW:
        return "UNKNOWN"
    provider = matching[0]
    if not _recent(parse_iso(provider.get("observed_at")), now):
        return "UNKNOWN"
    if provider.get("state") in ("SERVICE_UNAVAILABLE", "UNAVAILABLE"):
        return "PROVIDER_UNAVAILABLE"
    health = cache["health"]
    health_at = parse_iso(health.get("observed_at")) if health else None
    if (provider.get("state") == "HEALTHY" and health and health.get("source_valid") is True
            and health.get("stream_alive") is False
            and health.get("state") in ("STALLED", "FAILED", "RECOVERING")
            and health_at and health_at >= playing_at and _recent(health_at, now)):
        return "STREAM_ONLY"
    return "UNKNOWN"


def assess_connectivity(
    cache: CachedObservations, events: Sequence[_Row],
) -> tuple[Connectivity, datetime | None]:
    """Return public hints and the earliest later reporting success, if any."""
    now = parse_iso(cache.get("captured_at"))
    device = cache["device"]
    control = _control(device, now)
    verified = device.get("identity_verified")
    identity: _Identity = "VERIFIED" if verified is True else "UNCONFIRMED" if verified is False else "UNKNOWN"
    focus: _Focus = "UNKNOWN"
    success = None
    inbound = False
    if control == "FAILED":
        focus = "CONTROL_FAILED"
        failed = parse_iso(device.get("observed_at"))
        if failed and now:
            # ReportingState also records *outbound* scheduler results. Only
            # device-attributed, sampled REPORT_OK events prove local ingress.
            inbound = any(
                row.get("domain") == "REPORTING" and row.get("code") == "REPORT_OK"
                and (at := parse_iso(row.get("at"))) is not None and failed < at <= now
                for row in events
            )
            success = min((
                at for row in cache["reporting"]
                if (at := parse_iso(row.get("last_success_at"))) is not None and failed < at <= now
            ), default=None)
    elif control == "REACHABLE":
        if identity == "UNCONFIRMED":
            focus = "IDENTITY_UNCONFIRMED"
        elif identity == "VERIFIED":
            focus = _service_focus(cache, now)
    return {
        "focus": focus, "control": control, "identity": identity,
        "address": "CHANGED" if identity == "VERIFIED" and device.get("address_changed") is True else "UNKNOWN",
        "inbound_after_failure": inbound, "channel_change": "NOT_ESTABLISHED",
    }, success
