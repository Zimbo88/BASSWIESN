"""Opt-in, single-shot recovery of confirmed local live-radio end-of-stream.

No startup scan, six-hour timer, volume command, preset write or retry of an
ambiguous POST. Only the cloud process schedules work, after an incoming native
report. Durable generation and compare-and-swap prevent duplicate writes across
workers. A restarted process never replays old pending jobs.
"""
from __future__ import annotations

import asyncio
import ipaddress
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit
from uuid import uuid4
from xml.etree import ElementTree as ET

from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.services.dlna_metadata import is_dlna_callback
from basswiesn.app.models import Device, RuntimeState, Setting, Station
from basswiesn.app.services import live_radio_ledger as ledger
from basswiesn.app.services import live_radio_reports as reports
from basswiesn.app.services.device_policy import device_lock, policy_for_device
from basswiesn.app.services.device_settings_writer import ClientFactory, XmlClient, verify_settings_identity
from basswiesn.app.services.device_state import load_runtime_state
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.direct_selection import Selection, _source_ready
from basswiesn.app.services.live_radio_ledger import (
    ReconnectStopped, RecoveryBackup, cancel as cancel, command_target as command_target,
)
from basswiesn.app.services.logo_validation import validate_logo_reference
from basswiesn.app.services.network_security import validate_outbound_http_url
from basswiesn.app.services.orion import StationDescriptor, station_contract_key, station_location
from basswiesn.app.services.playback_observations import parse_iso
from basswiesn.app.services.protected_devices import is_protected_device, require_unprotected_device
from basswiesn.app.services.radio_signals import blocks_automatic_restart
from basswiesn.app.services.radio_snapshot import PATHS, RadioSnapshot, snapshot_root
from basswiesn.app.services.stream_compat import probe_stream_reachability
from basswiesn.app.services.xml import content_item_xml

# Keep existing callers and report fault injection on one persistence seam.
state = ledger.state
_compare_store = ledger.compare_store
PREFIX = ledger.PREFIX
FRESH_SECONDS = reports.FRESH_SECONDS
RECENT_PROGRESS_SECONDS = reports.RECENT_PROGRESS_SECONDS
COOLDOWN_SECONDS = reports.COOLDOWN_SECONDS
MAX_ATTEMPTS_PER_HOUR = reports.MAX_ATTEMPTS_PER_HOUR
DELAY_SECONDS = 5
# BoseApp source selection has two independently observed acknowledgement
# phases, each with a five-second firmware timeout.  Read-only confirmation
# therefore spans both phases plus a small scheduler margin; the write itself
# remains single-shot and is never replayed on a late readback.
READBACK_POLL_INTERVAL_SECONDS = 2
READBACK_ATTEMPTS = 6

StreamProbe = Callable[[str], Awaitable[Mapping[str, object]]]


class _Peer(Protocol):
    @property
    def host(self) -> str: ...


class _ProviderRequest(Protocol):
    @property
    def client(self) -> _Peer | None: ...

    @property
    def headers(self) -> Mapping[str, str]: ...


def enabled(db: Session, device_id: str) -> bool:
    row = db.query(Setting).filter_by(key=ledger.key(device_id)).one_or_none()
    return row is not None and row.value == "true"


