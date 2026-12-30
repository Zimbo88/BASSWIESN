"""Drive the actual write/readback and backup services using a simulated radio."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, DeviceActionJournal
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services import device_settings_writer
from basswiesn.app.services.airplay_bridge import pilot_source
from basswiesn.app.services.airplay_bridge.runtime_contract import derive_receiver_runtime_identity
from basswiesn.app.services.airplay_bridge.timed_lab_source import (
    TimedPilotSource,
    TimedRadioVolumePolicy,
    timed_pilot_source_scope,
)
from basswiesn.app.services.airplay_bridge.timed_lab_station import (
    TimedPilotProvider,
    new_timed_lab_station,
    staged_timed_volume,
)
from basswiesn.app.services.airplay_bridge.timed_provider_plan import TimedProviderTargetPlan
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.device_power import PowerActionError
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from basswiesn.app.services.station_playback import StationPlaybackError
from basswiesn.app.services.zone_changes import ZonePorts
from test_maintenance_reboot_safety import ID, now, volume
from test_station_playback_safety import rig, run as run_station

pytestmark = pytest.mark.integration
RADIO_IP = "10.77.0.41"
PCM_IP = "10.77.0.10"
BMX_BASE = "http://10.77.0.80:1517"


def _scope(rig, *, safe_volume=1, policy=TimedRadioVolumePolicy.LIMIT_ONE, on_close=None,
           listening_volume=None, on_provider=None):
    rig.device.ip_address = RADIO_IP
    rig.db.commit()  # The independent protection-policy read must see the exact mapping.
    identity = derive_receiver_runtime_identity(bytes(32))
    target = TimedProviderTargetPlan(
        ID, device_fingerprint(rig.device), RADIO_IP, identity.backend_instance,
        identity.nqptp_shared_memory_interface, identity.airplay_device_id, identity.identity_key_id,
        Path("/tmp/mock.sock"), Path("/tmp/mock.fifo"), PCM_IP, 18091,
        f"stream://{PCM_IP}:18091?no_delay&nonblocking&id=airplay2audio",
    )
    station = new_timed_lab_station(target, base_url=BMX_BASE, run_nonce="a" * 32)
    rig.db.add(station)
    rig.db.commit()
    provider = TimedPilotProvider(
        app_db.SessionLocal, station=station, target=target, base_url=BMX_BASE,
        guard=lambda: None, safe_volume=safe_volume,
    )
    if on_provider is not None:
        on_provider(provider)

    async def close():
        if on_close:
            on_close()

    return timed_pilot_source_scope(
        rig.db, rig.device, station=station, provider=provider,
        ports=ZonePorts(client=rig.factory, guard=enforce_ip_write_guard),
        guard_audio=lambda: None, close_audio=close, volume_policy=policy,
        listening_volume=listening_volume,
    )


def test_default_start_stays_at_one_then_closes_output_before_restoring(rig):
    before = rig.raw["/volume"]
    writes_at_close = []

    async def run():
        async with _scope(rig, on_close=lambda: writes_at_close.extend(rig.posts)) as owner:
            current = await owner.observe_output()
            assert current.volume == (1, False)
            assert current.selection.same_content(owner.selection)
            assert rig.db.get(ConfigBackup, owner.backup_id)
        assert owner.restore_result == "CAPTURED_STATE_RESTORED"

    asyncio.run(run())
    assert rig.raw["/volume"] == before
    assert sum(path == "/select" for path, _ in writes_at_close) == 1
    assert all(path != "/standby" for path, _ in writes_at_close)
    assert rig.posts.index(("/standby", "")) < rig.posts.index(("/volume", "<volume>15</volume>"))


@pytest.mark.parametrize("response", ["current", "stale", "different", "manual_level"])
def test_timed_switch_observes_pending_item_without_repeating_select(rig, response):
    observed = 0
    requested = ""
    staged_posts = []

    def switch():
        nonlocal requested
        if rig.posts[-1][0] == "/select":
            requested = rig.raw["/now_playing"]
            rig.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "BUFFERING_STATE", "old")
            staged_posts.extend(rig.posts)

    def observe(path):
        nonlocal observed
        if not requested or path != "/now_playing" or rig.posts != staged_posts:
            return
        observed += 1
        if observed == 2:
            if response in ("current", "manual_level"):
                rig.raw[path] = requested
            if response == "manual_level":
                rig.raw["/volume"] = volume(32, "true")
            if response == "different":
                rig.raw[path] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "other")

    rig.after_write, rig.after_read = switch, observe

    async def run():
        async with _scope(rig) as owner:
            assert response == "current"
            assert (await owner.observe_output()).selection.same_content(owner.selection)

    if response == "current":
        asyncio.run(run())
        assert rig.raw["/volume"] == volume(15)
    else:
        with pytest.raises((ValueError, StationPlaybackError)):
            asyncio.run(run())
        assert rig.posts == staged_posts
    assert 2 <= observed <= 8
    assert sum(path == "/select" for path, _ in rig.posts) == 1


def test_preserve_exact_fresh_operator_volume_never_writes_volume(rig):
    rig.raw["/volume"] = volume(4)

    async def run():
        async with _scope(rig, safe_volume=4, policy=TimedRadioVolumePolicy.PRESERVE) as owner:
            assert (await owner.observe_output()).volume == (4, False)

    asyncio.run(run())
    assert not [path for path, _ in rig.posts if path == "/volume"]


@pytest.mark.parametrize("change", ["source", "mute", "presets"])
def test_standby_does_not_adopt_an_operator_change_after_owner_readback(rig, monkeypatch, change):
    """A stable but different power-service START is not the owner's source."""
    original = pilot_source.execute_power
    rig.raw["/volume"] = volume(4)

    async def changed(*args, **kwargs):
        if change == "source":
            rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")
        elif change == "mute":
            rig.raw["/volume"] = volume(4, "true")
        else:
            rig.raw["/presets"] = '<presets><preset id="1"/></presets>'
        return await original(*args, **kwargs)

    monkeypatch.setattr(pilot_source, "execute_power", changed)

    async def run():
        with pytest.raises(PowerActionError, match="POWER_PREFLIGHT_FAILED"):
            async with _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT) as owner:
                await owner.observe_output()
                before_close = list(rig.posts)
        assert owner.restore_result == "MANUAL_REQUIRED"
        assert rig.posts == before_close

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["staging", "restore"])
@pytest.mark.parametrize("change", ["source", "mute", "presets"])
def test_operator_change_after_volume_intent_blocks_dispatch(rig, monkeypatch, phase, change):
    """The settings writer verifies level; the source owner must also fence context."""
    original = device_settings_writer.record_action
    intervened = []

    def interrupt(*args, **kwargs):
        original(*args, **kwargs)
        value = kwargs.get("requested_state")
        if kwargs.get("phase") != "settings_intent" or value != (1 if phase == "staging" else 15):
            return
        intervened.append(value)
        if change == "source":
            rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")
        elif change == "mute":
            rig.raw["/volume"] = volume(15 if phase == "staging" else 1, "true")
        else:
            rig.raw["/presets"] = '<presets><preset id="1"/></presets>'

    monkeypatch.setattr(device_settings_writer, "record_action", interrupt)

    async def run():
        with pytest.raises((ValueError, device_settings_writer.SettingsOperationError)):
            async with _scope(rig) as owner:
                await owner.observe_output()

    asyncio.run(run())
    assert intervened == [1 if phase == "staging" else 15]
    writes = [text for path, text in rig.posts if path == "/volume"]
    assert writes == ([] if phase == "staging" else ["<volume>1</volume>"])
    if phase == "staging":
        assert not rig.posts


