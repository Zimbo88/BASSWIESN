"""Two private owner sessions and delayed replies. No listeners or device I/O."""
import asyncio
from types import SimpleNamespace
import time

import pytest

from basswiesn.app.services.airplay_bridge.timed_provider_contract import MUTED_MICRODB
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TimedOutputGeneration
from basswiesn.app.services.airplay_bridge.timed_volume_control import TimedLevelControl, TimedLevelError

pytestmark = pytest.mark.unit


class Room:
    def __init__(self, instance="a", level=18, *, align_to_radio=False):
        self.listening_volume = self.actual = level
        self.sample = None
        self.sent = []
        self.feedback = []
        self.accept_feedback = True
        self.after_read = lambda: None
        self.override = {}
        self.reads = 0
        self.controller = TimedLevelControl(
            instance=instance, owner_digest="a" * 64, deployment_digest="b" * 64, source=self,
            generation=TimedOutputGeneration(40, 2), exchange=self.exchange, guard=lambda: None,
            align_to_radio=align_to_radio,
        )

    def move(self, seq, value, *, blocked=False):
        anchor = value if seq == 1 else self.sample["anchor_microdb"] if self.sample else -15_000_000
        self.sample = {"sequence": seq, "anchor_microdb": anchor, "current_microdb": value,
                       "observed_ns": time.monotonic_ns(), "blocked": blocked}

    async def exchange(self, msg):
        self.sent.append(msg["operation"])
        if msg["operation"] == "volume_feedback":
            assert 0 < msg["not_after_monotonic_ns"] - time.monotonic_ns() <= 700_000_000
            assert (msg["epoch"], msg["generation"], msg["sequence"]) == (40, 2, self.sample["sequence"])
            assert msg["owner"] == "a" * 64
            self.feedback.append((msg["instance"], msg["sequence"], msg["level"]))
            return {"status": "OK", "instance": msg["instance"], "epoch": 40,
                    "generation": 2, "deployment_digest": "b" * 64,
                    "queued": self.accept_feedback, **self.override}
        if msg["operation"] == "volume_resume":
            assert self.sample["sequence"] == msg["sequence"]
            self.sample["blocked"] = False
        return {"volume": self.sample, "status": "OK", "instance": msg["instance"], "epoch": 40,
                "generation": 2, "deployment_digest": "b" * 64, **self.override}

    async def observe_output(self):
        self.reads += 1
        self.after_read()
        return SimpleNamespace(volume=(self.actual, False))

    async def apply_airplay_level(self, *, previous, target, check_latest, observed):
        assert observed.volume == (previous, False) == (self.actual, False)
        if not await check_latest():
            return None
        self.sent.append(("set", target))
        self.actual = target
        return target


def test_radio_first_handles_sender_acceptance_and_cached_position_in_independent_rooms():
    async def run():
        accepted = Room("a", 42, align_to_radio=True)
        cached = Room("b", 51, align_to_radio=True)
        accepted.move(1, -17_400_000)  # 42%
        cached.move(1, -24_000_000)  # 20% retained by the phone
        await asyncio.gather(accepted.controller.poll(), cached.controller.poll())
        assert accepted.sent == cached.sent == ["volume"]
        accepted.move(2, -24_000_000)
        cached.move(2, -21_000_000)  # do not add 10 to the actual 51
        await asyncio.gather(accepted.controller.poll(), cached.controller.poll())
        assert (accepted.actual, cached.actual) == (20, 51)
        assert cached.controller.verified_changes == 0
        cached.move(3, -24_000_000)
        await cached.controller.poll()
        assert cached.actual == 20
        assert cached.controller.verified_changes == 1
        accepted.actual = 13  # a turn of the physical knob wins
        accepted.move(3, -19_500_000)
        await accepted.controller.poll()
        assert (accepted.actual, cached.actual) == (13, 20)
        assert accepted.controller.manual_changes == 1

    asyncio.run(run())


