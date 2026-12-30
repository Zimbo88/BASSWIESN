"""Model independently delayed radio pulls; no sockets or wall-clock sleeps."""

import pytest

from basswiesn.app.services.airplay_bridge.timed_provider_contract import AprtPacket, BackendEvent
from test_airplay_timed_provider_500 import Clock, record, request, response_fields, started

pytestmark = pytest.mark.unit

_BLOCK_NS = 20_000_000


class _PausedRoom:
    def __init__(self) -> None:
        self.clock = Clock()
        self.provider = started(self.clock)
        self.connection = self.provider.open_connection()
        self.sequence = 1
        assert self.provider.consume(record(BackendEvent.PAUSE, 3, queue=2))

    def pull(self) -> bool:
        wire = self.provider.answer_frame(
            self.connection, request(sequence=self.sequence, offset=self.connection.cursor),
        )
        if wire is None:
            return False
        data = response_fields(wire)[5]
        assert isinstance(data, bytes)
        packet = AprtPacket.decode(data)
        # APRT timestamps use a separate clock, not the pause schedule.
        assert packet.timestamp == 7_654_322
        assert packet.payload[44 if self.sequence == 1 else 0:] == bytes(882 * 4)
        self.sequence += 1
        return True

    def wait_ns(self) -> int:
        delay = self.provider.next_pull_wait_seconds()
        assert delay is not None
        return round(delay * 1_000_000_000)


def test_independent_scheduler_jitter_does_not_accumulate_during_a_ten_second_pause() -> None:
    rooms = (_PausedRoom(), _PausedRoom())
    end = rooms[0].clock.value + 10_000_000_000
    counts = []
    for room, jitter in zip(rooms, (100_000, 500_000), strict=True):
        while room.clock.value < end:
            assert room.pull()
            assert not room.pull()
            room.clock.value += room.wait_ns() + jitter
        counts.append(room.connection.pull_count)
    assert counts == [500, 500]


@pytest.mark.parametrize("delay", [5_000_001, _BLOCK_NS - 1, _BLOCK_NS, 3_000_000_000])
def test_late_pull_reanchors_without_replaying_missed_silence(delay: int) -> None:
    room = _PausedRoom()
    room.clock.value += delay
    assert room.pull()
    assert room.wait_ns() == _BLOCK_NS
    room.clock.value += _BLOCK_NS + delay
    assert room.pull()
    assert not room.pull()
    assert room.wait_ns() == _BLOCK_NS
    room.clock.value += _BLOCK_NS - 1
    assert not room.pull()
    room.clock.value += 1
    assert room.pull()


def test_correction_is_bounded_and_resume_cancels_the_old_schedule() -> None:
    room = _PausedRoom()
    assert room.pull()
    room.clock.value += _BLOCK_NS + 5_000_000
    assert room.pull()
    assert room.wait_ns() == 15_000_000
    assert room.provider.consume(record(BackendEvent.RESUME, 4, queue=3))
    room.clock.value += 1_000_000
    assert not room.pull()
    assert room.provider.next_pull_wait_seconds() is None
    assert room.provider.consume(record(BackendEvent.PAUSE, 5, queue=4))
    assert room.pull()
    assert room.wait_ns() == _BLOCK_NS
