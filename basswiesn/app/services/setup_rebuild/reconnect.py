"""Read-only post-setup observation: listener identity is not control readiness."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from xml.etree.ElementTree import ParseError

import httpx

from basswiesn.app.services.preset_observation import validated_preset_count
from basswiesn.app.services.radio_snapshot import SnapshotReader, snapshot_root

IdentityProbe = Callable[[], Awaitable[dict[str, Any]]]
_OFFLINE = (httpx.ConnectError, httpx.ConnectTimeout, ConnectionError)
_TRANSIENT = (httpx.HTTPStatusError, httpx.TransportError, ConnectionError, TimeoutError, ParseError)


async def wait_for_identity(
    identify: IdentityProbe, *, timeout: int, require_reboot: bool,
) -> dict[str, Any]:
    """Pairing may restart a listener. A reboot MUST show a connection loss.

    Some radios acknowledge the reboot before the old listener stops serving
    /info. An HTTP error, slow read or partial XML is not a connection loss.
    Identity and profile failures from the adapter are never retried.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    offline_seen = False
    last_error = "radio identity not verified"
    while loop.time() < deadline:
        try:
            identity = await identify()
        except _OFFLINE as exc:
            offline_seen = True
            last_error = type(exc).__name__
        except _TRANSIENT as exc:
            last_error = type(exc).__name__
        else:
            if identity.get("verified") is True and (not require_reboot or offline_seen):
                return identity
        await asyncio.sleep(2)
    if require_reboot and not offline_seen:
        raise RuntimeError("radio never entered the offline phase after reboot")
    raise RuntimeError(last_error)


# 2015/2016 can mean a missing or not-yet-ready handler on boot. /now_playing
# is deliberately not required: a newly reset radio can legitimately return
# 5xx for that volatile read while all three persistent handlers are ready.
CONTROL_HANDLERS = ("/sources", "/presets", "/volume")
PERSISTENT_HANDLERS = ("/info", "/networkInfo", *CONTROL_HANDLERS)


async def read_persistent(reader: SnapshotReader, path: str, device_id: str) -> str:
    """The same response must be acceptable for both readiness and backup."""
    if path not in PERSISTENT_HANDLERS or not device_id.strip():
        raise ValueError("invalid setup observation target")
    raw = await reader.get_xml(path)
    if path == "/presets":
        validated_preset_count(raw, device_id)
    else:
        root = snapshot_root(raw, path.removeprefix("/"), device_id)
        if path == "/info" and not root.get("deviceID"):
            raise ValueError("missing setup /info identity")
    return raw


async def wait_for_control(
    identify: IdentityProbe, reader: SnapshotReader, *, device_id: str, timeout: int,
) -> dict[str, Any]:
    """Observe all handlers in one pass following an exact profile match.

    A stale response from a handler invalidates the entire pass, including
    /info. A rejected identity at /info itself aborts setup immediately.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    attempts = 0
    last_error = "required setup handlers did not become ready"
    while loop.time() < deadline:
        attempts += 1
        try:
            identity = await identify()
            if identity.get("verified") is True:
                try:
                    for path in CONTROL_HANDLERS:
                        await read_persistent(reader, path, device_id)
                except ValueError as exc:
                    last_error = type(exc).__name__
                else:
                    return {
                        "listener_identity_verified": True,
                        "control_plane_ready": True,
                        "readiness_attempts": attempts,
                        "readiness_endpoints": sorted(CONTROL_HANDLERS),
                    }
            else:
                last_error = "identity listener is not verified"
        except _TRANSIENT as exc:
            last_error = type(exc).__name__
        await asyncio.sleep(2)
    raise RuntimeError(f"SETUP_CONTROL_PLANE_NOT_READY: {last_error}")