@pytest.mark.parametrize("manual", [False, True])
def test_stream_resume_never_reopens_at_the_higher_cached_room_level(manual):
    async def run():
        room = Room("b", 51, align_to_radio=True)
        room.move(1, -24_000_000)
        await room.controller.poll()
        room.move(2, MUTED_MICRODB, blocked=True)
        await room.controller.poll()
        assert room.actual == 51
        if manual:
            room.actual = 57
        room.move(3, -23_700_000, blocked=True)
        await room.controller.poll()
        if manual:
            assert room.actual == 57 and "volume_resume" not in room.sent
            room.move(4, -23_700_000, blocked=True)
            await room.controller.poll()
        assert room.actual == 21
        assert room.sent[-2:] == [("set", 21), "volume_resume"]

    asyncio.run(run())


def test_physical_steps_coalesce_no_new_reads_and_sender_echo_never_writes():
    async def run():
        room = Room("b", 27, align_to_radio=True)
        other = Room("a", 22, align_to_radio=True)
        for r in (room, other):
            r.move(1, (r.actual - 100) * 300_000)
            await r.controller.poll()
        for level in (27, 24, 21, 12, 12, 12, 12):
            room.actual = level
            await asyncio.gather(room.controller.observe_periodic((level, False)),
                                 other.controller.observe_periodic((other.actual, False)))
        assert room.feedback == [("b", 1, 12)] and other.feedback == []
        assert room.reads == other.reads == 1
        assert room.controller.summary()["feedback_matches"] == 0
        room.move(2, -26_400_000)  # echoed 12 must not apply 12/27 scaling again
        room.sample["accepted_reference"] = 12
        await room.controller.poll()
        assert room.actual == 12 and room.controller.summary()["feedback_matches"] == 1
        assert "feedback_references" not in room.controller.summary()
        assert not any(isinstance(op, tuple) for op in room.sent)
        room.move(3, -25_500_000)
        await room.controller.poll()
        assert room.actual == 15 and other.actual == 22
        for _ in range(3):
            await room.controller.observe_periodic((room.actual, False))
        assert room.feedback == [("b", 1, 12)]
        assert room.controller.verified_changes == 1

    asyncio.run(run())


@pytest.mark.parametrize("queued", [False, True])
def test_dial_change_without_sender_echo_keeps_relative_safety_and_never_retries(queued):
    async def run():
        room = Room("b", 50, align_to_radio=True)
        room.accept_feedback = queued
        room.move(1, -15_000_000)
        await room.controller.poll()
        room.actual = 12
        for _ in range(5):
            await room.controller.observe_periodic((12, False))
        assert room.feedback == [("b", 1, 12)]
        assert room.controller.summary()["feedback_queued"] == int(queued)
        assert room.controller.summary()["feedback_matches"] == 0
        room.move(2, -14_700_000)
        await room.controller.poll()
        assert room.actual == 13  # +1, not 51, even if the notification was queued
        assert room.controller.verified_changes == 1

    asyncio.run(run())


@pytest.mark.parametrize("crosses_mute", [False, True])
def test_delayed_echo_cannot_apply_gain_twice_or_release_a_new_mute(monkeypatch, crosses_mute):
    offset_ns = 0
    clock = SimpleNamespace(monotonic_ns=lambda: time.monotonic_ns() + offset_ns)
    monkeypatch.setattr("basswiesn.app.services.airplay_bridge.timed_volume_control.time", clock)

    async def run():
        nonlocal offset_ns
        room = Room("b", 27, align_to_radio=True)
        room.move(1, -21_900_000)
        await room.controller.poll()
        room.actual = 12
        for _ in range(2):
            await room.controller.observe_periodic((12, False))
        assert room.feedback == [("b", 1, 12)]
        if crosses_mute:
            room.move(2, MUTED_MICRODB, blocked=True)
            await room.controller.poll()
        else:
            offset_ns = 3_000_000_000
        room.move(3, -26_400_000, blocked=crosses_mute)
        room.sample["observed_ns"] = clock.monotonic_ns()
        await room.controller.poll()
        assert room.actual == 12 and room.controller.feedback_matches == 1
        assert room.controller.verified_changes == 0 and "volume_resume" not in room.sent
        if crosses_mute:
            room.move(4, -26_700_000, blocked=True)
            await room.controller.poll()
            assert room.actual == 11 and room.sent[-1] == "volume_resume"

    asyncio.run(run())


