"""Bounded per-room actions. A persisted claim precedes every possible radio write."""
from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import TypedDict

from fastapi import HTTPException
from sqlalchemy.orm import Session

from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import Device
from basswiesn.app.services.release_scope import ui_lab_active
from basswiesn.app.services.alarm_claims import minute_taken, read_marker, remember_minute, room_claim
from basswiesn.app.services.alarm_engine import _schedule_timezone
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.lab_routine_radio import Radio, Snapshot
from basswiesn.app.services.lab_routines import (
    Rule, StaleRule, existing_conflict, load_rules, permitted, scheduled_slots, store,
)
from basswiesn.app.services.protected_devices import immediate_policy_reads


def _arm(radio: Radio, rule: Rule, snap: Snapshot, now: int) -> None:
    rule.session = radio.session_key(snap)
    rule.initial = rule.level = snap.level
    rule.began = now
    rule.phase = "FADING"
    rule.next_check = now + 15


async def begin(radio: Radio, rule: Rule, now: int, others: list[Rule]) -> None:
    plan = rule.plan
    try:
        snap = await radio.observe()
    except ValueError as exc:
        if plan.kind != "alarm" or str(exc) not in {"MUTED", "GROUP_ACTIVE"}:
            raise
        rule.note(now, str(exc))
        rule.phase = "WAIT"
        return
    if plan.kind == "alarm":
        if snap.choice.source != "STANDBY":
            rule.note(now, "NOT_STANDBY")
            rule.phase = "WAIT"
            return
        # A listener can have put the radio in standby during an active
        # sleep/fade. A simultaneously due alarm must not undo that choice.
        # Also cover older approvals that predate elapsed-time checks.
        if any(other.phase == "FADING"
               and other.began <= now <= other.began + 60 * other.plan.minutes + 45
               for other in others):
            rule.note(now, "OTHER_TIMER")
            rule.phase = "WAIT"
            return
        # Standby ends the previous listening session, even if a monitor
        # wasn't due to poll. Retire it *before* selecting the same station
        # can make its old session key match the new alarm's playback.
        for other in others:
            if other.phase == "WATCH":
                other.phase, other.enabled = "REVIEW", False
                other.note(now, "CHANGED")
                store(radio.db, other)
        assert plan.station and plan.start
        fresh = await radio.start(plan.station, plan.start, snap)
        rule.note(now, "ALARM_STARTED")
        if plan.target != plan.start:
            _arm(radio, rule, fresh, now)
        else:
            rule.phase = "WAIT"
    elif plan.kind == "sleep":
        if snap.choice.play_status != "PLAY_STATE" or not snap.choice.location or snap.level == 0:
            raise ValueError("NOT_PLAYING")
        level = plan.start or snap.level
        if level > snap.level:
            raise ValueError("NO_VOLUME_INCREASE")
        await radio.volume(snap, level)
        _arm(radio, rule, Snapshot(snap.choice, level), now)
        rule.note(now, "SLEEP_STARTED")
    else:
        if not plan.station or not radio.matches(snap, plan.station) or snap.level == 0:
            raise ValueError("WRONG_STATION")
        rule.session, rule.current = radio.session_key(snap), plan.station
        rule.phase, rule.next_check = "WATCH", now + 60
        rule.note(now, "WATCH_STARTED")


async def _fade(radio: Radio, rule: Rule, now: int) -> None:
    duration = 60 * rule.plan.minutes
    elapsed = now - rule.began
    if not 0 <= elapsed <= duration + 45:
        raise ValueError("EXPIRED")
    snap = await radio.observe()
    if snap.choice.play_status != "PLAY_STATE" or radio.session_key(snap) != rule.session or snap.level != rule.level:
        raise ValueError("USER_OVERRIDE")
    sleep = rule.plan.kind == "sleep"
    if elapsed >= duration and sleep:
        await radio.end(snap, rule.plan.standby)
        rule.phase, rule.enabled = "DONE", False
        rule.note(now, "SLEEP_FINISHED")
        return
    target = 1 if sleep else rule.plan.target
    if target is None:
        raise ValueError("TARGET")
    step = (target - rule.initial) * min(elapsed, duration) / duration
    level = rule.initial + int(step)
    await radio.volume(snap, level)
    if level != snap.level:
        # Advance ownership only after the writer verified our own change.
        rule.session = radio.session_key(snap)
    rule.level = level
    rule.next_check = min(now + 15, rule.began + duration)
    if elapsed >= duration:
        rule.phase = "WAIT"
        rule.note(now, "RAMP_FINISHED")
    else:
        rule.phase = "FADING"


