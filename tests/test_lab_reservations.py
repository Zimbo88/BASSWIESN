"""Cross-feature foreground reservations must be all-or-nothing."""
import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from basswiesn.app.routers.lab_dependencies import RoomBusy, reserve_rooms

pytestmark = pytest.mark.unit
A, B, C = "192.0.2.40", "192.0.2.41", "192.0.2.42"


@pytest.mark.parametrize("rooms", [(), ("",), (A, A), (A, "::ffff:" + A), (A, "unknown")])
def test_bad_selections_claim_no_addresses(rooms):
    with pytest.raises(RoomBusy), reserve_rooms(*rooms):
        pytest.fail("invalid selection admitted")
    with reserve_rooms(A, B):
        assert try_claim(A) is False


def try_claim(*rooms: str) -> bool:
    try:
        with reserve_rooms(*rooms):
            return True
    except RoomBusy:
        return False


def test_overlapping_threads_cannot_take_or_release_each_others_rooms():
    with ThreadPoolExecutor(max_workers=1) as pool:
        with reserve_rooms(A, B):
            assert not pool.submit(try_claim, C, "::ffff:" + B).result(timeout=3)
            assert pool.submit(try_claim, C).result(timeout=3)
            assert not try_claim(B)
        assert try_claim(A, B, C)


def test_cancelled_observation_releases_every_room():
    async def scenario() -> None:
        started = asyncio.Event()

        async def sample() -> None:
            with reserve_rooms(A, B):
                started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(sample())
        await asyncio.wait_for(started.wait(), 2)
        assert not try_claim(B)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert try_claim(A, B)

    asyncio.run(scenario())