@pytest.mark.parametrize("burst", ["none", "coalesced", "dispatch"])
def test_accepted_dial_without_echo_moves_from_new_reference_even_during_a_burst(burst):
    async def run():
        room = Room("b", 22, align_to_radio=True)
        room.move(1, -23_400_000)
        await room.controller.poll()
        room.actual = 9
        for _ in range(3):
            await room.controller.observe_periodic((9, False))
        assert room.feedback == [("b", 1, 9)] and room.controller.verified_changes == 0
        # iOS accepted 9% but never sent a matching SET_PARAMETER before
        # the user moved to 16. The old 22% anchor would have targeted 7.
        room.move(2, -25_200_000 if burst == "none" else -25_800_000)
        room.sample["accepted_reference"] = 9
        if burst == "coalesced":
            room.after_read = lambda: room.move(3, -25_200_000)
        if burst == "dispatch":
            apply = room.apply_airplay_level

            async def supersede(**kwargs):
                assert kwargs["target"] == 14
                room.move(3, -25_200_000)
                room.apply_airplay_level = apply
                return await apply(**kwargs)

            room.apply_airplay_level = supersede
        await room.controller.poll()
        if burst == "dispatch":
            assert room.actual == 9
            await room.controller.poll()
        assert room.actual == 16
        assert [x for x in room.sent if isinstance(x, tuple)] == [("set", 16)]
        assert room.controller.feedback_matches == 0
        assert room.controller.summary()["feedback_references"] == 1

    asyncio.run(run())


@pytest.mark.parametrize("case", ["wrong_level", "not_queued", "later_sequence", "changed", "muted"])
def test_only_ack_for_last_queued_level_on_next_unblocked_sample_can_reanchor(case):
    async def run():
        room = Room("b", 50, align_to_radio=True)
        room.accept_feedback = case != "not_queued"
        room.move(1, -15_000_000)
        await room.controller.poll()
        room.actual = 12
        for _ in range(2):
            await room.controller.observe_periodic((12, False))
        if case in {"later_sequence", "muted"}:
            muted = case == "muted"
            room.move(2, MUTED_MICRODB if muted else -15_000_000, blocked=muted)
            await room.controller.poll()
        if case == "changed":
            room.actual = 8
        room.move(3, -14_700_000, blocked=case == "muted")
        room.sample["accepted_reference"] = 20 if case == "wrong_level" else 12
        await room.controller.poll()
        assert room.actual == (8 if case == "changed" else 13)
        assert "feedback_references" not in room.controller.summary()

    asyncio.run(run())


@pytest.mark.parametrize("invalid", [True, None, 12.0, -1, 0, 101, "12"])
def test_accepted_reference_must_be_a_nonzero_radio_step(invalid):
    async def run():
        room = Room("b", 22, align_to_radio=True)
        room.move(1, -23_400_000)
        room.sample["accepted_reference"] = invalid
        with pytest.raises(TimedLevelError, match="INVALID_SLIDER_REFERENCE"):
            await room.controller.poll()
        assert room.reads == 0 and not room.feedback

    asyncio.run(run())