@pytest.mark.parametrize("change", ["source", "presets"])
def test_staged_radio_handoff_never_adopts_another_station_start(rig, monkeypatch, change):
    rig.raw["/volume"] = volume(4)
    original = pilot_source.play_station

    async def interrupt(*args, **kwargs):
        if change == "source":
            rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")
        else:
            rig.raw["/presets"] = '<presets><preset id="1"/></presets>'
        return await original(*args, **kwargs)

    monkeypatch.setattr(pilot_source, "play_station", interrupt)

    async def run():
        with pytest.raises((ValueError, StationPlaybackError)):
            async with _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT):
                pytest.fail("the station service must not adopt a newer manual source or preset state")

    asyncio.run(run())
    assert not rig.posts


@pytest.mark.parametrize("level", [1, 2, 5, 0, 6, 29])
def test_current_volume_freezes_only_a_safe_level_and_serves_the_verified_url(rig, level, monkeypatch):
    rig.raw["/volume"] = volume(level)
    expected = level if 1 <= level <= 5 else 1
    observed = []
    seen = []
    original = rig.post_xml

    async def run():
        scope = _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT, on_provider=seen.append)
        async with scope as owner:
            assert (await owner.observe_output()).volume == (level, False)
            assert owner.volume == owner.provider.safe_volume == expected

    async def post(path, payload):
        response = await original(path, payload)
        if path == "/key" and 'state="press"' in payload and any(p == "/select" for p, _ in rig.posts):
            provider = seen[0]
            with app_db.SessionLocal() as db:
                gate = load_playback_safety_gate(db, ID, timed_station_key=provider.timed_station_key)
            assert gate["state"] == "VERIFIED" and gate["mute_readback"] is True
            assert gate["safe_volume"] == gate["volume_readback"] == expected
            transport = httpx.ASGITransport(app=provider, client=(RADIO_IP, 5678))
            async with httpx.AsyncClient(transport=transport) as http:
                out = await http.get(provider.location)
            assert out.status_code == 200 and out.json()["audio"]["streamUrl"] == provider.target.stream_url
            observed.append(expected)
        return response

    monkeypatch.setattr(rig, "post_xml", post)
    asyncio.run(run())
    assert observed == [expected]
    writes = [body for path, body in rig.posts if path == "/volume"]
    assert writes == ([] if expected == level else ["<volume>1</volume>", f"<volume>{level}</volume>"])
    assert rig.raw["/volume"] == volume(level)


