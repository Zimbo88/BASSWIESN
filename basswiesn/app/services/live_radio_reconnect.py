"""Opt-in, single-shot recovery of confirmed local live-radio end-of-stream.

No startup scan, six-hour timer, volume command, preset write or retry of an
ambiguous POST. Only the cloud process schedules work, after an incoming native
report. Durable generation and compare-and-swap prevent duplicate writes across
workers. A restarted process never replays old pending jobs.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, replace
from datetime import UTC, datetime
from hashlib import sha256
import ipaddress
import json
import time
from uuid import uuid4
from xml.etree import ElementTree as ET

from sqlalchemy import update
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core.errors import UnsafeActionBlocked
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import ConfigBackup, Device, RuntimeState, Setting, Station
from basswiesn.app.services.device_policy import device_lock, policy_for_device
from basswiesn.app.services.network_security import validate_outbound_http_url
from basswiesn.app.services.orion import StationDescriptor, station_contract_key, station_location
from basswiesn.app.services.protected_devices import is_protected_device, require_unprotected_device
from basswiesn.app.services.stream_compat import probe_stream_reachability
from basswiesn.app.services.xml import content_item_xml
from basswiesn.app.services.logo_validation import validate_logo_reference
from basswiesn.app.services.device_settings_writer import verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.direct_selection import Selection, _source_ready
from basswiesn.app.services.maintenance_reboot import PATHS, RebootSnapshot, _root

PREFIX = "live_radio_reconnect:"
DELAY_SECONDS = 5
FRESH_SECONDS = 90
COOLDOWN_SECONDS = 300
MAX_ATTEMPTS_PER_HOUR = 3
# BoseApp source selection has two independently observed acknowledgement
# phases, each with a five-second firmware timeout.  Read-only confirmation
# therefore spans both phases plus a small scheduler margin; the write itself
# remains single-shot and is never replayed on a late readback.
READBACK_POLL_INTERVAL_SECONDS = 2
READBACK_ATTEMPTS = 6


def _key(device_id):
    return PREFIX + device_id.upper()


def enabled(db, device_id):
    row = db.query(Setting).filter_by(key=_key(device_id)).one_or_none()
    return row is not None and row.value == "true"


def state(db, device_id):
    row = db.query(RuntimeState).filter_by(key=_key(device_id)).one_or_none()
    value = json.loads(row.value) if row else {}
    if not isinstance(value, dict):
        raise ValueError("invalid reconnect state")
    return row, value


def _store(db, device_id, value):
    row = db.query(RuntimeState).filter_by(key=_key(device_id)).one_or_none()
    if row is None:
        row = RuntimeState(key=_key(device_id))
        db.add(row)
    row.value = json.dumps(value, sort_keys=True)
    row.updated_at = datetime.now(UTC)
    db.flush()


def _compare_store(db, row, value):
    """Do not let a delayed report overwrite another worker's claim."""
    return db.execute(
        update(RuntimeState).where(RuntimeState.id == row.id, RuntimeState.value == row.value)
        .values(value=json.dumps(value, sort_keys=True), updated_at=datetime.now(UTC)),
        execution_options={"synchronize_session": False},
    ).rowcount == 1


def cancel(db: Session, device_id: str) -> None:
    row, value = state(db, device_id)
    if row:
        value.update(phase="CANCELLED", generation=str(uuid4()))
        _store(db, device_id, value)


def command_target(db: Session, device_id: str, ip_address: str) -> str | None:
    """Bind explicit intent to a stable inventory ID, never a reused address."""
    device_id = device_id.strip().upper()
    matches = Device.ip_address == ip_address
    if device_id:
        matches = matches | (Device.device_id == device_id)
    # Read both sides from the same inventory snapshot.
    owners = db.query(Device.device_id, Device.ip_address).filter(matches).limit(2).all()
    if device_id:
        if len(owners) != 1 or (owners[0].device_id, owners[0].ip_address) != (device_id, ip_address):
            raise UnsafeActionBlocked("Radio identity or address changed; refresh the target.")
        return device_id
    # Older commands may not carry an ID. Only a unique inventory mapping can
    # own recovery; a never-registered target has no session to cancel.
    if len(owners) > 1:
        raise UnsafeActionBlocked("Radio address has ambiguous ownership; refresh the target.")
    return owners[0].device_id if owners else None


