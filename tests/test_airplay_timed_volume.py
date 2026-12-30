"""Synthetic, already-verified levels; no network, receiver or radio."""
from __future__ import annotations

from dataclasses import replace

import pytest

from basswiesn.app.services.airplay_bridge.timed_volume import RadioVolume, TimedVolume, VolumeWrite


pytestmark = pytest.mark.unit

GEN = (42, 3)


def _reserve(room: TimedVolume, previous: RadioVolume, target: RadioVolume) -> VolumeWrite:
    write = room.next_write()
    assert write is not None
    assert write.generation == GEN
    assert write.previous == previous == room.current
    assert write.target == target
    assert (target[0] != previous[0]) != (target[1] != previous[1])
    assert room.next_write() is None
    return write


@pytest.mark.parametrize("level", [0, 1, 18, 99, 100])
@pytest.mark.parametrize("sender", [-30.0, -15.0, 0.0])
def test_initial_position_never_sets_the_amplifier(level: int, sender: float) -> None:
    room = TimedVolume(GEN, level)
    assert room.next_write() is None
    assert room.offer(GEN, 0, sender)
    assert room.offer(GEN, 1, sender)
    assert room.current == (level, False)
    assert room.next_write() is None


def test_independent_sender_anchors_preserve_room_offsets_and_mute_only_one_room() -> None:
    left, right = TimedVolume(GEN, 18), TimedVolume(GEN, 9)
    # A 10-point group increase from two different iPhone start positions.
    left.offer(GEN, 0, -6)
    right.offer(GEN, 0, -21)
    left.offer(GEN, 1, -3)
    right.offer(GEN, 1, -18)
    a = _reserve(left, (18, False), (28, False))
    b = _reserve(right, (9, False), (19, False))
    assert right.complete(b, 19, False)
    assert left.complete(a, 28, False)
    right.offer(GEN, 2, -144)
    mute = _reserve(right, (19, False), (19, True))
    assert right.complete(mute, 19, True)
    assert left.current == (28, False) and left.next_write() is None
    left.offer(GEN, 2, -6)
    back = _reserve(left, (28, False), (18, False))
    assert left.complete(back, 18, False)
    assert right.current == (19, True)


def test_same_shape_receipt_from_another_room_or_late_reply_is_not_proof() -> None:
    rooms = [TimedVolume(GEN, 8), TimedVolume(GEN, 8)]
    for room in rooms:
        room.offer(GEN, 0, -15)
        room.offer(GEN, 1, -12)
    first, second = [_reserve(room, (8, False), (18, False)) for room in rooms]
    assert first == second and first is not second
    assert not rooms[1].complete(first, 18, False)
    assert not rooms[1].complete(replace(second), 18, False)
    assert rooms[1].current == (8, False)
    assert rooms[1].complete(second, 18, False)
    assert not rooms[1].complete(second, 12, False)
    assert rooms[1].current == (18, False)


def test_slider_burst_only_latest_target_survives_and_older_sequences_cannot_replay() -> None:
    room = TimedVolume(GEN, 18)
    room.offer(GEN, 0, -15)
    for seq, db in enumerate((-3, -6, -12), 1):
        assert room.offer(GEN, seq, db)
    assert not room.offer(GEN, 2, -144)
    assert not room.offer(GEN, 3, 0)
    assert not room.offer((43, 3), 100, 0)
    assert not room.offer((42, 4), 100, 0)
    a = _reserve(room, (18, False), (28, False))
    assert a.sequence == 3
    assert room.offer(GEN, 4, -3)
    assert room.offer(GEN, 5, -18)
    assert room.next_write() is None
    assert room.complete(a, 28, False)
    b = _reserve(room, (28, False), (14, False))
    assert b.sequence == 5
    assert room.complete(b, 14, False)
    assert room.next_write() is None


@pytest.mark.parametrize(("level", "db", "bound"), [(95, 0, 100), (5, -30, 0)])
def test_clipping_is_bounded_and_returning_to_the_anchor_restores_the_original_position(
    level: int, db: int, bound: int,
) -> None:
    room = TimedVolume(GEN, level)
    room.offer(GEN, 0, -15)
    room.offer(GEN, 1, db)
    a = _reserve(room, (level, False), (bound, False))
    assert room.complete(a, bound, False)
    room.offer(GEN, 2, -15)
    b = _reserve(room, (bound, False), (level, False))
    assert room.complete(b, level, False)