def test_current_volume_drift_after_first_snapshot_denies_selection(rig):
    rig.raw["/volume"] = volume(4)

    def drift(path):
        if path == "/info" and rig.reads.count("/info") == 2:
            rig.raw["/volume"] = volume(3)

    rig.after_read = drift

    async def run():
        with pytest.raises(ValueError, match="PREVIOUS_STATE_CHANGED"):
            async with _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT):
                pytest.fail("the second snapshot must not rebind the initial volume")

    asyncio.run(run())
    assert not rig.posts and rig.raw["/volume"] == volume(3)


@pytest.mark.parametrize("level", [0, 4, 6, 29, 100])
@pytest.mark.parametrize("current", [True, False])
def test_current_volume_drift_at_station_boundary_cannot_be_written_back(rig, monkeypatch, level, current):
    rig.raw["/volume"] = volume(level)
    staged = (level if 1 <= level <= 5 else 1) if current else staged_timed_volume(level)
    original = TimedPilotSource.volume_write

    async def turn_down(owner, device, value, previous, **kwargs):
        await original(owner, device, value, previous, **kwargs)
        if owner.preparing and value == staged:
            rig.raw["/volume"] = volume(2)

    monkeypatch.setattr(TimedPilotSource, "volume_write", turn_down)

    async def run():
        with pytest.raises(StationPlaybackError):
            policy = TimedRadioVolumePolicy.PRESERVE_CURRENT if current else TimedRadioVolumePolicy.PRESERVE
            async with _scope(rig, policy=policy, safe_volume=1 if current else staged,
                              listening_volume=None if current else level):
                pytest.fail("the station transaction must not undo newer operator input")

    asyncio.run(run())
    assert rig.posts == ([] if staged == level else [("/volume", f"<volume>{staged}</volume>")])
    assert rig.raw["/volume"] == volume(2)


