"""Timed AP2 controls, two independent simulated rooms, no network or audio."""

import asyncio
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge.timed_provider_contract import MUTED_MICRODB
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import SLIDER_FRESH_NS
from test_airplay_timed_slider_owner import Room

pytestmark = pytest.mark.unit


def _slider(level: int) -> int:
    return (level - 100) * 300_000


async def _dial(room: Room, level: int) -> None:
    room.actual = level
    for _ in range(2):
        await room.controller.observe_periodic((level, False))


def test_lowest_positive_slider_tie_survives_stream_mute_in_its_own_room() -> None:
    async def run() -> None:
        a = Room("a", 22, align_to_radio=True)
        b = Room("b", 51, align_to_radio=True)
        for room in (a, b):
            room.move(1, _slider(room.actual))
        await asyncio.gather(a.controller.poll(), b.controller.poll())
        assert not any(isinstance(op, tuple) for op in a.sent + b.sent)

        b.move(2, -29_850_000)
        await b.controller.poll()
        assert (a.actual, b.actual) == (22, 1)
        b.move(3, MUTED_MICRODB, blocked=True)
        await b.controller.poll()
        assert b.sample["blocked"] and b.actual == 1
        b.move(4, -29_850_000, blocked=True)
        await b.controller.poll()
        assert (a.actual, b.actual) == (22, 1)
        assert b.sent.count("volume_resume") == 1 and not b.sample["blocked"]
        assert [op for op in a.sent + b.sent if isinstance(op, tuple)] == [("set", 1)]

    asyncio.run(run())


@pytest.mark.parametrize("offset", [-30_000, 30_000])
def test_near_duplicate_echo_during_mute_does_not_release_the_feedback_room(offset: int) -> None:
    async def run() -> None:
        a = Room("a", 22, align_to_radio=True)
        b = Room("b", 34, align_to_radio=True)
        for room in (a, b):
            room.move(1, _slider(room.actual))
        await asyncio.gather(a.controller.poll(), b.controller.poll())
        await _dial(a, 12)
        assert a.feedback == [("a", 1, 12)]
        for room in (a, b):
            room.move(2, MUTED_MICRODB, blocked=True)
        await asyncio.gather(a.controller.poll(), b.controller.poll())

        # Native events deduplicate identical microdB values, not the radio's
        # rounded steps. B has no pending feedback; its 12 is a real gesture.
        for room in (a, b):
            room.move(3, _slider(12), blocked=True)
        await asyncio.gather(a.controller.poll(), b.controller.poll())
        assert b.actual == 12 and b.sent[-2:] == [("set", 12), "volume_resume"]
        assert a.sample["blocked"] and "volume_resume" not in a.sent
        a.move(4, _slider(12) + offset, blocked=True)
        await a.controller.poll()
        assert a.sample["blocked"] and "volume_resume" not in a.sent
        assert not any(isinstance(op, tuple) for op in a.sent)

        a.move(5, _slider(11), blocked=True)
        await a.controller.poll()
        assert a.sent[-2:] == [("set", 11), "volume_resume"]
        assert (a.actual, b.actual) == (11, 12)
        assert a.controller.resumes == b.controller.resumes == 1

    asyncio.run(run())


def test_ambiguous_mute_echo_does_not_extend_original_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 5_000_000_000
    clock = SimpleNamespace(monotonic_ns=lambda: now)
    monkeypatch.setattr("basswiesn.app.services.airplay_bridge.timed_volume_control.time", clock)
    # Room uses its own clock to check the exchange's dispatch deadline.
    monkeypatch.setattr("test_airplay_timed_slider_owner.time", clock)

    async def run() -> None:
        nonlocal now
        room = Room("a", 30, align_to_radio=True)
        room.move(1, _slider(30))
        await room.controller.poll()
        await _dial(room, 10)
        room.move(2, MUTED_MICRODB, blocked=True)
        await room.controller.poll()
        now += SLIDER_FRESH_NS - 1
        room.move(3, _slider(10), blocked=True)
        await room.controller.poll()
        assert room.sample["blocked"]
        now += 2
        room.move(4, _slider(10) + 10_000, blocked=True)
        await room.controller.poll()
        assert not room.sample["blocked"]
        assert room.sent.count("volume_resume") == 1
        assert room.controller.verified_changes == 0

    asyncio.run(run())


@pytest.mark.parametrize("final", [MUTED_MICRODB, _slider(10)])
def test_simultaneous_dial_and_phone_drag_before_dispatch_leave_the_other_room_live(final: int) -> None:
    async def run() -> None:
        a = Room("a", 22, align_to_radio=True)
        b = Room("b", 51, align_to_radio=True)
        for room in (a, b):
            room.move(1, _slider(room.actual))
        await asyncio.gather(a.controller.poll(), b.controller.poll())
        await _dial(a, 9)
        a.move(2, _slider(25))
        a.sample["accepted_reference"] = 9
        entered, release = asyncio.Event(), asyncio.Event()
        apply = a.apply_airplay_level

        async def hold_before_dispatch(**kwargs):
            assert kwargs["target"] == 25
            entered.set()
            await release.wait()
            a.apply_airplay_level = apply
            return await apply(**kwargs)

        a.apply_airplay_level = hold_before_dispatch
        async with asyncio.timeout(2):
            pending = asyncio.create_task(a.controller.poll())
            await entered.wait()
            # A is waiting at the pre-POST fence while B takes a real
            # independent gesture at the very step A just reported.
            b.move(2, _slider(9))
            await b.controller.poll()
            assert b.actual == 9
            for seq, level in enumerate((18, 12, 11), start=3):
                a.move(seq, _slider(level))
            a.move(6, final, blocked=final == MUTED_MICRODB)
            release.set()
            await pending
        assert a.actual == 9 and a.controller.superseded == 1
        await asyncio.gather(a.controller.poll(), b.controller.poll())
        assert [x for x in b.sent if isinstance(x, tuple)] == [("set", 9)]
        assert not b.feedback
        if final == MUTED_MICRODB:
            assert a.actual == 9 and a.sample["blocked"] and "volume_resume" not in a.sent
            assert a.controller.verified_changes == 0
        else:
            assert [x for x in a.sent if isinstance(x, tuple)] == [("set", 10)]

    asyncio.run(run())
