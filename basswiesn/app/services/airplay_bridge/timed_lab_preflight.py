"""Explicit readback-only prerequisites for the timed LAB owner."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from basswiesn.app.services.device_settings_writer import verify_settings_identity
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.direct_selection import Selection, _source_ready
from basswiesn.app.services.radio_snapshot import RadioSnapshot, snapshot_root
from basswiesn.app.services.station_playback import read_timed_pair
from basswiesn.app.services.zone_changes import ZonePorts, require_selected_scope

from .pilot_runner import PilotConfig, PilotRunner, preflight


class TimedPreflightRejected(ValueError):
    """A known room state prevents starting; not a transport or identity error."""

    def __init__(self, code: str) -> None:
        if code not in {"AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY", "AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDBY",
                        "AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDALONE", "AIRPLAY_TIMED_PREFLIGHT_REQUIRES_UNMUTED"}:
            raise ValueError("invalid timed preflight reason")
        self.code = code
        super().__init__(code)


def _reject_sparse_airplay(xml: str, identity: str) -> None:
    # SCM can report the native source with empty track fields and no status.
    # This identifies a conflicting selection, not playing audio or standby.
    # Keep strict snapshot parsing for every other case, including ambiguity.
    root = snapshot_root(xml, "nowPlaying", identity)
    if (root.get("source") == "AIRPLAY" and root.get("deviceID")
            and root.find("playStatus") is None):
        items = root.findall("ContentItem")
        if not items or (len(items) == 1 and items[0].get("source") == "AIRPLAY"):
            raise TimedPreflightRejected("AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY")


@dataclass(frozen=True)
class TimedTargetReadback:
    device_id: str
    current_volume: int
    safe_volume: int
    identity_verified: bool
    standby: bool
    standalone: bool
    unmuted: bool
    source_ready: bool


async def verify_live_timed_targets(
    config: PilotConfig, factory: Callable[[], Session], *,
    preserve_targets: frozenset[str] = frozenset(), ports: ZonePorts | None = None,
    timeout_seconds: float = 10.0,
) -> dict[str, TimedTargetReadback]:
    """Observe the selected targets; no station, provider or radio write is created.

    All endpoints are from the fixed read set. Ownership serializes this
    observation against other managed jobs, but does not freeze physical
    buttons or authorize a later selection; the owner must read again.
    """
    config.validate()
    exact = {target.device_id for target in config.devices}
    if not preserve_targets <= exact or type(timeout_seconds) not in (int, float) or not 1 <= timeout_seconds <= 45:
        raise ValueError("AIRPLAY_TIMED_PREFLIGHT_SCOPE_INVALID")
    runner = PilotRunner(config, factory, ports=ports, manage_signals=False)
    findings: dict[str, TimedTargetReadback] = {}
    async with asyncio.timeout(timeout_seconds), runner._isolated_radio_transport():
        with factory() as db:
            devices = preflight(db, config)
            async with device_transaction(exact):
                # Check the whole known set under ownership before constructing
                # even the first transport, then recheck each request's edge.
                for device in devices:
                    runner.ports.guard(db, device)
                for device in devices:
                    identity = device.device_id
                    runner.ports.guard(db, device)
                    client = runner.ports.client(device)
                    get_xml = client.get_xml
                    info = await get_xml("/info")
                    snapshot_root(info, "info", identity)
                    verify_settings_identity(device, info)
                    raw = {"/info": info}
                    for path in ("/now_playing", "/volume"):
                        runner.ports.guard(db, device)
                        raw[path] = await get_xml(path)
                        if path == "/now_playing":
                            _reject_sparse_airplay(raw[path], identity)
                    # Preserve early rejection of a native Apple session;
                    # only independent inventory reads may run concurrently.
                    runner.ports.guard(db, device)
                    raw.update(await read_timed_pair(client, topology=True))
                    runner.ports.guard(db, device)
                    observed = RadioSnapshot.parse(raw, identity)
                    if not observed.zone.standalone(identity):
                        raise TimedPreflightRejected("AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDALONE")
                    require_selected_scope(observed.zone, {identity: device.ip_address})
                    if observed.selection.source == "AIRPLAY":
                        raise TimedPreflightRejected("AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY")
                    if (observed.selection.source, observed.selection.play_status) != ("STANDBY", "STOP_STATE"):
                        raise TimedPreflightRejected("AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDBY")
                    volume, muted = observed.volume
                    if muted:
                        raise TimedPreflightRejected("AIRPLAY_TIMED_PREFLIGHT_REQUIRES_UNMUTED")
                    if identity in preserve_targets and not 1 <= volume <= 5:
                        raise ValueError("AIRPLAY_TIMED_PREFLIGHT_PRESERVE_OUT_OF_RANGE")
                    runner.ports.guard(db, device)
                    _source_ready(await get_xml("/sources"), identity, Selection("LOCAL_INTERNET_RADIO", "", ""))
                    runner.ports.guard(db, device)
                    final_info = await get_xml("/info")
                    snapshot_root(final_info, "info", identity)
                    verify_settings_identity(device, final_info)
                    runner.ports.guard(db, device)
                    findings[identity] = TimedTargetReadback(
                        identity, volume, volume if identity in preserve_targets else 1,
                        identity_verified=True, standby=True, standalone=True, unmuted=True, source_ready=True,
                    )
    return findings
