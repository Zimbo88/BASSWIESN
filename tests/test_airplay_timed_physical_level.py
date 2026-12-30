"""Radio-level changes use the real SQLite/settings owner and a simulated speaker."""
import asyncio

import httpx
import pytest

from basswiesn.app.models import DeviceActionJournal
from basswiesn.app.services.airplay_bridge.timed_lab_source import TimedRadioVolumePolicy
from basswiesn.app.services.device_settings_writer import SettingsOperationError
from basswiesn.app.services.setup_rebuild.audio_safety import lock_audio_safety
from test_airplay_timed_lab_source_500 import _scope
from test_maintenance_reboot_safety import ID, now, volume
from test_station_playback_safety import rig

pytestmark = pytest.mark.integration
CURRENT = TimedRadioVolumePolicy.PRESERVE_CURRENT


async def _latest() -> bool:
    return True


@pytest.mark.parametrize("timeout", [False, True])
def test_latest_absolute_level_verified_even_if_response_lost_and_preserved_on_end(rig, timeout):
    async def run():
        async with _scope(rig, policy=CURRENT) as owner:
            assert (await owner.observe_output()).volume == (15, False)
            start = len(rig.posts)
            if timeout:
                # The radio applies the write, but its response never arrives.
                rig.error = httpx.ReadTimeout("synthetic response lost")
            level = await owner.apply_airplay_level(previous=15, target=23, check_latest=_latest)
            rig.error = None
            assert level == 23
            assert rig.posts[start:] == [("/volume", "<volume>23</volume>")]
            assert rig.raw["/volume"] == volume(23)
            assert rig.db.query(DeviceActionJournal).filter_by(
                job_id=owner.job, phase="AIRPLAY_VOLUME_READBACK", verified=True,
            ).count() == 1
        assert rig.posts[start + 1:] == [("/standby", "")]
        assert owner.restore_result == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"

    asyncio.run(run())
    assert rig.raw["/volume"] == volume(23)


def test_legal_bounds_noop_and_local_dial_change_at_end(rig):
    async def run():
        async with _scope(rig, policy=CURRENT) as owner:
            await owner.observe_output()
            start = len(rig.posts)
            for previous, target in [(15, 15), (15, 0), (0, 100)]:
                actual = await owner.apply_airplay_level(previous=previous, target=target, check_latest=_latest)
                assert actual == target
            assert rig.posts[start:] == [("/volume", "<volume>0</volume>"),
                                         ("/volume", "<volume>100</volume>")]
            rig.raw["/volume"] = volume(12)
        assert rig.raw["/volume"] == volume(12)

    asyncio.run(run())


@pytest.mark.parametrize("policy", list(TimedRadioVolumePolicy))
def test_requires_preserve_current_and_verified_source_in_owning_task(rig, policy):
    async def run():
        rig.raw["/volume"] = volume(1)
        async with _scope(rig, policy=policy) as owner:
            start = len(rig.posts)
            with pytest.raises(ValueError, match="NOT_ARMED"):
                await owner.apply_airplay_level(previous=1, target=17, check_latest=_latest)
            level = (await owner.observe_output()).volume[0]
            if policy is CURRENT:
                with pytest.raises(ValueError, match="TARGET_CHANGED"):
                    await asyncio.create_task(owner.apply_airplay_level(
                        previous=level, target=17, check_latest=_latest,
                    ))
            else:
                with pytest.raises(ValueError, match="NOT_ARMED"):
                    await owner.apply_airplay_level(previous=level, target=17, check_latest=_latest)
            assert len(rig.posts) == start

    asyncio.run(run())


def test_invalid_level_stale_or_locally_muted_precondition_refuses_before_post(rig):
    async def run():
        async with _scope(rig, policy=CURRENT) as owner:
            await owner.observe_output()
            start = len(rig.posts)
            for previous, target in [(True, 16), (15, True), (15, 101), (15, -1), (15, 0.1)]:
                with pytest.raises(ValueError, match="INVALID_LEVEL"):
                    await owner.apply_airplay_level(previous=previous, target=target, check_latest=_latest)
            for observed in [volume(14), volume(15, "true")]:
                rig.raw["/volume"] = observed
                with pytest.raises(ValueError, match="OUTPUT_DIVERGED"):
                    await owner.apply_airplay_level(previous=15, target=17, check_latest=_latest)
            assert len(rig.posts) == start
            rig.raw["/volume"] = volume(15)

    asyncio.run(run())