@pytest.mark.parametrize("when", ["first", "second"])
def test_gesture_during_periodic_radio_read_supersedes_unsent_feedback(when):
    async def run():
        room = Room("b", 50, align_to_radio=True)
        room.move(1, -15_000_000)
        await room.controller.poll()
        room.actual = 12
        if when == "second":
            await room.controller.observe_periodic((12, False))
        room.move(2, -14_700_000)
        await room.controller.observe_periodic((12, False))
        assert not room.feedback
        await room.controller.poll()
        assert room.actual == (12 if when == "first" else 13)
        for _ in range(3):
            await room.controller.observe_periodic((room.actual, False))
        assert not room.feedback

    asyncio.run(run())


def test_blocked_unverified_inactive_or_unarmed_never_reports_physical_level():
    async def run():
        room = Room("b", 50, align_to_radio=True)
        legacy = Room("a", 50)
        for r in (room, legacy):
            await r.controller.observe_periodic((18, False))
            r.move(1, -15_000_000)
            await r.controller.poll()
        for actual in ((0, False), (14, True), None, (True, False), (51, 0), (101, False), (46, False)):
            for _ in range(2):
                await room.controller.observe_periodic(actual)
                await legacy.controller.observe_periodic((22, False))
        assert not legacy.feedback
        assert room.feedback == [("b", 1, 46)]
        room.move(2, MUTED_MICRODB, blocked=True)
        await room.controller.poll()
        for _ in range(2):
            await room.controller.observe_periodic((24, False))
        room.controller.close()
        await room.controller.observe_periodic((24, False))
        assert room.feedback == [("b", 1, 46)]
        assert "volume_resume" not in room.sent

    asyncio.run(run())


@pytest.mark.parametrize("override", [{"queued": 1}, {"instance": "wrong"}, {"epoch": 99}, {"volume": {}}])
def test_feedback_invalid_receipt_is_not_replayed_or_treated_as_an_ack(override):
    async def run():
        room = Room("b", 27, align_to_radio=True)
        room.move(1, -21_900_000)
        await room.controller.poll()
        await room.controller.observe_periodic((12, False))
        original = room.controller._exchange

        async def incorrect(request):
            reply = await original(request)
            return {**reply, **override} if request["operation"] == "volume_feedback" else reply

        room.controller._exchange = incorrect
        with pytest.raises(TimedLevelError):
            await room.controller.observe_periodic((12, False))
        with pytest.raises(TimedLevelError, match="SLIDER_CLOSED"):
            await room.controller.poll()
        assert room.feedback == [("b", 1, 12)]
        assert room.controller.summary()["feedback_queued"] == 0
        assert room.controller.verified_changes == 0

    asyncio.run(run())


def test_coalesced_prestart_is_only_a_baseline_and_idle_ticks_do_not_hit_radio():
    async def run():
        first, second = Room(), Room("b", 9)
        for room in (first, second):
            room.move(7, -6_000_000)
            for _ in range(10):
                await room.controller.poll()
            assert room.sent == ["volume"] * 10
            assert room.reads == 1
        first.move(8, -15_000_000)
        second.move(8, -3_000_000)
        await asyncio.gather(first.controller.poll(), second.controller.poll())
        assert (first.actual, second.actual) == (11, 19)
        first.controller.close()
        with pytest.raises(TimedLevelError):
            await first.controller.poll()
        second.move(9, -6_000_000)
        await second.controller.poll()
        assert second.actual == 9

    asyncio.run(run())


@pytest.mark.parametrize("override", [
    {"instance": "b"}, {"epoch": 41}, {"generation": True}, {"deployment_digest": "0"*64},
    {"volume": None}, {"unexpected": True},
])
def test_unbound_reply_or_lost_slider_never_authorizes_gain(override):
    async def run():
        room = Room()
        room.move(1, -15_000_000)
        await room.controller.poll()
        room.move(2, 0)
        room.override = override
        with pytest.raises(TimedLevelError):
            await room.controller.poll()
        assert room.sent == ["volume", "volume"] and room.reads == 1
        assert room.actual == 18

    asyncio.run(run())


