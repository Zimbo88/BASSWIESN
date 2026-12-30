"""Synthetic LAB radio: preserve the boundary between metadata and display text."""

import pytest
from fastapi.testclient import TestClient

from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit
TRACK = BASE + "/track"
READS = ["client", "/info", "/now_playing", "/capabilities"]
EXTRA_READS = [*READS, "/trackInfo", "/now_playing"]
NOW = (
    f'<nowPlaying deviceID="{ROOM}" source="LOCAL_INTERNET_RADIO">'
    f'<ContentItem source="LOCAL_INTERNET_RADIO" location="https://example.invalid/{PRIVATE}/station" '
    f'sourceAccount="{PRIVATE}-account"/>'
    "<playStatus>PLAY_STATE</playStatus><track>Song</track><artist>Artist</artist></nowPlaying>"
)
EXTRA = "Presenter - Headline"


def _playing(radio: Radio, advertised: str = '<capability url="/trackInfo"/>') -> None:
    radio.responses.update({
        "/now_playing": NOW,
        "/capabilities": f'<capabilities deviceID="{ROOM}">{advertised}</capabilities>',
        "/trackInfo": f'<trackInfo deviceID="{ROOM}"><text>{EXTRA}</text></trackInfo>',
    })


def test_track_requires_explicit_consent_before_transport(web: TestClient, radio: Radio) -> None:
    assert web.post(TRACK, json={"confirm": False}).status_code == 422
    assert not radio.calls


@pytest.mark.parametrize("advertised", [
    "",
    '<capability name="trackInfo"/><capability url="/trackInfo?extra=1"/>'
    '<capability url="https://example.invalid/trackInfo"/><vendor><capability url="/trackInfo"/></vendor>',
])
def test_track_no_speculative_secondary_read(web: TestClient, radio: Radio, advertised: str) -> None:
    _playing(radio, advertised)
    result = web.post(TRACK, json=CONSENT)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    report = result.json()
    assert report["status"] == "OBSERVED" and len(report["readings"]) == 1
    reading = report["readings"][0]
    assert reading["topic"] == "metadata"
    assert reading["values"] == {"track": "Song", "artist": "Artist"}
    assert PRIVATE not in result.text and EXTRA not in result.text
    assert radio.calls == READS


def test_track_display_text_stays_separate_from_title_and_artist(web: TestClient, radio: Radio) -> None:
    _playing(radio)
    result = web.post(TRACK, json=CONSENT)
    assert result.json()["status"] == "OBSERVED"
    structured, display = result.json()["readings"]
    assert structured["topic"] == "metadata"
    assert structured["values"] == {"track": "Song", "artist": "Artist"}
    assert display["values"] == {"text": EXTRA}
    assert PRIVATE not in result.text
    assert radio.calls == EXTRA_READS


@pytest.mark.parametrize("initial", [NOW, NOW.replace("<track>Song</track><artist>Artist</artist>", "")])
def test_published_track_format_fills_only_missing_fields(web: TestClient, radio: Radio, initial: str) -> None:
    _playing(radio)
    # The published secondary shape omits the redundant root account.
    radio.responses["/now_playing"] = initial.replace("<nowPlaying ", f'<nowPlaying sourceAccount="{PRIVATE}-account" ')
    radio.responses["/trackInfo"] = NOW.replace("<playStatus>PLAY_STATE</playStatus>", "<album>Album</album>")
    result = web.post(TRACK, json=CONSENT)
    assert result.json()["readings"] == [{
        "topic": "metadata", "state": "READ_BACK",
        "values": {"artist": "Artist", "track": "Song", "album": "Album"},
    }]
    assert radio.calls == EXTRA_READS
    assert PRIVATE not in result.text


def test_supplement_never_revives_an_explicitly_cleared_title(web: TestClient, radio: Radio) -> None:
    _playing(radio)
    radio.responses["/now_playing"] = NOW.replace("<track>Song</track>", "<track/>")
    radio.responses["/trackInfo"] = NOW
    assert web.post(TRACK, json=CONSENT).json()["readings"][0]["values"] == {"artist": "Artist"}


@pytest.mark.parametrize("other", [
    NOW.replace("Song", "Stale"),
    NOW.replace("station", "sibling"),
    NOW.replace("-account", "-other"),
    NOW.replace("<track>", "<track>Duplicate</track><track>"),
    "<not-xml", f'<unknown deviceID="{ROOM}"/>',
])
def test_stale_or_malformed_supplement_never_erases_primary_metadata(
    web: TestClient, radio: Radio, other: str,
) -> None:
    _playing(radio)
    radio.responses["/trackInfo"] = other.replace("</nowPlaying>", "<album>Wrong</album></nowPlaying>")
    result = web.post(TRACK, json=CONSENT)
    primary, additional = result.json()["readings"]
    assert primary["values"] == {"artist": "Artist", "track": "Song"}
    assert additional == {"topic": "extra", "state": "UNCONFIRMED", "values": {}}
    assert radio.calls == EXTRA_READS


@pytest.mark.parametrize("after,status", [
    (NOW.replace("/station", "/other"), "CHANGED"),
    (NOW.replace("-account", "-other"), "CHANGED"),
    (NOW.replace("Song", "Next song"), "CHANGED"),
    (f'<nowPlaying deviceID="{ROOM}" source="STANDBY"/>', "CHANGED"),
    (NOW.replace(ROOM, "OTHER"), "IDENTITY_MISMATCH"),
])
def test_track_discards_both_observations_when_context_changes(
    web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch, after: str, status: str
) -> None:
    _playing(radio)
    get_xml = radio.get_xml

    async def change_while_reading(path: str) -> str:
        reply = await get_xml(path)
        if path == "/trackInfo":
            radio.responses["/now_playing"] = after
        return reply

    monkeypatch.setattr(radio, "get_xml", change_while_reading)
    result = web.post(TRACK, json=CONSENT)
    assert result.json() == {"status": status, "readings": []}
    assert radio.calls == EXTRA_READS


@pytest.mark.parametrize("path", ["/now_playing", "/capabilities", "/trackInfo"])
def test_track_fails_closed_on_wrong_radio(web: TestClient, radio: Radio, path: str) -> None:
    _playing(radio)
    radio.responses[path] = str(radio.responses[path]).replace(ROOM, "OTHER")
    result = web.post(TRACK, json=CONSENT)
    assert result.json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    assert radio.calls == EXTRA_READS[:EXTRA_READS.index(path) + 1]
