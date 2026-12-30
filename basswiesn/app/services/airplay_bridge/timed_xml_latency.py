"""Bounded, in-memory XML client timings for an explicitly armed timed trial."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic_ns
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from basswiesn.app.services.device_settings_writer import XmlClient


_ROUTES = {
    ("GET", "/info"): "GET_INFO",
    ("GET", "/sources"): "GET_SOURCES",
    ("GET", "/now_playing"): "GET_NOW_PLAYING",
    ("GET", "/presets"): "GET_PRESETS",
    ("GET", "/volume"): "GET_VOLUME",
    ("GET", "/getZone"): "GET_ZONE",
    ("GET", "/standby"): "GET_STANDBY",
    ("POST", "/volume"): "POST_VOLUME",
    ("POST", "/key"): "POST_KEY",
    ("POST", "/select"): "POST_SELECT",
}
_PHASES = ("PREPARING_RADIO", "VERIFYING_RADIO", "STREAMING", "CLOSING")


@dataclass(slots=True)
class _Timing:
    calls: int = 0
    raised: int = 0
    total_ns: int = 0
    max_ns: int = 0


class XmlLatency:
    """Per room, never a request timeline. No XML, URL or target in a bucket."""

    def __init__(self) -> None:
        self._stats: dict[tuple[str, str], _Timing] = {}

    def snapshot_ms(self) -> dict[str, dict[str, dict[str, int]]]:
        result: dict[str, dict[str, dict[str, int]]] = {}
        for (phase, route), row in self._stats.items():
            # A trial has at most 600 s plus 100 s for cleanup. Omit an
            # out-of-budget observation rather than publishing a clipped sum.
            if row.calls <= 10_000 and row.total_ns <= 700_000_000_000:
                result.setdefault(phase, {})[route] = {
                    "calls": row.calls, "raised": row.raised,
                    "total": row.total_ns // 1_000_000, "max": row.max_ns // 1_000_000,
                }
        return result

    async def observe(self, stage: str, method: str, path: str, call: Awaitable[str]) -> str:
        route = _ROUTES.get((method, path))
        if route is None or stage not in _PHASES:
            return await call
        start = monotonic_ns()
        returned = False
        try:
            response = await call
            returned = True
            return response
        finally:
            # Cancellation, timeout and transport errors must propagate
            # unchanged. A raised call says nothing about write delivery.
            elapsed = max(0, monotonic_ns() - start)
            row = self._stats.setdefault((stage, route), _Timing())
            row.calls += 1
            row.raised += int(not returned)
            row.total_ns += elapsed
            row.max_ns = max(row.max_ns, elapsed)


class MeasuredXmlClient:
    def __init__(self, client: XmlClient, phase: Callable[[], str], latency: XmlLatency) -> None:
        self._client, self._phase, self._latency = client, phase, latency

    async def get_xml(self, path: str) -> str:
        return await self._latency.observe(self._phase(), "GET", path, self._client.get_xml(path))

    async def post_xml(self, path: str, xml: str) -> str:
        return await self._latency.observe(self._phase(), "POST", path, self._client.post_xml(path, xml))
