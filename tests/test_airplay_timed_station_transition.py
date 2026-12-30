"""Exercise the radio and its concurrent Orion callback in one isolated transaction."""

import asyncio
from xml.etree import ElementTree as ET

import httpx
import pytest

from basswiesn.app.services.airplay_bridge.pilot_provider import PilotProvider
from basswiesn.app.services.airplay_bridge.runtime_contract import RADIO_VOLUME_PATCH_SHA256
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.station_playback import _timed_conflict
from test_airplay_timed_lab_app_500 import rig, trial
from test_maintenance_reboot_safety import now, volume

pytestmark = pytest.mark.integration


def _interactive_owner(make, sidecar):
    # The private listening build includes the separate radio-level backend.
    # Exercise the actual staged contract, without changing its artifact pins.
    radio_first = sidecar.backend_patch_sha256 == RADIO_VOLUME_PATCH_SHA256
    app = make(current=True, trial_radio_volume=radio_first, trial_nonrealtime=True)
    app._require_station_request = True
    return app


@pytest.mark.parametrize("handoff", ["delayed", "stuck", "playing", "sparse", "level", "mute"])
def test_callback_during_source_handoff(trial, rig, handoff, monkeypatch):
    make, sidecar, config = trial
    rig.raw["/volume"] = volume(26)
    app = _interactive_owner(make, sidecar)
    issued = []
    calls = []
    requested = ""
    reads = 0
    gate = PilotProvider._await_gate
    correction = asyncio.Event()

    async def delayed_db_check(provider, peer, identity):
        if handoff == "delayed":
            # Resume the callback one turn after the source has been
            # corrected. A fast simulated radio can finish before that.
            await correction.wait()
            await asyncio.sleep(.075)
        await gate(provider, peer, identity)

    monkeypatch.setattr(PilotProvider, "_await_gate", delayed_db_check)

    async def resolve(location):
        transport = httpx.ASGITransport(app=sidecar.provider_app, client=(rig.device.ip_address, 5473))
        async with httpx.AsyncClient(transport=transport) as client:
            return await client.get(location)

    def simulate_select():
        nonlocal requested
        if requested and rig.raw["/volume"] == volume(1, "true"):
            correction.set()
        if rig.posts[-1][0] != "/select":
            return
        issued.extend(rig.posts)
        requested = rig.raw["/now_playing"]
        calls.append(asyncio.create_task(resolve(ET.fromstring(rig.posts[-1][1]).attrib["location"])))
        state = "PLAY_STATE" if handoff == "playing" else "BUFFERING_STATE"
        rig.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", state, "old-private-location")
        rig.raw["/volume"] = volume(10, "false")

    def observe(path):
        nonlocal reads
        if path != "/now_playing" or not requested or rig.posts != issued:
            return
        reads += 1
        if reads == 2 and handoff == "sparse":
            rig.raw[path] = '<nowPlaying source="LOCAL_INTERNET_RADIO"/>'
        if reads == 2 and handoff in {"level", "mute"}:
            rig.raw[path] = requested
            rig.raw["/volume"] = volume(11) if handoff == "level" else volume(10, "true")
        if reads == 3 and handoff == "delayed":
            rig.raw[path] = requested

    rig.after_write, rig.after_read = simulate_select, observe
    sidecar.tap = lambda op: app.request_stop() if op == "release" else None

    async def run():
        async with asyncio.timeout(12):
            result = await app.run()
            callback, = calls
            return result, await callback

    result, response = asyncio.run(run())
    target, = result["targets"]
    assert sum(path == "/select" for path, _ in rig.posts) == 1
    assert "old-private-location" not in config.receipt_path.read_text()
    assert not target["audible_audio_verified"]
    if handoff == "delayed":
        assert response.status_code == 200 and "audio" in response.json(), (target.get("source_failure"), target["trial_stage"], response.text)
        assert result["status"] == "FINISHED"
        assert sidecar.events.count("release") == 1
        assert target["radio_readback_verified"] and target["timed_output_released"]
        assert rig.raw["/volume"] == volume(26)
    else:
        assert response.status_code == 503 and "audio" not in response.json()
        assert not target["timed_output_released"] and "release" not in sidecar.events
        assert rig.posts == issued
        assert result["status"] in {"FAILED", "MANUAL_REQUIRED"}
        if handoff == "stuck":
            assert target["source_failure"]["handoff_reads"] == 3
            assert target["source_failure"]["item_state"] == "BUFFERING_STATE"


@pytest.mark.parametrize("failure", ["absent", "dropped", "takeover"])
def test_held_callback_must_finish_before_unmute(trial, rig, failure):
    make, sidecar, config = trial
    app = _interactive_owner(make, sidecar)
    rig.raw["/volume"] = volume(4)
    pending = []
    selected = []

    async def resolve(location):
        async def interrupter(scope, receive, send):
            async def wrapped(message):
                if message["type"] == "http.response.body":
                    if failure == "dropped":
                        raise ConnectionResetError("simulated client left after headers")
                    rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")
                await send(message)

            await sidecar.provider_app(scope, receive, wrapped)

        transport = httpx.ASGITransport(app=interrupter, client=(rig.device.ip_address, 5321))
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get(location)

    def launch():
        if rig.posts[-1][0] == "/select":
            selected.extend(rig.posts)
            if failure != "absent":
                location = ET.fromstring(rig.posts[-1][1]).attrib["location"]
                pending.append(asyncio.create_task(resolve(location)))

    rig.after_write = launch

    async def run():
        async with asyncio.timeout(10):
            receipt = await app.run()
            return receipt, await asyncio.gather(*pending, return_exceptions=True)

    result, events = asyncio.run(run())
    target, = result["targets"]
    assert selected and not target["timed_output_released"] and "release" not in sidecar.events
    assert result["status"] in {"FAILED", "MANUAL_REQUIRED"}
    assert not any(path in {"/select", "/key"} for path, _ in rig.posts[len(selected):])
    if failure == "takeover":
        assert rig.posts == selected
        assert rig.raw["/now_playing"] == now("AUX", "PLAY_STATE")
    else:
        assert target["source_failure"]["error_code"] == "AIRPLAY_STATION_RESPONSE_UNCONFIRMED"
        if failure == "dropped":
            assert len(events) == 1 and isinstance(events[0], ConnectionResetError)
        assert "simulated client left" not in config.receipt_path.read_text()


def test_other_items_are_classified_without_returning_urls():
    def selection(url):
        return Selection("LOCAL_INTERNET_RADIO", "", url)

    desired = selection("http://fixture.invalid/station?data=current")
    old = selection("http://fixture.invalid/station?data=old")
    assert _timed_conflict(old, desired) == "SAME_ORION_ENDPOINT"
    assert _timed_conflict(old, desired, preset=True) == "PRESET_LOCATION"
    assert _timed_conflict(selection("private"), desired, reference="private") == "PRIVATE_REFERENCE"
    assert _timed_conflict(selection("http://other.invalid/station?data=old"), desired) == "OTHER_LOCATION"
