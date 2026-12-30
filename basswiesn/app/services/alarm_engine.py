import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import get_settings
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.rejections import TargetNotFound
from basswiesn.app.db import SessionLocal
from basswiesn.app.core.room_ids import split_csv as split_csv
from basswiesn.app.models import Device, DeviceActionJournal, PlayHistory, RuntimeState, ScheduledAction, Station, Setting, utc_now
from basswiesn.app.models.history_time import readable_times
from basswiesn.app.services.alarm_claims import (
    claim_schedule_marker as _claim_schedule_marker, marker_row, plan_key,
    NO_STOP_AUTHORITY as _NO_STOP_AUTHORITY, read_marker, stop_targets, targets,
)
from basswiesn.app.services.alarm_plan import day_matches as _day_matches, schedule_block
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.radio_commands import key_command, power_command
from basswiesn.app.services.write_guard import enforce_ip_write_guard
from basswiesn.app.services.zone_request import known_devices_or_404

# Both scheduler and manual trigger receive the same checked group transaction.
ZoneStarter = Callable[[dict[str, object], Session], Awaitable[dict[str, Any]]]


def _normalize_volume(value: str | int | None, default: int = 25) -> int:
    try:
        volume = int(value if value is not None else default)
    except (TypeError, ValueError):
        volume = default
    return max(0, min(100, volume))




def _schedule_timezone(db: Session) -> ZoneInfo:
    row = db.query(Setting).filter(Setting.key == "default_timezone").one_or_none()
    name = (row.value if row and row.value else "") or getattr(get_settings(), "default_timezone", "") or "Europe/Berlin"
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        write_masterlog("alarm_timer_timezone_invalid", timezone=name, fallback="UTC")
        return ZoneInfo("UTC")


def _schedule_payload(row: ScheduledAction, *, trigger: str, dry_run: bool | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "enabled": bool(row.enabled),
        "start_time": row.start_time,
        "end_time": row.end_time,
        "days": row.days,
        "device_ids": split_csv(row.device_ids),
        "station_id": row.station_id,
        "preset_button": row.preset_button,
        "volume": row.volume,
        "multiroom_master_id": row.multiroom_master_id,
        "multiroom_member_ids": split_csv(row.multiroom_member_ids),
        "stop_action": row.stop_action or "stop_standby",
        "dry_run": bool(row.dry_run) if dry_run is None else dry_run,
        "trigger": trigger,
    }


def _play_failure(exc: Exception) -> str:
    # A group preflight may carry the full list of missing room IDs. Store
    # only a known reason, not the structured payload or arbitrary input.
    if isinstance(exc, TargetNotFound):
        reason = exc.detail.get("error") if isinstance(exc.detail, dict) else exc.detail
        if reason in ("master device not found", "unknown multiroom devices", "station not found"):
            return f"{exc.code}: {reason}"
    return str(exc)


def _blocked_schedule(schedule_id: int, trigger: str, reason: str) -> dict[str, Any]:
    write_masterlog("alarm_timer_blocked", schedule_id=schedule_id, trigger=trigger, reason=reason)
    return {"ok": False, "verified": False, "schedule_id": schedule_id,
            "status": "BLOCKED", "error": reason}


