"""Manual LAB recovery with durable START and identity-bound readback.

This legacy route may restore explicitly captured playback. The newer reboot
manager deliberately does not resume playback. Neither schedules this legacy
operation. Command acceptance is never verified reboot/restore success.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from time import monotonic
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree as ET

from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import get_settings
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import ConfigBackup, Device, Setting, Station, utc_now
from basswiesn.app.services.action_journal import record_action, record_transport_attempt
from basswiesn.app.services.action_preflight import action_preflight, port_open
from basswiesn.app.services.device_settings_writer import ClientFactory, IdentityMismatch, XmlClient, verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.device_ownership import DeviceBusy, DeviceLockUnavailable
from basswiesn.app.services.playback_state import close_open_sessions, confirm_playback_session
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.radio_snapshot import (
    CEILING_PATHS as CEILING_PATHS,
    PATHS as PATHS,
    RadioSnapshot,
    canonical_element,
    finish_ceiling_snapshot as finish_ceiling_snapshot,
    snapshot_root,
)

# Historical callers keep the same objects, not a second snapshot implementation.
RebootSnapshot = RadioSnapshot
_root = snapshot_root
_canonical = canonical_element

CliSender = Callable[..., Awaitable[Any]]


def maintenance_reboot_lab_enabled(db: Session) -> bool:
    row = db.query(Setting).filter(Setting.key == "lab_mode").one_or_none()
    return bool(get_settings().lab_mode or (row is not None and str(row.value).strip().lower() == "true"))


def _summary(snapshot: RebootSnapshot, device_id: str, db: Session) -> dict[str, Any]:
    """Retain the legacy snapshot envelope; catalog labels are not verification."""
    result = snapshot.summary(device_id)
    if snapshot.selection.location:
        station = db.query(Station).filter(Station.stream_url == snapshot.selection.location,
                                           Station.internal.is_(False)).one_or_none()
        if station:
            result.update(station_name=station.name, station_id=station.id)
    return result


async def capture_reboot_snapshot(device: Device, db: Session, *,
                                  client_factory: ClientFactory = SoundTouchClient) -> dict[str, Any]:
    """Read-only compatibility entry; verify identity before reading state."""
    require_unprotected_device(device, action="maintenance_reboot_snapshot", requester="maintenance_reboot")
    client = client_factory(device.ip_address, device_id=device.device_id,
                            request_purpose="maintenance_reboot", trigger="manual_lab")
    raw = {"/info": await client.get_xml("/info")}
    _root(raw["/info"], "info", device.device_id)
    _root(device.info_xml, "info", device.device_id)
    verify_settings_identity(device, raw["/info"])
    for path in PATHS:
        raw[path] = await client.get_xml(path)
    return _summary(RebootSnapshot.parse(raw, device.device_id), device.device_id, db)


@dataclass(frozen=True)
class _Start:
    state: RebootSnapshot
    backup_id: int
    digest: str
    summary: dict[str, Any]

    @property
    def reference(self) -> str:
        return f"config-backup:{self.backup_id}:sha256:{self.digest}"

    def check(self, db: Session, identity: str) -> None:
        stored = db.get(ConfigBackup, self.backup_id, populate_existing=True)
        if stored is None or stored.device_id != identity or sha256(stored.content.encode()).hexdigest() != self.digest:
            raise ValueError("START backup missing or changed")


class _ManualReboot:
    """One invocation owns one immutable target and one durable START receipt."""

    def __init__(self, device: Device, db: Session, result: dict[str, Any]) -> None:
        self.db, self.device, self.result = db, device, result
        self.frozen = device_fingerprint(device)
        self.identity, self.address = self.frozen[:2]
        self.started = datetime.now(UTC)
        self.attempted = False
        self.code = "MAINTENANCE_PREFLIGHT_FAILED"

    def guard(self) -> None:
        self.db.refresh(self.device)
        if device_fingerprint(self.device) != self.frozen:
            raise IdentityMismatch("stored target changed")
        require_unprotected_device(self.device, action="maintenance_reboot", requester="maintenance_reboot")

    async def observe(self, client: XmlClient) -> RebootSnapshot:
        self.guard()
        raw = {"/info": await client.get_xml("/info")}
        _root(raw["/info"], "info", self.identity)
        _root(self.frozen[4], "info", self.identity)
        verify_settings_identity(self.device, raw["/info"])
        for path in PATHS:
            self.guard()
            raw[path] = await client.get_xml(path)
        self.guard()
        observed = RebootSnapshot.parse(raw, self.identity, require_settled_volume=True)
        if not observed.zone.standalone(self.identity):
            raise ValueError("active multiroom cannot be changed by single-radio recovery")
        return observed

    def _record(
        self, start: _Start, phase: str, outcome: str, *, requested: object = None,
        actual: RebootSnapshot | None = None,
    ) -> None:
        self.device.maintenance_phase = phase
        record_action(
            self.db, job_id=self.result["job_id"], device_id=self.identity, ip_address=self.address,
            action="maintenance_reboot", trigger="manual_lab", phase=phase, before_state=start.summary,
            requested_state=requested, backup_ref=start.reference, result=outcome,
            after_state=actual.summary(self.identity) if actual is not None else None, verified=actual is not None,
        )
        self.db.commit()

    def _persist_start(self, before: RebootSnapshot) -> _Start:
        summary = _summary(before, self.identity, self.db)
        self.result["snapshot"] = summary
        content = json.dumps({"schema": 1, "device_id": self.identity, "http": before.raw}, sort_keys=True)
        digest = sha256(content.encode()).hexdigest()
        backup = ConfigBackup(device_id=self.identity, path="http8090:maintenance-reboot-start", content=content)
        self.db.add(backup)
        self.db.flush()
        start = _Start(before, backup.id, digest, summary)
        self.result["backup_ref"] = start.reference
        self.device.maintenance_last_attempt_at = self.started
        self._record(start, "snapshot_captured", "PREPARED")
        return start

    def intent(self, start: _Start, phase: str, requested: object) -> None:
        self.guard()
        start.check(self.db, self.identity)
        self._record(start, phase, "PENDING_READBACK", requested=requested)
        self.guard()
        start.check(self.db, self.identity)

    async def _request(self, client: XmlClient, start: _Start, send_cli: CliSender | None) -> None:
        self.code = "WRITE_PRECONDITION_FAILED"
        if not start.state.same_state(await self.observe(client)):
            raise ValueError("state changed after START")
        self.intent(start, "reboot_requested", "sys reboot")
        if not start.state.same_state(await self.observe(client)):
            raise ValueError("state changed while reboot intent was committed")
        if send_cli is None:
            from basswiesn.app.adapters.legacy_cli import send_cli17000
            send_cli = send_cli17000
        self.code = "REBOOT_OUTCOME_UNKNOWN"
        self.attempted = True
        await send_cli(self.address, ["sys reboot"], timeout=10.0)

    async def _await_return(self, client: XmlClient) -> RebootSnapshot:
        # A listener that stayed reachable does not prove a reboot. Require
        # an unavailable interval and full identity verification on return.
        deadline = monotonic() + get_settings().maintenance_reboot_return_timeout_seconds
        seen_offline = False
        while monotonic() < deadline:
            self.guard()
            if not await port_open(self.address, get_settings().radio_port, 2.0):
                seen_offline = True
            elif seen_offline:
                return await self.observe(client)
            await asyncio.sleep(2)
        raise TimeoutError("offline/identity-return transition not observed")

    def _complete(self, start: _Start, actual: RebootSnapshot) -> dict[str, Any]:
        before = start.state
        if not before.same_state(actual):
            raise ValueError("final state does not match START")
        start.check(self.db, self.identity)
        self.guard()
        self.code = "MAINTENANCE_RESULT_COMMIT_FAILED"
        close_open_sessions(self.db, self.identity, reason="maintenance_reboot", device_last_seen=self.device.last_seen)
        if before.selection.play_status == "PLAY_STATE":
            station = self.db.query(Station).filter(
                Station.stream_url == before.selection.location, Station.internal.is_(False),
            ).one_or_none()
            confirm_playback_session(
                self.db, self.device, observed_at=utc_now(), source=before.selection.source,
                station_id=station.id if station else None, station_name=station.name if station else "",
                stream_url=before.selection.location, trigger="maintenance_restore",
                trigger_type="station", internal_event=False,
            )
        self.device.maintenance_last_success_at = utc_now()
        self.device.maintenance_next_run_at = None
        self.device.maintenance_last_result = "state_restored_verified"
        self.device.maintenance_failure_count = 0
        self._record(start, "completed", "VERIFIED", actual=actual)
        return {**self.result, "ok": True, "verified": True, "phase": "completed", "result": "state_restored_verified"}

    async def execute(
        self, client_factory: ClientFactory, send_cli: CliSender | None, wait_for_return: bool,
    ) -> dict[str, Any]:
        require_unprotected_device(self.device, action="maintenance_reboot", requester="maintenance_reboot")
        _root(self.frozen[4], "info", self.identity)
        verify_settings_identity(self.device, self.frozen[4])
        async with device_transaction([self.identity]):
            self.guard()
            preflight = await action_preflight(self.db, self.device, required_port=17000, action="maintenance_reboot")
            if not preflight["ok"]:
                return {**self.result, "code": preflight["code"], "message": preflight["message"]}
            self.guard()
            client = client_factory(
                self.address, device_id=self.identity, request_purpose="maintenance_reboot", trigger="manual_lab",
            )
            start = self._persist_start(await self.observe(client))
            await self._request(client, start, send_cli)
            if not wait_for_return:
                self.device.maintenance_phase = "pending_readback"
                self.device.maintenance_last_result = "reboot_pending_readback"
                self.db.commit()
                return {**self.result, "code": "REBOOT_PENDING_READBACK", "phase": "pending_readback",
                        "reconciliation_required": True}

            returned = await self._await_return(client)
            self.result["offline_online_observed"] = True
            self.code = "RESTORE_READBACK_MISMATCH"
            actual = await _Restore(self, client, start).restore(returned)
            return self._complete(start, actual)

    def failure(self, exc: BaseException) -> dict[str, Any]:
        self.db.rollback()
        code = "IDENTITY_MISMATCH" if isinstance(exc, IdentityMismatch) else self.code
        if isinstance(exc, (DeviceBusy, DeviceLockUnavailable)):
            code = "DEVICE_BUSY" if isinstance(exc, DeviceBusy) else "DEVICE_LOCK_UNAVAILABLE"
        phase = "diverged" if self.attempted else "blocked"
        # Outcome persistence is best effort. Never repeat an action because
        # the audit store failed, including during cancellation.
        backup_ref = self.result.get("backup_ref", "")
        record_transport_attempt(
            device_id=self.identity, ip_address=self.address, action="maintenance_reboot", trigger="manual_lab",
            phase=phase, result=phase.upper(), job_id=self.result["job_id"], backup_ref=backup_ref,
            rollback_ref=backup_ref, error_category=code, verified=False,
        )
        try:
            self.db.refresh(self.device)
            if device_fingerprint(self.device) == self.frozen:
                self.device.maintenance_phase = phase
                self.device.maintenance_last_result = code
                self.device.maintenance_failure_count = (self.device.maintenance_failure_count or 0) + 1
                self.device.maintenance_next_run_at = None
                self.db.commit()
        except Exception:
            self.db.rollback()
        return {**self.result, "code": code, "phase": phase, "reconciliation_required": self.attempted,
                "message": "Zustand nicht bestätigt. Keine automatische Wiederholung; START und Radiozustand prüfen."}


@dataclass(frozen=True)
class _Restore:
    """Apply only the changes still authorized by the last checked observation."""

    run: _ManualReboot
    client: XmlClient
    start: _Start

    async def _observe(self) -> RebootSnapshot:
        current = await self.run.observe(self.client)
        self._check_scope(current)
        return current

    def _check_scope(self, current: RebootSnapshot) -> None:
        before = self.start.state
        if current.zone != before.zone or current.presets != before.presets:
            raise ValueError("topology or presets changed; no restore writes")

    async def _expected(self, expected: RebootSnapshot) -> RebootSnapshot:
        current = await self._observe()
        if not current.same_state(expected):
            raise ValueError("radio changed between restore steps")
        return current

    async def _post(self, path: str, xml: str, current: RebootSnapshot) -> None:
        self.run.intent(self.start, "restoring_state", {"path": path})
        await self._expected(current)
        try:
            await self.client.post_xml(path, xml)
        except Exception:
            # One observation on a lost response. No retry, toggle or follow-up
            # action; a matching field cannot verify an interrupted sequence.
            try:
                last = await self.run.observe(self.client)
                self.run.result["last_observation"] = last.summary(self.run.identity)
            except Exception:
                self.run.result["readback_unavailable"] = True
            raise

    async def _key(self, name: str, expected: RebootSnapshot) -> None:
        await self._post("/key", f'<key state="press" sender="Gabbo">{name}</key>', await self._expected(expected))
        # A press may already have changed the observed selection or mute.
        # Release only on the same guarded radio, never repeat the press.
        await self._post("/key", f'<key state="release" sender="Gabbo">{name}</key>', await self._observe())

    async def _levels(self, returned: RebootSnapshot) -> RebootSnapshot:
        level, muted = self.start.state.volume
        if returned.volume[0] != level:
            await self._post("/volume", f"<volume>{level}</volume>", await self._expected(returned))
        current = await self._observe()
        if current.selection != returned.selection or current.volume != (level, returned.volume[1]):
            raise ValueError("volume not restored or selection/mute changed")
        if current.volume[1] != muted:
            await self._key("MUTE", current)
        current = await self._observe()
        if current.selection != returned.selection or current.volume != self.start.state.volume:
            raise ValueError("selection changed or actual volume/mute differ from START")
        return current

    async def _playback(self, current: RebootSnapshot) -> None:
        before = self.start.state
        if current.selection == before.selection:
            return
        if before.selection.source == "STANDBY":
            if current.selection.source != "STANDBY":
                await self._key("POWER", current)
        elif before.selection.play_status == "PLAY_STATE":
            if before.preset_id:
                await self._key(f"PRESET_{before.preset_id}", current)
            elif before.selection.source == "LOCAL_INTERNET_RADIO" and not before.selection.source_account:
                item = _root(before.raw["/now_playing"], "nowPlaying").find("ContentItem")
                if item is None or item.get("type") != "stationurl":
                    raise ValueError("unsupported restore ContentItem")
                # Restore captured identity, not a resolved URL or inferred account.
                await self._post("/select", ET.tostring(item, encoding="unicode"), await self._expected(current))

    async def restore(self, returned: RebootSnapshot) -> RebootSnapshot:
        self._check_scope(returned)
        original = self.start.state.selection
        live = returned.selection
        # A reboot may return in standby. A different live selection is not
        # a request to interrupt that source with the old station.
        if original.source != "STANDBY" and live.source != "STANDBY" and (
            not live.same_content(original) or (live.play_status == "PAUSE_STATE" and live != original)
        ):
            raise ValueError("different source, account, station or paused selection")
        current = await self._levels(returned)
        await self._playback(current)
        return await self.run.observe(self.client)


async def run_maintenance_reboot(device: Device, db: Session, *, trigger: str = "automatic",
                                send_cli: CliSender | None = None,
                                client_factory: ClientFactory = SoundTouchClient,
                                wait_for_return: bool = True) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "verified": False, "job_id": f"maintenance-{uuid4().hex}",
                             "automatic_retry": False, "audible_audio_verified": False,
                             "reconciliation_required": False}
    if trigger != "manual_lab":
        return {**result, "code": "AUTOMATIC_RADIO_REBOOT_DISABLED",
                "message": "Radio-Reboot ist ausschliesslich als manuelle LAB-Aktion erlaubt."}
    if not maintenance_reboot_lab_enabled(db):
        return {**result, "code": "LAB_MODE_REQUIRED", "message": "Radio-Reboot erfordert den LAB-Modus."}

    run = _ManualReboot(device, db, result)
    try:
        return await run.execute(client_factory, send_cli, wait_for_return)
    except (Exception, asyncio.CancelledError) as exc:
        failed = run.failure(exc)
        if isinstance(exc, asyncio.CancelledError):
            raise
        return failed


async def run_due_maintenance(db: Session) -> list[dict[str, Any]]:
    """Disable legacy scheduled radio reboots without contacting a device."""
    changed = False
    for device in db.query(Device).filter(Device.maintenance_reboot_enabled.is_(True)).all():
        device.maintenance_reboot_enabled = False
        device.maintenance_next_run_at = None
        device.maintenance_phase = "idle"
        device.maintenance_last_result = "automatic_reboot_disabled_in_1_6"
        changed = True
        write_masterlog("maintenance_reboot_schedule_disabled", device_id=device.device_id,
                        reason="radio reboot is manual LAB only")
    if changed:
        db.commit()
    return []


async def maintenance_reboot_loop(stop_event: asyncio.Event) -> None:
    """Compatibility no-op: legacy maintenance never schedules a radio reboot."""
    del stop_event
    write_masterlog("maintenance_reboot_scheduler_disabled", reason="radio reboot is manual LAB only")
