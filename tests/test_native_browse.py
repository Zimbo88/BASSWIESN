"""Synthetic 27.0.6 library conversation, not a hardware compatibility claim."""

import re
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, Setting
from basswiesn.app.routers import native_media
from test_settings_write_safety import BUILD, DEVICE_ID, info

pytestmark = pytest.mark.integration
ADDRESS = "192.0.2.42"
ENDPOINT = f"/api/lab/native-media/{DEVICE_ID}/browse"
ACCOUNT = "test-library/0"
SOURCE = f'source="STORED_MUSIC" sourceAccount="{ACCOUNT}"'
ROUTES = (f'<supportedURLs deviceID="{DEVICE_ID}"><URL location="/navigate"/>'
          '<URL location="/search"/><URL location="/searchStation"/></supportedURLs>')
SOURCES = f'<sources deviceID="{DEVICE_ID}"><sourceItem {SOURCE} status="READY"/></sources>'
FOLDER = ('<item><name>Test folder</name><type>dir</type>'
          f'<ContentItem {SOURCE} location="1" isPresetable="true"/></item>')
TRACK = ('<item><name>Track &amp; Song</name><type>track</type><artistName>Artist</artistName>'
         '<albumName>Album</albumName><availability>OK</availability>'
         '<token>private-example</token><url>https://music.invalid/private-example</url></item>')


def page(items=FOLDER, total=1, kind="navigate"):
    return (f'<{kind}Response {SOURCE}><totalItems>{total}</totalItems><items>{items}</items>'
            f'</{kind}Response>')


class Library:
    def __init__(self):
        self.gets = {"/info": info(), "/supportedURLs": ROUTES, "/sources": SOURCES}
        self.calls = []
        self.posts = []
        self.replies = []
        self.after_post = lambda: None

    def factory(self, ip, *, device_id, **kwargs):
        self.calls.append("client")
        assert (ip, device_id) == (ADDRESS, DEVICE_ID)
        return self

    async def get_xml(self, path):
        self.calls.append(path)
        return self.gets[path]

    async def post_xml(self, path, body):
        self.calls.append(path)
        self.posts.append((path, ET.fromstring(body)))
        assert path in {"/navigate", "/search"}
        self.after_post()
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def radio(monkeypatch):
    with app_db.SessionLocal() as db:
        db.add_all([Device(device_id=DEVICE_ID, ip_address=ADDRESS, model="SoundTouch 30",
                           firmware=BUILD, info_xml=info()), Setting(key="ui_mode", value="lab")])
        db.commit()
    fake = Library()
    monkeypatch.setattr(native_media, "SoundTouchClient", fake.factory)
    with TestClient(create_web_app(background_tasks=False)) as web:
        fake.web = web
        yield fake


def call(radio, **changes):
    result = radio.web.post(ENDPOINT, json={
        "confirm": True, "path": [], "start": 1, "filter": None, "query": "", **changes,
    })
    for private in (DEVICE_ID, ADDRESS, ACCOUNT, "private-example", "music.invalid", "ContentItem"):
        assert private not in result.text
    return result


def directory(radio):
    radio.replies.append(page())
    response = call(radio)
    assert response.status_code == 200, response.text
    key = response.json()["items"][0]["folder_key"]
    assert re.fullmatch(r"[a-f0-9]{64}", key)
    radio.posts.clear()
    radio.calls.clear()
    return [{"start": 1, "key": key}]


def test_root_pagination_and_private_projection(radio):
    radio.replies = [page(FOLDER + TRACK * 19, 21), page(TRACK, 21)]
    first = call(radio)
    assert first.status_code == 200 and "no-store" in first.headers["cache-control"]
    data = first.json()
    assert data["kind"] == "navigate" and data["total"] == 21 and data["next_start"] == 21
    assert data["search_supported"] is True and len(data["items"]) == 20
    assert data["items"][1] == {"kind": "track", "name": "Track & Song", "artist": "Artist",
                               "album": "Album", "availability": "OK", "folder_key": None}
    assert radio.calls[0:2] == ["client", "/info"] and radio.calls[-1] == "/info"
    assert "/sources" in radio.calls and "/supportedURLs" in radio.calls
    assert call(radio, start=data["next_start"]).json()["next_start"] is None
    assert [path for path, _ in radio.posts] == ["/navigate", "/navigate"]
    for (_, body), expected in zip(radio.posts, ("1", "21"), strict=True):
        assert body.tag == "navigate" and body.get("source") == "STORED_MUSIC"
        assert body.get("sourceAccount") == ACCOUNT and body.find("item") is None
        assert body.findtext("startItem") == expected and body.findtext("numItems") == "20"