@pytest.mark.parametrize("level", [0, 4, 29])
def test_post_select_firmware_level_is_still_corrected_while_silent(rig, level):
    rig.raw["/volume"] = volume(level)

    def normalize():
        if rig.posts[-1][0] == "/select":
            rig.raw["/volume"] = volume(17, "true")

    rig.after_write = normalize

    async def run():
        async with _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT) as owner:
            assert (await owner.observe_output()).volume == (level, False)
        assert owner.restore_result == "CAPTURED_STATE_RESTORED"

    asyncio.run(run())
    staged = 4 if level == 4 else 1
    select, = [index for index, (path, _) in enumerate(rig.posts) if path == "/select"]
    assert rig.posts[select + 1] == ("/volume", f"<volume>{staged}</volume>")
    assert rig.raw["/volume"] == volume(level)


def test_out_of_gate_operator_volume_refuses_before_writes(rig):
    async def run():
        with pytest.raises(ValueError, match="PRESERVE_ABOVE_GATE_OR_CHANGED"):
            async with _scope(rig, safe_volume=4, policy=TimedRadioVolumePolicy.PRESERVE):
                pytest.fail("unverified operator volume was used")

    asyncio.run(run())
    assert not rig.posts


def test_preserve_mode_honors_manual_change_on_cleanup(rig):
    rig.raw["/volume"] = volume(4)

    async def run():
        async with _scope(rig, safe_volume=4, policy=TimedRadioVolumePolicy.PRESERVE) as owner:
            assert (await owner.observe_output()).volume == (4, False)
            rig.raw["/volume"] = volume(8)  # Simulate the operator changing volume after release.
            assert (await owner.observe_output()).volume == (8, False)
        assert owner.restore_result == "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"

    asyncio.run(run())
    assert ("/standby", "") in rig.posts
    assert not [path for path, _ in rig.posts if path == "/volume"]
    assert rig.raw["/volume"] == volume(8)


@pytest.mark.parametrize("current", [False, True])
def test_changed_level_before_initial_release_is_not_overwritten(rig, current):
    rig.raw["/volume"] = volume(4)

    async def run():
        with pytest.raises(ValueError, match="OUTPUT_DIVERGED"):
            policy = TimedRadioVolumePolicy.PRESERVE_CURRENT if current else TimedRadioVolumePolicy.PRESERVE
            async with _scope(rig, safe_volume=1 if current else 4, policy=policy) as owner:
                rig.raw["/volume"] = volume(8)
                await owner.observe_output()

    asyncio.run(run())
    assert rig.raw["/now_playing"] == now()
    assert rig.raw["/volume"] == volume(8)
    assert not [path for path, _ in rig.posts if path == "/volume"]


def test_timed_mute_finishes_the_same_key_after_fresh_identity_only(rig):
    read_at_press: list[int] = []
    completed: list[list[str]] = []

    def trace():
        path, body = rig.posts[-1]
        if path == "/key" and ">MUTE</key>" in body:
            if 'state="press"' in body:
                read_at_press.append(len(rig.reads))
            else:
                completed.append(rig.reads[read_at_press.pop():])

    rig.after_write = trace

    async def run():
        async with _scope(rig) as owner:
            await owner.observe_output()

    asyncio.run(run())
    assert completed == [["/info"], ["/info"]]


