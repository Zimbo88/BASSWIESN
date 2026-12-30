"""Firmware descriptor fixtures are not claims of live browse support."""
import httpx

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.models import MediaItem, MediaRoot, Setting
from basswiesn.app.services.native_media import parse_catalog
from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit
READ = BASE + "/media"
CATALOG = "/api/lab/native-media/catalog"
LIBRARY = "/api/lab/native-media/library"
FAVORITE = LIBRARY + "/17/favorite"
ROUTES = (
    f'<supportedURLs deviceID="{ROOM}"><URL location="/navigate"/><URL location="/searchStation"/>'
    f'<URL location="https://example.invalid/{PRIVATE}"/><URL location="/playbackRequest"/></supportedURLs>'
)
SOURCES = (
    f'<sources deviceID="{ROOM}"><sourceItem source="AUX" status="READY"/>'
    f'<sourceItem source="UPNP" status="UNAVAILABLE" sourceAccount="{PRIVATE}"/>'
    '<sourceItem source="UPNP" status="READY"/></sources>'
)
ENTRY = (
    f'<item><type>track</type><name>Test &amp; Song</name><token>{PRIVATE}</token>'
    f'<url>https://example.invalid/{PRIVATE}</url><artistName>Artist</artistName>'
    '<albumName>Album</albumName><availability>GEO_RESTRICTION</availability></item>'
)
PAGE = (
    f'<searchResponse source="UPNP" sourceAccount="{PRIVATE}"><totalItems>120</totalItems>'
    f'<sections><section><title>{PRIVATE}</title><items>{ENTRY}</items></section></sections>'
    '</searchResponse>'
)


def test_source_ready_count_and_feedback_require_explicit_read(web: TestClient, radio: Radio) -> None:
    radio.responses["/sources"] = SOURCES
    radio.responses["/supportedURLs"] = ROUTES
    radio.responses["/now_playing"] = (
        f'<nowPlaying deviceID="{ROOM}" source="UPNP" sourceAccount="{PRIVATE}">'
        '<track>Test</track><album>Example</album><favoriteEnabled/><isFavorite/><rateEnabled/>'
        '<rating>UP</rating></nowPlaying>'
    )
    assert web.post(READ, json={"confirm": False}).status_code == 422
    assert not radio.calls
    result = web.post(READ, json=CONSENT)
    assert PRIVATE not in result.text
    assert result.json()["readings"] == [
        {"topic": "UPNP", "state": "READ_BACK", "values": {"listed": 2, "ready": 1, "unknown": 0}},
        {"topic": "routes", "state": "HINT_ONLY", "values": {"navigate": True, "playbackRequest": True}},
        {"topic": "selection", "state": "READ_BACK", "values": {"track": "Test", "album": "Example"}},
        {"topic": "favoriteEnabled", "state": "READ_BACK", "values": {}},
        {"topic": "isFavorite", "state": "READ_BACK", "values": {}},
        {"topic": "rateEnabled", "state": "READ_BACK", "values": {}},
        {"topic": "rating", "state": "READ_BACK", "values": {"rating": "UP"}},
    ]
    assert radio.calls == ["client", "/info", "/sources", "/supportedURLs", "/now_playing"]


def test_absent_or_ambiguous_feedback_is_not_a_negative_rating(web: TestClient, radio: Radio) -> None:
    radio.responses["/sources"] = f'<sources deviceID="{ROOM}"/>'
    radio.responses["/supportedURLs"] = OSError(PRIVATE)
    radio.responses["/now_playing"] = (
        f'<nowPlaying deviceID="{ROOM}" source="AIRPLAY"><isFavorite value="false"/>'
        '<favoriteEnabled/><favoriteEnabled/><rateEnabled>false</rateEnabled><rating>invalid</rating>'
        '</nowPlaying>'
    )
    assert web.post(READ, json=CONSENT).json()["readings"] == [
        {"topic": "library", "state": "NOT_ADVERTISED", "values": {}},
        {"topic": "routes", "state": "UNAVAILABLE", "values": {}},
    ]


def test_unknown_source_and_duplicate_routes_do_not_approve_controls(web: TestClient, radio: Radio) -> None:
    radio.responses["/sources"] = f'<sources deviceID="{ROOM}"><sourceItem source="UPNP"/></sources>'
    radio.responses["/supportedURLs"] = (
        f'<supportedURLs deviceID="{ROOM}"><URL location="/search"/><URL location="/search"/>'
        '<URL location="/searchStation"/></supportedURLs>'
    )
    radio.responses["/now_playing"] = (
        f'<nowPlaying deviceID="{ROOM}" source="STANDBY"><isFavorite/><track>{PRIVATE}</track></nowPlaying>'
    )
    assert web.post(READ, json=CONSENT).json()["readings"] == [
        {"topic": "UPNP", "state": "READ_BACK", "values": {"listed": 1, "ready": 0, "unknown": 1}},
        {"topic": "routes", "state": "UNCONFIRMED", "values": {}},
    ]