@pytest.mark.parametrize("filter_name", [None, "track", "artist", "album"])
def test_folder_reloaded_before_browse_or_search(radio, filter_name):
    path = directory(radio)
    kind = "search" if filter_name else "navigate"
    query = "Jazz & Soul" if filter_name else ""
    radio.replies = [page(), page(TRACK, kind=kind)]
    result = call(radio, path=path, filter=filter_name, query=query)
    assert result.status_code == 200, result.text
    assert result.json()["kind"] == kind and result.json()["items"][0]["artist"] == "Artist"
    assert [endpoint for endpoint, _ in radio.posts] == ["/navigate", "/" + kind]
    request = radio.posts[-1][1]
    assert request.tag == kind and request.get("sourceAccount") == ACCOUNT
    assert request.find("item/ContentItem").get("location") == "1"
    assert path[0]["key"] not in ET.tostring(request, encoding="unicode")
    if filter_name:
        assert request.findtext("searchTerm") == query
        assert request.find("searchTerm").get("filter") == filter_name
    assert radio.calls[-1] == "/info"


def test_invalid_input_never_opens_transport(radio):
    folder = {"key": "1" * 64, "start": 1}
    for invalid in (
        {"confirm": False}, {"confirm": 1}, {"path": [folder] * 5}, {"path": [dict(folder, start=0)]},
        {"path": [dict(folder, key="private-example")]}, {"start": 0}, {"start": True},
        {"filter": "track", "query": "text"}, {"path": [folder], "filter": "genre", "query": "Jazz"},
        {"path": [folder], "filter": "album", "query": "x" * 81},
        {"path": [folder], "filter": "artist", "query": " "}, {"sourceAccount": ACCOUNT},
        {"location": "https://music.invalid/private-example"},
    ):
        assert call(radio, **invalid).status_code == 422, invalid
    assert not radio.calls


@pytest.mark.parametrize("rule,value", [("ui_mode", "standard"), ("protected_device_ids", DEVICE_ID.lower()),
                                        ("protected_device_ips", ADDRESS)])
def test_protection_and_lab_before_transport(radio, rule, value):
    with app_db.SessionLocal() as db:
        if rule == "ui_mode":
            db.query(Setting).filter_by(key=rule).one().value = value
        else:
            db.add(Setting(key=rule, value=value))
        db.commit()
    assert call(radio).status_code == (409 if rule == "ui_mode" else 403)
    assert not radio.calls


@pytest.mark.parametrize("route,reply", [
    ("/info", info(build="27.0.6.UNKNOWN")),
    ("/supportedURLs", ROUTES.replace("/navigate", "/search")),
    ("/supportedURLs", ROUTES.replace(DEVICE_ID, "OTHER")),
    ("/sources", SOURCES.replace("READY", "UNAVAILABLE")),
    ("/sources", SOURCES.replace(DEVICE_ID, "OTHER")),
    ("/sources", SOURCES.replace("</sources>", f'<sourceItem {SOURCE} status="READY"/></sources>')),
])
def test_require_matching_profile_routes_and_unambiguous_ready_source(radio, route, reply):
    radio.gets[route] = reply
    assert call(radio).status_code in {409, 502}
    assert not radio.posts


@pytest.mark.parametrize("reply", [
    page().replace(ACCOUNT, "another/0"), page().replace('location="1"', 'location="2"'),
    page().replace("Test folder", "Another folder"), page(FOLDER * 2, 2), page(TRACK),
])
def test_stale_folder_never_dispatched(radio, reply):
    path = directory(radio)
    radio.replies = [reply]
    result = call(radio, path=path)
    if "another/0" in reply:
        assert result.status_code == 502 and result.json()["detail"]["code"] == "INVALID_CATALOG"
    else:
        assert result.status_code == 409 and result.json()["detail"]["code"] == "FOLDER_CHANGED"
    assert [name for name, _ in radio.posts] == ["/navigate"]


@pytest.mark.parametrize("reply", [
    TimeoutError("private-example"), "<invalid", "<!DOCTYPE test>" + page(), page(TRACK * 21, 21),
    page(kind="search"), page().replace(ACCOUNT, "other-account"), page().replace("STORED_MUSIC", "UPNP"),
])
def test_no_retry_or_data_on_transport_or_contract_failure(radio, reply):
    radio.replies = [reply]
    result = call(radio)
    expected = "BROWSE_UNAVAILABLE" if isinstance(reply, TimeoutError) else "INVALID_CATALOG"
    assert result.status_code == 502 and result.json()["detail"]["code"] == expected
    assert len(radio.posts) == 1