@pytest.mark.parametrize("drift", [False, True])
def test_timed_mute_readback_and_live_select_check_straddle_durable_intent(rig, drift):
    marks = {}

    def trace_write():
        path, body = rig.posts[-1]
        if path == "/key" and 'state="release"' in body:
            marks.setdefault("mute", len(rig.reads))
        if path == "/select":
            marks["select"] = len(rig.reads)

    def trace_read(path):
        if path != "/info" or "mute" not in marks or "intent" in marks:
            return
        # A separate session sees only committed intent. Changing a real
        # knob here must still block dispatch, despite the prior MUTE proof.
        with app_db.SessionLocal() as db:
            row = (db.query(DeviceActionJournal).filter_by(device_id=ID, phase="STATION_WRITE_INTENT")
                   .order_by(DeviceActionJournal.id.desc()).first())
            if row is not None and json.loads(row.requested_state)["path"] == "/select":
                marks["intent"] = len(rig.reads) - 1
                if drift:
                    rig.raw["/volume"] = volume(8, "true")

    rig.after_write, rig.after_read = trace_write, trace_read

    async def run():
        async with _scope(rig) as owner:
            await owner.observe_output()

    if drift:
        with pytest.raises(ValueError, match="RECONCILIATION") as failure:
            asyncio.run(run())
        original = failure.value.__context__
        assert isinstance(original, StationPlaybackError)
        assert original.detail["undispatched_path"] == "/select"
        assert original.detail["changed_fields"] == ["volume"]
        assert "select" not in marks and rig.raw["/volume"] == volume(8, "true")
    else:
        asyncio.run(run())
    snapshot = ["/info", "/now_playing", "/volume", "/getZone", "/presets", "/sources"]
    assert rig.reads[marks["intent"]:marks.get("select", marks["intent"] + len(snapshot))] == snapshot
    assert rig.reads[marks["mute"]:marks["intent"]] == snapshot


@pytest.mark.parametrize("foreign", [
    now("AIRPLAY", "PLAY_STATE"),
    '<nowPlaying source="AIRPLAY"><ContentItem source="AIRPLAY"/></nowPlaying>',
    now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "http://example.invalid/another"),
    '<nowPlaying source="LOCAL_INTERNET_RADIO"><ContentItem location="another"/></nowPlaying>',
], ids=["airplay", "sparse-airplay", "other-station", "incomplete-other-station"])
def test_timed_takeover_before_correction_never_writes_or_releases_audio(rig, foreign):
    rig.raw["/volume"] = volume(33)
    providers = []

    def takeover():
        if rig.posts[-1][0] == "/select":
            rig.raw["/now_playing"] = foreign
            rig.raw["/volume"] = volume(17, "false")

    rig.after_write = takeover

    async def run():
        with pytest.raises(ValueError):
            async with _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT, on_provider=providers.append):
                pytest.fail("the selected station no longer owns this radio")

    asyncio.run(run())
    select, = [i for i, (path, _) in enumerate(rig.posts) if path == "/select"]
    assert rig.posts[select + 1:] == []
    assert rig.raw["/volume"] == volume(17, "false")
    assert rig.raw["/now_playing"] == foreign
    gate = load_playback_safety_gate(rig.db, ID, timed_station_key=providers[0].timed_station_key)
    assert gate["state"] == "FAILED"
    assert rig.db.query(DeviceActionJournal).filter_by(phase="AIRPLAY_SOURCE_RECONCILIATION").count() == 1


@pytest.mark.parametrize("takeover", ["select", "stop"])
def test_timed_rejected_select_never_shuts_down_a_foreign_source(rig, takeover):
    observed = []

    def reject():
        path, body = rig.posts[-1]
        if (takeover == "select" and path == "/select") or (
            takeover == "stop" and path == "/key" and 'state="release"' in body and ">STOP</key>" in body
        ):
            rig.raw["/now_playing"] = now("AIRPLAY", "PLAY_STATE")
            observed.append(len(rig.posts))
        if path == "/select":
            httpx.Response(500, request=httpx.Request("POST", "http://example.invalid/select")).raise_for_status()

    rig.after_write = reject

    async def run():
        with pytest.raises(ValueError, match="RECONCILIATION"):
            async with _scope(rig):
                pytest.fail("explicit rejection cannot verify an AirPlay session")

    asyncio.run(run())
    assert observed == [len(rig.posts)]
    assert rig.raw["/now_playing"] == now("AIRPLAY", "PLAY_STATE")