async def _watch(radio: Radio, rule: Rule, now: int) -> None:
    primary = rule.plan.station
    if not primary or not rule.current:
        raise ValueError("MISSING")
    snap = await radio.observe()
    if radio.session_key(snap) != rule.session or not radio.matches(snap, rule.current, monitoring=True) or not snap.level:
        raise ValueError("CHANGED")
    rule.phase, rule.next_check = "WATCH", now + 60
    ok = await radio.available(rule.current, buffering=snap.choice.play_status in {"BUFFERING_STATE", "BUFFERING"})
    if ok is False and rule.down is None:
        rule.note(now, "STATION_DOWN")
    rule.down = (rule.down or now) if ok is False else None
    if rule.current != primary:
        rule.up = (rule.up or now) if await radio.available(primary) is True else None
    destination = None
    if rule.up is not None and now - rule.up >= rule.plan.wait:
        destination = primary
    elif rule.down is not None and now - rule.down >= rule.plan.wait:
        for sid in rule.plan.reserves:
            if sid != rule.current and await radio.available(sid) is True:
                destination = sid
                break
    if destination:
        after = await radio.start(destination, snap.level, snap)
        rule.note(now, f"SWITCH:{rule.current}:{destination}")
        rule.session, rule.current = radio.session_key(after), destination
        rule.up = rule.down = None


def _outside_window(rule: Rule, now: int) -> bool:
    # A clock reset may move the next check far into the future. Do not
    # resume an old session when wall time eventually catches up. Epoch
    # seconds keep a normal daylight-saving transition continuous.
    interval, grace = (60, 90) if rule.phase == "WATCH" else (15, 45)
    return not -interval - grace <= now - rule.next_check <= grace


def due(rule: Rule, local: datetime) -> bool:
    if not rule.enabled:
        return False
    if rule.phase == "WAIT":
        minute = local.strftime("%Y-%m-%dT%H:%M")
        return (rule.plan.kind == "alarm" and local.weekday() in rule.plan.days and
                minute[-5:] == rule.plan.at and minute != rule.minute and minute not in rule.earlier)
    now = int(local.timestamp())
    return rule.phase in ("FADING", "WATCH") and (rule.next_check <= now or _outside_window(rule, now))


def _alarm_times(rule: Rule, local: datetime, days: int) -> Iterator[int]:
    """At most one unhandled local minute per date, including during a repeated hour."""
    if (not rule.enabled or rule.phase != "WAIT" or rule.plan.kind != "alarm"
            or local.tzinfo is None or rule.approved_timezone != str(local.tzinfo)):
        return
    floor = int(local.replace(second=0, microsecond=0).timestamp())
    hour, minute = map(int, rule.plan.at.split(":"))
    for offset in range(days):
        day = local.date() + timedelta(days=offset)
        if day.weekday() not in rule.plan.days:
            continue
        for fold in (0, 1):
            candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=local.tzinfo, fold=fold)
            stamp = int(candidate.timestamp())
            # Round-trip through UTC: replacing tzinfo on a nonexistent local
            # time alone would silently move a 02:30 alarm to 03:30.
            actual = datetime.fromtimestamp(stamp, local.tzinfo)
            if stamp >= floor and actual.date() == day and due(rule, actual):
                yield stamp
                break


def next_alarm_at(rule: Rule, local: datetime) -> int | None:
    """Include the week following a skipped spring Sunday."""
    return next(_alarm_times(rule, local, 15), None)


class AlarmOccurrence(TypedDict):
    uid: str
    at: int
    conflict_at: int | None
    sleep_until: int | None


