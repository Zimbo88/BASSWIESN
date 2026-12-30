"""Sound Big handoff order: a different PLAY item until the exact Orion reply."""

import asyncio
from xml.etree import ElementTree as ET

import httpx
import pytest

from basswiesn.app.services.airplay_bridge.timed_lab_owner import TimedLabOwner
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from test_airplay_timed_lab_app_500 import radio_level_trial, rig, trial
from test_maintenance_reboot_safety import ID, now, volume

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("initial", ["previous_play", "invalid"])
@pytest.mark.parametrize("case", [
    "normal", "replacement", "failed_hold", "level_drift", "takeover",
    "delayed", "sparse", "early_drift", "mute_drift", "second_hold_lost",
])
def test_resolve_silently_before_matching_the_item(radio_level_trial, rig, monkeypatch, initial, case):
    make, sidecar, config = radio_level_trial
    rig.raw["/volume"] = volume(26)
    app = make(current=True, trial_radio_volume=True, trial_held_station=True)
    issued, tasks, checks = [], [], []
    original = TimedLabOwner.verify_silent_descriptor

    async def verify(owner):
        checks.append(sidecar.phase)
        if case == "failed_hold" or (case == "second_hold_lost" and len(checks) == 2):
            raise ValueError("unavailable")
        await original(owner)

    monkeypatch.setattr(TimedLabOwner, "verify_silent_descriptor", verify)

    async def callback(location, next_item):
        transport = httpx.ASGITransport(app=sidecar.provider_app, client=(rig.device.ip_address, 5321))
        async with httpx.AsyncClient(transport=transport) as client:
            response = await client.get(location)
            assert sidecar.phase != "RELEASED"
            if response.status_code == 200:
                assert sidecar.phase == "HELD" and rig.posts == issued
                assert load_playback_safety_gate(
                    rig.db, ID, timed_station_key=app.slots[ID].station_key,
                )["state"] == "ARMED"
                if case == "takeover":
                    rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")
                elif case in {"delayed", "sparse"}:
                    reads = 0

                    def observe(path):
                        nonlocal reads
                        if path == "/now_playing":
                            reads += 1
                            if case == "delayed" and reads == 3:
                                rig.raw[path] = next_item
                            elif case == "sparse" and reads >= 2:
                                rig.raw[path] = '<nowPlaying source="LOCAL_INTERNET_RADIO"/>'

                    if case == "sparse":
                        rig.raw["/now_playing"] = next_item
                    rig.after_read = observe
                elif case != "replacement":
                    rig.raw["/now_playing"] = next_item
                if case == "mute_drift":
                    rig.raw["/volume"] = volume(10, "true")
                if case == "level_drift":
                    rig.raw["/volume"] = volume(11)
                duplicate = await client.get(location)
                assert duplicate.status_code == 503 and "streamUrl" not in duplicate.text
            return response

    def choose():
        if rig.posts[-1][0] == "/select":
            requested = rig.raw["/now_playing"]
            rig.raw["/volume"] = volume(35 if case == "early_drift" else 10)
            rig.raw["/now_playing"] = (
                now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "old-station") if initial == "previous_play"
                else now("INVALID_SOURCE", "INVALID_SOURCE", "")
            )
            issued.extend(rig.posts)
            tasks.append(asyncio.create_task(callback(ET.fromstring(rig.posts[-1][1]).attrib["location"], requested)))

    def tap(operation):
        if operation == "release":
            assert rig.raw["/volume"] == volume(26)
            assert checks == ["HELD", "HELD"]
            app.request_stop()

    sidecar.tap, rig.after_write = tap, choose

    async def run():
        async with asyncio.timeout(12):
            receipt = await app.run()
            task, = tasks
            return receipt, await task

    receipt, response = asyncio.run(run())
    target, = receipt["targets"]
    assert sum(path == "/select" for path, _ in rig.posts) == 1
    assert receipt["held_station_trial"] and not receipt["audible_audio_verified"]
    assert "old-station" not in config.receipt_path.read_text()
    if case in {"normal", "delayed"}:
        assert response.status_code == 200
        assert target["timed_output_released"] and target["radio_readback_verified"]
        assert receipt["status"] == "FINISHED"
        assert receipt["orion"][0]["gate_verified"] == 1
        assert target["restore"] == "CAPTURED_STATE_RESTORED"
        assert rig.raw["/volume"] == volume(26)
    else:
        assert not target["timed_output_released"] and "release" not in sidecar.events
        assert receipt["status"] in {"FAILED", "MANUAL_REQUIRED"}
        if case == "failed_hold":
            assert response.status_code == 503 and "streamUrl" not in response.text
        if case == "second_hold_lost":
            assert checks == ["HELD", "HELD"]
            assert rig.raw["/volume"] != volume(26)
        else:
            assert rig.posts == issued