def test_mute_before_anchor_and_dragging_during_mute_never_zero_or_flash_a_loud_level() -> None:
    room = TimedVolume(GEN, 30)
    room.offer(GEN, 0, -144)
    mute = _reserve(room, (30, False), (30, True))
    assert room.complete(mute, 30, True)
    room.offer(GEN, 1, -144)
    assert room.next_write() is None
    # First normal sender value is an anchor, not absolute 90%.
    room.offer(GEN, 2, -3)
    resume = _reserve(room, (30, True), (30, False))
    assert room.complete(resume, 30, False)
    room.offer(GEN, 3, -144)
    mute = _reserve(room, (30, False), (30, True))
    assert room.complete(mute, 30, True)
    room.offer(GEN, 4, -9)
    quieter = _reserve(room, (30, True), (23, True))
    assert room.complete(quieter, 23, True)
    assert not room.observe(23, True)
    resume = _reserve(room, (23, True), (23, False))
    assert room.complete(resume, 23, False)


def test_local_buttons_win_over_pending_slider_and_block_remote_unmute() -> None:
    room = TimedVolume(GEN, 15)
    room.offer(GEN, 0, -15)
    room.offer(GEN, 1, -12)
    assert room.observe(21, False)
    assert room.next_write() is None
    room.offer(GEN, 2, -12)
    assert room.next_write() is None
    room.offer(GEN, 3, -9)
    louder = _reserve(room, (21, False), (31, False))
    assert room.complete(louder, 31, False)
    assert room.observe(31, True)
    room.offer(GEN, 4, -144)
    room.offer(GEN, 5, 0)
    assert room.next_write() is None
    assert room.observe(31, False)
    assert room.next_write() is None
    room.offer(GEN, 6, -3)
    quieter = _reserve(room, (31, False), (28, False))
    assert room.complete(quieter, 28, False)


def test_repeated_mute_does_not_override_physical_unmute() -> None:
    room = TimedVolume(GEN, 11)
    room.offer(GEN, 0, -144)
    write = _reserve(room, (11, False), (11, True))
    assert room.complete(write, 11, True)
    assert room.observe(11, False)
    room.offer(GEN, 1, -144)
    assert room.next_write() is None


@pytest.mark.parametrize("actual", [(28, False), (18, False), (19, False), (28, True)])
def test_response_lost_readback_is_authoritative_without_replay(actual: RadioVolume) -> None:
    room = TimedVolume(GEN, 18)
    room.offer(GEN, 0, -15)
    room.offer(GEN, 1, -12)
    write = _reserve(room, (18, False), (28, False))
    # The transport timed out. A real fresh readback is the only evidence.
    assert room.complete(write, *actual) is (actual == (28, False))
    assert room.current == actual
    assert room.next_write() is None
    assert not room.offer(GEN, 1, -12)
    assert room.offer(GEN, 2, -12)
    assert room.next_write() is None


def test_divergence_drops_intervening_intents_and_requires_fresh_movement() -> None:
    room = TimedVolume(GEN, 18)
    room.offer(GEN, 0, -15)
    room.offer(GEN, 1, -12)
    write = _reserve(room, (18, False), (28, False))
    room.offer(GEN, 2, -9)
    assert not room.complete(write, 17, False)
    assert room.next_write() is None
    room.offer(GEN, 3, -12)
    _reserve(room, (17, False), (15, False))


def test_positive_slider_never_zeroes_an_audible_room_and_returns_to_anchor() -> None:
    for level in (1, 8, 18, 30, 65, 99, 100):
        for start in range(101):
            room = TimedVolume(GEN, level)
            assert room.offer(GEN, 0, (start - 100) * .3)
            prior = 0
            for seq, position in enumerate((*range(101), start), 1):
                assert room.offer(GEN, seq, (position - 100) * .3)
                write = room.next_write()
                if write:
                    assert room.complete(write, *write.target)
                current = room.current[0]
                if position == start:
                    assert current == level
                if position:
                    assert current > 0
                if seq <= 101:
                    assert prior <= current <= 100
                    prior = current


def test_missing_readback_does_not_allow_a_second_write_or_rearm_after_close() -> None:
    room = TimedVolume(GEN, 18)
    room.offer(GEN, 0, -15)
    room.offer(GEN, 1, -12)
    write = _reserve(room, (18, False), (28, False))
    with pytest.raises(RuntimeError):
        room.observe(28, False)
    with pytest.raises(ValueError):
        room.complete(write, -1, False)
    assert room.next_write() is None
    room.close()
    assert not room.complete(write, 28, False)
    assert not room.offer(GEN, 2, -3)
    assert room.next_write() is None


def test_invalid_preconditions_and_events_cannot_move_a_room() -> None:
    for level in (-1, 101, True):
        with pytest.raises(ValueError):
            TimedVolume(GEN, level)
    with pytest.raises(ValueError):
        TimedVolume(GEN, 14, muted=True)
    with pytest.raises(ValueError):
        TimedVolume((0, -1), 14)
    with pytest.raises(ValueError, match="INVALID_ALIGNMENT"):
        TimedVolume(GEN, 14, align_to_radio=1)  # type: ignore[arg-type]
    room = TimedVolume((1, 2), 14)
    assert not room.offer((True, 2), 0, -15)
    for seq in (-1, True, 2**64):
        assert not room.offer((1, 2), seq, -15)
    with pytest.raises(ValueError):
        room.offer((1, 2), 0, float("nan"))
    assert room.offer((1, 2), 0, -15)
    assert room.next_write() is None