async def trigger_schedule(
    row: ScheduledAction, db: Session, *, trigger: str = "scheduler",
    force_dry_run: bool | None = None, start_zone: ZoneStarter | None = None,
    start_claim: str | None = None,
) -> dict[str, Any]:
    # A caller may preview a live schedule, never promote a preview to live.
    dry_run = row.dry_run != 0 or (force_dry_run is not None and force_dry_run is not False)
    payload = _schedule_payload(row, trigger=trigger, dry_run=dry_run)
    if trigger == "manual":
        write_masterlog("timer_manual_trigger", schedule_id=row.id, name=row.name, dry_run=dry_run)
    if dry_run:
        write_masterlog("alarm_timer_due", schedule_id=row.id, trigger=trigger, name=row.name, dry_run=True)
        return {"ok": True, "dry_run": True, "schedule": payload, "actions": _planned_actions(payload)}
    if reason := schedule_block(row):
        return _blocked_schedule(row.id, trigger, reason)

    # A transport commits its own ledger. Expiring and reloading the ORM row
    # mid-batch must not silently change the plan or the history attribution.
    row = ScheduledAction(**{col.name: getattr(row, col.name) for col in ScheduledAction.__table__.columns})
    write_masterlog("alarm_timer_due", schedule_id=row.id, trigger=trigger, name=row.name, dry_run=False)
    write_masterlog("timer_trigger_start", schedule_id=row.id, trigger=trigger, name=row.name)
    write_masterlog("alarm_timer_play_start", schedule_id=row.id, trigger=trigger, name=row.name)
    try:
        if row.multiroom_master_id and row.multiroom_member_ids:
            if start_zone is None:
                raise RuntimeError("zone starter not configured")
            result = await start_zone(
                {
                    "master_device_id": row.multiroom_master_id,
                    "member_device_ids": split_csv(row.multiroom_member_ids),
                    "station_id": row.station_id,
                    "preset_button": row.preset_button,
                    **({"volume": row.volume} if row.volume is not None else {"preserve_volumes": True}),
                    "latency_mode": "SYNC_TO_ZONE",
                    "dry_run": False,
                    "memory_checked": True,
                },
                db,
            )
        else:
            result = await _play_schedule_devices(row, db)
    except Exception as exc:
        error = _play_failure(exc)
        write_masterlog("alarm_timer_play_failed", schedule_id=row.id, trigger=trigger, name=row.name, error=error)
        _record_schedule_history(row, db, trigger=trigger, success=False, error_message=error)
        write_masterlog("timer_trigger_failed", schedule_id=row.id, trigger=trigger, name=row.name, error=error)
        raise
    if row.multiroom_master_id and row.multiroom_member_ids:
        # A verified topology is not evidence that every member plays audio.
        verified_devices = {row.multiroom_master_id} if (result.get("playback") or {}).get("verified") is True else set()
        expected = {row.multiroom_master_id, *split_csv(row.multiroom_member_ids)}
    else:
        expected = set(split_csv(row.device_ids))
        verified_devices = {identity for identity in expected if isinstance(result.get(identity), dict)
                            and result[identity].get("verified") is True}
    verified = bool(expected) and verified_devices == expected
    history = _record_schedule_history(row, db, trigger=trigger, success=verified,
                                       verified_devices=verified_devices, observed=result,
                                       error_message="" if verified else "PLAYBACK_PENDING_READBACK")
    if verified_devices and start_claim is not None and row.end_time and not (row.multiroom_master_id and row.multiroom_member_ids):
        _confirm_start(db, row, start_claim, history, result)
    write_masterlog("alarm_timer_play_complete" if verified else "alarm_timer_play_pending",
                    schedule_id=row.id, trigger=trigger, verified=verified)
    return {"ok": verified, "verified": verified, "dry_run": False,
            "status": "VERIFIED" if verified else "PENDING_READBACK", "schedule": payload, "result": result}


async def _play_schedule_devices(row: ScheduledAction, db: Session) -> dict[str, Any]:
    from basswiesn.app.services.station_activation import start_scheduled

    result: dict[str, Any] = {}
    device_ids = list(dict.fromkeys(split_csv(row.device_ids)))
    if not row.preset_button and not row.station_id:
        return {"skipped": True, "reason": "no station_id or preset_button configured"}
    target_volume = _normalize_volume(row.volume)
    async with device_transaction(device_ids, enabled=len(device_ids) > 1):
        if len(device_ids) > 1:
            for device in known_devices_or_404(db, device_ids, role="timer"):
                enforce_ip_write_guard(db, device)
        for device_id in device_ids:
            try:
                if row.preset_button:
                    command = {"key": f"PRESET_{row.preset_button}", "safe_volume": target_volume, "trigger": "scheduler"}
                    result[device_id] = await key_command(device_id, command, db, client=SoundTouchClient)
                elif row.station_id:
                    result[device_id] = await start_scheduled(db, device_id, row.station_id, target_volume)
            except Exception as exc:
                if not result or not db.is_active:
                    raise
                # Do not lose earlier read-backs or retry an uncertain start.
                result[device_id] = {"verified": False, "error": type(exc).__name__}
                for remaining in device_ids:
                    if remaining not in result:
                        result[remaining] = {"verified": False, "skipped": True, "reason": "NOT_ATTEMPTED"}
                break
    return result


