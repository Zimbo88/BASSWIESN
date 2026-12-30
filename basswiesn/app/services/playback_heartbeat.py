"""Read the two authoritative player endpoints before interpreting a heartbeat.

There are no database updates, network retries or recovery actions here.
The caller owns the poll lock and tracks attempted reads, including failures.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any, Protocol
from xml.etree import ElementTree as ET

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.device_state import runtime_from_now_playing
from basswiesn.app.services.playback_observations import explicit_position, parse_iso, playback_state, source
from basswiesn.app.services.playback_state import is_confirmed_playing
from basswiesn.app.services.radio_signals import blocks_automatic_restart


class HeartbeatReader(Protocol):
    """Deliberately no radio command port, including during automatic recovery."""

    async def get_xml(self, path: str) -> str: ...


async def read_endpoint(client: HeartbeatReader, endpoint: str, reads: list[str]) -> str:
    reads.append(endpoint)
    return await client.get_xml(endpoint)


class HeartbeatIdentityMismatch(ValueError):
    """The endpoint answered for a different radio, not just a failed poll."""


def validate_heartbeat(xml: str, expected_tag: str, device_id: str) -> ET.Element:
    root = parse_xml(xml)
    if root.tag != expected_tag:
        raise ValueError(f"Expected {expected_tag} read-back")
    # Older firmware can omit deviceID on these endpoints. A contradictory
    # identity is never valid evidence for reopening a stored radio.
    reported = root.get("deviceID")
    if reported is not None and reported.strip().upper() != device_id.strip().upper():
        raise HeartbeatIdentityMismatch("Radio identity changed during playback read-back")
    return root


def recovery_sample(
    xml: str, device_id: str, expected_source: str, *, initial: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Abort the whole bounded plan if another source or a user stop intervenes."""
    player = validate_heartbeat(xml, "nowPlaying", device_id)
    observed = runtime_from_now_playing(xml)
    current = source(observed)
    if blocks_automatic_restart(player) or not current or current == "STANDBY":
        raise ValueError("Recovery observation no longer active")
    # INVALID_SOURCE can itself carry STOP_STATE. That is not conclusive
    # evidence of user intent; it permits observation, never a radio write.
    if current != "INVALID_SOURCE" and (
        current != expected_source or playback_state(observed) in {"STOP_STATE", "PAUSE_STATE", "STANDBY"}
    ):
        raise ValueError("Recovery source changed or stopped")
    if initial is not None and not _recovery_selection_matches(initial, observed):
        raise ValueError("Recovery selection changed")
    return observed


def _selection(runtime: dict[str, Any]) -> tuple[str, str, str]:
    # Track metadata can rotate while the radio stays on the same station.
    selected = runtime.get("selected_content_item")
    item = selected if isinstance(selected, dict) else {}
    return (
        source(runtime).strip(),
        str(item.get("location") or "").strip(),
        str(item.get("sourceAccount") or "").strip(),
    )


def progress_binding(runtime: dict[str, Any]) -> str:
    # Other observers may update the shared runtime between two polls. Bind
    # this cursor to its own sample without retaining a second URL/account.
    return sha256("\0".join(_selection(runtime)).encode("utf-8")).hexdigest()


def _recovery_selection_matches(initial: dict[str, Any], observed: dict[str, Any]) -> bool:
    before = _selection(initial)
    after = _selection(observed)
    if before[0] != "INVALID_SOURCE":
        return before == after
    # During a provider failure the radio may omit the entire ContentItem.
    # recovery_sample has already checked the expected pre-failure source.
    return all(not old or old == new for old, new in zip(before[1:], after[1:], strict=True))


def confirms_recovery(
    initial: dict[str, Any], observed: dict[str, Any], *, require_progress: bool,
) -> bool:
    """A stream stall needs progress, not another identical PLAY_STATE."""
    if (
        source(observed) in {"", "INVALID_SOURCE", "STANDBY"}
        or playback_state(observed) not in {"PLAYING", "PLAY_STATE"}
        or not _recovery_selection_matches(initial, observed)
    ):
        return False
    if not require_progress:
        return True
    previous = explicit_position(initial)
    position = explicit_position(observed)
    if previous is not None and position is not None:
        return position > previous
    return playback_state(initial) in {"BUFFERING", "BUFFERING_STATE"}


@dataclass(frozen=True, slots=True)
class Heartbeat:
    device_id: str
    observed_at: datetime
    now_xml: str
    player: ET.Element
    volume_xml: str
    runtime: dict[str, Any]
    playing: bool
    previous_playing: bool
    previous_source: str
    previous_started: datetime | None
    manual_stop: bool
    preset_slot: int

    @property
    def source(self) -> str:
        return source(self.runtime)

    @property
    def state(self) -> str:
        return playback_state(self.runtime)

    @property
    def binding_source(self) -> str:
        # INVALID_SOURCE does not tell us which provider was previously active.
        return self.previous_source if self.source == "INVALID_SOURCE" else self.source

    @property
    def entered_invalid_source(self) -> bool:
        return self.source == "INVALID_SOURCE" and self.previous_source != "INVALID_SOURCE"

    @property
    def started_at(self) -> datetime | None:
        if not self.playing:
            return None
        return self.previous_started if self.previous_playing and self.previous_started else self.observed_at

    @property
    def duration(self) -> int:
        start = self.started_at
        return int((self.observed_at - start).total_seconds()) if start else 0


async def read_heartbeat(
    client: HeartbeatReader, device_id: str, reads: list[str], *,
    now: datetime, stored: dict[str, Any],
) -> Heartbeat:
    now_xml = await read_endpoint(client, "/now_playing", reads)
    player = validate_heartbeat(now_xml, "nowPlaying", device_id)
    volume_xml = await read_endpoint(client, "/volume", reads)
    validate_heartbeat(volume_xml, "volume", device_id)
    runtime = runtime_from_now_playing(now_xml)
    playing = is_confirmed_playing(
        reachable=True, current_source=runtime.get("current_source"),
        playback_state=runtime.get("playback_state"), play_status=runtime.get("play_status"),
        state_observed_at=now, now=now, stale_after_seconds=30,
    )
    previous = stored.get("playback_keepalive") or {}
    # A provider fault can report STOP_STATE as well. That is not by itself
    # a manual stop, but it must never override a previously observed stop.
    stopped = source(runtime) != "INVALID_SOURCE" and (
        source(runtime) == "STANDBY" or playback_state(runtime) in {"STOP_STATE", "PAUSE_STATE", "STANDBY"}
    )
    preset = runtime.get("current_preset") or previous.get("last_preset_slot") or stored.get("current_preset")
    try:
        slot = int(preset or 0)
    except (TypeError, ValueError):
        slot = 0
    return Heartbeat(
        device_id=device_id, observed_at=now, now_xml=now_xml, player=player, volume_xml=volume_xml,
        runtime=runtime, playing=playing, previous_playing=bool(previous.get("playing")),
        previous_source=str(previous.get("last_source") or "").upper(),
        previous_started=parse_iso(previous.get("playback_started_at")),
        manual_stop=bool(previous.get("manual_stop")) or stopped, preset_slot=slot,
    )
