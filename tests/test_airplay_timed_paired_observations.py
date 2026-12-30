"""Use real concurrency with delayed XML fixtures, not a radio or sender."""

import asyncio
from dataclasses import replace
from time import perf_counter
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge.pilot_source import PilotSource
from basswiesn.app.services.direct_selection import Selection
from test_airplay_timed_lab_preflight_500 import trial, rig, _SLEEP
from test_maintenance_reboot_safety import ID, now, volume

pytestmark = pytest.mark.integration


def test_preflight_pairs_only_after_identity_and_native_source_checks(trial, rig):
    run, _ = trial
    active = set()
    overlap = set()
    read = rig.get_xml

    async def delayed(path):
        active.add(path)
        try:
            if len(active) > 1:
                overlap.add(frozenset(active))
            await _SLEEP(.04)
            return await read(path)
        finally:
            active.remove(path)

    rig.get_xml = delayed
    start = perf_counter()
    assert run()[ID].identity_verified
    print("preflight_ms", round((perf_counter() - start) * 1000))
    assert not active and not rig.posts
    assert overlap == {frozenset({"/getZone", "/presets"})}


@pytest.mark.parametrize("timed,diverged", [(False, False), (True, False), (True, True)])
def test_buffer_sample_is_not_release_authority(timed, diverged):
    current = Selection.read(now("LOCAL_INTERNET_RADIO", "PLAY_STATE"), ID)
    active = set()
    calls = []
    full = []
    overlap = []

    async def read_xml(path):
        calls.append(path)
        active.add(path)
        try:
            if len(active) > 1:
                overlap.append(frozenset(active))
            await asyncio.sleep(.04)
            return volume(5) if path == "/volume" else now("LOCAL_INTERNET_RADIO", "PLAY_STATE")
        finally:
            active.remove(path)

    async def snapshot(_):
        assert not active
        full.append(True)
        initial = len(full) == 1
        return SimpleNamespace(
            volume=(5 if initial or not diverged else 8, False), presets=(),
            zone=SimpleNamespace(standalone=lambda identity: identity == ID),
            selection=replace(current, play_status="BUFFERING_STATE") if initial else current,
        )

    owner = SimpleNamespace(
        master=SimpleNamespace(device_id=ID), clients={ID: SimpleNamespace(get_xml=read_xml)},
        selection=current, before={ID: SimpleNamespace(presets=())}, db=None, guard=lambda *_: None,
        read=snapshot, timed_station_key="fixture" if timed else None,
    )
    start = perf_counter()
    if diverged:
        with pytest.raises(ValueError, match="STARTUP_DIVERGED"):
            asyncio.run(PilotSource._await_master_play_state(owner, 5))
    else:
        asyncio.run(PilotSource._await_master_play_state(owner, 5))
    print("timed", timed, "sample_ms", round((perf_counter() - start) * 1000))
    assert len(full) == 2 and not active and calls == ["/now_playing", "/volume"]
    assert overlap == ([frozenset(calls)] if timed else [])
