"""Volume receipts for simulated station selections, without additional I/O."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from basswiesn.app.services.station_playback import StationPlaybackError, play_station
from test_maintenance_reboot_safety import info as fixture_info, now as fixture_now, volume as fixture_volume
from test_station_playback_safety import LOCATION, rig as rig, run as fixture_run

pytestmark = pytest.mark.integration
info: Callable[[str], str] = fixture_info
now: Callable[..., str] = fixture_now
volume: Callable[..., str] = fixture_volume
run: Callable[..., dict[str, Any]] = fixture_run


def test_delayed_station_wake_is_not_permission_to_accept_an_unrequested_jump(rig: Any) -> None:
    rig.raw["/volume"] = volume(1)
    rig.respond_with = now()
    polls = 0

    def delayed_wake(path: str) -> None:
        nonlocal polls
        if rig.posts and path == "/now_playing":
            polls += 1
            if polls == 2:
                rig.raw[path] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE", LOCATION)
                rig.raw["/volume"] = volume(10)

    rig.after_read = delayed_wake
    result = run(rig)
    assert result.get("status_code") == 502, result
    failure = result["detail"]
    assert failure["status"] == "DIVERGED" and not failure["verified"]
    assert failure["smart_volume"] == {
        "before": 1, "before_muted": False, "requested": None,
        "activation": 10, "activation_muted": False, "final": None, "final_muted": None,
        "low": 10, "high": 70, "woke": True, "matches_wake_threshold": True,
    }
    assert polls == 2 and [path for path, _ in rig.posts] == ["/select"]


def test_station_safe_start_keeps_first_readback_before_normalization(rig: Any) -> None:
    def waking() -> None:
        if rig.posts[-1][0] == "/select":
            rig.raw["/volume"] = volume(10, "true")

    rig.after_write = waking
    result = run(rig, safe_volume=1)
    assert result["verified"] is True
    assert result["smart_volume"] == {
        "before": 15, "before_muted": False, "requested": 1,
        "activation": 10, "activation_muted": True, "final": 1, "final_muted": False,
        "low": 10, "high": 70, "woke": True, "matches_wake_threshold": True,
    }
    assert [path for path, _ in rig.posts] == [
        "/volume", "/key", "/key", "/select", "/volume", "/key", "/key",
    ]


def test_station_target_applied_after_power_does_not_explain_the_wake(rig: Any) -> None:
    rig.raw["/volume"] = volume(2)

    def power() -> None:
        if ">POWER<" in rig.posts[-1][1] and "release" in rig.posts[-1][1]:
            rig.raw["/volume"] = volume(10)

    rig.after_write = power
    result = run(rig, target_volume=20)
    assert result.get("verified") is True, result
    receipt = result["smart_volume"]
    assert receipt["before"] == 2 and receipt["activation"] == 10
    assert receipt["matches_wake_threshold"] and receipt["requested"] == receipt["final"] == 20
    assert [path for path, _ in rig.posts] == ["/key", "/key", "/volume", "/select"]


def test_station_identity_change_suppresses_previously_seen_readings(rig: Any) -> None:
    def intervene() -> None:
        path, _ = rig.posts[-1]
        if path == "/select":
            rig.raw["/volume"] = volume(10, "true")
        elif path == "/volume" and len(rig.posts) > 1:
            rig.raw["/info"] = info("BB22CC33DD44")

    rig.after_write = intervene
    failure = run(rig, safe_volume=1)["detail"]
    assert failure["code"] == "IDENTITY_MISMATCH"
    assert "smart_volume" not in failure


def test_buffering_station_does_not_claim_verified_final_volume(rig: Any) -> None:
    rig.respond_with = now("LOCAL_INTERNET_RADIO", "BUFFERING_STATE", LOCATION)
    pending = run(rig)
    assert pending["status"] == "PENDING_READBACK"
    assert pending["smart_volume"]["activation"] == 15
    assert pending["smart_volume"]["final"] is None


@pytest.mark.parametrize("fail", [False, True])
def test_private_timed_airplay_does_not_expose_a_volume_receipt(rig: Any, fail: bool) -> None:
    key = "airplay-timed-test-" + "0" * 32
    url = f"http://192.0.2.80/airplay-timed-reference/{key}"
    station = rig.station
    station.provider_station_id = key
    station.purpose = "airplay_bridge"
    station.internal = station.lab_only = True
    station.stream_url = station.stream_url_original = station.stream_url_resolved = url
    rig.db.commit()
    # A muted start lets this fixture exercise the private /select path directly.
    rig.raw["/volume"] = volume(1, "true")
    if fail:
        rig.respond_with = now("AUX", "PLAY_STATE")
    xml = f'<ContentItem source="LOCAL_INTERNET_RADIO" type="stationurl" location="{LOCATION}"/>'
    action = play_station(
        rig.db, rig.device, station, xml, guard=lambda *_: None, client_factory=rig.factory,
        timed_station_key=key, safe_volume=1, trigger="explicit_airplay_test", internal_event=True,
    )
    if fail:
        with pytest.raises(StationPlaybackError) as error:
            asyncio.run(action)
        result = error.value.detail
        assert result["status"] == "DIVERGED"
    else:
        result = asyncio.run(action)
        assert result["verified"] is True
    assert "smart_volume" not in result
    assert [path for path, _ in rig.posts] == ["/select"]