def _record_schedule_history(row: ScheduledAction, db: Session, *, trigger: str, success: bool,
                             error_message: str = "", verified_devices: set[str] | None = None,
                             observed: dict[str, Any] | None = None) -> dict[str, int]:
    records: dict[str, PlayHistory] = {}
    station = db.query(Station).filter(Station.id == row.station_id).one_or_none() if row.station_id else None
    trigger_type = "timer"
    source = "PRESET" if row.preset_button else "LOCAL_INTERNET_RADIO"
    for device_id in sorted(targets(row)):
        device_success = success if verified_devices is None else device_id in verified_devices
        outcome = (observed or {}).get(device_id)
        failure = error_message
        if isinstance(outcome, dict) and outcome.get("skipped") is True and outcome.get("reason") == "NOT_ATTEMPTED":
            failure = "NOT_ATTEMPTED"
        device = db.query(Device).filter(Device.device_id == device_id).one_or_none()
        # PRESET is the command type, not the radio's source. Otherwise the
        # first ordinary playback observation would close our timer session.
        actual_source = source
        if row.preset_button and device_success and observed:
            readback = (observed.get(device_id) or {}).get("readback") or {}
            actual_source = readback.get("current_source") or source
        records[device_id] = PlayHistory(
            device_id=device_id,
            device_name=device.name if device else "",
            device_ip=device.ip_address if device else "",
            station_id=station.id if station else None,
            station_name=station.name if station else (f"Preset {row.preset_button}" if row.preset_button else row.name),
            stream_url=station.stream_url if station else "",
            source=actual_source,
            source_type=source,
            zone_master_id=row.multiroom_master_id or "",
            zone_member_ids=",".join(split_csv(row.multiroom_member_ids)),
            trigger=trigger,
            trigger_type=trigger_type,
            preset_button=row.preset_button,
            preset_name=f"Preset {row.preset_button}" if row.preset_button else "",
            volume=_normalize_volume(row.volume) if row.volume is not None else None,
            success=1 if device_success else 0,
            error_message="" if device_success else failure[:1024],
            ended_at=utc_now() if not device_success else None,
        )
        db.add(records[device_id])
    db.flush()
    ids = {identity: item.id for identity, item in records.items()}
    db.commit()
    write_masterlog("playback_event_complete" if success else "playback_event_failed", schedule_id=row.id, trigger=trigger, trigger_type=trigger_type, success=success, error_message=error_message[:300])
    return ids


def _session_key(history_id: int, job_id: str, choice: Selection, volume: int) -> str:
    # Neither a preset's URL nor its source account belongs in a timer marker.
    return sha256(json.dumps((history_id, job_id, choice.source, choice.source_account,
                              choice.location, volume)).encode()).hexdigest()


def _confirm_start(db: Session, row: ScheduledAction, claim: str,
                   history: dict[str, int], result: dict[str, Any]) -> None:
    """Only the verified selection, not the pre-dispatch claim, can authorize an end."""
    sessions = {}
    for identity, history_id in history.items():
        action = result.get(identity) or {}
        if action.get("verified") is not True:
            sessions[identity] = _NO_STOP_AUTHORITY
            continue
        observed = action.get("readback") or {}
        item = observed.get("content_item") or observed.get("selected_content_item") or {}
        source = observed.get("source") or observed.get("current_source")
        status = observed.get("play_status") or observed.get("playback_state")
        level = observed.get("volume")
        job = action.get("job_id")
        if (not job or not source or not item.get("location") or status != "PLAY_STATE"
                or observed.get("muted") is not False or level != _normalize_volume(row.volume)):
            sessions[identity] = _NO_STOP_AUTHORITY
            continue
        choice = Selection(source, item.get("sourceAccount", ""), item["location"], status)
        sessions[identity] = _session_key(history_id, job, choice, level)
    if not any(token != _NO_STOP_AUTHORITY for token in sessions.values()):
        return
    # An edit, a deletion or a newer start during readback revokes this claim.
    db.execute(update(RuntimeState)
               .where(RuntimeState.key == f"alarm:last_run:{row.id}", RuntimeState.value == claim)
               .values(value=json.dumps({**json.loads(claim), "sessions": sessions}), updated_at=utc_now()),
               execution_options={"synchronize_session": False})
    db.commit()


