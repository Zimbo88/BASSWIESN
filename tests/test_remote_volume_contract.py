"""Volume safety through the public routes, with isolated simulated radio transports."""
from typing import Any

import pytest

from basswiesn.app.routers import telemetry
from test_key_action_safety import keys as keys, run as key
from test_maintenance_reboot_safety import rig as recovery, run as restore, volume
from test_settings_write_safety import DEVICE_ID, post, rig as settings
from test_station_playback_safety import rig as station_radio, run as play_station

pytestmark = [pytest.mark.integration, pytest.mark.release]


def _with_target(actual: int, target: int, muted: str = "false") -> str:
    return volume(actual, muted).replace("<volume>", f"<volume><targetvolume>{target}</targetvolume>")


def _volume_request(settings: Any, responses: list[str], previous: int, requested: int) -> Any:
    radio, client = settings
    original = radio.get_xml
    values = iter(responses)

    async def get_xml(path: str) -> str:
        return next(values) if path == "/volume" else await original(path)

    radio.get_xml = get_xml
    return post(client, "settings/volume", {
        "value": requested, "expected_previous": {"volume": previous}, "dry_run": False,
    })


@pytest.mark.parametrize(("shown", "new", "requested"), [(60, 1, 55), (1, 60, 6)])
def test_stale_step_cannot_reverse_direction(settings: Any, shown: int, new: int, requested: int) -> None:
    radio, _ = settings
    result = _volume_request(settings, [volume(new)], shown, requested)
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "WRITE_PRECONDITION_FAILED"
    assert not radio.after_write


@pytest.mark.parametrize("bad", [
    "<volume><actualvolume>5</actualvolume><actualvolume>1</actualvolume></volume>",
    "<volume><actualvolume>5<other/></actualvolume></volume>",
    "<volume><targetvolume>5</targetvolume></volume>",
    _with_target(5, 1),
    _with_target(5, 5).replace("</volume>", "<targetvolume>5</targetvolume></volume>"),
])
def test_ambiguous_value_or_pending_ramp_cannot_authorize_step(settings: Any, bad: str) -> None:
    radio, _ = settings
    result = _volume_request(settings, [volume(5), bad, volume(10)], 5, 10)
    assert result.status_code == 409
    assert result.json()["detail"]["status"] == "BLOCKED"
    assert not radio.after_write


@pytest.mark.parametrize("bad", [
    "<volume><actualvolume>0</actualvolume><actualvolume>60</actualvolume></volume>",
    _with_target(0, 60),
])
def test_unsettled_or_ambiguous_readback_never_confirms_or_retries(settings: Any, bad: str) -> None:
    radio, _ = settings
    result = _volume_request(settings, [volume(5), volume(5), bad], 5, 0)
    assert result.status_code == 409
    assert result.json()["detail"]["status"] == "DIVERGED"
    assert radio.calls.count(("POST", "/volume")) == 1


@pytest.mark.parametrize("change", ["false", "absent", "duplicate"])
@pytest.mark.parametrize("when", ["dispatch", "readback"])
def test_step_must_not_lose_mute_or_accept_ambiguous_mute(settings: Any, change: str, when: str) -> None:
    radio, _ = settings
    before = volume(5, "true")
    values = [before, before, volume(10, "true")]
    index = 1 if when == "dispatch" else 2
    mute = "<muteenabled>true</muteenabled>"
    replacement = {"false": "<muteenabled>false</muteenabled>", "absent": "", "duplicate": mute + mute}
    values[index] = values[index].replace(mute, replacement[change])
    result = _volume_request(settings, values, 5, 10)
    assert result.status_code == 409
    assert result.json()["detail"]["status"] == ("BLOCKED" if when == "dispatch" else "DIVERGED")
    assert radio.calls.count(("POST", "/volume")) == (0 if when == "dispatch" else 1)


def test_legacy_volume_only_observations_can_still_verify(settings: Any) -> None:
    values = [f"<volume><actualvolume>{level}</actualvolume></volume>" for level in (1, 1, 0)]
    result = _volume_request(settings, values, 1, 0)
    assert result.status_code == 200 and result.json()["verified"] == 0


