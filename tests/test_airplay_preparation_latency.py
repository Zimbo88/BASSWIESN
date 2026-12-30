"""Verify startup timing boundaries against the real guarded station trajectory."""

import asyncio

import pytest

from basswiesn.app.services.airplay_bridge import timed_lab_source as source
from basswiesn.app.services.station_playback import StationPlaybackError
from test_airplay_timed_lab_source_500 import _scope
from test_maintenance_reboot_safety import now, volume
import test_station_playback_safety as station

pytestmark = pytest.mark.integration
rig = station.rig


@pytest.mark.parametrize("level", [4, 21])
def test_readback_and_hearing_level_are_measured_separately_from_station_selection(rig, monkeypatch, level):
    rig.raw["/volume"] = volume(level)
    boundaries = []
    stamps = iter([150, 360, 540, 4_660, 8_710, 9_750])

    def clock():
        boundaries.append((tuple(path for path, _ in rig.posts), len(rig.reads)))
        return next(stamps) * 1_000_000

    monkeypatch.setattr(source, "monotonic_ns", clock)
    expected = {
        "snapshot_backup": 210, "stage_level": 180, "station": 4_120,
        "play_state": 4_050, "listening_level": 1_040,
    }

    async def run():
        async with _scope(rig, policy=source.TimedRadioVolumePolicy.PRESERVE_CURRENT) as owner:
            assert owner.preparation_ms == expected
            owner.preparation_ms.clear()  # A receipt is not the owner's mutable state.
            assert (await owner.observe_output()).volume == (level, False)
        assert owner.restore_result == "CAPTURED_STATE_RESTORED"
        assert owner.preparation_ms == expected

    asyncio.run(run())
    assert len(boundaries) == 6
    initial, backup, staged, selected, playing, listening = boundaries
    assert not initial[0] and not backup[0] and initial[1] < backup[1]
    assert staged[0] == (("/volume",) if level > 5 else ())
    assert selected[0].count("/select") == 1
    assert playing[0] == selected[0] and playing[1] > selected[1]
    assert listening[0] == playing[0] + (("/volume",) if level > 5 else ())
    assert rig.raw["/volume"] == volume(level)


def test_failed_station_does_not_claim_playback_or_measure_rollback(rig, monkeypatch):
    captured = []
    prepare = source.TimedPilotSource.prepare

    async def capture(self):
        captured.append(self)
        await prepare(self)

    monkeypatch.setattr(source.TimedPilotSource, "prepare", capture)
    rig.respond_with = now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "other")

    async def run():
        async with _scope(rig, policy=source.TimedRadioVolumePolicy.PRESERVE_CURRENT):
            pytest.fail("A foreign source cannot reach playback")

    with pytest.raises((StationPlaybackError, ValueError)):
        asyncio.run(run())
    assert set(captured[0].preparation_ms) == {"snapshot_backup", "stage_level"}
    assert sum(path == "/select" for path, _ in rig.posts) == 1