@pytest.mark.parametrize("expire_at", ["poll", "readback", "confirmed"])
def test_unmute_aging_during_readback_cannot_reopen_output(monkeypatch, expire_at):
    stamp = [time.monotonic_ns()]
    monkeypatch.setattr("basswiesn.app.services.airplay_bridge.timed_volume_control.time",
                        SimpleNamespace(monotonic_ns=lambda: stamp[0]))

    async def run():
        room = Room()
        room.move(1, -15_000_000)
        stamp[0] = room.sample["observed_ns"]
        await room.controller.poll()
        room.move(2, MUTED_MICRODB, blocked=True)
        stamp[0] = room.sample["observed_ns"]
        await room.controller.poll()
        room.move(3, -14_700_000 if expire_at == "confirmed" else -15_000_000, blocked=True)
        stamp[0] = room.sample["observed_ns"]
        if expire_at == "poll":
            stamp[0] += 2_500_000_000
        elif expire_at == "readback":
            room.after_read = lambda: stamp.__setitem__(0, stamp[0] + 2_500_000_000)
        else:
            apply = room.apply_airplay_level

            async def delay_confirmation(**kwargs):
                result = await apply(**kwargs)
                stamp[0] += 2_500_000_000
                return result

            room.apply_airplay_level = delay_confirmation
        await room.controller.poll()
        await room.controller.poll()
        assert room.sample["blocked"] and "volume_resume" not in room.sent
        assert room.controller.summary()["expired_before_resume"] == 1
        expected = 19 if expire_at == "confirmed" else 18
        assert room.actual == expected
        assert room.sent.count(("set", 19)) == int(expire_at == "confirmed")
        room.after_read = lambda: None
        room.move(4, room.sample["current_microdb"], blocked=True)
        stamp[0] = room.sample["observed_ns"]
        await room.controller.poll()
        assert room.sent.count("volume_resume") == 1
        assert not room.sample["blocked"] and room.actual == expected
        assert room.sent.count(("set", 19)) == int(expire_at == "confirmed")

    asyncio.run(run())


@pytest.mark.parametrize("expire_at", ["poll", "dispatch"])
def test_expired_unsent_position_cannot_end_playback_or_rebase_other_levels(monkeypatch, expire_at):
    stamp = [time.monotonic_ns()]
    monkeypatch.setattr("basswiesn.app.services.airplay_bridge.timed_volume_control.time",
                        SimpleNamespace(monotonic_ns=lambda: stamp[0]))

    async def run():
        room = Room(level=34)
        room.move(1, -15_000_000)
        stamp[0] = room.sample["observed_ns"]
        await room.controller.poll()
        room.move(2, -30_000_000)
        stamp[0] = room.sample["observed_ns"]

        def expire():
            stamp[0] += 2_000_000_000

        if expire_at == "dispatch":
            room.after_read = expire
        else:
            expire()
        await room.controller.poll()
        room.after_read = lambda: None
        await room.controller.poll()
        assert room.actual == 34 and all(op == "volume" for op in room.sent)
        assert room.controller.summary()["expired_before_write"] == 1
        assert room.controller.summary()["slider_floor_events"] == 1
        assert room.controller.verified_changes == room.controller.superseded == 0

        # A stale slider at zero must not turn a return to 50% into +50.
        for seq, position in [(3, -15_000_000), (4, -14_700_000)]:
            room.move(seq, position)
            stamp[0] = room.sample["observed_ns"]
            await room.controller.poll()
        assert [op for op in room.sent if isinstance(op, tuple)] == [("set", 35)]
        assert room.controller.verified_changes == 1

    asyncio.run(run())


