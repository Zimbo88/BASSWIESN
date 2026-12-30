"""Private BMX source for one explicitly pinned timed AirPlay LAB target."""

from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from time import monotonic_ns
from urllib.parse import urlsplit

from sqlalchemy.orm import Session
from starlette.types import Message, Receive, Scope, Send

from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.models import Device, Station
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.radio_snapshot import RadioSnapshot
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor
from basswiesn.app.services.playback_safety_gate import (
    TIMED_AIRPLAY_REFERENCE_PREFIX, PlaybackSafetyGateError, load_playback_safety_gate, provider_gate_result,
)
from basswiesn.app.services.protected_devices import is_device_access_protected

from .pilot_provider import PilotProvider
from .runtime_contract import validate_numeric_ipv4
from .timed_provider_plan import TimedProviderTargetPlan

_STATION_NAME = "AP2 Timed LAB"
_RUN_NONCE = re.compile(r"[a-f0-9]{32}")


@dataclass(slots=True)
class OrionDiagnostics:
    """Event-loop-local aggregates. No request-derived keys or payload storage."""

    requests: int = 0
    http_200: int = 0
    http_403: int = 0
    http_429: int = 0
    http_503: int = 0
    http_other: int = 0
    http_no_status: int = 0
    http_total_ns: int = 0
    http_max_ns: int = 0
    gate_started: int = 0
    gate_verified: int = 0
    gate_timeout: int = 0
    gate_failed: int = 0
    gate_cancelled: int = 0
    gate_total_ns: int = 0
    gate_max_ns: int = 0

    def snapshot(self) -> dict[str, int]:
        return {
            "requests": self.requests,
            "http_200": self.http_200, "http_403": self.http_403,
            "http_429": self.http_429, "http_503": self.http_503,
            "http_other": self.http_other, "http_no_status": self.http_no_status,
            "http_total_ms": self.http_total_ns // 1_000_000, "http_max_ms": self.http_max_ns // 1_000_000,
            "gate_started": self.gate_started, "gate_verified": self.gate_verified,
            "gate_timeout": self.gate_timeout, "gate_failed": self.gate_failed,
            "gate_cancelled": self.gate_cancelled,
            "gate_total_ms": self.gate_total_ns // 1_000_000, "gate_max_ms": self.gate_max_ns // 1_000_000,
        }


def staged_timed_volume(listening_volume: int | None) -> int:
    """Use a low *temporary* level only for the existing source safety gate."""
    if listening_volume is None:
        return 1
    if type(listening_volume) is not int or not 0 <= listening_volume <= 100:
        raise ValueError("AIRPLAY_TIMED_LISTENING_VOLUME_INVALID")
    # PilotSource requires a 1..10 staging setting. A pre-existing zero is
    # restored before any PCM is released, so its temporary 1 remains silent.
    return min(5, max(1, listening_volume))


def _validate_binding(target: TimedProviderTargetPlan, base_url: str) -> None:
    target.validate()
    parsed = urlsplit(base_url)
    bmx_host = str(validate_numeric_ipv4(parsed.hostname or ""))
    if (
        target.device_id != target.device_id.strip().upper()
        or len(target.device_id) > 128
        or parsed.port is None
        or not 1024 <= parsed.port <= 65535
        or (bmx_host, parsed.port) == (target.provider_host, target.provider_port)
        or base_url != f"http://{bmx_host}:{parsed.port}"
        or bmx_host == target.radio_ip
        or is_device_access_protected(target.radio_ip, target.device_id)
        or is_device_access_protected(target.provider_host)
        or is_device_access_protected(bmx_host)
    ):
        raise ValueError("AIRPLAY_TIMED_PROVIDER_BINDING_INVALID")


def _station_reference(target: TimedProviderTargetPlan, run_nonce: str, base_url: str) -> tuple[str, str]:
    if not _RUN_NONCE.fullmatch(run_nonce):
        raise ValueError("AIRPLAY_TIMED_PROVIDER_NONCE_INVALID")
    key = f"airplay-timed-{target.instance_id}-{run_nonce}"
    return key, base_url + TIMED_AIRPLAY_REFERENCE_PREFIX + key