@pytest.mark.parametrize("cause", ["superseded", "timeout", "lost_owner", "locked", "malformed"])
def test_latest_checked_at_post_and_guarded_again_before_radio_dispatch(rig, cause):
    async def run():
        async with _scope(rig, policy=CURRENT) as owner:
            await owner.observe_output()
            start, reads = len(rig.posts), len(rig.reads)
            called = []

            def expired():
                raise RuntimeError("lease expired")

            async def check():
                called.append(tuple(rig.reads[reads:]))
                if cause == "timeout":
                    raise TimeoutError("control timed out")
                if cause == "lost_owner":
                    owner.guard_audio = expired
                if cause == "locked":
                    lock_audio_safety(rig.db, ID, "synthetic safety stop")
                if cause == "malformed":
                    return 1
                return cause != "superseded"

            change = owner.apply_airplay_level(previous=15, target=12, check_latest=check)
            if cause == "superseded":
                assert await change is None
            else:
                expected, message = {
                    "timeout": (TimeoutError, "control timed out"),
                    "lost_owner": (RuntimeError, "lease expired"),
                    "locked": (ValueError, "SAFETY_LOCKED"),
                    "malformed": (ValueError, "UNVERIFIED"),
                }[cause]
                with pytest.raises(expected, match=message):
                    await change
            assert len(called) == 1
            latest = rig.db.query(DeviceActionJournal).filter_by(
                action="setting:volume", device_id=ID,
            ).order_by(DeviceActionJournal.id.desc()).first()
            assert latest.phase == "settings_blocked"
            assert latest.result == "BLOCKED"
            assert latest.error_category == "WRITE_DISPATCH_BLOCKED"
            # A second full read is the dispatch fence, after the settings
            # writer has done its own precondition and backup.
            assert called[0].count("/getZone") == called[0].count("/now_playing") == 2
            assert len(rig.posts) == start
            assert owner.clients[ID] is rig

    asyncio.run(run())


@pytest.mark.parametrize("reuse", [True, False])
def test_intervening_source_change_at_dispatch_never_writes_or_checks_stale_slider(rig, reuse):
    async def run():
        async with _scope(rig, policy=CURRENT) as owner:
            observed = await owner.observe_output()
            start = len(rig.posts)
            normal = rig.raw["/now_playing"]
            snapshots = []

            def replace_source(path):
                if path == "/now_playing":
                    snapshots.append(path)
                    if len(snapshots) == (1 if reuse else 2):
                        rig.raw[path] = now("AUX", "PLAY_STATE")

            async def unexpected():
                pytest.fail("dispatch was not allowed")

            rig.after_read = replace_source
            with pytest.raises(SettingsOperationError):
                await owner.apply_airplay_level(previous=15, target=12, check_latest=unexpected,
                                                observed=observed if reuse else None)
            assert len(snapshots) == (1 if reuse else 2)
            assert len(rig.posts) == start
            rig.raw["/now_playing"] = normal

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["ignored", "timeout", "read_failure", "external_mute"])
def test_never_retry_uncertain_or_divergent_output(rig, failure):
    async def run():
        async with _scope(rig, policy=CURRENT) as owner:
            await owner.observe_output()
            start = len(rig.posts)
            if failure in ("ignored", "timeout"):
                rig.ignore_volume = True
            if failure == "timeout":
                rig.error = TimeoutError("synthetic lost write")

            def after():
                if failure == "read_failure":
                    rig.raw["/volume"] = TimeoutError("lost readback")
                if failure == "external_mute":
                    rig.raw["/volume"] = volume(12, "true")

            rig.after_write = after
            with pytest.raises((SettingsOperationError, ValueError)):
                await owner.apply_airplay_level(previous=15, target=12, check_latest=_latest)
            assert rig.posts[start:] == [("/volume", "<volume>12</volume>")]
            assert not rig.db.query(DeviceActionJournal).filter_by(
                job_id=owner.job, phase="AIRPLAY_VOLUME_READBACK",
            ).count()
            rig.after_write = lambda: None
            rig.raw["/volume"] = volume(15)
            rig.error = None

    asyncio.run(run())
