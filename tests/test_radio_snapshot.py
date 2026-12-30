"""Shared snapshot contract exercised only with local XML and a read-only fake."""
from __future__ import annotations

import asyncio

import pytest
from defusedxml.common import DTDForbidden

from basswiesn.app.models import Device
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.radio_snapshot import (
    CEILING_PATHS,
    PATHS,
    RadioSnapshot,
    finish_ceiling_snapshot,
)

ID = "AA11BB22CC33"
ITEM = '<ContentItem source="LOCAL_INTERNET_RADIO" sourceAccount="A" location="station:1"/>'
VOLUME = '<volume><actualvolume>7</actualvolume><muteenabled>false</muteenabled></volume>'


def observations() -> dict[str, str]:
    return {
        "/now_playing": (
            f'<nowPlaying source="LOCAL_INTERNET_RADIO" deviceID="{ID.lower()}">{ITEM}'
            '<playStatus>PLAY_STATE</playStatus><track>One</track></nowPlaying>'
        ),
        "/volume": VOLUME,
        "/getZone": "<zone/>",
        "/presets": f'<presets><preset buttonNumber="3">{ITEM}</preset></presets>',
    }


@pytest.mark.parametrize("path", ["/now_playing", "/volume", "/getZone", "/presets"])
def test_foreign_readback_is_never_part_of_a_snapshot(path: str) -> None:
    raw = observations()
    if path == "/now_playing":
        raw[path] = raw[path].replace(ID.lower(), "001122334455")
    else:
        raw[path] = raw[path].replace(PATHS[path], f'{PATHS[path]} deviceID="001122334455"', 1)
    with pytest.raises(IdentityMismatch):
        RadioSnapshot.parse(raw, ID)


def test_track_progress_and_xml_attribute_order_are_not_a_device_change() -> None:
    raw = observations()
    before = RadioSnapshot.parse(raw, ID)
    raw["/now_playing"] = raw["/now_playing"].replace("One", "Two")
    raw["/presets"] = raw["/presets"].replace(
        ITEM, '<ContentItem location="station:1" sourceAccount="A" source="LOCAL_INTERNET_RADIO"/>',
    )
    after = RadioSnapshot.parse(raw, ID)
    assert before.same_state(after)
    assert before.preset_id == after.preset_id == 3
    assert before.summary(ID)["now_playing"] == {"playStatus": "PLAY_STATE", "track": "One"}
    assert after.summary(ID)["now_playing"] == {"playStatus": "PLAY_STATE", "track": "Two"}


@pytest.mark.parametrize(("path", "old", "new"), [
    ("/now_playing", 'sourceAccount="A"', 'sourceAccount="B"'),
    ("/now_playing", "PLAY_STATE", "PAUSE_STATE"),
    ("/volume", ">7<", ">8<"),
    ("/volume", "false", "true"),
    ("/getZone", "<zone/>", f'<zone master="{ID}"><member>001122334455</member></zone>'),
    ("/presets", ITEM, ITEM.replace("/>", ' other="changed"/>')),
])
def test_user_changes_invalidate_an_expected_snapshot(path: str, old: str, new: str) -> None:
    raw = observations()
    before = RadioSnapshot.parse(raw, ID)
    raw[path] = raw[path].replace(old, new)
    assert not before.same_state(RadioSnapshot.parse(raw, ID))


def test_two_matching_slots_cannot_select_a_restore_button() -> None:
    raw = observations()
    raw["/presets"] = raw["/presets"].replace("</presets>", f'<preset id="4">{ITEM}</preset></presets>')
    assert RadioSnapshot.parse(raw, ID).preset_id is None


def test_pending_is_an_explicit_observation_not_proof_of_playback() -> None:
    raw = observations()
    raw["/now_playing"] = '<nowPlaying source="LOCAL_INTERNET_RADIO"/>'
    with pytest.raises(ValueError, match="missing playback"):
        RadioSnapshot.parse(raw, ID)
    state = RadioSnapshot.parse(raw, ID, allow_pending=True)
    assert state.selection.play_status == "UNCONFIRMED_STATE"
    assert not state.summary(ID)["confirmed_playing"]
    assert state.preset_id is None


def test_status_read_can_report_actual_but_moving_volume_never_authorizes_a_change() -> None:
    raw = observations()
    raw["/volume"] = VOLUME.replace("</volume>", "<targetvolume>90</targetvolume></volume>")
    assert RadioSnapshot.parse(raw, ID).volume == (7, False)
    with pytest.raises(ValueError, match="unsettled"):
        RadioSnapshot.parse(raw, ID, require_settled_volume=True)


def test_catalogue_rejects_doctypes_and_bounds_utf8_bytes_not_character_count() -> None:
    raw = observations()
    raw["/presets"] = "<!DOCTYPE presets><presets/>"
    with pytest.raises(DTDForbidden):
        RadioSnapshot.parse(raw, ID)
    raw["/presets"] = "<presets>" + "ä" * 65536 + "</presets>"
    with pytest.raises(ValueError, match="excessive"):
        RadioSnapshot.parse(raw, ID)


def test_ceiling_refresh_rechecks_exact_profile_before_touching_zone_or_volume() -> None:
    firmware = "27.0.6.46330.5043500"
    info = (
        f'<info deviceID="{ID}"><type>SoundTouch 30</type><variant>mojo</variant>'
        '<moduleType>SCM</moduleType><productID>0x0924</productID>'
        f'<components><component><softwareVersion>{firmware}</softwareVersion></component></components></info>'
    )
    device = Device(
        device_id=ID, ip_address="192.0.2.42", model="SoundTouch 30", firmware=firmware, info_xml=info,
    )
    trace: list[str] = []

    class Reader:
        async def get_xml(self, path: str) -> str:
            trace.append(path)
            return info.replace(firmware, "27.0.6.46330.5043501")

    assert tuple(PATHS) == ("/now_playing", "/volume", "/getZone", "/presets")
    assert CEILING_PATHS == ("/now_playing", "/presets")
    raw = {path: observations()[path] for path in CEILING_PATHS}
    with pytest.raises(IdentityMismatch, match="model or firmware"):
        asyncio.run(finish_ceiling_snapshot(raw, device, Reader(), lambda: trace.append("guard")))
    assert trace == ["guard", "/info"]
    assert tuple(raw) == CEILING_PATHS
