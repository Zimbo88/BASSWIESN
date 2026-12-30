"""Pure native report decisions for opt-in live radio recovery.

Elapsed time alone is never permission to restart. Only STOP/FINISH after
recent confirmed progress may propose a PENDING state. The caller must still
atomically persist it before scheduling, and the worker must recheck the radio.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, NotRequired, TypeAlias, TypedDict

FRESH_SECONDS = 90
RECENT_PROGRESS_SECONDS = 30
COOLDOWN_SECONDS = 300
MAX_ATTEMPTS_PER_HOUR = 3
# One ordinary Orion reporting interval for counter/clock skew. This is
# local policy, not a radio timeout or extra tolerance for each packet.
_COUNTER_LEAD_SECONDS = 6

_ProgressPhase: TypeAlias = Literal["ARMED", "BUFFER_PAUSED", "BUFFER_RESUMING"]


class Progress(TypedDict):
    phase: _ProgressPhase
    position: int
    progress_at: float
    advanced: bool
    counter_origin: NotRequired[float]


class Pending(TypedDict):
    phase: Literal["PENDING"]
    finish_at: float
    finish_position: int
    attempts: list[float]


# Session records are persisted JSON from several schema generations. "advanced"
# absent and "advanced": false are intentionally different states.
_Session: TypeAlias = Mapping[str, Any]
_Fields: TypeAlias = Mapping[str, object]
ReportChange: TypeAlias = Progress | Pending | Literal["CANCEL", "COOLDOWN"] | None


def _reachable(value: _Session, position: int, now: float) -> bool:
    # A new play of the same station shares the reporting URL. Bound the
    # counter by the native START, not by delivery of the last TIMED: a
    # network interruption can deliver several legitimate reports together.
    created: float = value["created"]
    origin: float = value.get("counter_origin", created)
    return position <= now - origin + _COUNTER_LEAD_SECONDS and position <= now - created + 60


def _buffer_transition(
    value: _Session, fields: _Fields, now: float,
) -> _ProgressPhase | None:
    """Only an already advancing native session can survive a buffer gap."""
    phase = value["phase"]
    event, reason = fields.get("eventType"), fields.get("reason")
    previous, position = value.get("position"), fields.get("timeIntoTrack")
    if type(previous) is not int or type(position) is not int or previous <= 0:
        return None
    age = now - value.get("progress_at", 0)
    delta = position - previous
    if not 0 <= age <= FRESH_SECONDS or position > now - value["created"] + 60:
        return None

    # SoundTouch can report STOP/SYSTEM_PAUSE and then START/BUFFER_UNDERFLOW
    # one media second later, even though the wall clock advanced much more.
    # Neither message is permission to select a station.
    if phase == "ARMED":
        if (event == "STOP" and reason == "SYSTEM_PAUSE" and value.get("advanced") is True
                and age <= RECENT_PROGRESS_SECONDS and 0 <= delta <= age + 2):
            return "BUFFER_PAUSED"
    elif phase == "BUFFER_PAUSED":
        if event == "START" and reason == "BUFFER_UNDERFLOW" and delta in (0, 1):
            return "BUFFER_RESUMING"
    elif phase == "BUFFER_RESUMING":
        # A fresh, advancing counter is required after the native resume.
        if event == "TIMED" and age <= RECENT_PROGRESS_SECONDS and 0 < delta <= age + 2:
            return "ARMED"
    return None


def _finish(
    value: _Session, position: object, now: float,
) -> Pending | Literal["COOLDOWN"] | None:
    previous = value.get("position")
    if (not value.get("advanced") or type(position) is not int or type(previous) is not int or position < 60
            or not 0 <= position - previous <= FRESH_SECONDS
            or not 0 <= now - value.get("progress_at", 0) <= RECENT_PROGRESS_SECONDS
            or not _reachable(value, position, now)):
        return None
    attempts = [t for t in value.get("attempts", []) if now - t < 3600]
    if len(attempts) >= MAX_ATTEMPTS_PER_HOUR or (attempts and now - attempts[-1] < COOLDOWN_SECONDS):
        return "COOLDOWN"
    return Pending(phase="PENDING", finish_at=now, finish_position=position, attempts=attempts)


def _progress(
    value: _Session, event: object, position: object, now: float,
) -> Progress | Literal["CANCEL"] | None:
    if event not in {"START", "TIMED"} or type(position) is not int or position < 0:
        return None
    # There is no native session ID. Bind the generation to a fresh START at
    # zero. Pre-upgrade TIMED-only positions are not owned START evidence.
    previous = value.get("position") if "advanced" in value else None
    if previous is None:
        if event == "START" and position == 0:
            return Progress(phase="ARMED", position=0, progress_at=now, advanced=False, counter_origin=now)
    elif position < previous or (event == "START" and position != previous):
        return "CANCEL"
    elif event == "TIMED" and position > previous and _reachable(value, position, now):
        return Progress(phase="ARMED", position=position, progress_at=now, advanced=True)
    return None


def _stale_stop(value: _Session, fields: _Fields, now: float) -> bool:
    # Only ignore a terminal whose positive counter could not have been
    # produced since this contract began. Otherwise a user stop always wins.
    position = fields.get("timeIntoTrack")
    return bool(
        value.get("phase") == "ARMED" and "position" not in value
        and fields.get("eventType") == "STOP" and fields.get("reason") == "USER_STOP"
        and type(position) is int and position > max(0, now - value["created"]) + 1
    )


def report_transition(value: _Session, fields: _Fields, now: float, ip_address: str) -> ReportChange:
    """Return a state delta or a terminal decision; None leaves the row alone."""
    event, reason, position = fields.get("eventType"), fields.get("reason"), fields.get("timeIntoTrack")
    phase = value.get("phase")
    if phase in {"BUFFER_PAUSED", "BUFFER_RESUMING"} or (
        phase == "ARMED" and event == "STOP" and reason == "SYSTEM_PAUSE"
    ):
        next_phase = _buffer_transition(value, fields, now)
        if next_phase is None or value.get("ip_address") != ip_address or type(position) is not int:
            return "CANCEL"
        change = Progress(phase=next_phase, position=position, progress_at=now, advanced=next_phase == "ARMED")
        if next_phase == "BUFFER_RESUMING":
            # Frozen buffering time is not a license to skip media seconds.
            change["counter_origin"] = now - position
        return change
    if phase in {"ARMED", "PENDING", "ATTEMPTED"} and (
        event == "PAUSE" or (event == "STOP" and reason != "FINISH")
    ):
        return None if _stale_stop(value, fields, now) else "CANCEL"
    if phase in {"PENDING", "ATTEMPTED"}:
        # A player can resume without requesting another provider contract.
        # A late duplicate at or before FINISH is not evidence of a resume.
        terminal = value.get("finish_position")
        if event == "START" or (event == "TIMED" and type(terminal) is int and type(position) is int
                                and position > terminal and _reachable(value, position, now)):
            return "CANCEL"
        return None
    if phase != "ARMED":
        return None
    if event == "STOP" and reason == "FINISH":
        return _finish(value, position, now)
    return _progress(value, event, position, now)