def preference(db: Session, device_id: str) -> dict[str, Any]:
    _row, value = state(db, device_id)
    phase = value.get("phase", "IDLE")
    if phase in {"PENDING", "ATTEMPTED"} and time.time() - value.get("finish_at", 0) > FRESH_SECONDS:
        phase = "EXPIRED"
    # Historical evidence for this profile is not a hardware test of the
    # queried unit, a live readback, or permission to write to a new profile.
    evidence = None
    device = db.query(Device).filter_by(device_id=device_id).one_or_none()
    if device and device.info_xml and not is_protected_device(device):
        try:
            profile = verify_settings_identity(device, device.info_xml)
        except (ValueError, ET.ParseError):
            profile = None
        if (profile == "soundtouch-30-scm-27.0.6.46330.5043500"
                and device.model.strip().casefold() == "soundtouch 30"):
            evidence = {"profile": profile, "station": "Bayern 3", "date": "2026-11-26",
                        "devices_tested": 1, "natural_finish_seconds": 21604,
                        "outcome": "AUDIBLE_RECOVERY_OBSERVED"}
    return {"enabled": enabled(db, device_id), "state": phase,
            **ledger.outcome(db, device_id, value), "volume_action": "NONE",
            "requires_new_playback": True, "hardware_validation": "OPEN",
            "profile_evidence": evidence}


def save_preference(db: Session, device_id: str, value: object) -> dict[str, Any]:
    if type(value) is not bool:
        raise ValueError("enabled must be boolean")
    row = db.query(Setting).filter_by(key=ledger.key(device_id)).one_or_none()
    if row is None:
        row = Setting(key=ledger.key(device_id))
        db.add(row)
    row.value = "true" if value else "false"
    # Changing preference cannot arm an already-ended session.
    cancel(db, device_id)
    db.commit()
    return preference(db, device_id)


def _native_peer(request: _ProviderRequest, device: Device) -> bool:
    try:
        return (request.client is not None
                and ipaddress.ip_address(request.client.host) == ipaddress.ip_address(device.ip_address))
    except ValueError:
        return False


def is_lab_audio(*urls: object) -> bool:
    """Reserve both relay paths; never infer a one-shot from its display name."""
    for url in urls:
        if not isinstance(url, str):
            continue
        try:
            path = unquote(urlsplit(url).path)
        except ValueError:
            continue
        if path.startswith(("/lab-stereo/", "/lab-notice/")):
            return True
    return False


def _finite_audio(*urls: object) -> bool:
    # FINISH is expected for a file, even after minutes of TIMED events.
    # DLNA still needs its ordinary Orion metadata and reporting responses.
    return is_lab_audio(*urls) or is_dlna_callback(*urls)


def _stored_lab(value: dict[str, Any]) -> bool:
    descriptor = value.get("descriptor")
    return isinstance(descriptor, dict) and _finite_audio(
        descriptor.get("stream_url"), descriptor.get("stream_url_resolved")
    )


def _disarm_lab(db: Session, row: RuntimeState, value: dict[str, Any]) -> None:
    # Don't keep the old selection armed through an interruption. Preserve
    # the cooldown across the later, explicitly verified station return.
    if not _compare_store(db, row, {
        "generation": str(uuid4()), "phase": "CANCELLED",
        "attempts": value.get("attempts", []), "last_result": value.get("last_result"),
    }):
        # A concurrent START/TIMED or another selection changed ownership.
        # Do not publish a ticket while cancellation is uncertain.
        raise ValueError("RECONNECT_SESSION_CHANGED")


def observe_contract(
    db: Session, request: _ProviderRequest, device: Device, descriptor: StationDescriptor,
) -> None:
    """Bind only a new native selection while opt-in is already enabled."""
    if not enabled(db, device.device_id) or not _native_peer(request, device):
        return
    require_unprotected_device(device, action="live_reconnect_registration")
    row, old = state(db, device.device_id)
    if _finite_audio(descriptor.stream_url, descriptor.stream_url_resolved):
        if row is not None:
            _disarm_lab(db, row, old)
        return
    now = time.time()
    # Never retain/replay a previously resolved signed CDN URL.
    descriptor = replace(descriptor, stream_url_resolved="")
    ledger.store(db, device.device_id, {
        "generation": str(uuid4()), "phase": "ARMED", "created": now,
        "station_id": station_contract_key(descriptor), "descriptor": asdict(descriptor),
        "provider_host": request.headers.get("host", ""),
        "ip_address": device.ip_address,
        "attempts": [t for t in old.get("attempts", []) if now - t < 3600],
        "last_result": old.get("last_result"),
    })


