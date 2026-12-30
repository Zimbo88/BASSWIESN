"""Two independent BWAP/APRT providers, deterministic time, no network."""

import pytest

from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from tools.ap2_timed_pressure import exercise_pair

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("scenario, seconds, stop_ms, b_pulls, stale, preroll, unread, reason", [
    # Two five-second cycles, each with a recovered stall and 21 skipped
    # blocks across PAUSE. Two old records per cycle plus one after END.
    ("stalls", 11, 10_000, 458, 5, 3528, 22 * 3558, None),
    ("boundary", 6, 5000, 250 - 148, 1, 148 * 3528, 3602, None),
    ("future", 6, 2960, 0, 0, 148 * 3528, 0, "preroll_overflow"),
    pytest.param("slow", 600, 588_000, 294 * 99, 0, 3528, 294 * 3558, "connection_buffer_overflow",
                 marks=pytest.mark.slow),
])
def test_independent_room_pressure(scenario, seconds, stop_ms, b_pulls, stale, preroll, unread, reason):
    report = exercise_pair(seconds, scenario=scenario)
    assert report["scope"] == "VIRTUAL_PROVIDER_PAIR_ONLY"
    assert report["result"] == "PASS" and report["hardware"] == "NOT_RUN"
    assert report["challenged_stop_ms"] == stop_ms
    assert report["healthy_pulls_after_stop"] == seconds * 50 - stop_ms // 20 - 1 > 0
    assert report["healthy"] == {
        "pulls": seconds * 50, "bytes": seconds * 50 * 3558 + 44, "stale_rejected": 0,
        "peak_preroll_bytes": 3528, "peak_connection_bytes": 3602, "fatal_reason": None,
    }
    assert report["challenged"] == {
        "pulls": b_pulls, "bytes": b_pulls * 3558 + (44 if b_pulls else 0), "stale_rejected": stale,
        "peak_preroll_bytes": preroll, "peak_connection_bytes": unread, "fatal_reason": reason,
    }


@pytest.mark.parametrize(("seconds", "scenario"), [
    (True, "stalls"), (5, "boundary"), (86_401, "future"), (599, "slow"), (10, "unknown"),
])
def test_pressure_rejects_incomplete_or_unbounded_exercises(seconds, scenario):
    with pytest.raises(ValueError):
        exercise_pair(seconds, scenario=scenario)


def test_pressure_detects_one_stale_sample_after_resume(monkeypatch):
    original = TimedBosePullProvider.answer_frame

    def replay(self, peer, request):
        wire = original(self, peer, request)
        if self.instance_id == "B" and self.fence.queue_generation == 3 and wire:
            # Keep all lengths, counters, timestamps and framing intact.
            return wire.replace(b"B\x7e\0\0", b"B\x4f\0\0", 1)
        return wire

    monkeypatch.setattr(TimedBosePullProvider, "answer_frame", replay)
    with pytest.raises(RuntimeError, match="B: wrong packet at 125"):
        exercise_pair(6, scenario="stalls")
