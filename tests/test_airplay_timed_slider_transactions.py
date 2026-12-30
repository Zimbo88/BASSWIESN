"""AP2 stream mute across the real settings transaction, using an in-memory receiver."""

import asyncio

import httpx
import pytest

from basswiesn.app.models import DeviceActionJournal
from basswiesn.app.services.airplay_bridge.timed_lab_source import TimedRadioVolumePolicy
from basswiesn.app.services.airplay_bridge.timed_provider_contract import MUTED_MICRODB
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TimedOutputGeneration
from basswiesn.app.services.airplay_bridge.timed_volume_control import TimedLevelControl, TimedLevelError
from basswiesn.app.services.device_settings_writer import SettingsOperationError
from test_airplay_timed_lab_source_500 import _scope
from test_airplay_timed_slider_owner import Room
from test_airplay_timed_slider_rejoin import ticks as ticks
from test_airplay_volume_interleavings import _slider
from test_maintenance_reboot_safety import now, volume
from test_station_playback_safety import rig as rig

pytestmark = pytest.mark.integration
CURRENT = TimedRadioVolumePolicy.PRESERVE_CURRENT


async def _muted(owner, rig):
    await owner.observe_output()
    radio = Room("a", 15)

    async def exchange(request):
        if request["operation"] == "volume_resume":
            # The real settings transaction must have settled before a
            # single stream release, even if the device lost its reply.
            assert rig.raw["/volume"] == volume(3)
            assert rig.db.query(DeviceActionJournal).filter_by(
                job_id=owner.job, phase="AIRPLAY_VOLUME_READBACK", verified=True,
            ).count() == 1
        return await radio.exchange(request)

    control = TimedLevelControl(
        instance="a", source=owner, owner_digest="a" * 64, deployment_digest="b" * 64,
        generation=TimedOutputGeneration(40, 2), exchange=exchange,
        guard=owner.guard_audio, align_to_radio=True,
    )
    radio.move(1, MUTED_MICRODB, blocked=True)
    await control.poll()
    assert radio.sample["blocked"]
    radio.move(2, _slider(3), blocked=True)
    radio.sample["anchor_microdb"] = _slider(3)
    return radio, control


@pytest.mark.parametrize("lost_reply", [False, True])
def test_stream_resume_needs_confirmed_level_and_never_retries(ticks, rig, lost_reply):
    async def run():
        async with _scope(rig, policy=CURRENT) as owner:
            start = len(rig.posts)
            radio, control = await _muted(owner, rig)
            if lost_reply:
                rig.error = httpx.ReadTimeout("simulated lost reply")
            await control.poll()
            rig.error = None
            await control.poll()
            assert control.verified_changes == control.resumes == 1
            assert radio.sent.count("volume_resume") == 1 and not radio.sample["blocked"]
            control.close()
        assert rig.posts[start:] == [("/volume", "<volume>3</volume>"), ("/standby", "")]
        assert rig.raw["/volume"] == volume(3)
        assert owner.restore_result == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"

    asyncio.run(run())


@pytest.mark.parametrize("when", ["before_write", "after_write"])
def test_operator_source_change_during_resume_blocks_release_and_cleanup_writes(ticks, rig, when):
    async def run():
        with pytest.raises(ValueError, match="RESTORE_NEEDS_RECONCILIATION"):
            async with _scope(rig, policy=CURRENT) as owner:
                start = len(rig.posts)
                radio, control = await _muted(owner, rig)
                snapshots = 0

                def change():
                    rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")

                def read(path):
                    nonlocal snapshots
                    if path == "/now_playing":
                        snapshots += 1
                        if snapshots == 2:
                            change()

                if when == "before_write":
                    rig.after_read = read
                    with pytest.raises(SettingsOperationError):
                        await control.poll()
                else:
                    rig.after_write = change
                    with pytest.raises(ValueError, match="SOURCE_OUTPUT_DIVERGED"):
                        await control.poll()
                with pytest.raises(TimedLevelError, match="SLIDER_CLOSED"):
                    await control.poll()
                assert radio.sample["blocked"] and "volume_resume" not in radio.sent
                assert not control.verified_changes
        expected = [] if when == "before_write" else [("/volume", "<volume>3</volume>")]
        assert rig.posts[start:] == expected
        assert owner.restore_result == "MANUAL_REQUIRED"
        assert rig.raw["/now_playing"] == now("AUX", "PLAY_STATE")

    asyncio.run(run())