def observe_report(
    db: Session, request: _ProviderRequest, device: Device, station_id: str, fields: Mapping[str, object],
) -> str | None:
    """Return a generation to schedule; never open a transport here."""
    if not enabled(db, device.device_id) or not _native_peer(request, device):
        return None
    row, value = state(db, device.device_id)
    if not row or value.get("station_id") != station_id:
        return None
    if _stored_lab(value):
        # A pre-upgrade row may already contain an expiring local ticket.
        _disarm_lab(db, row, value)
        return None
    change = reports.report_transition(value, fields, time.time(), device.ip_address)
    return _persist_change(db, device.device_id, row, value, change)


def _persist_change(
    db: Session, device_id: str, row: RuntimeState, value: dict[str, Any], change: reports.ReportChange,
) -> str | None:
    if change is None:
        return None
    if change == "CANCEL":
        value.update(phase="CANCELLED", generation=str(uuid4()))
    elif change == "COOLDOWN":
        value.update(phase="CANCELLED", last_result="COOLDOWN")
    else:
        value.update(change)
    generation = None
    if value["phase"] == "PENDING":
        generation = value.get("generation")
        if not isinstance(generation, str) or not generation:
            raise ValueError("invalid reconnect generation")
    # No scheduler call or journal entry can be based on stale evidence.
    if not _compare_store(db, row, value):
        return None
    if change == "COOLDOWN":
        ledger.record_result(db, device_id, value["generation"], "COOLDOWN")
    return generation


class ReconnectOutcomeUnknown(Exception):
    """The single write may have happened, but final state is not established."""


async def public_stream_probe(url: str) -> Mapping[str, object]:
    return await probe_stream_reachability(url, public_only=True)