def test_slow_second_room_and_fast_muting_do_not_share_write_or_resume_authority(monkeypatch):
    stamp = [time.monotonic_ns()]
    monkeypatch.setattr("basswiesn.app.services.airplay_bridge.timed_volume_control.time",
                        SimpleNamespace(monotonic_ns=lambda: stamp[0]))

    async def run():
        fast, slow = Room(), Room("b", 34)

        def move(room, seq, value, blocked=False):
            room.move(seq, value, blocked=blocked)
            room.sample["observed_ns"] = stamp[0]

        for room in (fast, slow):
            move(room, 1, -15_000_000)
            await room.controller.poll()
            move(room, 2, -11_100_000)
            await room.controller.poll()
        assert (fast.actual, slow.actual) == (31, 47)
        for room in (fast, slow):
            move(room, 3, -18_000_000)
        await fast.controller.poll()
        slow.after_read = lambda: stamp.__setitem__(0, stamp[0] + 2_500_000_000)
        await slow.controller.poll()
        assert (fast.actual, slow.actual) == (14, 47)
        assert slow.controller.expired == 1 and fast.controller.expired == 0

        for room in (fast, slow):
            move(room, 4, MUTED_MICRODB, blocked=True)
            await room.controller.poll()
            move(room, 5, -15_000_000, blocked=True)
        await asyncio.gather(fast.controller.poll(), slow.controller.poll())
        assert fast.controller.resumes == 1
        assert slow.controller.resumes == 0 and slow.sample["blocked"]
        assert (fast.actual, slow.actual) == (18, 47)
        assert "volume_resume" not in slow.sent
        slow.after_read = lambda: None
        move(slow, 6, -15_300_000, blocked=True)
        await slow.controller.poll()
        assert (fast.actual, slow.actual) == (18, 33)
        assert slow.controller.resumes == 1 and slow.sent.count("volume_resume") == 1
        assert [x for x in slow.sent if isinstance(x, tuple)] == [("set", 47), ("set", 33)]

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["timeout", "wrong_room", "still_blocked"])
def test_ambiguous_resume_after_dispatch_remains_terminal(failure):
    async def run():
        room = Room()
        room.move(1, -15_000_000)
        await room.controller.poll()
        room.move(2, MUTED_MICRODB, blocked=True)
        await room.controller.poll()
        room.move(3, -15_000_000, blocked=True)
        exchange = room.controller._exchange

        async def uncertain(request):
            reply = await exchange(request)
            if request["operation"] == "volume_resume":
                if failure == "timeout":
                    raise TimeoutError("simulated lost acknowledgement")
                if failure == "wrong_room":
                    return {**reply, "instance": "another-room"}
                return {**reply, "volume": {**reply["volume"], "blocked": True}}
            return reply

        room.controller._exchange = uncertain
        with pytest.raises(TimeoutError if failure == "timeout" else TimedLevelError):
            await room.controller.poll()
        assert room.controller.resumes == room.controller.expired_resumes == 0
        room.move(4, -15_000_000)
        with pytest.raises(TimedLevelError, match="SLIDER_CLOSED"):
            await room.controller.poll()
        assert room.sent.count("volume_resume") == 1

    asyncio.run(run())


@pytest.mark.parametrize("final", [-13_500_000, MUTED_MICRODB])
def test_slider_burst_during_full_snapshot_skips_stale_settings_transaction(final):
    async def run():
        room = Room()
        room.move(1, -15_000_000)
        await room.controller.poll()
        started = []
        apply = room.apply_airplay_level

        async def record(**kwargs):
            started.append(kwargs["target"])
            return await apply(**kwargs)

        room.apply_airplay_level = record
        room.move(2, -3_000_000)
        room.after_read = lambda: room.move(3, final, blocked=final == MUTED_MICRODB)
        await room.controller.poll()
        assert room.reads == 2  # one anchor, one gesture, no repeated snapshot
        assert room.controller.superseded == 1
        if final == MUTED_MICRODB:
            assert not started and room.actual == 18
            assert room.controller.mutes == 1
        else:
            assert started == [23] and room.actual == 23
        await room.controller.poll()
        assert room.reads == 2

    asyncio.run(run())