async def _owned_selection(db: Session, device: Device, token: str, level: int) -> tuple[Selection, int]:
    identity = device.device_id
    latest = (db.query(PlayHistory).filter_by(device_id=identity)
              .order_by(PlayHistory.id.desc()).populate_existing().first())
    action = (db.query(DeviceActionJournal).filter_by(device_id=identity)
              .order_by(DeviceActionJournal.id.desc()).populate_existing().first())
    if (not latest or not readable_times(latest) or latest.ended_at is not None
            or not latest.success or latest.trigger_type != "timer"
            or latest.device_ip != device.ip_address or not action or not action.verified):
        raise ValueError("timer playback no longer current")
    client = SoundTouchClient(device.ip_address, device_id=identity, request_purpose="key_command",
                              trigger="scheduler")
    choice = Selection.read(await client.get_xml("/now_playing"), identity)
    if choice.play_status != "PLAY_STATE" or _session_key(latest.id, action.job_id, choice, level) != token:
        raise ValueError("timer playback changed")
    return choice, latest.id


def _planned_actions(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if payload.get("multiroom_master_id") and payload.get("multiroom_member_ids"):
        return [
            {
                "action": "multiroom_play",
                "master_device_id": payload["multiroom_master_id"],
                "member_device_ids": payload["multiroom_member_ids"],
                "station_id": payload["station_id"],
                "preset_button": payload.get("preset_button"),
                "volume": payload["volume"],
            }
        ]
    return [
        {"action": "play_preset" if payload.get("preset_button") else "play_station", "device_id": device_id, "station_id": payload["station_id"], "preset_button": payload.get("preset_button"), "volume": payload["volume"]}
        for device_id in payload.get("device_ids", [])
    ]


async def stop_schedule(row: ScheduledAction, db: Session, *, trigger: str = "scheduler",
                        sessions: dict[str, str] | None = None) -> dict[str, Any]:
    device_ids = targets(row)
    stop_action = (row.stop_action or "stop_standby").strip().lower()
    if stop_action not in {"stop", "standby", "stop_standby"}:
        stop_action = "stop_standby"
    if row.dry_run != 0:
        # A simulated start owns no playback. In particular, do not stop a
        # different session someone started before this timer expired.
        write_masterlog("alarm_timer_stop_preview", schedule_id=row.id, trigger=trigger, dry_run=True)
        return {"ok": True, "dry_run": True, "verified": False, "schedule_id": row.id,
                "actions": [{"device_id": target, "action": stop_action} for target in sorted(device_ids)]}
    write_masterlog("alarm_timer_stop_start", schedule_id=row.id, trigger=trigger, name=row.name)
    result = {}
    try:
        # A missing receipt is not a reason to bypass the protected-device
        # check. Only a complete claim can exclude an unstarted participant.
        authorized = stop_targets(row, sessions) if sessions and set(sessions) == device_ids else device_ids
        if not authorized:
            raise ValueError("no verified timer playback")
        devices = db.query(Device).filter(Device.device_id.in_(authorized)).order_by(Device.device_id).all()
        if len(devices) != len(authorized) or {item.device_id for item in devices} != authorized:
            raise ValueError("schedule targets missing; no stop attempted")
        for device in devices:
            enforce_ip_write_guard(db, device)
        if not sessions or set(sessions) != device_ids:
            raise ValueError("no verified timer playback")
        async with device_transaction(authorized):
            level = _normalize_volume(row.volume)
            owned = {d.device_id: await _owned_selection(db, d, sessions[d.device_id], level) for d in devices}
            for device in devices:
                choice, _ = owned[device.device_id]
                actions = {}
                if stop_action in {"stop", "stop_standby"}:
                    actions["stop"] = await key_command(
                        device.device_id, {"key": "STOP", "trigger": trigger}, db,
                        expected_unmuted=(choice, level), client=SoundTouchClient)
                    if actions["stop"].get("verified") is not True:
                        result[device.device_id] = {"ok": False, "actions": actions}
                        continue  # Unknown STOP cannot authorize a follow-up.
                    choice = replace(choice, play_status="STOP_STATE")
                if stop_action in {"standby", "stop_standby"}:
                    # Uses the shared identified, backed-up power transaction.
                    # Existing groups fail closed; never silently dissolve them.
                    actions["standby"] = await power_command(
                        device.device_id, "standby", {"dry_run": False, "confirmation": "YES"}, db,
                        expected_unmuted=(choice, level), client=SoundTouchClient)
                verified = all(isinstance(item, dict) and item.get("verified") is True for item in actions.values())
                result[device.device_id] = {"ok": verified, "stop_action": stop_action, "actions": actions}
    except Exception as exc:
        write_masterlog("alarm_timer_stop_failed", schedule_id=row.id, trigger=trigger, name=row.name, error=str(exc))
        raise
    verified = set(result) == device_ids and all(item["ok"] for item in result.values())
    completed = {owned[key][1] for key, item in result.items() if item["ok"]}
    if completed:
        _close_schedule_history(completed, db)
    write_masterlog("alarm_timer_stop_complete" if verified else "alarm_timer_stop_pending", schedule_id=row.id, trigger=trigger)
    return {"ok": verified, "verified": verified, "schedule_id": row.id, "result": result}


def _close_schedule_history(history_ids: set[int], db: Session) -> None:
    now = utc_now()
    active = (
        db.query(PlayHistory)
        .filter(PlayHistory.id.in_(history_ids))
        .filter(PlayHistory.trigger_type == "timer")
        .filter(PlayHistory.ended_at.is_(None))
        .all()
    )
    for item in active:
        if not readable_times(item):
            continue
        item.ended_at = now
        item.end_reason = "timer_stop"
    db.commit()


def _claimed_plan(
    db: Session, schedule_id: int, signature: str, zone: str, live_minute: int | None, *, retired: bool,
) -> ScheduledAction | None:
    # A claim can wait on another SQLite writer and its commit expires the
    # ORM object. Never dispatch a different plan (especially preview ->
    # live) or a past minute. Keep the reservation even when skipping.
    row = db.get(ScheduledAction, schedule_id, populate_existing=True)
    if row is None or row.enabled != int(not retired) or plan_key(row, zone) != signature:
        return None
    if str(_schedule_timezone(db)) != zone:
        return None
    if live_minute is not None and datetime.now(UTC).timestamp() // 60 != live_minute:
        return None
    return row


async def run_alarm_engine_once(
    db: Session, now: datetime | None = None, *, start_zone: ZoneStarter | None = None,
    stop_event: asyncio.Event | None = None,
) -> list[dict[str, Any]]:
    live_clock = now is None
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    live_minute = int(now.timestamp() // 60) if live_clock else None
    local_now = now.astimezone(UTC).astimezone(_schedule_timezone(db))
    current_minute = local_now.strftime("%Y-%m-%dT%H:%M")
    current_time = local_now.strftime("%H:%M")
    results = []
    # The lowest schedule ID wins a contested room, for the entire minute.
    # Commits expire ORM objects. Never dereference a deleted or repurposed
    # pending row after another radio's readback or use a stale minute.
    zone = str(local_now.tzinfo)
    pending = [(row.id, plan_key(row, zone))
               for row in db.query(ScheduledAction).filter_by(enabled=1).order_by(ScheduledAction.id)
               if current_time in (row.start_time, row.end_time) or row.days.strip().lower() == "once"]
    recheck_zone = False
    for schedule_id, signature in pending:
        if stop_event is not None and stop_event.is_set():
            break  # Only finish the in-flight action during shutdown.
        if live_minute is not None and datetime.now(UTC).timestamp() // 60 != live_minute:
            break
        if recheck_zone:
            # An operator may have moved the remaining alarms while we
            # waited for another room's readback in the same UTC minute.
            if str(_schedule_timezone(db)) != zone:
                break
            recheck_zone = False
        row = db.get(ScheduledAction, schedule_id, populate_existing=True)
        if row is None or not row.enabled or plan_key(row, zone) != signature:
            continue
        if reason := schedule_block(row):
            row.enabled = 0
            db.commit()
            results.append(_blocked_schedule(schedule_id, "scheduler", reason))
            continue
        once = (row.days or "").strip().lower() == "once"
        marker = marker_row(db, f"alarm:last_run:{row.id}")
        prior = read_marker(marker)
        if prior is None:
            continue
        if once and marker.id is not None:
            # Even a crash before readback consumes the one-shot. Its enabled
            # flag only keeps a possible end pending. Never catch up a missed
            # (including nonexistent) local end or run the start again. A
            # date before the recorded start means a clock correction, not
            # a repeated hour on the same daylight-saving transition date.
            start = prior.get("minute")
            end = prior.get("end")
            if (prior.get("plan") != signature or not isinstance(end, str) or end < current_minute
                    or not isinstance(start, str) or start[:10] > current_minute[:10]):
                row.enabled = 0
                db.commit()
                continue
        elif row.start_time == current_time and _day_matches(row.days, local_now):
            end_day = local_now + timedelta(days=int(row.end_time < row.start_time))
            details = {"plan": signature, "end": f"{end_day:%Y-%m-%d}T{row.end_time}" if row.end_time else "",
                       "start_fold": local_now.fold}
            retire = once and not row.end_time
            if _claim_schedule_marker(db, marker, current_minute, action=row, details=details,
                                      retire=row if retire else None):
                recheck_zone = True
                approved = _claimed_plan(db, schedule_id, signature, zone, live_minute, retired=retire)
                if approved is None:
                    continue
                try:
                    results.append(await trigger_schedule(approved, db, trigger="scheduler", start_zone=start_zone,
                                                          start_claim=marker.value))
                except Exception as exc:
                    db.rollback()
                    error = _play_failure(exc)
                    write_masterlog("alarm_timer_play_failed", schedule_id=schedule_id, trigger="scheduler", error=error)
                    results.append({"ok": False, "schedule_id": schedule_id, "error": error})
            continue
        if not row.end_time or row.end_time != current_time:
            continue
        start_day = local_now - timedelta(days=int(row.end_time < row.start_time))
        if (prior.get("minute") != f"{start_day:%Y-%m-%d}T{row.start_time}"
                or prior.get("end") != current_minute or prior.get("plan") != signature
                or not _day_matches(row.days, start_day)):
            continue
        # A missed first 02:15 is not permission to stop an hour late.
        # Only a start in the repeated hour owns its second end minute.
        # Older claims have no evidence of a second-hour start.
        if (local_now.fold != prior.get("start_fold", 0)
                and local_now.replace(fold=0).utcoffset() != local_now.replace(fold=1).utcoffset()):
            if once:
                row.enabled = 0
                db.commit()
            continue
        sessions = prior.get("sessions")
        if row.dry_run == 0 and (not isinstance(sessions, dict) or set(sessions) != targets(row)):
            if once:
                row.enabled = 0
                db.commit()
            continue
        end_marker = marker_row(db, f"alarm:last_stop:{row.id}")
        if _claim_schedule_marker(db, end_marker, current_minute, action=row,
                                  retire=row if once else None, stop_sessions=sessions):
            recheck_zone = True
            approved = _claimed_plan(db, schedule_id, signature, zone, live_minute, retired=once)
            if approved is None:
                continue
            try:
                results.append(await stop_schedule(approved, db, trigger="scheduler", sessions=sessions))
            except Exception as exc:
                db.rollback()
                write_masterlog("alarm_timer_stop_failed", schedule_id=schedule_id, trigger="scheduler", error=str(exc))
                results.append({"ok": False, "schedule_id": schedule_id, "error": str(exc)})
    return results


async def alarm_engine_loop(stop_event: asyncio.Event, *, start_zone: ZoneStarter) -> None:
    while not stop_event.is_set():
        try:
            with SessionLocal() as db:
                await run_alarm_engine_once(db, start_zone=start_zone, stop_event=stop_event)
        except OperationalError as exc:
            # Abandon only this poll on SQLite contention. Never retry a
            # dispatched write; the next poll checks fresh time and claims.
            code = getattr(exc.orig, "sqlite_errorcode", 0) & 0xFF
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            write_masterlog("alarm_timer_tick_deferred", reason="DATABASE_BUSY")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=30)
        except asyncio.TimeoutError:
            pass