@pytest.mark.parametrize(("drift", "field"), [
    (None, None), ("/volume", "volume"), ("/key", "volume"),
    ("/volume", "source"), ("/key", "source"),
])
def test_timed_normalization_rechecks_each_correction_after_durable_intent(rig, drift, field):
    """Firmware raises the level and drops mute together on /select."""
    starts, intents, dispatches = {}, {}, {}
    pending = None

    def trace_write():
        nonlocal pending
        path, _ = rig.posts[-1]
        if path == "/select":
            rig.raw["/volume"] = volume(17, "false")
            pending = "/volume"
        elif pending and path == pending:
            dispatches[path] = len(rig.reads)
            pending = "/key" if path == "/volume" else None
        if pending:
            starts[pending] = len(rig.reads)

    def trace_read(path):
        if path != "/info" or not pending or pending in intents:
            return
        with app_db.SessionLocal() as db:
            row = (db.query(DeviceActionJournal).filter_by(device_id=ID, phase="STATION_WRITE_INTENT")
                   .order_by(DeviceActionJournal.id.desc()).first())
            if row is not None and json.loads(row.requested_state)["path"] == pending:
                intents[pending] = len(rig.reads) - 1
                if drift == pending and field == "source":
                    rig.raw["/now_playing"] = now("AIRPLAY", "PLAY_STATE")
                elif drift == pending:
                    rig.raw["/volume"] = volume(12, "false")

    rig.after_write, rig.after_read = trace_write, trace_read

    async def run():
        async with _scope(rig) as owner:
            assert (await owner.observe_output()).volume == (1, False)
        assert owner.restore_result == "CAPTURED_STATE_RESTORED"

    if drift:
        with pytest.raises(ValueError, match="RECONCILIATION") as failure:
            asyncio.run(run())
        original = failure.value.__context__
        assert isinstance(original, StationPlaybackError)
        assert original.detail["undispatched_path"] == drift
        assert original.detail["changed_fields"] == [field]
        assert drift not in dispatches
        if field == "volume":
            assert rig.raw["/volume"] == volume(12, "false")
        else:
            assert rig.raw["/volume"] == volume(17 if drift == "/volume" else 1, "false")
            assert rig.raw["/now_playing"] == now("AIRPLAY", "PLAY_STATE")
    else:
        asyncio.run(run())
        assert list(dispatches) == ["/volume", "/key"]
        assert rig.raw["/volume"] == volume(15)

    snapshot = ["/info", "/now_playing", "/volume", "/getZone", "/presets", "/sources"]
    assert list(intents) == (["/volume"] if drift == "/volume" else ["/volume", "/key"])
    for path, intent in intents.items():
        assert rig.reads[starts[path]:intent] == snapshot
        assert rig.reads[intent:dispatches.get(path, intent + len(snapshot))] == snapshot
    assert sum(path == "/select" for path, _ in rig.posts) == 1


@pytest.mark.parametrize("timed_pending", [False, True], ids=["ordinary", "timed-pending"])
def test_normalization_keeps_all_three_snapshots_outside_confirmed_timed_source(rig, timed_pending):
    rig.raw["/volume"] = volume(1)
    marks = {}

    def trace():
        path, _ = rig.posts[-1]
        if path == "/select":
            marks["selected"] = len(rig.reads)
            rig.raw["/volume"] = volume(17, "true")
            if timed_pending:
                marks["playing"] = rig.raw["/now_playing"]
                rig.raw["/now_playing"] = '<nowPlaying source="LOCAL_INTERNET_RADIO"/>'
        elif path == "/volume" and "selected" in marks:
            marks["corrected"] = len(rig.reads)
            if timed_pending:
                rig.raw["/now_playing"] = marks["playing"]

    rig.after_write = trace
    if timed_pending:
        async def run():
            async with _scope(rig) as owner:
                assert (await owner.observe_output()).volume == (1, False)

        asyncio.run(run())
    else:
        assert run_station(rig, safe_volume=1)["verified"]
    snapshot = ["/info", "/now_playing", "/volume", "/getZone", "/presets", "/sources"]
    assert rig.reads[marks["selected"]:marks["corrected"]] == snapshot * 3


