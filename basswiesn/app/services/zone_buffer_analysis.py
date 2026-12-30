"""Compare APServer buffer policy reports within one capture, never across pipelines.

The latency manager reports a ring-buffer minimum or a redistribution setting.
The decoded ring buffer separately reports capacity and minFree. Neither is
the current fill level, and the firmware formats do not establish units.
"""
from __future__ import annotations

import re
from typing import Literal, NotRequired, TypedDict


class Adjustment(TypedDict):
    line: int
    code: Literal["BUFFER_CAPACITY_SET", "ZONE_FIRST_MEMBER_JOINED", "ZONE_LAST_MEMBER_LEFT"]
    previous_line: NotRequired[int]
    group_line: NotRequired[int]
    capacity_raw: NotRequired[int]
    previous_capacity_raw: NotRequired[int]
    min_free_raw: NotRequired[int]
    previous_min_free_raw: NotRequired[int]
    ring_min_raw: NotRequired[str]
    previous_ring_min_raw: NotRequired[str]
    latency_raw: NotRequired[int]
    redistribution_mode_raw: NotRequired[int]


class BufferReport(TypedDict):
    capacity_changes: int
    low_warnings: int
    empty_reports: int
    underruns: int
    refills: int
    adjustments: list[Adjustment]


# The shared marker recognizer validates process, component and message.
# Only project bounded numeric fields from those already recognized messages.
_CAPACITY = re.compile(r"SetBufferCapSize: ([0-9]{1,10}), minFree: ([0-9]{1,10})")
_MINIMUM = re.compile(r"(First slave joined|Last slave left); ringBufferMinTime=([0-9]{1,10}\.[0-9]{1,6})")
_LATENCY = re.compile(r"First slave joined; latency=([0-9]{1,10}), RedistributionMode ([0-9]{1,10})")
_BOUNDARIES = {
    "ZONE_MASTER_MODE", "ZONE_MEMBER_MODE", "ZONE_CLOCK_MASTER_CHANGED",
    "MEMBER_FAILURE", "MASTER_RECONNECT",
}


def _values(pattern: re.Pattern[str], message: str) -> tuple[int, int] | None:
    match = pattern.fullmatch(message)
    if not match:
        return None
    first, second = int(match[1]), int(match[2])
    # Both fields are logged with %d by the 32-bit process.
    return (first, second) if max(first, second) < 2**31 else None


class ZoneBufferAnalysis:
    """One bounded timeline; only line references and measurements leave this object."""

    def __init__(self) -> None:
        self._pid: str | None = None
        self._report: BufferReport = {
            "capacity_changes": 0, "low_warnings": 0, "empty_reports": 0,
            "underruns": 0, "refills": 0, "adjustments": [],
        }
        self._reset()

    def _reset(self) -> None:
        self._capacity: tuple[int, int, int] | None = None
        self._minimum: tuple[int, str] | None = None
        self._last: Adjustment | None = None
        self._needs_refill = False

    def observe(self, *, pid: str, component: str, message: str, line: int, code: str | None) -> None:
        """Receive every APServer row, including unclassified stop and restart events."""
        if (pid != self._pid or code in _BOUNDARIES
                or component == "APAudioControl" and message.startswith(
                    ("PipelineStoppedAction:", "ElementRequested - DownloadStarted:"))
                or component == "APAsyncRBDecoded" and message == "RingBuffer Reset"):
            self._reset()
        self._pid = pid
        if code == "BUFFER_LOW":
            self._report["low_warnings"] += 1
            self._needs_refill = True
        elif code == "BUFFER_EMPTY":
            self._report["empty_reports"] += 1
            self._needs_refill = True
        elif code == "BUFFER_UNDERRUN":
            self._report["underruns"] += 1
            self._needs_refill = True
        elif code == "BUFFERED" and self._needs_refill:
            self._report["refills"] += 1
            self._needs_refill = False
        elif code == "BUFFER_CAPACITY_SET" and component == "APAsyncRBDecoded":
            self._record_capacity(line, message)
        elif component == "APLatencyManager" and code in (
            "ZONE_FIRST_MEMBER_JOINED", "ZONE_LAST_MEMBER_LEFT",
        ):
            self._record_policy(line, message)

    def _record_capacity(self, line: int, message: str) -> None:
        values = _values(_CAPACITY, message)
        if values is None:
            self._capacity = None
            return
        capacity, minimum_free = values
        row: Adjustment = {
            "line": line, "code": "BUFFER_CAPACITY_SET",
            "capacity_raw": capacity, "min_free_raw": minimum_free,
        }
        if self._capacity is not None:
            previous_line, old_capacity, old_free = self._capacity
            row["previous_line"] = previous_line
            row["previous_capacity_raw"] = old_capacity
            row["previous_min_free_raw"] = old_free
            if old_capacity != capacity:
                self._report["capacity_changes"] += 1
        self._capacity = line, capacity, minimum_free
        self._append(row)

    def _record_policy(self, line: int, message: str) -> None:
        if match := _MINIMUM.fullmatch(message):
            row: Adjustment = {
                "line": line, "ring_min_raw": match[2],
                "code": ("ZONE_FIRST_MEMBER_JOINED" if match[1] == "First slave joined"
                         else "ZONE_LAST_MEMBER_LEFT"),
            }
            if self._minimum is not None:
                row["previous_line"], row["previous_ring_min_raw"] = self._minimum
            self._minimum = line, match[2]
        elif pair := _values(_LATENCY, message):
            row = {
                "line": line, "code": "ZONE_FIRST_MEMBER_JOINED",
                "latency_raw": pair[0], "redistribution_mode_raw": pair[1],
            }
        else:
            self._minimum = None
            return
        self._append(row)

    def _append(self, row: Adjustment) -> None:
        # A neighbouring group line is useful context, not a causal link.
        # Do not choose a side when the capacity sits between two reports.
        previous = self._last
        if previous is not None and previous["line"] + 1 == row["line"]:
            if "capacity_raw" in previous and "capacity_raw" not in row:
                if "group_line" in previous:
                    del previous["group_line"]
                else:
                    previous["group_line"] = row["line"]
            elif "capacity_raw" in row and "capacity_raw" not in previous:
                row["group_line"] = previous["line"]
        self._report["adjustments"].append(row)
        self._last = row

    def report(self) -> BufferReport:
        return {**self._report, "adjustments": [row.copy() for row in self._report["adjustments"]]}
