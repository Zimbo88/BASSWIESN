"""Compare reboot evidence without sending a command or exposing source accounts."""
from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypedDict

import httpx

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.radio_snapshot import canonical_element, snapshot_root

STABLE_PATHS = ("/presets", "/bass", "/language", "/clockDisplay", "/systemtimeout", "/rebroadcastlatencymode")

# SoundTouch can answer /info before all accounts register. Only an otherwise
# unchanged radio with a strict subset of its original sources may settle.
_SOURCE_DELAYS = (2, 4, 6, 8, 10)
_SETTLE_BUDGET = 45
Registry = Counter[tuple[str, str]]


class Snapshot(TypedDict):
    http: dict[str, str]
    routing: dict[str, str]
    sha256: str


def active_state(snapshot: Snapshot, device_id: str = "") -> dict[str, bool]:
    raw = snapshot["http"]
    playing = snapshot_root(raw["/now_playing"], "nowPlaying", device_id)
    zone = snapshot_root(raw["/getZone"], "zone", device_id)
    source = playing.get("source", "").strip()
    if not source:
        raise ValueError("Missing playback source")
    standby = source == "STANDBY"
    # Some older observations contain only the source attribute. When extra
    # claims are present, never infer standby from a contradictory response.
    if standby and (playing.findall("ContentItem") or playing.findall("playStatus")):
        standby = Selection.read(raw["/now_playing"], device_id).play_status == "STOP_STATE"
    return {"standby": standby, "zone": bool(zone.get("master") or zone.findall(".//member"))}


def registry(raw: str, device_id: str) -> Registry:
    root = snapshot_root(raw, "sources", device_id)
    entries = Counter((item.get("source", ""), item.get("sourceAccount", ""))
                      for item in root.iter("sourceItem"))
    if not entries or any(not name.strip() for name, _ in entries):
        raise ValueError("Incomplete source registry")
    return entries


def _volume(raw: str) -> dict[str, str]:
    root = parse_xml(raw)
    return {"actual": root.findtext("actualvolume", ""), "target": root.findtext("targetvolume", ""),
            "muted": root.findtext("muteenabled", root.get("muted", ""))}


def _comparison(start: Snapshot, end: Snapshot, device_id: str) -> dict[str, bool]:
    before, after = start["http"], end["http"]
    values = {key: canonical_element(parse_xml(before[key])) == canonical_element(parse_xml(after[key]))
              for key in (*STABLE_PATHS, "/volume")}
    values["routing"] = start["routing"] == end["routing"]
    # A reboot never requests playback or zone membership, even when the
    # operator allowed interruption of a previously playing source.
    state = active_state(end, device_id)
    values["zone_clear"] = not state["zone"]
    values["standby"] = state["standby"]
    return values

async def _settle(
    expected: Registry, device_id: str, folder: Path,
    read: Callable[[str], Awaitable[str]], capture: Callable[[Path], Awaitable[Snapshot]],
) -> tuple[Snapshot | None, int]:
    attempts = 0
    try:
        async with asyncio.timeout(_SETTLE_BUDGET):
            for delay in _SOURCE_DELAYS:
                await asyncio.sleep(delay)
                attempts += 1
                current = registry(await read("/sources"), device_id)
                if current == expected:
                    # An isolated matching response is not a successful reboot.
                    # Check the whole device again, including volume and routing.
                    await asyncio.sleep(2)
                    return await capture(folder / "RECHECK"), attempts
                if not current < expected:
                    break
    except PermissionError:
        raise
    except (TimeoutError, httpx.HTTPError, ConnectionError):
        # Never turn a lost response into a positive observation.
        pass
    return None, attempts


async def compare_restart(
    start: Snapshot, end: Snapshot, device_id: str, folder: Path,
    read: Callable[[str], Awaitable[str]], capture: Callable[[Path], Awaitable[Snapshot]],
) -> dict[str, object]:
    preserved = _comparison(start, end, device_id)
    original = registry(start["http"]["/sources"], device_id)
    observed = registry(end["http"]["/sources"], device_id)
    attempts = 0
    status = "NOT_NEEDED"
    final = end
    if observed != original:
        status = "UNCONFIRMED" if all(preserved.values()) else "SKIPPED_OTHER_DIFFERENCE"
        if status == "UNCONFIRMED" and observed < original:
            confirmation, attempts = await _settle(original, device_id, folder, read, capture)
            if confirmation is not None:
                final = confirmation
                preserved = _comparison(start, final, device_id)
                observed = registry(final["http"]["/sources"], device_id)
                if observed == original:
                    status = "RECOVERED"

    preserved["source_accounts"] = observed == original
    verified = all(preserved.values())
    result: dict[str, object] = {
        "status": "VERIFIED" if verified else "STATE_DIFFERENCE",
        "verified": verified, "preserved": preserved, "endpoint_restart_observed": True,
        "volume_before": _volume(start["http"]["/volume"]),
        "volume_after": _volume(final["http"]["/volume"]),
        "source_registry_changed": not preserved["source_accounts"],
        "source_recheck": {"status": status, "attempts": attempts},
        "source": parse_xml(final["http"]["/now_playing"]).get("source", ""),
        "end_sha256": end["sha256"], "playback_resumed": False, "volume_commands": 0,
    }
    if final is not end:
        result["recheck_sha256"] = final["sha256"]
    return result