class LiveRadioReconnect:
    def __init__(
        self, session_factory: Callable[[], Session], *,
        client_factory: ClientFactory = SoundTouchClient, probe: StreamProbe = public_stream_probe,
    ) -> None:
        self.session_factory = session_factory
        self.client_factory = client_factory
        self.probe = probe
        self.tasks: dict[tuple[str, str], asyncio.Task[None]] = {}

    def schedule(self, device_id: str, generation: str) -> None:
        key = (device_id, generation)
        if key in self.tasks:
            return
        task = asyncio.create_task(self.run(device_id, generation), name="live-radio-reconnect")
        self.tasks[key] = task
        task.add_done_callback(lambda done: self.tasks.pop(key, None))

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _current(
        self, device_id: str, generation: str, phases: set[str], *, claim: RecoveryBackup | None = None,
    ) -> tuple[Device, dict[str, Any]]:
        from basswiesn.app.services.write_guard import enforce_ip_write_guard
        with self.session_factory() as db:
            device = db.query(Device).filter_by(device_id=device_id).one_or_none()
            if device is None or not enabled(db, device_id):
                raise ReconnectStopped("DISABLED_OR_REMOVED")
            require_unprotected_device(device, action="live_radio_reconnect")
            enforce_ip_write_guard(db, device)
            verify_settings_identity(device, device.info_xml)
            _, runtime = load_runtime_state(db, device_id)
            if not policy_for_device(device, db, runtime_state=runtime).allow_invalid_source_recovery:
                raise ReconnectStopped("DEVICE_POLICY_BLOCKED")
            row, value = state(db, device_id)
            if row is not None and _stored_lab(value):
                _disarm_lab(db, row, value)
                db.commit()
                raise ReconnectStopped("LAB_INTERRUPTION")
            if (value.get("generation") != generation or value.get("phase") not in phases
                    or value.get("ip_address") != device.ip_address
                    or not 0 <= time.time() - value.get("finish_at", 0) <= FRESH_SECONDS):
                raise ReconnectStopped("SESSION_CHANGED_OR_EXPIRED")
            # A physical pause or standby may have no native STOP report.
            # Never transfer that veto to later, advancing playback.
            keepalive = runtime.get("playback_keepalive") or {}
            interrupted = parse_iso(keepalive.get("last_pause_or_standby_at"))
            if interrupted and interrupted.timestamp() >= value.get("progress_at", value["finish_at"]):
                raise ReconnectStopped("USER_STATE_OR_SOURCE_CHANGED")
            if claim is not None:
                claim.require(db)
            return device, value

    def _result(
        self, device_id: str, generation: str, result: str, *, claimed: bool = False,
    ) -> None:
        persisted = False
        with self.session_factory() as db:
            row, value = state(db, device_id)
            # Only the claiming worker may close ATTEMPTED. Duplicate deliveries
            # must not overwrite its readback or finish another generation.
            if (
                row
                and value.get("generation") == generation
                and value.get("phase") == ("ATTEMPTED" if claimed else "PENDING")
            ):
                value["last_result"] = result
                value["phase"] = "FINISHED"
                persisted = _compare_store(db, row, value)
                if persisted and not claimed:
                    ledger.record_result(db, device_id, generation, result)
                db.commit()
        write_masterlog(
            "live_radio_reconnect_result",
            device_id=device_id,
            result=result,
            volume_action="NONE",
            state_persisted=persisted,
        )

    async def run(self, device_id: str, generation: str) -> None:
        try:
            await asyncio.sleep(DELAY_SECONDS)
            async with device_lock(device_id):
                await self._run_locked(device_id, generation)
        except asyncio.CancelledError:
            # Never replay this job after shutdown/restart.
            raise
        except ReconnectStopped as exc:
            self._safe_result(device_id, generation, str(exc))
        except ReconnectOutcomeUnknown:
            self._safe_result(device_id, generation, "OUTCOME_UNKNOWN_AFTER_WRITE", claimed=True)
        except Exception as exc:
            self._safe_result(device_id, generation, "FAILED_" + type(exc).__name__)

    def _safe_result(
        self, device_id: str, generation: str, result: str, *, claimed: bool = False,
    ) -> None:
        try:
            self._result(device_id, generation, result, claimed=claimed)
        except Exception as exc:
            write_masterlog("live_radio_reconnect_storage_failed", error_type=type(exc).__name__)

    async def _run_locked(self, device_id: str, generation: str) -> None:
        device, value = self._current(device_id, generation, {"PENDING"})
        frozen = device_fingerprint(device)
        client = self.client_factory(
            device.ip_address, device_id=device_id,
            request_purpose="live_radio_reconnect", trigger="confirmed_live_eos",
        )
        attempt = _Attempt(self, device_id, generation, device, frozen, client)
        start = await attempt.start()
        selection = await attempt.prepare_selection(value)
        with self.session_factory() as db:
            backup = RecoveryBackup.save_start(db, device_id, generation, start.raw)
        await attempt.require_unchanged(start, selection)
        with self.session_factory() as db:
            claim = backup.claim(db)
        result = await attempt.dispatch_once(start, selection, claim)
        self._safe_result(device_id, generation, result, claimed=True)