@pytest.mark.parametrize("wrong", ["/sources", "/supportedURLs", "/now_playing"])
def test_identity_mismatch_discards_all_results(web: TestClient, radio: Radio, wrong: str) -> None:
    radio.responses["/sources"] = SOURCES
    radio.responses["/supportedURLs"] = ROUTES
    radio.responses[wrong] = str(radio.responses[wrong]).replace(ROOM, "OTHER")
    assert web.post(READ, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    assert radio.calls[-1] == wrong


@pytest.mark.parametrize("failure", [
    httpx.HTTPStatusError(PRIVATE, request=httpx.Request("GET", "https://example.invalid"), response=httpx.Response(500)),
    httpx.ReadTimeout(PRIVATE), TimeoutError(PRIVATE), ConnectionError(PRIVATE),
])
def test_missing_player_does_not_discard_verified_sources(web: TestClient, radio: Radio, failure: Exception) -> None:
    radio.responses.update({"/sources": SOURCES, "/supportedURLs": ROUTES, "/now_playing": failure})
    result = web.post(READ, json=CONSENT)
    assert PRIVATE not in result.text
    assert result.json() == {"status": "OBSERVED", "readings": [
        {"topic": "UPNP", "state": "READ_BACK", "values": {"listed": 2, "ready": 1, "unknown": 0}},
        {"topic": "routes", "state": "HINT_ONLY", "values": {"navigate": True, "playbackRequest": True}},
        {"topic": "selection", "state": "UNAVAILABLE", "values": {}},
    ]}
    assert radio.calls == ["client", "/info", "/sources", "/supportedURLs", "/now_playing"]


@pytest.mark.parametrize("path", ["/info", "/sources", "/supportedURLs", "/now_playing"])
def test_nested_conflict_stops_media_inspection(web: TestClient, radio: Radio, path: str) -> None:
    radio.responses.update({"/sources": SOURCES, "/supportedURLs": ROUTES})
    radio.responses[path] = str(radio.responses[path]).replace(">", '><item deviceId="OTHER"/>', 1)
    assert web.post(READ, json=CONSENT).json() == {"status": "IDENTITY_MISMATCH", "readings": []}
    assert radio.calls[-1] == path


@pytest.mark.parametrize("invalid", ['<nowPlaying/>', '<nowPlaying>', '<error/>'])
def test_invalid_player_response_is_not_a_transport_failure(web: TestClient, radio: Radio, invalid: str) -> None:
    radio.responses.update({"/sources": SOURCES, "/supportedURLs": ROUTES, "/now_playing": invalid})
    report = web.post(READ, json=CONSENT).json()
    assert report["status"] in {"IDENTITY_MISMATCH", "INVALID_RESPONSE"} and not report["readings"]


def test_catalog_is_explicit_lab_only_and_not_a_transport(web: TestClient, radio: Radio) -> None:
    result = web.post(CATALOG, json={"xml": PAGE})
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert PRIVATE not in result.text and "example.invalid" not in result.text
    assert result.json() == {"kind": "search", "total": 120, "items": [
        {"kind": "track", "name": "Test & Song", "artist": "Artist", "album": "Album",
         "availability": "GEO_RESTRICTION"}
    ]}
    for data in ({"xml": PAGE, "url": PRIVATE}, {"xml": PRIVATE * 9000}, {"xml": PRIVATE}):
        error = web.post(CATALOG, json=data)
        assert error.status_code == 422 and PRIVATE not in error.text
    with app_db.SessionLocal() as db:
        db.query(Setting).filter_by(key="ui_mode").one().value = "standard"
        db.commit()
    assert web.post(CATALOG, json={"xml": PAGE}).status_code == 409
    assert web.post(READ, json=CONSENT).status_code == 409
    assert not radio.calls


def test_flat_page_empty_page_and_source_unknown() -> None:
    doc = '<navigateresponse><totalItems>1</totalItems><items><item><name>Jazz</name>'
    page = parse_catalog(doc + '<type>dir</type></item></items></navigateresponse>')
    assert page.kind == "navigate" and page.items[0].availability == "UNKNOWN"
    assert parse_catalog('<navigateResponse><totalItems>0</totalItems></navigateResponse>').items == []


@pytest.mark.parametrize("xml", [
    '<!DOCTYPE test>' + PAGE, '<navigate/>', PAGE.replace("120", "-1"), PAGE.replace("120", "0"),
    PAGE.replace("<type>", "<type>track</type><type>"), PAGE.replace("track", PRIVATE),
    PAGE.replace("<sections>", "<items/><sections>"), PAGE.replace("GEO_RESTRICTION", "unknown"),
    PAGE.replace("Artist", "ä" * 32768),
    '<searchResponse source="UPNP"><totalItems>251</totalItems><items>' + ENTRY * 251 + '</items></searchResponse>',
    PAGE.replace(' source="UPNP"', ''),
], ids=["dtd", "request", "negative", "too-many", "duplicate", "unknown", "layout", "restriction",
        "bytes", "items", "source"])
def test_reject_ambiguous_unsafe_and_unbounded_documents(xml: str) -> None:
    with pytest.raises(ValueError):
        parse_catalog(xml)


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASSWIESN_MEDIA_ENABLED", "true")
    get_settings.cache_clear()
    with app_db.SessionLocal() as db:
        db.add_all([
            MediaRoot(id=1, path="not-a-real-directory", enabled=True),
            MediaRoot(id=2, path="disabled", enabled=False),
            MediaItem(id=17, root_id=1, title="Example", artist="100%", album="Jazz", relative_path=PRIVATE),
            MediaItem(id=18, root_id=1, title="Example", artist="Other", relative_path="other"),
            MediaItem(id=19, root_id=2, title="Disabled", relative_path=PRIVATE, favorite=True),
        ])
        db.commit()


def test_favorites_only_change_the_explicit_index_entry(
    web: TestClient, library: None, radio: Radio
) -> None:
    result = web.post(LIBRARY, json={"query": "%"})
    assert "no-store" in result.headers["cache-control"] and PRIVATE not in result.text
    track, = result.json()["items"]
    assert track["id"] == 17 and track["favorite"] is False
    assert web.post(LIBRARY, json={"query": "jazz"}).json()["items"] == [track]
    assert len(web.post(LIBRARY, json={}).json()["items"]) == 2
    assert web.post(LIBRARY, json={"favorites_only": True}).json()["items"] == []
    body = {"favorite": True, "revision": track["revision"]}
    assert web.post(FAVORITE, json={**body, "favorite": 1}).status_code == 422
    assert web.post(FAVORITE, json={**body, "path": PRIVATE}).status_code == 422
    assert web.post(LIBRARY + "/18/favorite", json=body).status_code == 409
    saved = web.post(FAVORITE, json=body).json()
    assert saved["favorite"] is True and saved["revision"] != track["revision"]
    assert web.post(LIBRARY, json={"favorites_only": True}).json()["items"] == [saved]
    assert web.post(FAVORITE, json={**body, "favorite": False}).status_code == 409
    assert web.post(FAVORITE, json={"favorite": False, "revision": saved["revision"]}).json() == track
    assert not radio.calls


@pytest.mark.parametrize("change", ["rescan", "root", "media", "mode"])
def test_cannot_change_a_disabled_or_rescanned_item(
    web: TestClient, library: None, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = web.post(LIBRARY, json={}).json()["items"][0]
    with app_db.SessionLocal() as db:
        if change == "media":
            monkeypatch.setenv("BASSWIESN_MEDIA_ENABLED", "false")
            get_settings.cache_clear()
        elif change == "root":
            db.query(MediaRoot).filter_by(id=1).one().enabled = False
        elif change == "rescan":
            db.query(MediaItem).filter_by(id=17).one().sha256 = "rescan"
        else:
            db.query(Setting).filter_by(key="ui_mode").one().value = "easy"
        db.commit()
    response = web.post(FAVORITE, json={"revision": track["revision"], "favorite": True})
    assert response.status_code == 409
    with app_db.SessionLocal() as db:
        assert db.query(MediaItem).filter_by(id=17).one().favorite is False


def test_local_search_pages_and_cursor(web: TestClient, library: None) -> None:
    with app_db.SessionLocal() as db:
        db.add_all([MediaItem(id=i, root_id=1, title="One", relative_path=str(i)) for i in range(25, 77)])
        db.commit()
    first = web.post(LIBRARY, json={"query": "One"}).json()
    assert first["has_more"] and len(first["items"]) == 50
    last = web.post(LIBRARY, json={"query": "One", "after": first["items"][-1]["id"]}).json()
    assert last["has_more"] is False and [row["id"] for row in last["items"]] == [75, 76]
