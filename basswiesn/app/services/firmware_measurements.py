"""Optional counters, not a feature blacklist. Never cache a measured value."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from threading import Lock
from time import monotonic
from typing import Literal, Protocol

import httpx

from basswiesn.app.services.radio_notifications import bound_xml, check_observation_ids
from basswiesn.app.services.setup_rebuild.profiles.base import DeviceFacts

Path = Literal["/bluetoothInfo", "/outputLatency"]


class Reader(Protocol):
    async def get_xml(self, path: str) -> str: ...


@dataclass(frozen=True)
class Measurement:
    state: str
    value: int | None = None
    deferred: bool = False


# A missing route on one build is not evidence about another radio, even
# with the same model name. A read timeout is weaker still. Bounded and
# process-local: no persisted failure, peer names, XML or automatic retry.
_pauses: OrderedDict[tuple[DeviceFacts, Path], tuple[float, Measurement]] = OrderedDict()
_lock = Lock()


async def _read(client: Reader, facts: DeviceFacts, path: Path, parse: Callable[[str, str], int | None]) -> Measurement:
    # Older, sparse inventories may have no usable profile. Preserve their
    # single legacy probe; never infer support from a name or platform alone.
    if facts.model and facts.firmware:
        try:
            directory = await client.get_xml("/supportedURLs")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            # A missing directory says nothing about either optional path.
        else:
            root = bound_xml(directory, facts.device_id, "supportedURLs")
            check_observation_ids(root, facts.device_id)
            locations = [item.get("location") for item in root.findall("URL")]
            if not all(locations):
                return Measurement("INVALID_RESPONSE")
            if path not in locations:
                return Measurement("NOT_ADVERTISED")
            if locations.count(path) != 1:
                return Measurement("INVALID_RESPONSE")
    try:
        # Keep the read surfaces explicit for the device-access inventory.
        if path == "/bluetoothInfo":
            xml = await client.get_xml("/bluetoothInfo")
        else:
            xml = await client.get_xml("/outputLatency")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return Measurement("NOT_FOUND")
        raise
    value = parse(xml, facts.device_id)
    return Measurement("READ_BACK", value) if value is not None else Measurement("UNCONFIRMED")


async def measure(client: Reader, facts: DeviceFacts, path: Path,
                  parse: Callable[[str, str], int | None]) -> Measurement:
    key = facts, path
    with _lock:
        if key in _pauses:
            until, previous = _pauses[key]
            if until > monotonic():
                return replace(previous, deferred=True)
            del _pauses[key]
    try:
        # The directory check and the probe share one optional read budget.
        async with asyncio.timeout(2):
            result = await _read(client, facts, path, parse)
    except (TimeoutError, httpx.TimeoutException):
        result = Measurement("TIMEOUT")
    except (httpx.HTTPError, OSError):
        return Measurement("UNAVAILABLE")
    except ValueError as exc:
        if str(exc) == "IDENTITY_MISMATCH":
            raise
        result = Measurement("INVALID_RESPONSE")
    if result.state in {"TIMEOUT", "INVALID_RESPONSE", "NOT_FOUND", "NOT_ADVERTISED"}:
        delay = 900 if result.state in {"NOT_FOUND", "NOT_ADVERTISED"} else 60
        with _lock:
            _pauses[key] = monotonic() + delay, result
            if len(_pauses) > 256:
                _pauses.popitem(last=False)
    return result
