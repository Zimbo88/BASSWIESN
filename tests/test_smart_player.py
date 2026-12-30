"""Use the real remote and event routes, backed only by an offline radio."""

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting
from test_firmware_lab_api import CONSENT, EVENTS, PRIVATE, ROOM, Radio, radio as radio, web as web
from test_remote_playback import ITEM, NOW, PRESET, URL, remote_target as remote_target

pytestmark = pytest.mark.unit

TRACK = NOW.replace('<seekSupported value="false"/>', (
    '<seekSupported value="true"/><streamType>TRACK_ONDEMAND</streamType>'
    '<trackID>42</trackID><track>Song</track><artist>Band</artist><stationName>Station</stationName>'
))
DIRECT = TRACK.replace(ITEM, ITEM[:-2] + '><preset id="3"/></ContentItem>')
SECOND_SLOT = PRESET.replace('id="3"', 'id="6"')
FRAME = f'<updates deviceID="{ROOM}"><nowSelectionUpdated><preset id="3">{ITEM}</preset></nowSelectionUpdated></updates>'


@pytest.mark.parametrize("reason", [
    "<isAdvertisement/>", "<userAccountSuspended/>", "<inactivityTimeoutExpired/>",
    "<streamType>NO_TRANSPORT_CONTROLS</streamType>", "<isAdvertisement value='bad'/>",
])
def test_stale_markers_during_restriction_do_not_offer_track_controls(web: TestClient, radio: Radio, reason: str) -> None:
    radio.responses["/now_playing"] = TRACK.replace(
        "</nowPlaying>", "<favoriteEnabled/><isFavorite/><rateEnabled/><rating>DOWN</rating>" + reason + "</nowPlaying>"
    )
    result = web.get(URL).json()["transport"]
    assert result["next"] is result["previous"] is False
    assert not set(result).intersection({
        "shuffleSetting", "repeatSetting", "seekSupported", "seekPreview",
        "favoriteEnabled", "isFavorite", "rateEnabled", "rating",
    })
    if reason in {"<userAccountSuspended/>", "<inactivityTimeoutExpired/>", "<isAdvertisement/>"}:
        assert result[reason[1:-2]] is True


def test_provider_readback_requires_exact_empty_markers_and_known_rating(web: TestClient, radio: Radio) -> None:
    radio.responses["/now_playing"] = TRACK.replace(
        "</nowPlaying>", "<isFavorite/><rating>NONE</rating><rateEnabled/><favoriteEnabled/></nowPlaying>"
    )
    result = web.get(URL).json()["transport"]
    assert result["rating"] == "NONE"
    assert all(result[field] is True for field in ("isFavorite", "rateEnabled", "favoriteEnabled"))
    radio.responses["/now_playing"] = TRACK.replace(
        "</nowPlaying>", "<favoriteEnabled/><favoriteEnabled/><isFavorite>false</isFavorite>"
                         "<rateEnabled value='true'/><rating>invalid</rating></nowPlaying>"
    )
    invalid = web.get(URL).json()["transport"]
    assert not set(invalid).intersection({"favoriteEnabled", "isFavorite", "rateEnabled", "rating"})


def test_preview_only_on_identified_tracks_and_in_exact_lab_mode(web: TestClient, radio: Radio) -> None:
    radio.responses["/now_playing"] = TRACK
    result = web.get(URL).json()["transport"]
    assert result["seekPreview"] is result["seekSupported"] is True
    assert (result["elapsed"], result["total"]) == (155, 160)
    with app_db.SessionLocal() as db:
        db.query(Setting).filter_by(key="ui_mode").one().value = "standard"
        db.commit()
    result = web.get(URL).json()["transport"]
    assert result["seekSupported"] is True and "seekPreview" not in result
    assert not any("seek" in path.lower() for path in radio.calls)


@pytest.mark.parametrize("old,new", [
    ('<seekSupported value="true"/>', '<seekSupported value="true"/><seekSupported value="false"/>'),
    ('<seekSupported value="true"/>', '<seekSupported>true</seekSupported>'),
    ('<seekSupported value="true"/>', '<seekSupported value="true">false</seekSupported>'),
    ('<seekSupported value="true"/>', '<seekSupported value="false"/>'),
    ('<trackID>42</trackID>', ''),
    ('TRACK_ONDEMAND', 'RADIO_STREAMING'),
    ('TRACK_ONDEMAND', 'NO_TRANSPORT_CONTROLS'),
    ('MUSIC_LIBRARY', 'LOCAL_INTERNET_RADIO'),
    ('PAUSE_STATE', 'BUFFERING_STATE'),
    ('>155</time>', '>160</time>'),
    (ITEM, ''),
    ('</nowPlaying>', '<isAdvertisement>false</isAdvertisement></nowPlaying>'),
])
def test_no_preview_from_partial_or_contradictory_evidence(
    web: TestClient, radio: Radio, old: str, new: str,
) -> None:
    radio.responses["/now_playing"] = TRACK.replace(old, new)
    result = web.get(URL).json()["transport"]
    assert "seekPreview" not in result and "seekSupported" not in result