def preference(db, device_id):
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
        if profile == "soundtouch-30-scm-27.0.6.46330.5043500" and device.model.strip().casefold() == "soundtouch 30":
            evidence = {"profile": profile, "station": "Bayern 3", "date": "2026-11-26",
                        "devices_tested": 1, "natural_finish_seconds": 21604,
                        "outcome": "AUDIBLE_RECOVERY_OBSERVED"}
    return {"enabled": enabled(db, device_id), "state": phase,
            "last_result": value.get("last_result"), "volume_action": "NONE",
            "requires_new_playback": True, "hardware_validation": "OPEN",
            "profile_evidence": evidence}


def save_preference(db, device_id, value):
    if type(value) is not bool:
        raise ValueError("enabled must be boolean")
    row = db.query(Setting).filter_by(key=_key(device_id)).one_or_none()
    if row is None:
        row = Setting(key=_key(device_id))
        db.add(row)
    row.value = "true" if value else "false"
    # Changing preference cannot arm an already-ended session.
    cancel(db, device_id)
    db.commit()
    return preference(db, device_id)


def _native_peer(request, device):
    try:
        return request.client is not None and ipaddress.ip_address(request.client.host) == ipaddress.ip_address(device.ip_address)
    except ValueError:
        return False


def observe_contract(db, request, device, descriptor):
    """Bind only a new native selection while opt-in is already enabled."""
    if not enabled(db, device.device_id) or not _native_peer(request, device):
        return
    require_unprotected_device(device, action="live_reconnect_registration")
    _row, old = state(db, device.device_id)
    now = time.time()
    # Never retain/replay a previously resolved signed CDN URL.
    descriptor = replace(descriptor, stream_url_resolved="")
    _store(db, device.device_id, {
        "generation": str(uuid4()), "phase": "ARMED", "created": now,
        "station_id": station_contract_key(descriptor), "descriptor": asdict(descriptor),
        "provider_host": request.headers.get("host", ""),
        "ip_address": device.ip_address,
        "attempts": [t for t in old.get("attempts", []) if now - t < 3600],
        "last_result": old.get("last_result"),
    })


def observe_report(db, request, device, station_id, fields):
    """Return a generation to schedule; never open a transport here."""
    if not enabled(db, device.device_id) or not _native_peer(request, device):
        return None
    row, value = state(db, device.device_id)
    if not row or value.get("station_id") != station_id:
        return None
    now = time.time()
    event, reason, position = fields.get("eventType"), fields.get("reason"), fields.get("timeIntoTrack")
    if (event == "PAUSE" or (event == "STOP" and reason != "FINISH")) and value.get("phase") in {"ARMED", "PENDING", "ATTEMPTED"}:
        # A previous same-station session can report USER_STOP before the new
        # START. Only ignore that terminal when its positive counter could
        # not belong to the fresh contract. All other ambiguity favours STOP.
        if (value.get("phase") == "ARMED" and "position" not in value
                and event == "STOP" and reason == "USER_STOP" and type(position) is int
                and position > max(0, now - value["created"]) + 1):
            return None
        value.update(phase="CANCELLED", generation=str(uuid4()))
        _compare_store(db, row, value)
        return None
    if value.get("phase") != "ARMED":
        return None
    if event == "STOP" and reason == "FINISH":
        previous = value.get("position")
        if (not value.get("advanced") or type(position) is not int or type(previous) is not int or position < 60
                or not 0 <= position - previous <= FRESH_SECONDS
                or not 0 <= now - value.get("progress_at", 0) <= 30
                or position > now - value["created"] + 60):
            return None
        attempts = [t for t in value.get("attempts", []) if now - t < 3600]
        if len(attempts) >= MAX_ATTEMPTS_PER_HOUR or (attempts and now - attempts[-1] < COOLDOWN_SECONDS):
            value.update(phase="CANCELLED", last_result="COOLDOWN")
            _compare_store(db, row, value)
            return None
        value.update(phase="PENDING", finish_at=now, attempts=attempts)
        return value["generation"] if _compare_store(db, row, value) else None
    if event in {"START", "TIMED"} and type(position) is int and position >= 0:
        # There is no native session ID. Bind the generation to a fresh START
        # at zero; a delayed TIMED on its own cannot establish session identity.
        # Pre-upgrade rows can contain TIMED-only positions. Do not promote
        # them to owned START evidence on the next heartbeat.
        previous = value.get("position") if "advanced" in value else None
        if previous is None:
            if event == "START" and position == 0:
                value.update(position=0, progress_at=now, advanced=False)
                _compare_store(db, row, value)
        elif position < previous or (event == "START" and position != previous):
            value.update(phase="CANCELLED", generation=str(uuid4()))
            _compare_store(db, row, value)
        elif event == "TIMED" and position > previous and position <= now - value["created"] + 60:
            value.update(position=position, progress_at=now, advanced=True)
            _compare_store(db, row, value)
    return None