def alarm_agenda(db: Session, device_id: str, approved: list[Rule], local: datetime) -> list[AlarmOccurrence]:
    """Forecast approved alarms for today and six more local dates without polling a radio."""
    alarms = [(stamp, rule) for rule in approved for stamp in _alarm_times(rule, local, 7)]
    if not alarms:
        return []
    reserved = set(scheduled_slots(db, device_id))
    now = int(local.timestamp())
    sleep_end = max((r.began + 60 * r.plan.minutes for r in approved
                     if r.enabled and r.phase == "FADING" and r.plan.kind == "sleep" and 0 < r.began <= now),
                    default=0)
    result: list[AlarmOccurrence] = []
    # Older approvals can still overlap, e.g. after a timezone rule change.
    # Compare elapsed intervals, not labels on either side of the clock jump.
    intervals = [(stamp, stamp + (60 * r.plan.minutes if r.plan.start != r.plan.target else 0), r.uid)
                 for stamp, r in alarms]
    intervals.extend((r.began, r.began + 60 * r.plan.minutes, r.uid) for r in approved
                     if r.enabled and r.phase == "FADING" and r.plan.kind == "alarm")
    for stamp, rule in alarms:
        # A fade uses elapsed seconds; a classic timer uses local clock minutes.
        # Compare actual instants so a clock change cannot invent or hide a slot.
        fade = rule.plan.minutes if rule.plan.start != rule.plan.target else 0
        conflict = min((max(start, stamp) for start, end, uid in intervals
                        if uid != rule.uid and start <= stamp + 60 * fade and end >= stamp), default=None)
        if reserved:
            for instant in range(stamp, stamp + 60 * fade + 1, 60):
                minute = datetime.fromtimestamp(instant, local.tzinfo)
                if minute.weekday() * 1440 + minute.hour * 60 + minute.minute in reserved:
                    conflict = min(instant, conflict) if conflict is not None else instant
                    break
        result.append({"uid": rule.uid, "at": stamp, "conflict_at": conflict,
                       "sleep_until": sleep_end if sleep_end >= max(stamp, now) else None})
    return sorted(result, key=lambda item: item["at"])


async def execute(db: Session, device: Device, rule: Rule, local: datetime, *, new: bool = False) -> None:
    """Never replay CLAIMED, even after a crash between a write and its readback."""
    # The scheduler's snapshot predates the room queue and device lock.
    # A previous owner may have left another operation unresolved since then.
    others = [r for r in load_rules(db) if r.device_id == rule.device_id and r.uid != rule.uid and r.enabled]
    if any(other.phase == "CLAIMED" for other in others):
        if new:
            raise ValueError("PENDING_VERIFICATION")
        return
    before = rule.phase
    now = int(local.timestamp())
    waking = rule.plan.kind == "alarm" and before == "WAIT"
    if waking:
        rule.earlier = remember_minute(rule.minute, rule.earlier)
        rule.minute = local.strftime("%Y-%m-%dT%H:%M")
    try:
        permitted(db, device, rule)
    except (ValueError, HTTPException):
        if new:
            raise
        rule.phase, rule.enabled = "REVIEW", False
        rule.note(now, "APPROVAL_CHANGED")
        store(db, rule)
        return
    if before in ("FADING", "WATCH") and _outside_window(rule, now):
        rule.phase, rule.enabled = "REVIEW", False
        rule.note(now, "EXPIRED")
        store(db, rule)
        return
    slot = local.weekday() * 1440 + local.hour * 60 + local.minute
    # A classic one-shot can already be disabled before its radio call.
    # Its room remains reserved for both workers throughout this minute.
    reserved = read_marker(room_claim(db, rule.device_id))
    if (reserved is None or minute_taken(reserved, local.strftime("%Y-%m-%dT%H:%M"))
            or existing_conflict(db, rule.device_id, {slot})):
        if new:
            raise ValueError("OVERLAP")
        if not waking:
            rule.phase, rule.enabled = "REVIEW", False
        rule.note(now, "OTHER_TIMER")
        store(db, rule)
        return
    rule.phase = "CLAIMED"
    store(db, rule, new=new)
    try:
        async with asyncio.timeout(45):
            radio = Radio(db, device, rule)
            if before == "FADING":
                await _fade(radio, rule, now)
            elif before == "WATCH":
                await _watch(radio, rule, now)
            else:
                await begin(radio, rule, now, others)
    except Exception as exc:
        # Never log a driver exception or a stream address. A lost reply
        # can mean the command succeeded and needs a fresh manual read.
        db.rollback()
        reason = str(exc) if isinstance(exc, ValueError) else ""
        rule.phase, rule.enabled = "REVIEW", False
        rule.note(now, reason if reason in {
            "AUDIO_LOCKED",
            "MUTED", "GROUP_ACTIVE", "NOT_STANDBY", "NOT_PLAYING", "NO_VOLUME_INCREASE",
            "USER_OVERRIDE", "EXPIRED", "WRONG_STATION", "OFFLINE_MODE", "CHANGED"
        } else "VERIFY_BEFORE_RETRY")
    store(db, rule)


