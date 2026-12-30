"""Synthetic, redacted versions of APServer 27.0.6 diagnostic messages."""
import json

import pytest

from basswiesn.app.services.smart_timeline import inspect
from basswiesn.app.services.zone_buffer_analysis import BufferReport

pytestmark = pytest.mark.unit


def ap(component: str, message: str, pid: int = 12) -> str:
    return f"APServer[{pid}]: [(1):{component}:INFO]{message}"


def capacity(size: int, free: int = 0, pid: int = 12) -> str:
    return ap("APAsyncRBDecoded", f"SetBufferCapSize: {size}, minFree: {free}", pid)


def report(*lines: str) -> BufferReport:
    result: BufferReport = inspect("\n".join(lines))["zone_buffer"]
    return result


JOIN = ap("APLatencyManager", "First slave joined; ringBufferMinTime=0.250000")
MODE = ap("APLatencyManager", "First slave joined; latency=150, RedistributionMode 1")
LEAVE = ap("APLatencyManager", "Last slave left; ringBufferMinTime=0.100000")
LOW = ap("RBDecodedBehavior", "FrameRead: sending BufferingLow:")
EMPTY = ap("RBDecodedBehavior", "FrameRead, BUFFER EMPTY, SAMPLES!?!")
UNDERRUN = ap("AP-STATE-MACHINE", "convert to STMEvtBufferUnderrun")
FILLED = ap("RBDecodedBehavior", "FrameWritten: Going BUFFERED:")


def test_policy_capacity_and_redistribution_are_different_quantities() -> None:
    result = report(capacity(960000, 612864), JOIN, MODE, capacity(1572864), "other", LEAVE)
    first, join, mode, second, leave = result["adjustments"]
    assert first == {
        "line": 1, "code": "BUFFER_CAPACITY_SET", "capacity_raw": 960000,
        "min_free_raw": 612864, "group_line": 2,
    }
    assert join == {"line": 2, "code": "ZONE_FIRST_MEMBER_JOINED", "ring_min_raw": "0.250000"}
    assert mode == {
        "line": 3, "code": "ZONE_FIRST_MEMBER_JOINED",
        "latency_raw": 150, "redistribution_mode_raw": 1,
    }
    assert second == {
        "line": 4, "code": "BUFFER_CAPACITY_SET", "capacity_raw": 1572864, "min_free_raw": 0,
        "previous_capacity_raw": 960000, "previous_min_free_raw": 612864,
        "previous_line": 1, "group_line": 3,
    }
    assert leave == {
        "line": 6, "code": "ZONE_LAST_MEMBER_LEFT", "ring_min_raw": "0.100000",
        "previous_ring_min_raw": "0.250000", "previous_line": 2,
    }
    assert result["capacity_changes"] == 1
    assert result["underruns"] == result["low_warnings"] == result["refills"] == 0


def test_settings_are_not_fill_levels_and_repeated_size_is_not_a_change() -> None:
    result = report(capacity(1000), capacity(1000, 100), capacity(1000, 100), FILLED)
    assert result["capacity_changes"] == result["empty_reports"] == result["refills"] == 0
    assert result["adjustments"][1]["previous_min_free_raw"] == 0
    assert result["adjustments"][2]["previous_min_free_raw"] == 100


def test_do_not_guess_group_context_across_a_gap_or_between_two_group_lines() -> None:
    result = report(JOIN, capacity(100), LEAVE, "unrelated", capacity(200))
    assert all("group_line" not in row for row in result["adjustments"])
    assert result["capacity_changes"] == 1


def test_count_independent_warnings_and_only_observed_refills() -> None:
    result = report(FILLED, LOW, LOW, EMPTY, UNDERRUN, FILLED, FILLED, LOW, FILLED)
    assert result == {
        "adjustments": [], "capacity_changes": 0, "low_warnings": 3,
        "empty_reports": 1, "underruns": 1, "refills": 2,
    }
    assert report(EMPTY)["underruns"] == report(LOW)["underruns"] == 0


@pytest.mark.parametrize("boundary", [
    ap("APAudioControl", "PipelineStoppedAction:"),
    ap("APAudioControl", "ElementRequested - DownloadStarted: private-path"),
    ap("APAsyncRBDecoded", "RingBuffer Reset"),
    ap("APClockSyncClient", "STATE IS SET CLOCK MASTER CHANGED"),
    ap("APZoneControl", "SETZONE: I am master"),
    ap("Other", "not a known marker", pid=42),
])
def test_pipeline_boundaries_include_unclassified_messages(boundary: str) -> None:
    result = report(JOIN, capacity(1572864), LOW, boundary, FILLED, capacity(960000, 612864), LEAVE)
    assert result["capacity_changes"] == result["refills"] == 0
    assert not any("previous_line" in row for row in result["adjustments"])
    assert "private-path" not in json.dumps(result)


def test_pid_switch_on_a_capacity_setting_does_not_inherit_the_previous_group() -> None:
    result = report(capacity(100), JOIN, capacity(200, pid=13))
    assert result["capacity_changes"] == 0
    assert "group_line" not in result["adjustments"][-1]


@pytest.mark.parametrize("invalid", [
    capacity(-1), capacity(2**31), capacity(42, 2**31),
    ap("APLatencyManager", "First slave joined; latency=3000000000, RedistributionMode 1"),
    ap("APLatencyManager", "Last slave left; ringBufferMinTime=0.1234567890123456789"),
    ap("Other", "SetBufferCapSize: 100, minFree: 0"),
    "Title: " + JOIN, JOIN + " hidden",
    "<updates><note>SetBufferCapSize: 100, minFree: 0</note></updates>",
])
def test_untrusted_or_unrepresentable_values_are_not_returned(invalid: str) -> None:
    assert report(invalid)["adjustments"] == []