@pytest.mark.parametrize("change", ["device", "ip"])
def test_changed_target_invalidates_post_response(radio, change):
    def change_target():
        if change == "device":
            radio.gets["/info"] = info(device_id="OTHER")
        else:
            with app_db.SessionLocal() as db:
                db.query(Device).filter_by(device_id=DEVICE_ID).one().ip_address = "192.0.2.99"
                db.commit()

    radio.replies = [page()]
    radio.after_post = change_target
    result = call(radio)
    assert result.status_code == 409 and "Test folder" not in result.text
    assert len(radio.posts) == 1


def test_only_generic_search_route_enables_search(radio):
    radio.gets["/supportedURLs"] = ROUTES.replace('<URL location="/search"/>', '')
    path = directory(radio)
    response = call(radio, path=path, filter="track", query="Music")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "BROWSE_UNSUPPORTED"
    assert not radio.posts


def test_fresh_valid_account_invalidates_old_key_even_for_identical_folder(radio):
    path = directory(radio)
    radio.gets["/sources"] = SOURCES.replace(ACCOUNT, "renamed/0")
    radio.replies = [page().replace(ACCOUNT, "renamed/0")]
    result = call(radio, path=path)
    assert result.status_code == 409 and result.json()["detail"]["code"] == "FOLDER_CHANGED"
    assert "renamed/0" not in result.text and len(radio.posts) == 1


def test_nested_pages_revalidate_each_parent_in_order_at_depth_limit(radio):
    path = []
    for level in range(5):
        radio.replies = [page(total=21)] * (level + 1)
        radio.posts.clear()
        result = call(radio, path=path, start=21)
        assert result.status_code == 200 and result.json()["next_start"] is None
        assert len(radio.posts) == level + 1
        assert all(body.findtext("startItem") == "21" for _, body in radio.posts)
        key = result.json()["items"][0]["folder_key"]
        if level == 4:
            assert key is None
        else:
            assert key and key not in [step["key"] for step in path]
            path.append({"start": 21, "key": key})


def test_ambiguous_restricted_or_external_items_never_become_navigation_handles(radio):
    entries = [
        FOLDER, FOLDER,
        FOLDER.replace("1", "3").replace("</item>", "<availability>GEO_RESTRICTION</availability></item>"),
        FOLDER.replace("1", "https://music.invalid/private-example"),
        FOLDER.replace("1", "../private-example"),
        FOLDER.replace("1", "4").replace(ACCOUNT, "another/0"),
        FOLDER.replace("1", "5").replace("STORED_MUSIC", "UPNP"),
    ]
    radio.replies = [page("".join(entries), len(entries))]
    result = call(radio)
    assert result.status_code == 200
    assert [entry["folder_key"] for entry in result.json()["items"]] == [None] * len(entries)
    assert len(radio.posts) == 1


def test_folder_request_does_not_forward_unknown_fields_or_follow_media_links(radio):
    path = directory(radio)
    details = ('<containerArt>https://music.invalid/private-example</containerArt>'
               '<token>private-example</token>')
    extra = FOLDER.replace('/></item>', '>' + details + '</ContentItem></item>')
    radio.replies = [page(extra), page(TRACK)]
    result = call(radio, path=path)
    assert result.status_code == 200
    assert [name for name, _ in radio.posts] == ["/navigate", "/navigate"]
    body = ET.tostring(radio.posts[-1][1], encoding="unicode")
    assert "private-example" not in body and "music.invalid" not in body


def test_changed_device_between_parent_and_child_prevents_second_post(radio):
    path = directory(radio)
    radio.replies = [page()]
    radio.after_post = lambda: radio.gets.update({"/info": info(device_id="OTHER")})
    result = call(radio, path=path)
    assert result.status_code == 409 and result.json()["detail"]["code"] == "IDENTITY_MISMATCH"
    assert len(radio.posts) == 1


SECOND = "z-second/1"
MULTIPLE = SOURCES.replace("</sources>", f'<source source="STORED_MUSIC" sourceAccount="{SECOND}" '
                           'status="READY"/><source source="STORED_MUSIC" sourceAccount="offline/0" '
                           'status="UNAVAILABLE"/></sources>')
ALBUM = FOLDER.replace("Test folder", "Test album").replace(">dir<", ">album<")
MARKER = "<item><type>playall</type><name>Play All</name></item>"