@pytest.mark.parametrize("marker", [
    '<isAdvertisement>false</isAdvertisement>', '<isAdvertisement value="true"/>',
    '<isAdvertisement/><isAdvertisement/>', '<vendor><isAdvertisement/></vendor>', '',
])
def test_ad_labels_are_not_guessed(web: TestClient, radio: Radio, marker: str) -> None:
    radio.responses["/now_playing"] = TRACK.replace("</nowPlaying>", marker + "</nowPlaying>")
    result = web.get(URL).json()
    assert "isAdvertisement" not in result["transport"]
    assert result["now_playing"]["track"] == "Song"


def test_provider_marker_overrides_song_until_next_observation(web: TestClient, radio: Radio) -> None:
    radio.responses["/now_playing"] = TRACK.replace("</nowPlaying>", "<isAdvertisement/></nowPlaying>")
    result = web.get(URL).json()
    assert result["transport"]["isAdvertisement"] is True and "seekPreview" not in result["transport"]
    assert result["now_playing"] == {"stationName": "Station"}
    radio.responses["/now_playing"] = TRACK
    assert web.get(URL).json()["now_playing"]["artist"] == "Band"


def test_direct_selection_disambiguates_identical_content_only_in_the_reported_slot(
    web: TestClient, radio: Radio,
) -> None:
    radio.responses["/presets"] = f"<presets>{PRESET}{SECOND_SLOT}</presets>"
    radio.responses["/now_playing"] = DIRECT
    result = web.get(URL).json()
    assert result["selected_preset"] == result["transport"]["reportedPreset"] == 3
    radio.responses["/now_playing"] = TRACK
    assert web.get(URL).json()["selected_preset"] is None


@pytest.mark.parametrize("direct", [
    '<preset id="0"/>', '<preset id="6"/>', '<preset id="3"/><preset id="3"/>',
    '<preset id="03"/>', '<preset id="3">6</preset>',
])
def test_contradictory_selection_does_not_fall_back_to_content(
    web: TestClient, radio: Radio, direct: str,
) -> None:
    radio.responses["/now_playing"] = DIRECT.replace('<preset id="3"/>', direct)
    result = web.get(URL).json()
    assert result["selected_preset"] is None and "reportedPreset" not in result["transport"]


def test_event_verifies_slot_after_closing_and_omits_raw_metadata(web: TestClient, radio: Radio) -> None:
    radio.responses["/presets"] = f"<presets>{PRESET}{SECOND_SLOT}</presets>"
    radio.responses["/now_playing"] = TRACK.replace("</nowPlaying>", "<isAdvertisement/></nowPlaying>")
    radio.frames = [FRAME, RuntimeError("only one frame allowed")]
    response = web.post(EVENTS, json=CONSENT)
    assert PRIVATE not in response.text and ROOM not in response.text
    assert response.json()["readings"] == [
        {"topic": "reportedPreset", "state": "READ_BACK", "values": {"slot": 3}},
        {"topic": "playback", "state": "READ_BACK", "values": {"playStatus": "PAUSE_STATE", "isAdvertisement": True}},
    ]
    assert radio.calls == ["client", "/info", "listen", "close", "/now_playing", "/info", "/presets"]


@pytest.mark.parametrize("frame", [
    FRAME.replace('id="3"', 'id="0"'), FRAME.replace('id="3"', 'id="4"'),
    FRAME.replace(PRIVATE, "other"), FRAME.replace(ITEM, ITEM + ITEM), FRAME.replace(ITEM, ""),
    FRAME.replace('id="3"', 'id="3" buttonNumber="4"'),
    FRAME.replace(ITEM, ITEM[:-2] + '><preset id="4"/></ContentItem>'),
])
def test_event_never_certifies_an_unconfirmed_slot(web: TestClient, radio: Radio, frame: str) -> None:
    radio.frames = [frame]
    response = web.post(EVENTS, json=CONSENT)
    assert response.json()["readings"][0] == {"topic": "reportedPreset", "state": "UNCONFIRMED", "values": {}}
    assert PRIVATE not in response.text


def test_event_and_snapshot_must_agree_even_when_two_slots_have_identical_content(
    web: TestClient, radio: Radio,
) -> None:
    radio.frames = [FRAME.replace('id="3"', 'id="6"')]
    radio.responses["/now_playing"] = DIRECT
    radio.responses["/presets"] = f"<presets>{PRESET}{SECOND_SLOT}</presets>"
    response = web.post(EVENTS, json=CONSENT)
    assert response.json()["readings"][0] == {"topic": "reportedPreset", "state": "UNCONFIRMED", "values": {}}
    assert "/presets" not in radio.calls


@pytest.mark.parametrize("mismatch", ["event", "slot"])
def test_wrong_device_drops_the_entire_event(web: TestClient, radio: Radio, mismatch: str) -> None:
    radio.frames = [FRAME.replace('<preset ', '<preset deviceID="OTHER" ') if mismatch == "event" else FRAME]
    if mismatch == "slot":
        radio.responses["/presets"] = f'<presets deviceID="OTHER">{PRESET}</presets>'
    assert web.post(EVENTS, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