@pytest.mark.parametrize(("initial", "requested"), [(0, 1), (1, 0)])
def test_verified_step_to_or_from_zero(settings: Any, initial: int, requested: int) -> None:
    result = _volume_request(settings, [volume(initial), volume(initial), _with_target(requested, requested)],
                             initial, requested)
    assert result.status_code == 200
    assert result.json()["verified"] == requested
    assert type(result.json()["verified"]) is int


@pytest.mark.parametrize("actual", ["1</actualvolume><actualvolume>42", "1<bad/>", "-1", "101"])
def test_remote_never_reports_ambiguous_or_impossible_levels(
    settings: Any, monkeypatch: pytest.MonkeyPatch, actual: str,
) -> None:
    radio, client = settings
    monkeypatch.setattr(telemetry, "SoundTouchClient", radio.factory)
    original = radio.get_xml

    async def read(path: str) -> str:
        if path == "/volume":
            return f"<volume><actualvolume>{actual}</actualvolume></volume>"
        if path == "/now_playing":
            return '<nowPlaying source="STANDBY"><playStatus>STOP_STATE</playStatus></nowPlaying>'
        return await original(path)

    radio.get_xml = read
    response = client.get(f"/api/devices/{DEVICE_ID}/remote-state")
    assert response.status_code == 502
    assert response.json()["detail"]["error"] == "invalid_radio_readback"
    assert ("GET", "/info") in radio.calls


@pytest.mark.parametrize("safe", [0, 1])
def test_safe_station_start_verifies_exact_zero_or_one(station_radio: Any, safe: int) -> None:
    result = play_station(station_radio, safe_volume=safe)
    assert result["verified"] is True
    assert result["confirmed_volume"] == safe
    assert station_radio.raw["/volume"] == volume(safe)


@pytest.mark.parametrize("safe", [0, 1])
def test_explicit_safe_preset_preserves_mute(keys: Any, safe: int) -> None:
    keys.raw["/volume"] = volume(safe, "true")
    result = key(keys, "PRESET_1", safe_volume=safe)
    assert result["verified"] is True and result["confirmed_volume"] == safe
    assert result["readback"]["volume"] == safe and result["readback"]["muted"] is True
    assert keys.raw["/volume"] == volume(safe, "true")
    assert not any(">MUTE<" in body for _, body in keys.writes)


def test_safe_preset_never_releases_tone_during_volume_ramp(keys: Any) -> None:
    keys.raw["/volume"] = volume(1)

    def ramp(path: str) -> None:
        if path == "/key" and ">PRESET_1<" in keys.writes[-1][1]:
            keys.raw["/volume"] = _with_target(1, 42, "true")

    keys.after_write = ramp
    result = key(keys, "PRESET_1", safe_volume=1)
    assert result["detail"]["status"] == "DIVERGED"
    assert sum(">MUTE<" in body for _, body in keys.writes) == 2  # one pair to mute, no unmute
    assert keys.raw["/volume"] == _with_target(1, 42, "true")


def test_safe_station_blocks_previous_volume_ramp(station_radio: Any) -> None:
    station_radio.raw["/volume"] = _with_target(1, 42)
    result = play_station(station_radio, safe_volume=1)
    assert result["detail"]["status"] == "BLOCKED"
    assert not station_radio.posts


def test_pending_volume_does_not_prevent_explicit_stop(keys: Any) -> None:
    keys.raw["/volume"] = _with_target(1, 42)
    assert key(keys, "STOP", safe_volume=1)["verified"] is True
    assert all(">STOP<" in body for _, body in keys.writes)


def test_restoring_quiet_volume_never_wakes_standby_for_changed_content(recovery: Any) -> None:
    recovery.raw["/volume"] = volume(1, "true")
    recovery.after_reboot = {
        "/volume": volume(42, "true"),
        "/now_playing": '<nowPlaying source="STANDBY"><ContentItem source="STANDBY" location="old"/></nowPlaying>',
    }
    recovery.apply_writes = True
    result = restore(recovery)
    assert recovery.writes == [("/volume", "<volume>1</volume>")]
    assert recovery.raw["/volume"] == volume(1, "true")
    assert result["verified"] is False and result["code"] == "RESTORE_READBACK_MISMATCH"