def test_choose_an_opaque_library_and_never_switch_accounts_on_failure(radio):
    radio.gets["/sources"] = MULTIPLE
    response = call(radio)
    assert response.status_code == 200 and SECOND not in response.text and "offline" not in response.text
    choices = response.json()
    assert choices["kind"] == "libraries" and choices["library_key"] is None
    first, second = choices["library_keys"]
    assert first != second and re.fullmatch(r"[a-f0-9]{64}", second)
    assert call(radio, start=2).status_code == 409
    assert call(radio, library_key="0" * 64).status_code == 409
    assert call(radio, library_key=ACCOUNT).status_code == 422
    assert not radio.posts
    radio.replies = [page().replace(ACCOUNT, SECOND), page()]
    result = call(radio, library_key=second)
    assert result.status_code == 200 and SECOND not in result.text
    assert result.json()["library_key"] == second and radio.posts[-1][1].get("sourceAccount") == SECOND
    key = result.json()["items"][0]["folder_key"]
    assert call(radio, library_key=first, path=[{"key": key, "start": 1}]).status_code == 409
    radio.gets["/sources"] = SOURCES
    assert call(radio, library_key=second).json()["detail"]["code"] == "LIBRARY_CHANGED"
    assert len(radio.posts) == 2


def test_library_change_while_waiting_discards_catalog(radio):
    radio.replies = [page(TRACK)]
    radio.after_post = lambda: radio.gets.update({"/sources": MULTIPLE})
    result = call(radio)
    assert result.status_code == 409 and "Track" not in result.text
    assert len(radio.posts) == 1


def test_account_echoes_are_not_exported_as_labels(radio):
    radio.gets["/sources"] = MULTIPLE
    key = call(radio).json()["library_keys"][0]
    spoofed = TRACK.replace("Track &amp; Song", ACCOUNT.upper()).replace(">Artist<", f">{SECOND}<")
    radio.replies = [page(spoofed.replace(">Album<", f">{ACCOUNT}<"))]
    result = call(radio, library_key=key)
    assert result.status_code == 200 and SECOND not in result.text and ACCOUNT.upper() not in result.text
    item = result.json()["items"][0]
    assert item["name"] == "[…]" and not item["artist"] and not item["album"]


def test_album_search_is_replayed_and_pages_are_resolved_without_playback(radio):
    path = directory(radio)
    radio.gets["/supportedURLs"] = ROUTES.replace("</supportedURLs>", '<URL location="/playbackRequest"/></supportedURLs>')
    radio.replies = [page(), page(ALBUM, kind="search")]
    result = call(radio, path=path, filter="album", query="Test")
    key = result.json()["items"][0]["folder_key"]
    path.append({"start": 1, "key": key, "album_query": "Test"})
    radio.posts.clear()
    radio.replies = [page(), page(ALBUM, kind="search"), page(MARKER + TRACK, 3),
                     page(TRACK.replace("Track &amp; Song", "Next"), 3)]
    album = call(radio, path=path).json()
    assert album["kind"] == "album" and album["next_start"] is None
    assert album["album"] == {"play_all_reported": True, "track_count": 2, "local_block": None,
                              "native_playback_available": False}
    assert [item["name"] for item in album["items"]] == ["Play All", "Track & Song", "Next"]
    assert [route for route, _ in radio.posts] == ["/navigate", "/search", "/navigate", "/navigate"]
    assert radio.posts[1][1].findtext("searchTerm") == "Test"
    assert radio.posts[-1][1].findtext("item/type") == "album"
    assert radio.posts[-1][1].findtext("startItem") == "3"
    assert radio.calls[-1] == "/info"
    path[-1]["album_query"] = "Different"
    radio.replies = [page(), page(ALBUM, kind="search")]
    assert call(radio, path=path).json()["detail"]["code"] == "FOLDER_CHANGED"
    assert len(radio.posts) == 6


@pytest.mark.parametrize("replies,block", [
    ([page(TRACK + TRACK, 2)], "ambiguous"),
    ([page(TRACK.replace(">OK<", ">LICENSE_RESTRICTION<"))], "restricted"),
    ([page(MARKER)], "ambiguous"),
    ([page(TRACK, 101)], "incomplete"),
    ([page(TRACK, 6)] * 5, "incomplete"),
    ([page(TRACK, 3), page(TRACK, 4)], "FOLDER_CHANGED"),
    ([page(TRACK.replace("</item>", '<ContentItem sourceAccount="other/0"/></item>'))], "INVALID_CATALOG"),
])
def test_unsafe_albums_do_not_produce_a_queue(radio, replies, block):
    radio.replies = [page(ALBUM), page(ALBUM), *replies]
    key = call(radio).json()["items"][0]["folder_key"]
    result = call(radio, path=[{"start": 1, "key": key}])
    if block.isupper():
        assert result.status_code in {409, 502} and result.json()["detail"]["code"] == block
    else:
        assert result.json()["album"]["local_block"] == block
    assert len(radio.posts) == 2 + len(replies)