def new_timed_lab_station(
    target: TimedProviderTargetPlan, *, base_url: str, run_nonce: str,
) -> Station:
    """Construct an unsaved catalog row. The HTTP reference is not an audio route."""
    _validate_binding(target, base_url)
    key, reference = _station_reference(target, run_nonce, base_url)
    # Keep the APServer transport out of the DB, generic stream probes, and
    # encoded station data. Only the dedicated station callback discloses it.
    return Station(
        name=_STATION_NAME,
        stream_url=reference,
        stream_url_original=reference,
        stream_url_resolved=reference,
        stream_format="",
        stream_mime="",
        stream_codec="",
        image_url="",
        provider="LOCAL_INTERNET_RADIO",
        provider_station_id=key,
        internal=True,
        lab_only=True,
        purpose="airplay_bridge",
    )


class TimedPilotProvider(PilotProvider):
    """Share the existing private ingress; tighten the station-release gate."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        station: Station,
        target: TimedProviderTargetPlan,
        base_url: str,
        guard: Callable[[], None],
        safe_volume: int = 1,
        orion: OrionDiagnostics | None = None,
        trial_nonrealtime: bool = False,
        require_station_request: bool = False,
    ) -> None:
        _validate_binding(target, base_url)
        if type(trial_nonrealtime) is not bool:
            raise ValueError("AIRPLAY_TIMED_PROVIDER_PROFILE_INVALID")
        if type(safe_volume) is not int or not 0 <= safe_volume <= 5:
            raise ValueError("AIRPLAY_TIMED_PROVIDER_SAFE_VOLUME_INVALID")
        key, reference = _station_reference(target, (station.provider_station_id or "")[-32:], base_url)
        if (
            type(station.id) is not int
            or station.id <= 0
            or station.provider_station_id != key
            or station.name != _STATION_NAME
            or (station.stream_url, station.stream_url_original, station.stream_url_resolved) != (reference,) * 3
            or any((station.stream_format, station.stream_mime, station.stream_codec, station.image_url))
            or station.provider != "LOCAL_INTERNET_RADIO"
        ):
            raise ValueError("AIRPLAY_TIMED_PROVIDER_STATION_INVALID")
        self._target = target
        self.orion = orion if orion is not None else OrionDiagnostics()
        self._require_station_request = require_station_request
        self._station_sent = asyncio.Event()
        self._selection_ack = asyncio.Event()
        self._gate_id: str | None = None
        self._held_check: Callable[[], Awaitable[None]] | None = None
        self._claimed = False
        self._safe_volume = safe_volume
        self._current_reserved = False
        self._current_stage: int | None = None
        self.timed_station_key = key
        super().__init__(session_factory, station=station, peers={target.radio_ip: target.device_id},
                         base_url=base_url, guard=guard)
        # Use a single spelling on /select, the Orion GET and exact radio
        # readback. The private URL-safe token needs no escaped '=' padding.
        self.encoded = self.encoded.rstrip("=")
        self.location = f"{base_url}{ORION_STATION_PATH}?data={self.encoded}"
        if trial_nonrealtime:
            # Compare a different APServer buffering policy, not a different
            # station. Only the gated, per-owner response carries this hint.
            audio = self.station_payload["audio"]
            audio["isRealtime"] = audio["streams"][0]["isRealtime"] = False

    @property
    def target(self) -> TimedProviderTargetPlan:
        return self._target

    @property
    def safe_volume(self) -> int:
        return self._current_stage if self._current_stage is not None else self._safe_volume

    def reserve_current_volume(self) -> Callable[[Device, RadioSnapshot], int]:
        """One binding for a live-level source, never a provider-side guess.

        A request arriving before the owner's first snapshot cannot use the
        provisional level of one. A snapshot only sets the expected level;
        the independent post-select mute and level gate is still mandatory.
        """
        if self._current_reserved or self._safe_volume != 1:
            raise ValueError("AIRPLAY_TIMED_PROVIDER_VOLUME_ALREADY_BOUND")
        self._current_reserved = True

        def bind(device: Device, first: RadioSnapshot) -> int:
            if (self._current_stage is not None or device_fingerprint(device) != self.target.fingerprint
                    or not device_lock(self.target.device_id).owned_by_current_task()):
                raise ValueError("AIRPLAY_TIMED_PROVIDER_VOLUME_SCOPE_CHANGED")
            level, muted = first.volume
            if (type(level) is not int or not 0 <= level <= 100 or muted is not False
                    or first.selection.source != "STANDBY" or not first.zone.standalone(self.target.device_id)):
                raise ValueError("AIRPLAY_PILOT_REQUIRES_STANDALONE_UNMUTED_STANDBY")
            self.guard()
            # Retain the original low staging policy for zero and levels
            # outside the established 1..5 safe startup range.
            self._current_stage = level if 1 <= level <= 5 else 1
            return self._current_stage

        return bind

    def content_item_xml(self) -> str:
        item = ET.Element("ContentItem", source="LOCAL_INTERNET_RADIO", type="stationurl", location=self.location)
        ET.SubElement(item, "itemName").text = _STATION_NAME
        return ET.tostring(item, encoding="unicode")

    @staticmethod
    def fingerprint(station: Station) -> tuple[object, ...]:
        return PilotProvider.fingerprint(station) + (
            station.provider, station.stream_url_original, station.stream_format,
            station.stream_mime, station.stream_codec, station.image_url,
        )

    def _reference_descriptor(self, station: Station) -> StationDescriptor:
        # The opaque reference has no resolved destination before the gate.
        # Repeating it here needlessly lengthens the radio's ContentItem.
        return StationDescriptor(station.name, station.stream_url, "", str(station.id))

    def _response_descriptor(self, reference: StationDescriptor) -> StationDescriptor:
        stream = self._target.stream_url
        return replace(reference, stream_url=stream, stream_url_resolved=stream)

    def _checked_device(self, db: Session, peer: str, identity: str) -> Device:
        if (peer, identity) != (self._target.radio_ip, self._target.device_id):
            raise ValueError("AIRPLAY_TIMED_PROVIDER_PEER_UNVERIFIED")
        device = super()._checked_device(db, peer, identity)
        if (
            device_fingerprint(device) != self._target.fingerprint
            or is_device_access_protected(self._target.provider_host)
            or is_device_access_protected(urlsplit(self.base_url).hostname)
        ):
            raise ValueError("AIRPLAY_TIMED_PROVIDER_TARGET_CHANGED")
        return device

    def _provider_released(self, gate: dict[str, object]) -> bool:
        if not gate or (self._current_reserved and self._current_stage is None):
            # Legacy MP3 pilot behavior permits the absent gate. Timed PCM
            # must never disclose its URL on that path or after gate cleanup.
            return False
        if gate.get("device_id") != self._target.device_id or gate.get("safe_volume") != self.safe_volume:
            raise PlaybackSafetyGateError("AIRPLAY_TIMED_PROVIDER_GATE_SCOPE_CHANGED")
        result = provider_gate_result(gate)
        return result is not None and result.get("state") == "VERIFIED"

    @property
    def silent_handoff(self) -> bool:
        return self._held_check is not None

    def bind_silent_owner(self, check: Callable[[], Awaitable[None]]) -> None:
        if self._held_check is not None or self.orion.requests or self._current_reserved:
            raise ValueError("AIRPLAY_TIMED_DESCRIPTOR_ALREADY_BOUND")
        self._held_check = check

    async def confirm_selection(self, gate_id: str) -> None:
        if (not self._held_check or self._selection_ack.is_set() or not self._current_reserved
                or not re.fullmatch(r"[a-f0-9]{32}", gate_id)):
            raise PlaybackSafetyGateError("AIRPLAY_TIMED_DESCRIPTOR_OUT_OF_SCOPE")
        self.guard()
        self._gate_id = gate_id
        self._selection_ack.set()
        async with asyncio.timeout(3):
            await self._station_sent.wait()
        self.guard()

    def _checked_handoff(self, peer: str, identity: str, *, verified: bool) -> None:
        with self.factory() as db:
            self._checked_device(db, peer, identity)
            gate = self._load_gate(db, identity)
            if (not self._gate_id or gate.get("gate_id") != self._gate_id
                    or gate.get("station_id") != self.station_id or gate.get("expired") is not False
                    or self._current_stage is None or type(gate.get("safe_volume")) is not int
                    or gate.get("safe_volume") != self._current_stage or gate.get("mute_required") is not True
                    or gate.get("state") != ("VERIFIED" if verified else "ARMED")
                    or self._provider_released(gate) is not verified):
                raise PlaybackSafetyGateError("AIRPLAY_TIMED_DESCRIPTOR_SCOPE_CHANGED")

    async def await_station_response(self) -> None:
        """Join this one-use provider's response, not another room's or a previous trial's."""
        if self._held_check:
            if not self._claimed or not self._station_sent.is_set():
                raise PlaybackSafetyGateError("AIRPLAY_TIMED_DESCRIPTOR_NOT_SENT")
            await self._held_check()
            self._checked_handoff(self.target.radio_ip, self.target.device_id, verified=True)
            self.guard()
            self.orion.gate_verified += 1
            return
        if not self._require_station_request and not self.orion.requests:
            # An injected XML-only transport has no HTTP client. If a
            # callback actually arrived it must complete even in that case.
            return
        self.guard()
        async with asyncio.timeout(2.0):
            await self._station_sent.wait()
        self.guard()

    def _load_gate(self, db: Session, identity: str) -> dict[str, object]:
        return load_playback_safety_gate(db, identity, timed_station_key=self.timed_station_key)

    async def _await_gate(self, peer: str, identity: str) -> None:
        stats = self.orion
        stats.gate_started += 1
        start = monotonic_ns()
        try:
            if self._held_check is not None:
                # Only a one-shot, independently muted runtime can supply
                # this descriptor. This is not a VERIFIED playback gate.
                if self._claimed:
                    raise PlaybackSafetyGateError("AIRPLAY_TIMED_DESCRIPTOR_REPLAY")
                self._claimed = True
                async with asyncio.timeout(3):
                    await self._selection_ack.wait()
                    self.guard()
                    self._checked_handoff(peer, identity, verified=False)
                    await self._held_check()
                    self._checked_handoff(peer, identity, verified=False)
                    self.guard()
                return
            await super()._await_gate(peer, identity)
        except asyncio.CancelledError:
            stats.gate_cancelled += 1
            raise
        except TimeoutError:
            stats.gate_timeout += 1
            raise
        except Exception:
            stats.gate_failed += 1
            raise
        else:
            stats.gate_verified += 1
        finally:
            elapsed = max(0, monotonic_ns() - start)
            stats.gate_total_ns += elapsed
            stats.gate_max_ns = max(stats.gate_max_ns, elapsed)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (scope["type"] != "http" or scope.get("method") != "GET"
                or scope.get("path") != ORION_STATION_PATH
                or canonical_peer(str((scope.get("client") or ("", 0))[0])) != self.target.radio_ip):
            return await super().__call__(scope, receive, send)

        # Count even pre-gate refusals. ASGI response start proves neither
        # delivery to the radio nor an APServer connection or audible output.
        stats = self.orion
        stats.requests += 1
        start = monotonic_ns()
        status: int | None = None

        async def observe(message: Message) -> None:
            nonlocal status
            if status is None and message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            if status == 200 and message["type"] == "http.response.body" and not message.get("more_body", False):
                # Local handoff only. The silent pull and actual PLAY readback
                # remain independent mandatory conditions for PCM release.
                self._station_sent.set()

        try:
            await super().__call__(scope, receive, observe)
        finally:
            elapsed = max(0, monotonic_ns() - start)
            stats.http_total_ns += elapsed
            stats.http_max_ns = max(stats.http_max_ns, elapsed)
            if status is None:
                stats.http_no_status += 1
            elif status == 200:
                stats.http_200 += 1
            elif status == 403:
                stats.http_403 += 1
            elif status == 429:
                stats.http_429 += 1
            elif status == 503:
                stats.http_503 += 1
            else:
                stats.http_other += 1