@dataclass(frozen=True)
class _Attempt:
    """One immutable target and one transport per claimed recovery."""

    worker: LiveRadioReconnect
    device_id: str
    generation: str
    device: Device
    frozen: tuple[str, str, str, str, str]
    client: XmlClient

    async def identity(self) -> str:
        from basswiesn.app.services.write_guard import enforce_ip_write_guard

        with self.worker.session_factory() as db:
            current = db.query(Device).filter_by(device_id=self.device_id).one_or_none()
            if current is None or device_fingerprint(current) != self.frozen:
                raise ReconnectStopped("TARGET_CHANGED")
            enforce_ip_write_guard(db, current)
        info = snapshot_root(await self.client.get_xml("/info"), "info", self.device_id)
        if info.tag != "info" or info.get("deviceID", "").upper() != self.device_id.upper():
            raise ReconnectStopped("IDENTITY_MISMATCH")
        xml = ET.tostring(info, encoding="unicode")
        verify_settings_identity(self.device, xml)
        return xml

    def require_pending(self) -> None:
        self.worker._current(self.device_id, self.generation, {"PENDING"})

    async def read_before_write(self, path: str) -> str:
        self.require_pending()
        await self.identity()
        self.require_pending()
        return await self.client.get_xml(path)

    def require_inactive(self, xml: str) -> None:
        root = snapshot_root(xml, "nowPlaying", self.device_id)
        if blocks_automatic_restart(root):
            raise ReconnectStopped("RADIO_RESTRICTION_PRESENT")
        # Some firmware reports only an INVALID_SOURCE ContentItem. A
        # conflicting explicit play/pause/buffering state is never idle.
        if (root.get("source") != "INVALID_SOURCE"
                or root.findtext("playStatus") not in {None, "STOP_STATE", "INVALID_SOURCE"}):
            raise ReconnectStopped("USER_STATE_OR_SOURCE_CHANGED")

    async def start(self) -> RadioSnapshot:
        before = {"/info": await self.identity()}
        before["/now_playing"] = await self.read_before_write("/now_playing")
        self.require_inactive(before["/now_playing"])
        before["/getZone"] = await self.read_before_write("/getZone")
        zone = snapshot_root(before["/getZone"], "zone", self.device_id)
        if zone.get("master") or zone.findall(".//member"):
            raise ReconnectStopped("ZONE_ACTIVE_OR_UNKNOWN")
        for path, root_name in (("/volume", "volume"), ("/presets", "presets"), ("/sources", "sources")):
            before[path] = await self.read_before_write(path)
            snapshot_root(before[path], root_name, self.device_id)
        start = RadioSnapshot.parse(before, self.device_id)
        _source_ready(before["/sources"], self.device_id, Selection("LOCAL_INTERNET_RADIO", "", ""))
        return start

    async def prepare_selection(self, value: dict[str, Any]) -> str:
        # Consent may have changed during the last radio read or the probe.
        # Don't start another request or save a backup for a cancelled job.
        self.require_pending()
        descriptor = StationDescriptor(**value["descriptor"])
        if not validate_outbound_http_url(descriptor.stream_url, public_only=True).ok:
            raise ReconnectStopped("STREAM_TARGET_BLOCKED")
        # Never reuse the old signed resolution on the next provider request.
        probe = await asyncio.wait_for(self.worker.probe(descriptor.stream_url), timeout=15)
        self.require_pending()
        if probe.get("status") != "VALID" or not probe.get("reachable"):
            raise ReconnectStopped("STREAM_NOT_VERIFIED")
        resolved = probe.get("resolved_url", "")
        if not isinstance(resolved, str) or not validate_outbound_http_url(resolved, public_only=True).ok:
            raise ReconnectStopped("RESOLVED_TARGET_BLOCKED")
        with self.worker.session_factory() as db:
            location = station_location(
                replace(descriptor, stream_url_resolved=resolved), db=db, request_host=value["provider_host"],
            )
            art_setting = db.query(Setting).filter_by(key=f"station_art_mode:{self.device_id}").one_or_none()
            art_mode = art_setting.value if art_setting else "radio_symbol"
        if not validate_outbound_http_url(location).ok:
            raise ReconnectStopped("PROVIDER_TARGET_BLOCKED")
        return content_item_xml(
            Station(name=descriptor.name, stream_url=descriptor.stream_url, image_url=descriptor.image_url),
            location,
            include_container_art=(
                art_mode == "station_logo" and validate_logo_reference(descriptor.image_url)["valid"]
            ),
            empty_container_art=art_mode == "no_station_logo",
        )

    async def require_unchanged(self, start: RadioSnapshot, selection: str) -> None:
        device_id = self.device_id
        latest = {"/info": await self.identity()}
        for path in PATHS:
            latest[path] = await self.read_before_write(path)
        self.require_inactive(latest["/now_playing"])
        _source_ready(
            await self.read_before_write("/sources"), device_id,
            Selection.content(snapshot_root(selection, "ContentItem")),
        )
        if not start.same_state(RadioSnapshot.parse(latest, device_id)):
            raise ReconnectStopped("START_CHANGED")

    async def dispatch_once(self, start: RadioSnapshot, selection: str, claim: RecoveryBackup) -> str:
        transport_invoked = False
        transport_outcome = "NOT_INVOKED_AFTER_CLAIM"
        try:
            self.worker._current(self.device_id, self.generation, {"ATTEMPTED"})
            await self.identity()
            # No event-loop yield between the final intent/backup check and
            # invoking the transport. A lost reply permits readback only.
            self.worker._current(self.device_id, self.generation, {"ATTEMPTED"}, claim=claim)
            try:
                transport_invoked = True
                transport_outcome = "IN_FLIGHT"
                await self.client.post_xml("/select", selection)
                transport_outcome = "ACKNOWLEDGED"
            except Exception:
                transport_outcome = "RESPONSE_LOST"
            result, after = await self.readback(start, selection, transport_outcome == "RESPONSE_LOST")
            with self.worker.session_factory() as db:
                claim.complete(db, after, result, transport_outcome)
            return result
        except (Exception, asyncio.CancelledError) as exc:
            self._record_unknown(claim, type(exc).__name__, transport_invoked, transport_outcome)
            if isinstance(exc, asyncio.CancelledError):
                self.worker._safe_result(
                    self.device_id, self.generation, "OUTCOME_UNKNOWN_AFTER_CANCELLATION", claimed=True,
                )
                raise
            raise ReconnectOutcomeUnknown from exc

    def _record_unknown(
        self, claim: RecoveryBackup, failure_type: str, transport_invoked: bool, transport_outcome: str,
    ) -> None:
        try:
            with self.worker.session_factory() as db:
                claim.record_unknown(
                    db, failure_type=failure_type, transport_invoked=transport_invoked,
                    transport_outcome=transport_outcome,
                )
        except Exception as exc:
            write_masterlog(
                "live_radio_reconnect_outcome_record_failed",
                device_id=self.device_id,
                error_type=type(exc).__name__,
            )

    async def readback(
        self, start: RadioSnapshot, selection: str, uncertain: bool,
    ) -> tuple[str, dict[str, str]]:
        # The provider may already have armed the next generation. Recheck
        # identity and protection on every read, not the former generation.
        result = "OUTCOME_UNKNOWN" if uncertain else "SENT_NOT_CONFIRMED"
        after = {}
        desired = Selection.content(snapshot_root(selection, "ContentItem"))
        for _ in range(READBACK_ATTEMPTS):
            await asyncio.sleep(READBACK_POLL_INTERVAL_SECONDS)
            await self.identity()
            after["/now_playing"] = await self.client.get_xml("/now_playing")
            # A partial response is pending, never proof of PLAY_STATE.
            now = Selection.read(after["/now_playing"], self.device_id, allow_pending=True)
            if now.same_content(desired) and now.play_status == "PLAY_STATE":
                # A lost receipt cannot invalidate positive device readback.
                result = "PLAYBACK_VERIFIED"
                break
            if now.source == "STANDBY":
                result = "USER_STANDBY"
                break
        for path in ("/volume", "/getZone", "/presets"):
            await self.identity()
            after[path] = await self.client.get_xml(path)
        observed = RadioSnapshot.parse(after, self.device_id)
        if (observed.volume, observed.zone, observed.presets) != (start.volume, start.zone, start.presets):
            result = "READBACK_DIVERGED"
        return result, after
