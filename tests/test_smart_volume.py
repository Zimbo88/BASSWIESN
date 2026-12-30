"""Wake-boundary diagnosis is not a new output policy."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from basswiesn.app.models import Device
from basswiesn.app.routers import api
from basswiesn.app.services.setup_rebuild.profiles.portable import PORTABLE_PROFILE
from basswiesn.app.services.setup_rebuild.profiles.stationary import ST30_LEGACY_PROFILE
from basswiesn.app.services.smart_volume import volume_observation, wake_bounds
from test_key_action_safety import BUILD, ID, info, keys as keys, now, run, volume


@pytest.mark.unit
def test_bounds_require_an_exact_known_build_and_platform() -> None:
    assert wake_bounds(PORTABLE_PROFILE.key) == (30, 70)
    assert wake_bounds(ST30_LEGACY_PROFILE.key) == (10, 70)
    assert wake_bounds(f"soundtouch-20-sm2-{BUILD}") == (10, 70)
    assert wake_bounds(f"soundtouch-10-sm2-{BUILD}") == (10, 70)
    assert wake_bounds(f"soundtouch-portable-sm2-{BUILD}") is None
    assert wake_bounds(f"{ST30_LEGACY_PROFILE.key}1") is None


@pytest.mark.unit
@pytest.mark.parametrize(("profile", "before", "at_wake", "woke", "matches"), [
    (ST30_LEGACY_PROFILE.key, 1, 10, True, True),
    (ST30_LEGACY_PROFILE.key, 10, 10, True, False),
    (ST30_LEGACY_PROFILE.key, 70, 70, True, False),
    (ST30_LEGACY_PROFILE.key, 81, 70, True, True),
    (ST30_LEGACY_PROFILE.key, 9, 11, True, False),
    (ST30_LEGACY_PROFILE.key, 1, 10, False, False),
    (PORTABLE_PROFILE.key, 25, 30, True, True),
    (PORTABLE_PROFILE.key, 1, 10, True, False),
    ("unknown", 1, 10, True, False),
])
def test_only_an_actual_wake_jump_is_a_hint(
    profile: str, before: int, at_wake: int, woke: bool, matches: bool,
) -> None:
    result = volume_observation(profile_key=profile, before=(before, False), requested=None,
                                activation=(at_wake, True), final=None, woke=woke)
    assert result["matches_wake_threshold"] is matches
    assert result["activation_muted"] is True
    assert result["final"] is None and result["final_muted"] is None


@pytest.mark.integration
def test_safe_start_explains_temporary_jump_even_if_final_volume_matches(keys: Any) -> None:
    keys.raw["/now_playing"] = now()
    keys.raw["/volume"] = volume(32)

    def normalize(path: str) -> None:
        if path == "/key" and ">PRESET_1<" in keys.writes[-1][1]:
            keys.raw["/volume"] = volume(10, "true")
        elif path == "/volume" and len(keys.writes) > 1:
            keys.raw["/volume"] = volume(1, "true")

    keys.after_write = normalize
    receipt = run(keys, "PRESET_1", safe_volume=1)
    assert receipt["verified"] is True
    assert receipt["smart_volume"] == {
        "before": 32, "before_muted": False, "requested": 1,
        "activation": 10, "activation_muted": True,
        "final": 1, "final_muted": False,
        "woke": True, "matches_wake_threshold": True, "low": 10, "high": 70,
    }
    assert "member_volumes" not in receipt
    assert [body for path, body in keys.writes if path == "/volume"] == ["<volume>1</volume>"] * 2
    assert sum(">PRESET_1<" in body for _, body in keys.writes) == 2  # one press and release


@pytest.mark.integration
def test_delayed_wake_with_preserve_does_not_authorize_an_implicit_correction(keys: Any) -> None:
    keys.raw["/now_playing"] = now()
    keys.after_write = lambda path: keys.raw.update({"/now_playing": now()})

    def wake(path: str) -> None:
        if path == "/now_playing" and len(keys.writes) == 2:
            keys.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE")
            keys.raw["/volume"] = volume(10)

    keys.after_read = wake
    failure = run(keys, "PRESET_1")["detail"]
    assert failure["status"] == "DIVERGED" and not failure["verified"]
    assert failure["smart_volume"]["requested"] is None
    assert failure["smart_volume"]["matches_wake_threshold"] is True
    assert failure["smart_volume"]["final"] is None
    assert len(keys.writes) == 2 and all(">PRESET_1<" in body for _, body in keys.writes)


@pytest.mark.integration
def test_mute_key_shows_only_actual_measurements(keys: Any) -> None:
    receipt = run(keys, "MUTE")["smart_volume"]
    assert not receipt["woke"] and not receipt["matches_wake_threshold"]
    assert receipt["activation"] is None and receipt["activation_muted"] is None
    assert receipt["before_muted"] is False and receipt["final_muted"] is True
    assert receipt["before"] == receipt["final"] == 1


@pytest.mark.integration
def test_zone_observations_keep_each_members_levels_and_profile_separate(
    keys: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    member_id = "BB22CC33DD44"
    model = "SoundTouch Portable"
    xml = info(member_id).replace("SoundTouch 30", model).replace("mojo", "taigan").replace("0924", "0925")
    member = Device(device_id=member_id, ip_address="192.0.2.43", model=model, firmware=BUILD, info_xml=xml)
    keys.db.add(member)
    keys.db.commit()
    keys.raw["/getZone"] = f'<zone master="{ID}"><member ipaddress="192.0.2.43">{member_id}</member></zone>'

    class Member:
        async def get_xml(self, path: str) -> str:
            fixed = {"/info": xml, "/getZone": f'<zone master="{ID}"/>', "/volume": volume(44, "true")}
            return fixed[path] if path in fixed else str(keys.raw[path])

        async def post_xml(self, path: str, body: str) -> str:
            pytest.fail("A receipt must never cause a member write")

    monkeypatch.setattr(api, "SoundTouchClient", lambda ip, **kwargs: keys if ip == "192.0.2.42" else Member())
    receipt = asyncio.run(api._execute_key_command(
        ID, {"key": "PRESET_1"}, keys.db, participants=[keys.device, member],
    ))
    primary = receipt["smart_volume"]
    follower = receipt["member_volumes"][member_id]
    assert primary["before"] == primary["final"] == 1 and primary["low"] == 10
    assert follower["before"] == follower["final"] == 44 and follower["low"] == 30
    assert follower["requested"] is None and follower["final_muted"] is True