def _settle(room: TimedVolume, sequence: int, position: int) -> int:
    assert room.offer(GEN, sequence, (position - 100) * .3)
    if write := room.next_write():
        assert write.previous != write.target
        assert room.complete(write, *write.target)
    assert room.next_write() is None
    return room.current[0]


@pytest.mark.parametrize(("radio", "positions", "expected"), [
    (42, [42, 42, 20, 42, 0, 100], [42, 42, 20, 42, 0, 100]),
    (50, [30, 30, 20, 21, 30], [50, 50, 20, 21, 30]),
    (50, [10, 25, 25, 20, 21], [50, 50, 50, 20, 21]),
    (50, [10, 35, 50, 51, 30], [50, 50, 50, 51, 30]),
    (50, [10, 60, 25, 26], [50, 60, 25, 26]),
    (18, [80, 40, 80, 81, 80, 0, 20], [18, 9, 18, 19, 18, 0, 20]),
    (0, [80, 80, 79, 81], [0, 0, 0, 1]),
])
def test_radio_first_pickup(radio: int, positions: list[int], expected: list[int]) -> None:
    room = TimedVolume(GEN, radio, align_to_radio=True)
    assert [_settle(room, i, p) for i, p in enumerate(positions)] == expected


def test_radio_first_coalesced_reversal_and_manual_override() -> None:
    room = TimedVolume(GEN, 50, align_to_radio=True)
    assert _settle(room, 1, 30) == 50
    assert room.offer(GEN, 2, -24)  # 20
    write = _reserve(room, (50, False), (20, False))
    assert room.offer(GEN, 3, -18)  # 40, while 20 is in flight
    assert room.complete(write, 20, False)
    followup = _reserve(room, (20, False), (40, False))
    assert room.complete(followup, 40, False)
    assert room.offer(GEN, 4, -15)
    assert room.observe(12, False)  # local knob wins and cancels that change
    assert room.next_write() is None
    assert _settle(room, 5, 50) == 12
    assert _settle(room, 6, 51) == 13
    assert room.observe(55, False)
    assert _settle(room, 7, 51) == 55
    assert _settle(room, 8, 20) == 20


def test_radio_first_superseded_target_is_not_a_confirmed_position() -> None:
    room = TimedVolume(GEN, 50, align_to_radio=True)
    assert _settle(room, 1, 30) == 50
    assert room.offer(GEN, 2, -24)
    room.supersede(_reserve(room, (50, False), (20, False)))
    assert room.current == (50, False)
    assert room.next_write() is None
    assert _settle(room, 3, 35) == 50
    assert _settle(room, 4, 20) == 20


def test_radio_first_divergence_does_not_transfer_an_unconfirmed_match() -> None:
    room = TimedVolume(GEN, 50, align_to_radio=True)
    assert _settle(room, 1, 30) == 50
    assert room.offer(GEN, 2, -24)
    write = _reserve(room, (50, False), (20, False))
    assert not room.complete(write, 9, False)
    assert room.next_write() is None
    assert _settle(room, 3, 20) == 9
    assert _settle(room, 4, 21) == 10


def test_radio_first_mute_is_not_a_zero_or_an_upward_gesture() -> None:
    room = TimedVolume(GEN, 50, align_to_radio=True)
    assert room.offer(GEN, 1, -144)
    assert room.complete(_reserve(room, (50, False), (50, True)), 50, True)
    assert room.offer(GEN, 2, -21)
    assert room.complete(_reserve(room, (50, True), (50, False)), 50, False)
    assert room.offer(GEN, 3, -144)
    assert room.complete(_reserve(room, (50, False), (50, True)), 50, True)
    assert room.offer(GEN, 4, -24)
    assert room.complete(_reserve(room, (50, True), (20, True)), 20, True)
    assert room.complete(_reserve(room, (20, True), (20, False)), 20, False)
    assert _settle(room, 5, 21) == 21


@pytest.mark.parametrize("start", [0, 1, 10, 42, 80, 99, 100])
def test_radio_first_smooth_sweeps_cannot_reverse_or_amplify_a_step(start: int) -> None:
    for level in (0, 1, 8, 18, 50, 99, 100):
        room = TimedVolume(GEN, level, align_to_radio=True)
        assert _settle(room, 0, start) == level
        previous = start
        for i, pos in enumerate((*range(start + 1, 101), *range(99, -1, -1), *range(1, 101)), 1):
            before = room.current[0]
            actual = _settle(room, i, pos)
            if before == previous:
                assert actual == pos
            if pos > previous:
                assert before <= actual <= before + pos - previous
            else:
                assert actual <= before
            previous = pos
