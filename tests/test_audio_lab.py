"""Only simulated radio reads. A transport for a protected partner is already too much."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting
from basswiesn.app.routers import lab_dependencies
from test_firmware_lab_api import ADDRESS, PRIVATE, ROOM, Radio, radio as radio, web as web
from test_radio_intelligence import info, routes
from test_zone_observation_api import OTHER_ADDRESS, PAIR, SECOND, pair as pair

pytestmark = pytest.mark.unit
URL = "/api/lab/audio/observe"
SINGLE = {"confirm": True, "device_ids": [ROOM]}
ROUTES = routes("/getGroup", "/addGroup", "/removeGroup", "/playNotification")


@pytest.fixture
def speakers(pair: dict[str, Radio]) -> dict[str, Radio]:
    for identity, client in pair.items():
        client.responses.update({
            "/info": info("10", "rhino", "sm2", "0x0939").replace(ROOM, identity),
            "/getZone": f'<zone deviceID="{identity}"/>',
            "/supportedURLs": ROUTES.replace(ROOM, identity),
            "/capabilities": (f'<capabilities deviceID="{identity}"><lrStereoCapable>true</lrStereoCapable>'
                              '</capabilities>'),
            "/getGroup": "<group/>",
        })
    return pair


def group() -> str:
    return (f'<group id="{PRIVATE}"><masterDeviceId>{ROOM}</masterDeviceId><status>GROUP_OK</status>'
            f'<roles><groupRole><deviceId>{ROOM}</deviceId><role>LEFT</role></groupRole>'
            f'<groupRole><deviceId>{SECOND}</deviceId><role>RIGHT</role></groupRole></roles></group>')


def test_native_profiles_are_not_a_pair(web: TestClient, speakers: dict[str, Radio]) -> None:
    result = web.post(URL, json=PAIR)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json()["status"] == "ST10_CANDIDATES"
    assert not result.json()["device_write_available"] and not result.json()["acoustic_tested"]
    for speaker in speakers.values():
        assert speaker.calls == ["client", "/info", "/supportedURLs", "/getZone", "/capabilities", "/getGroup", "/info"]
        speaker.responses["/getGroup"] = group()
    result = web.post(URL, json=PAIR)
    assert result.json()["status"] == "GROUP_MATCH"
    assert PRIVATE not in result.text and ROOM not in result.text
    assert web.post(URL, json={**PAIR, "device_ids": [SECOND, ROOM]}).json()["status"] == "GROUP_SWAPPED"
    assert [r["pair_channel"] for r in result.json()["rooms"]] == ["LEFT", "RIGHT"]
    speakers[SECOND].responses["/getGroup"] = group().replace(PRIVATE, "different")
    assert web.post(URL, json=PAIR).json()["status"] == "ROLE_CONFLICT"


@pytest.mark.parametrize("old,new", [
    ("GROUP_OK", "GROUP_OK_MARGE_ONLY"), ("RIGHT", "LEFT"), (SECOND, ROOM), (SECOND, "THIRD"),
    ("<role>LEFT", "<ipAddress>192.0.2.99</ipAddress><role>LEFT"),
])
def test_bad_partner_never_yields_one_sided_result(web: TestClient, speakers: dict[str, Radio], old: str, new: str) -> None:
    speakers[SECOND].responses["/getGroup"] = group().replace(old, new)
    result = web.post(URL, json=PAIR)
    assert result.status_code == 502 and PRIVATE not in result.text and "rooms" not in result.text


def test_portable_and_active_zone(web: TestClient, speakers: dict[str, Radio]) -> None:
    for identity, speaker in speakers.items():
        speaker.responses["/info"] = info("Portable", "taigan", "scm", "0x0925").replace(ROOM, identity)
        speaker.responses["/capabilities"] = (f'<capabilities deviceID="{identity}">'
                                               '<lrStereoCapable>false</lrStereoCapable></capabilities>')
    result = web.post(URL, json=PAIR).json()
    assert result["status"] == "NOT_ADVERTISED"
    assert all("/getGroup" not in s.calls for s in speakers.values())
    for speaker in speakers.values():
        speaker.responses["/getZone"] = (f'<zone master="{ROOM}"><member role="LEFT">{ROOM}</member>'
                                         f'<member role="RIGHT">{SECOND}</member></zone>')
    assert web.post(URL, json=PAIR).json()["status"] == "ZONE_ROLES"
    speakers[ROOM].responses["/getZone"] = f'<zone master="{ROOM}"><member>THIRD</member></zone>'
    assert web.post(URL, json=PAIR).status_code == 502


@pytest.mark.parametrize("key,value", [
    ("protected_device_ids", SECOND.lower()), ("protected_device_ips", OTHER_ADDRESS),
    ("ui_mode", "standard"), ("ui_mode", "easy"),
])
def test_protected_before_transport(web: TestClient, speakers: dict[str, Radio], key: str, value: str) -> None:
    with app_db.SessionLocal() as db:
        if key == "ui_mode":
            db.query(Setting).filter_by(key=key).one().value = value
        else:
            db.add(Setting(key=key, value=value))
        db.commit()
    assert web.post(URL, json=PAIR).status_code == (409 if key == "ui_mode" else 403)
    assert all(not c.calls for c in speakers.values())


def test_no_implicit_or_ambiguous_probe(web: TestClient, speakers: dict[str, Radio]) -> None:
    with lab_dependencies.reserve_rooms(OTHER_ADDRESS):
        assert web.post(URL, json=PAIR).status_code == 409
        with lab_dependencies.reserve_rooms(ADDRESS), pytest.raises(lab_dependencies.RoomBusy), lab_dependencies.reserve_rooms(OTHER_ADDRESS):
            pytest.fail("the existing reservation must survive a rejected selection")
    for change in ({"confirm": False}, {"confirm": 1}, {"device_ids": [ROOM, ROOM.lower()]}, {"url": PRIVATE}):
        result = web.post(URL, json={**PAIR, **change})
        assert result.status_code == 422 and PRIVATE not in result.text
    assert all(not c.calls for c in speakers.values())


def test_notice_levels_and_selection(web: TestClient, speakers: dict[str, Radio]) -> None:
    speaker = speakers[ROOM]
    speaker.responses["/info"] = info()
    now = (f'<nowPlaying deviceID="{ROOM}" source="LOCAL_INTERNET_RADIO">'
           f'<ContentItem source="LOCAL_INTERNET_RADIO" location="{PRIVATE}" sourceAccount="{PRIVATE}"/>'
           '<playStatus>PLAY_STATE</playStatus></nowPlaying>')
    speaker.responses["/now_playing"] = now
    result = web.post(URL, json=SINGLE)
    assert result.json()["status"] == "NOTICE_UNCONFIRMED"
    assert result.json()["rooms"][0]["volume"] is None
    speaker.responses["/volume"] = (f'<volume deviceID="{ROOM}"><actualvolume>17</actualvolume>'
                                    '<muteenabled>false</muteenabled></volume>')
    result = web.post(URL, json=SINGLE)
    assert result.json()["status"] == "NOTICE_CANDIDATE"
    assert PRIVATE not in result.text and ADDRESS not in result.text
    before = result.json()["rooms"][0]
    assert before["player"] == "PLAYING" and before["volume"] == 17 and before["selection"]
    assert before == web.post(URL, json=SINGLE).json()["rooms"][0]
    speaker.responses["/now_playing"] = now.replace(PRIVATE, "new-station")
    assert before["selection"] != web.post(URL, json=SINGLE).json()["rooms"][0]["selection"]
    speaker.responses["/now_playing"] = now.replace(ROOM, SECOND)
    assert web.post(URL, json=SINGLE).status_code == 502


def test_stereo_membership_without_zone_blocks_single_notice(web: TestClient, speakers: dict[str, Radio]) -> None:
    speakers[ROOM].responses.update({
        "/getGroup": group(),
        "/now_playing": f'<nowPlaying deviceID="{ROOM}" source="STANDBY"><ContentItem source="STANDBY"/></nowPlaying>',
    })
    assert web.post(URL, json=SINGLE).json()["status"] == "NOTICE_GROUP"
    assert not speakers[SECOND].calls


def test_peer_roles_must_agree_and_transition_is_not_empty(web: TestClient, speakers: dict[str, Radio]) -> None:
    speakers[SECOND].responses["/getGroup"] = "<group><status>GROUP_CONNECTING</status></group>"
    assert web.post(URL, json=PAIR).status_code == 502
    for identity, speaker in speakers.items():
        role = "LEFT" if identity == ROOM else "RIGHT"
        speaker.responses["/getGroup"] = "<group/>"
        speaker.responses["/getZone"] = (f'<zone master="{ROOM}"><member role="{role}">{ROOM}</member>'
                                         f'<member role="{role}">{SECOND}</member></zone>')
    assert web.post(URL, json=PAIR).json()["status"] == "ROLE_CONFLICT"
    for speaker in speakers.values():
        speaker.responses["/getGroup"] = group()
    assert web.post(URL, json=PAIR).json()["status"] == "ROLE_CONFLICT"
