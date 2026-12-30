"""Re-selection, delayed radio snapshots and independent AP2 volume cursors, without I/O."""

import asyncio
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge.timed_provider_contract import MUTED_MICRODB
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import SLIDER_FRESH_NS
from basswiesn.app.services.airplay_bridge.timed_volume_control import TimedLevelError
from test_airplay_timed_slider_owner import Room
from test_airplay_volume_interleavings import _slider

pytestmark = pytest.mark.unit


@pytest.fixture
def ticks(monkeypatch):
    ticks = [1_000_000_000]
    clock = SimpleNamespace(monotonic_ns=lambda: ticks[0])
    monkeypatch.setattr("basswiesn.app.services.airplay_bridge.timed_volume_control.time", clock)
    monkeypatch.setattr("test_airplay_timed_slider_owner.time", clock)
    return ticks


@pytest.mark.parametrize("age", [SLIDER_FRESH_NS - 1, SLIDER_FRESH_NS, SLIDER_FRESH_NS + 1])
def test_slow_pickup_cannot_change_direction_of_next_fresh_gesture(ticks, age):
    async def run():
        slow, live = Room("a", 51, align_to_radio=True), Room("b", 51, align_to_radio=True)
        for room in (slow, live):
            room.move(1, _slider(20))
            await room.controller.poll()
        # 40 cannot increase either amplifier. Even without a POST it
        # changes the pickup reference, but only if still fresh.
        def finish_snapshot():
            ticks[0] += age

        slow.after_read = finish_snapshot
        slow.move(2, _slider(40))
        await slow.controller.poll()
        slow.after_read = lambda: None
        live.move(2, _slider(40))
        await live.controller.poll()
        assert slow.actual == live.actual == 51
        for room in (slow, live):
            room.move(3, _slider(21))
        await asyncio.gather(slow.controller.poll(), live.controller.poll())
        assert live.actual == 21
        expired = age >= SLIDER_FRESH_NS
        assert slow.actual == (51 if expired else 21)
        assert slow.controller.expired == int(expired)
        assert [x for x in slow.sent if isinstance(x, tuple)] == ([] if expired else [("set", 21)])

    asyncio.run(run())


@pytest.mark.parametrize("position", [0, 3, 51, 87])
def test_first_gesture_after_observed_stream_mute_never_reopens_a_louder_radio(ticks, position):
    async def run():
        a = Room("a", 51, align_to_radio=True)
        b = Room("b", 12, align_to_radio=True)
        # The released owner has already seen an explicit mute, but has
        # never seen an ordinary level from this producer.
        a.move(1, MUTED_MICRODB, blocked=True)
        b.move(1, _slider(80))
        await asyncio.gather(a.controller.poll(), b.controller.poll())
        assert a.sample["blocked"] and a.actual == 51 and b.actual == 12
        ticks[0] += 100_000_000
        a.move(2, _slider(position), blocked=True)
        # The native cursor sets its anchor on the first *non-muted* sample.
        a.sample["anchor_microdb"] = _slider(position)
        b.move(2, _slider(81))
        await asyncio.gather(a.controller.poll(), b.controller.poll())
        assert b.actual == 13 and "volume_resume" not in b.sent
        assert a.actual == min(51, position)
        assert not a.sample["blocked"] and a.controller.resumes == 1
        if position < 51:
            assert a.sent[-2:] == [("set", position), "volume_resume"]
        else:
            assert not any(isinstance(op, tuple) for op in a.sent)

    asyncio.run(run())


@pytest.mark.parametrize("blocked", [False, True])
def test_prestart_burst_is_only_a_reference_not_a_write_or_loud_resume(ticks, blocked):
    async def run():
        room = Room("a", 51, align_to_radio=True)
        # A burst before release is not a deliberate gesture in this owner.
        # If already blocked, do not open the stream at 51 for a reported 3.
        room.move(7, _slider(3), blocked=blocked)
        for _ in range(3):
            await room.controller.poll()
        assert room.sent == ["volume"] * 3 and room.actual == 51
        assert room.sample["blocked"] is blocked
        room.move(8, _slider(2), blocked=blocked)
        await room.controller.poll()
        assert room.actual == 2 and not room.sample["blocked"]
        assert room.controller.resumes == int(blocked)

    asyncio.run(run())


@pytest.mark.parametrize("cut", ["before_check", "reply_pending"])
def test_rejoin_during_volume_fence_never_reuses_old_gain_or_stalls_other_room(ticks, cut):
    async def run():
        # A fresh owner may start with the same room, generation numbers
        # and slider sequences. Old deferred work must still be terminal.
        a = Room("a", 26, align_to_radio=True)
        b = Room("b", 12, align_to_radio=True)
        for room in (a, b):
            room.move(1, _slider(room.actual))
            await room.controller.poll()
        async with asyncio.timeout(5):
            for cycle in range(32):
                old = a
                entered, proceed = asyncio.Event(), asyncio.Event()
                apply = old.apply_airplay_level
                exchange = old.exchange
                at_dispatch = False

                async def reply(request):
                    result = await exchange(request)
                    if at_dispatch and cut == "reply_pending":
                        entered.set()
                        await proceed.wait()
                    return result

                async def hold(**kwargs):
                    nonlocal at_dispatch
                    at_dispatch = True
                    if cut == "before_check":
                        entered.set()
                        await proceed.wait()
                    return await apply(**kwargs)

                old.controller._exchange = reply
                old.apply_airplay_level = hold
                old.move(4, _slider(91))
                pending = asyncio.create_task(old.controller.poll())
                await entered.wait()
                old.controller.close()
                cutoff = len(old.sent)
                a = Room("a", old.actual, align_to_radio=True)
                a.move(1, _slider(a.actual))
                await a.controller.poll()
                assert a.sent == ["volume"]

                # The other room receives a dense burst, then both rooms
                # mute and resume. Never replay a superseded position.
                seq = 2 + 34 * cycle
                for step in range(32):
                    ticks[0] += 1_000_000
                    b.move(seq + step, _slider(20 + step))
                await b.controller.poll()
                assert b.actual == 51 and a.actual == old.actual
                a.move(2, MUTED_MICRODB, blocked=True)
                b.move(seq + 32, MUTED_MICRODB, blocked=True)
                await asyncio.gather(a.controller.poll(), b.controller.poll())
                assert a.sample["blocked"] and b.sample["blocked"]
                proceed.set()
                with pytest.raises(TimedLevelError, match="SLIDER_CLOSED"):
                    await pending
                assert len(old.sent) == cutoff and old.actual == a.actual

                left, right = 21 + cycle % 2, 7 + cycle % 3
                a.move(3, _slider(left), blocked=True)
                b.move(seq + 33, _slider(right), blocked=True)
                await asyncio.gather(a.controller.poll(), b.controller.poll())
                assert (a.actual, b.actual) == (left, right)
                assert a.sent[-2:] == [("set", left), "volume_resume"]
                assert b.sent[-2:] == [("set", right), "volume_resume"]
                assert not a.sample["blocked"] and not b.sample["blocked"]
                assert a.controller.verified_changes == a.controller.resumes == 1
                assert b.controller.verified_changes == 2 * (cycle + 1)
                assert b.controller.resumes == cycle + 1

    asyncio.run(run())