class ReconnectStopped(Exception):
    pass


class ReconnectOutcomeUnknown(Exception):
    """The single write may have happened, but final state is not established."""


async def public_stream_probe(url):
    return await probe_stream_reachability(url, public_only=True)


class LiveRadioReconnect:
    def __init__(self, session_factory, *, client_factory=SoundTouchClient, probe=public_stream_probe):
        self.session_factory = session_factory
        self.client_factory = client_factory
        self.probe = probe
        self.tasks = {}

    def schedule(self, device_id, generation):
        key = (device_id, generation)
        if key in self.tasks:
            return
        task = asyncio.create_task(self.run(device_id, generation), name="live-radio-reconnect")
        self.tasks[key] = task
        task.add_done_callback(lambda done: self.tasks.pop(key, None))

    async def shutdown(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _current(self, device_id, generation, phases):
        from basswiesn.app.routers.shared import enforce_ip_write_guard
        with self.session_factory() as db:
            device = db.query(Device).filter_by(device_id=device_id).one_or_none()
            if device is None or not enabled(db, device_id):
                raise ReconnectStopped("DISABLED_OR_REMOVED")
            require_unprotected_device(device, action="live_radio_reconnect")
            enforce_ip_write_guard(db, device)
            verify_settings_identity(device, device.info_xml)
            if not policy_for_device(device, db).allow_invalid_source_recovery:
                raise ReconnectStopped("DEVICE_POLICY_BLOCKED")
            _row, value = state(db, device_id)
            if (value.get("generation") != generation or value.get("phase") not in phases
                    or value.get("ip_address") != device.ip_address
                    or not 0 <= time.time() - value.get("finish_at", 0) <= FRESH_SECONDS):
                raise ReconnectStopped("SESSION_CHANGED_OR_EXPIRED")
            return device, value

    def _result(self, device_id, generation, result):
        persisted = False
        with self.session_factory() as db:
            row, value = state(db, device_id)
            # A delayed worker must not overwrite either a newer generation
            # or the terminal result already committed by its own generation.
            # observe_contract explicitly carries the last completed result
            # into a new generation, so stale workers have nothing to repair.
            if (
                row
                and value.get("generation") == generation
                and value.get("phase") != "FINISHED"
            ):
                value["last_result"] = result
                value["phase"] = "FINISHED"
                persisted = _compare_store(db, row, value)
                db.commit()
        write_masterlog(
            "live_radio_reconnect_result",
            device_id=device_id,
            result=result,
            volume_action="NONE",
            state_persisted=persisted,
        )

    async def run(self, device_id, generation):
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
            self._safe_result(device_id, generation, "OUTCOME_UNKNOWN_AFTER_WRITE")
        except Exception as exc:
            self._safe_result(device_id, generation, "FAILED_" + type(exc).__name__)

    def _safe_result(self, device_id, generation, result):
        try:
            self._result(device_id, generation, result)
        except Exception as exc:
            write_masterlog("live_radio_reconnect_storage_failed", error_type=type(exc).__name__)

    def _record_unknown_after_claim(
        self,
        device_id: str,
        generation: str,
        *,
        backup_id: int,
        expected_digest: str,
        failure_type: str,
        transport_invoked: bool,
        transport_outcome: str,
    ) -> None:
        """Preserve ambiguity without overwriting a completed/concurrent record."""

        try:
            with self.session_factory() as db:
                row = db.get(ConfigBackup, backup_id)
                if (
                    row is None
                    or row.device_id != device_id
                    or row.path != "live_radio_reconnect/" + generation
                    or sha256(row.content.encode()).hexdigest() != expected_digest
                ):
                    write_masterlog(
                        "live_radio_reconnect_outcome_record_skipped",
                        device_id=device_id,
                        reason="BACKUP_CHANGED_OR_MISSING",
                    )
                    return
                saved = json.loads(row.content)
                saved.update(
                    operation_phase=(
                        "OUTCOME_UNKNOWN_AFTER_WRITE_CLAIM"
                        if transport_invoked
                        else "CLAIM_ABORTED_BEFORE_WRITE"
                    ),
                    readback_result="OUTCOME_UNKNOWN",
                    write_transport_outcome=transport_outcome,
                    write_may_have_occurred=transport_invoked,
                    manual_review_required=True,
                    failure_type=failure_type,
                )
                row.content = json.dumps(saved, sort_keys=True)
                db.commit()
        except Exception as exc:
            write_masterlog(
                "live_radio_reconnect_outcome_record_failed",
                device_id=device_id,
                error_type=type(exc).__name__,
            )

    async def _run_locked(self, device_id, generation):
        device, value = self._current(device_id, generation, {"PENDING"})
        frozen = device_fingerprint(device)
        client = self.client_factory(device.ip_address, device_id=device_id, request_purpose="live_radio_reconnect", trigger="confirmed_live_eos")

        async def identity():
            from basswiesn.app.routers.shared import enforce_ip_write_guard
            with self.session_factory() as db:
                current = db.query(Device).filter_by(device_id=device_id).one_or_none()
                if current is None or device_fingerprint(current) != frozen:
                    raise ReconnectStopped("TARGET_CHANGED")
                enforce_ip_write_guard(db, current)
            info = _root(await client.get_xml("/info"), "info", device_id)
            if info.tag != "info" or info.get("deviceID", "").upper() != device_id.upper():
                raise ReconnectStopped("IDENTITY_MISMATCH")
            xml = ET.tostring(info, encoding="unicode")
            verify_settings_identity(device, xml)
            return xml

        async def read(path):
            self._current(device_id, generation, {"PENDING", "ATTEMPTED"})
            await identity()
            return await client.get_xml(path)

        def inactive(xml):
            root = _root(xml, "nowPlaying", device_id)
            if root.tag != "nowPlaying" or root.get("source") != "INVALID_SOURCE":
                raise ReconnectStopped("USER_STATE_OR_SOURCE_CHANGED")

        before = {"/info": await identity()}
        before["/now_playing"] = await read("/now_playing")
        inactive(before["/now_playing"])
        before["/getZone"] = await read("/getZone")
        zone = _root(before["/getZone"], "zone", device_id)
        if zone.get("master") or zone.findall(".//member"):
            raise ReconnectStopped("ZONE_ACTIVE_OR_UNKNOWN")
        for path, root_name in (("/volume", "volume"), ("/presets", "presets"), ("/sources", "sources")):
            before[path] = await read(path)
            _root(before[path], root_name, device_id)
        start = RebootSnapshot.parse(before, device_id)
        _source_ready(before["/sources"], device_id, Selection("LOCAL_INTERNET_RADIO", "", ""))
        descriptor = StationDescriptor(**value["descriptor"])
        if not validate_outbound_http_url(descriptor.stream_url, public_only=True).ok:
            raise ReconnectStopped("STREAM_TARGET_BLOCKED")
        # Bounded, guarded redirect/codec probe. Do not use an endless GET or
        # reuse the old signed resolved URL. Overall deadline caps slow peers.
        probe = await asyncio.wait_for(self.probe(descriptor.stream_url), timeout=15)
        if probe.get("status") != "VALID" or not probe.get("reachable"):
            raise ReconnectStopped("STREAM_NOT_VERIFIED")
        resolved = probe.get("resolved_url", "")
        if not validate_outbound_http_url(resolved, public_only=True).ok:
            raise ReconnectStopped("RESOLVED_TARGET_BLOCKED")
        with self.session_factory() as db:
            location = station_location(replace(descriptor, stream_url_resolved=resolved), db=db, request_host=value["provider_host"])
            art_setting = db.query(Setting).filter_by(key=f"station_art_mode:{device_id}").one_or_none()
            art_mode = art_setting.value if art_setting else "radio_symbol"
        if not validate_outbound_http_url(location).ok:
            raise ReconnectStopped("PROVIDER_TARGET_BLOCKED")
        selection = content_item_xml(
            Station(name=descriptor.name, stream_url=descriptor.stream_url, image_url=descriptor.image_url), location,
            include_container_art=art_mode == "station_logo" and validate_logo_reference(descriptor.image_url)["valid"],
            empty_container_art=art_mode == "no_station_logo")
        backup = {"kind": "live_radio_reconnect", "http": before,
                  "sha256": {k: sha256(v.encode()).hexdigest() for k, v in before.items()}}
        serialized = json.dumps(backup)
        digest = sha256(serialized.encode()).hexdigest()
        with self.session_factory() as db:
            saved_backup = ConfigBackup(device_id=device_id, path="live_radio_reconnect/" + generation,
                                        content=serialized)
            db.add(saved_backup)
            db.commit()  # A missing durable backup forbids the POST.
            backup_id = saved_backup.id
        latest = {"/info": await identity()}
        for path in PATHS:
            latest[path] = await read(path)
        inactive(latest["/now_playing"])
        _source_ready(await read("/sources"), device_id, Selection.content(_root(selection, "ContentItem")))
        if not start.same_state(RebootSnapshot.parse(latest, device_id)):
            raise ReconnectStopped("START_CHANGED")
        # Atomic single-use claim before POST; never reissue if response is lost.
        with self.session_factory() as db:
            saved_backup = db.get(ConfigBackup, backup_id)
            if saved_backup is None or saved_backup.device_id != device_id or sha256(saved_backup.content.encode()).hexdigest() != digest:
                raise ReconnectStopped("BACKUP_CHANGED")
            row, current = state(db, device_id)
            if not row or current.get("generation") != generation or current.get("phase") != "PENDING":
                raise ReconnectStopped("SESSION_CHANGED")
            claimed = dict(current, phase="ATTEMPTED", attempts=[*current["attempts"], time.time()])
            changed = db.execute(update(RuntimeState).where(RuntimeState.id == row.id, RuntimeState.value == row.value)
                                 .values(value=json.dumps(claimed, sort_keys=True))).rowcount
            if changed != 1:
                db.rollback()
                raise ReconnectStopped("ALREADY_CLAIMED")
            claimed_backup = json.loads(saved_backup.content)
            claimed_backup.update(
                operation_phase="WRITE_CLAIMED",
                readback_result="OUTCOME_PENDING",
                write_transport_outcome="OUTCOME_PENDING",
                write_may_have_occurred=True,
                manual_review_required=True,
            )
            saved_backup.content = json.dumps(claimed_backup, sort_keys=True)
            db.commit()
            claim_digest = sha256(saved_backup.content.encode()).hexdigest()
        transport_invoked = False
        transport_outcome = "NOT_INVOKED_AFTER_CLAIM"
        try:
            self._current(device_id, generation, {"ATTEMPTED"})
            await identity()
            # In-process safety: no event-loop yield between the last intent
            # check and invoking the transport other than the transport's I/O.
            self._current(device_id, generation, {"ATTEMPTED"})
            uncertain = False
            try:
                transport_invoked = True
                transport_outcome = "IN_FLIGHT"
                await client.post_xml("/select", selection)
                transport_outcome = "ACKNOWLEDGED"
            except Exception:
                transport_outcome = "RESPONSE_LOST"
                uncertain = True  # Read-only observation, never a second selection.
            # The new provider contract replaces generation; readback still
            # checks identity and protection but must not reject that expected
            # change.
            result = "OUTCOME_UNKNOWN" if uncertain else "SENT_NOT_CONFIRMED"
            after = {}
            desired = Selection.content(_root(selection, "ContentItem"))
            for _ in range(READBACK_ATTEMPTS):
                await asyncio.sleep(READBACK_POLL_INTERVAL_SECONDS)
                await identity()
                after["/now_playing"] = await client.get_xml("/now_playing")
                # The native source may be visible before its content or
                # playback state. Treat that partial read as pending, never
                # as proof of the requested selection or of PLAY_STATE.
                now = Selection.read(after["/now_playing"], device_id, allow_pending=True)
                if now.same_content(desired) and now.play_status == "PLAY_STATE":
                    # A lost POST response does not make a positive device
                    # readback ambiguous. Preserve the missing transport
                    # receipt separately, but accept authoritative readback.
                    result = "PLAYBACK_VERIFIED"
                    break
                if now.source == "STANDBY":
                    result = "USER_STANDBY"
                    break
            for path in ("/volume", "/getZone", "/presets"):
                await identity()
                after[path] = await client.get_xml(path)
            observed = RebootSnapshot.parse(after, device_id)
            if (observed.volume, observed.zone, observed.presets) != (
                start.volume,
                start.zone,
                start.presets,
            ):
                result = "READBACK_DIVERGED"
            with self.session_factory() as db:
                row = db.query(ConfigBackup).filter_by(
                    device_id=device_id, path="live_radio_reconnect/" + generation
                ).one()
                if sha256(row.content.encode()).hexdigest() != claim_digest:
                    raise ReconnectStopped("BACKUP_CHANGED")
                saved = json.loads(row.content)
                saved.update(
                    after_http=after,
                    after_sha256={
                        key: sha256(xml.encode()).hexdigest()
                        for key, xml in after.items()
                    },
                    operation_phase="READBACK_COMPLETE",
                    readback_result=result,
                    write_transport_outcome=(
                        "RESPONSE_LOST" if uncertain else "ACKNOWLEDGED"
                    ),
                    write_may_have_occurred=True,
                    manual_review_required=result not in {
                        "PLAYBACK_VERIFIED",
                        "USER_STANDBY",
                    },
                )
                saved.pop("failure_type", None)
                row.content = json.dumps(saved, sort_keys=True)
                db.commit()
        except (Exception, asyncio.CancelledError) as exc:
            self._record_unknown_after_claim(
                device_id,
                generation,
                backup_id=backup_id,
                expected_digest=claim_digest,
                failure_type=type(exc).__name__,
                transport_invoked=transport_invoked,
                transport_outcome=transport_outcome,
            )
            if isinstance(exc, asyncio.CancelledError):
                self._safe_result(
                    device_id,
                    generation,
                    "OUTCOME_UNKNOWN_AFTER_CANCELLATION",
                )
                raise
            raise ReconnectOutcomeUnknown from exc
        self._result(device_id, generation, result)