@pytest.mark.parametrize("manual_change", [False, True])
def test_buffering_then_delayed_silent_pull_requires_fresh_level(radio_level_trial, rig, manual_change):
    """Orion can complete before PLAY, and PLAY before a confirmed silent pull."""
    make, sidecar, _ = radio_level_trial
    rig.raw["/volume"] = volume(26)
    app = make(current=True, trial_radio_volume=True, trial_held_station=True)
    exchange = app.exchange
    tasks, polls = [], []

    async def delayed_proof(message):
        reply = await exchange(message)
        if sidecar.phase == "HELD":
            owner, _ = app.slots[ID].active
            if owner.trial_stage == "WAITING_FOR_SILENT_PULL" and message["operation"] == "status":
                polls.append(rig.raw["/volume"])
                if manual_change and len(polls) == 2:
                    rig.raw["/volume"] = volume(13)
            reply["output"]["has_silent_pull"] = len(polls) >= 2
        return reply

    async def resolve(location, selected):
        transport = httpx.ASGITransport(app=sidecar.provider_app, client=(rig.device.ip_address, 5321))
        async with httpx.AsyncClient(transport=transport) as client:
            response = await client.get(location)
        assert response.status_code == 200 and sidecar.phase == "HELD"
        assert rig.raw["/volume"] == volume(10)
        rig.raw["/now_playing"] = selected.replace("PLAY_STATE", "BUFFERING_STATE")
        # The real radio can still be buffering when its staged level is
        # unmuted. Do not feed PLAY until after that readback.
        while rig.raw["/volume"] != volume(1):
            await asyncio.sleep(.01)
        assert not polls and sidecar.phase == "HELD"
        rig.raw["/now_playing"] = selected

    def wake():
        if rig.posts[-1][0] == "/select":
            location = ET.fromstring(rig.posts[-1][1]).attrib["location"]
            tasks.append(asyncio.create_task(resolve(location, rig.raw["/now_playing"])))
            rig.raw["/now_playing"] = now("INVALID_SOURCE", "INVALID_SOURCE", "")
            rig.raw["/volume"] = volume(10)

    async def run():
        async with asyncio.timeout(8):
            receipt = await app.run()
            task, = tasks
            await task
            return receipt

    app.exchange = delayed_proof
    rig.after_write = wake
    sidecar.tap = lambda operation: app.request_stop() if operation == "release" else None
    result = asyncio.run(run())
    target, = result["targets"]
    assert polls == [volume(26), volume(26)]
    assert sum(path == "/select" for path, _ in rig.posts) == 1
    assert "silent_pull_verified" in target["since_producer_ms"]
    if manual_change:
        assert "release" not in sidecar.events and not target["timed_output_released"]
        assert not target["radio_readback_verified"]
        assert target["source_failure"]["error_code"] == "AIRPLAY_TIMED_SOURCE_OUTPUT_DIVERGED"
        assert target["restore"] == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"
        assert rig.raw["/volume"] == volume(13)
    else:
        assert result["status"] == "FINISHED" and sidecar.events.count("release") == 1
        assert target["radio_readback_verified"] and target["timed_output_released"]
        assert target["restore"] == "CAPTURED_STATE_RESTORED"
        assert rig.raw["/volume"] == volume(26)