@pytest.mark.parametrize("listening", [0, 29, 100])
def test_full_listening_range_only_after_verified_staged_source(rig, listening):
    staged = staged_timed_volume(listening)
    rig.raw["/volume"] = volume(listening)
    writes_at_close = []

    async def run():
        async with _scope(rig, safe_volume=staged, policy=TimedRadioVolumePolicy.PRESERVE,
                          listening_volume=listening, on_close=lambda: writes_at_close.extend(rig.posts)) as owner:
            assert (await owner.observe_output()).volume == (listening, False)
        assert owner.restore_result == "CAPTURED_STATE_RESTORED"

    asyncio.run(run())
    initial = ("/volume", f"<volume>{staged}</volume>")
    final = ("/volume", f"<volume>{listening}</volume>")
    select_index = next(i for i, (path, _) in enumerate(writes_at_close) if path == "/select")
    assert writes_at_close.index(initial) < select_index < writes_at_close.index(final)
    assert ("/standby", "") not in writes_at_close
    assert [post for post in rig.posts if post[0] == "/volume"] == [initial, final]
    assert rig.raw["/volume"] == volume(listening)


def test_source_changed_at_final_volume_boundary_never_raises_another_source(rig, monkeypatch):
    rig.raw["/volume"] = volume(40)
    original = TimedPilotSource.volume_write

    async def switch_source(owner, device, value, previous, **kwargs):
        if value == 40 and owner.preparing:
            rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")
        return await original(owner, device, value, previous, **kwargs)

    monkeypatch.setattr(TimedPilotSource, "volume_write", switch_source)

    async def run():
        with pytest.raises(ValueError, match="RECONCILIATION"):
            async with _scope(rig, safe_volume=5, policy=TimedRadioVolumePolicy.PRESERVE,
                              listening_volume=40):
                pytest.fail("a changed source must never reach release")

    asyncio.run(run())
    assert ("/volume", "<volume>40</volume>") not in rig.posts
    assert ("/standby", "") not in rig.posts


def test_cancel_after_final_volume_dispatch_restores_owned_source_without_repeating_post(rig):
    rig.raw["/volume"] = volume(40)

    def cancel_after_post():
        if rig.posts[-1] == ("/volume", "<volume>40</volume>"):
            raise asyncio.CancelledError

    rig.after_write = cancel_after_post

    async def run():
        with pytest.raises(asyncio.CancelledError):
            async with _scope(rig, safe_volume=5, policy=TimedRadioVolumePolicy.PRESERVE,
                              listening_volume=40):
                pytest.fail("a cancelled volume acknowledgement must not release output")

    asyncio.run(run())
    assert rig.posts.count(("/volume", "<volume>40</volume>")) == 1
    assert ("/standby", "") in rig.posts
    assert rig.raw["/now_playing"] == now()
    assert rig.raw["/volume"] == volume(40)


@pytest.mark.parametrize("invalid", [True, -1, 101, "3"])
def test_explicit_listening_volume_not_coerced(invalid):
    with pytest.raises(ValueError, match="LISTENING_VOLUME_INVALID"):
        staged_timed_volume(invalid)


def test_limit_one_policy_is_checked_before_transport_construction(rig):
    async def run():
        with pytest.raises(ValueError, match="VOLUME_LIMIT"):
            async with _scope(rig, safe_volume=2):
                pytest.fail("unsafe startup volume was authorized")

    asyncio.run(run())
    assert rig.constructed == 0 and not rig.posts


def test_close_failure_records_reconciliation_and_issues_no_restore_writes(rig):
    writes_at_close = []

    def close_failed():
        writes_at_close.extend(rig.posts)
        raise RuntimeError("no output-close acknowledgement")

    async def run():
        with pytest.raises(RuntimeError, match="no output-close acknowledgement"):
            async with _scope(rig, on_close=close_failed) as owner:
                await owner.observe_output()
        assert owner.restore_result == "MANUAL_REQUIRED"

    asyncio.run(run())
    assert writes_at_close and rig.posts == writes_at_close