async def run_once(
    db: Session, now: datetime | None = None, *, stop_event: asyncio.Event | None = None,
) -> None:
    if (stop_event is not None and stop_event.is_set()) or not ui_lab_active(db):
        return
    local = (now or datetime.now(UTC)).astimezone(_schedule_timezone(db))
    rooms: dict[str, list[Rule]] = {}
    rules = load_rules(db)
    # After an interrupted radio action, even a different alarm must not
    # take over this room before the operator stops the unresolved rule.
    unresolved = {r.device_id for r in rules if r.enabled and r.phase == "CLAIMED"}
    for rule in rules:
        if rule.device_id not in unresolved and due(rule, local):
            rooms.setdefault(rule.device_id, []).append(rule)
    if not rooms:
        return
    pool = asyncio.Semaphore(4)
    bind = db.get_bind()
    db.rollback()  # Do not keep a SQLite snapshot open for the duration of a radio call.

    async def run_room(identity: str, plans: list[Rule]) -> None:
        async with pool:
            with Session(bind=bind, autoflush=False) as session:
                # Observe waking alarms *before* a simultaneous sleep action
                # can put the room in standby and thereby authorize a wake.
                # A stable tiebreaker also covers overlapping legacy rules.
                for plan in sorted(plans, key=lambda r: (r.phase != "WAIT", r.uid)):
                    # A queued room can acquire its slot while an earlier
                    # room finishes read-back during shutdown.
                    if stop_event is not None and stop_event.is_set():
                        return
                    try:
                        with immediate_policy_reads():
                            async with device_transaction([identity]):
                                # Waiting for the device is another yield point.
                                # Leave unstarted rules unclaimed and untouched.
                                if stop_event is not None and stop_event.is_set():
                                    return
                                session.rollback()
                                current = (now or datetime.now(UTC)).astimezone(_schedule_timezone(session))
                                if not due(plan, current):
                                    continue
                                device = session.query(Device).filter_by(device_id=identity).one_or_none()
                                if device is None:
                                    plan.phase, plan.enabled = "REVIEW", False
                                    plan.note(int(current.timestamp()), "APPROVAL_CHANGED")
                                    store(session, plan)
                                    continue
                                await execute(session, device, plan, current)
                    except StaleRule:
                        # Another worker may already have claimed this generation.
                        session.rollback()
                    except Exception:
                        session.rollback()
                        # Do not log exception details, which may contain a
                        # station address, credentials or serialized DB values.
                        write_masterlog("lab_routine_poll_failed", code="ROOM_PROCESSING_FAILED")
                        break
    await asyncio.gather(*(run_room(key, plans) for key, plans in rooms.items()))


async def routine_loop(stop: asyncio.Event) -> None:
    from basswiesn.app.db import SessionLocal
    from basswiesn.app.services.lab_room_state import expire_samples

    loop = asyncio.get_running_loop()
    prune_at = loop.time()
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=15)
            return
        except TimeoutError:
            pass
        try:
            with SessionLocal() as db:
                await run_once(db, stop_event=stop)
        except Exception:
            write_masterlog("lab_routine_poll_failed", code="LOCAL_STORE_UNAVAILABLE")
        # Age out opt-in samples even after the operator stops recording or
        # leaves LAB. No scan of radios, no replay of jobs, no new daemon.
        if not stop.is_set() and loop.time() >= prune_at:
            try:
                await asyncio.to_thread(expire_samples, datetime.now(UTC))
                prune_at = loop.time() + 6 * 3600
            except Exception:
                prune_at = loop.time() + 1800
                write_masterlog("lab_sample_expiry_deferred", code="LOCAL_STORE_UNAVAILABLE")
