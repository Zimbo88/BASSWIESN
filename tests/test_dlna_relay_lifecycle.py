"""Race, cancellation and wire-format regressions on the real DLNA routes."""
import asyncio
import json

import httpx
import pytest
from starlette.requests import Request
from starlette.requests import ClientDisconnect

from basswiesn.app import db as database
from basswiesn.app.models import Setting, Station
from basswiesn.app.routers import dlna
from basswiesn.app.services.dlna_library import ContentDirectory
from test_dlna_library_300 import connect, fixture as fixture, imported_path, web as web

pytestmark = pytest.mark.integration


def media_response(monkeypatch, fixture, respond):
    def handle(request):
        if request.url.path == "/audio.mp3":
            return respond(request)
        return fixture.handle(request)

    monkeypatch.setattr(dlna, "client_factory", lambda: ContentDirectory(transport=httpx.MockTransport(handle)))


@pytest.mark.parametrize("old", ["Example Track", "Example Artist", "Example Album"])
def test_rescan_must_not_play_a_different_song_after_import(web, fixture, monkeypatch, old):
    server, path = imported_path(web)
    original = fixture.didl
    fixture.resource += "?temporary=renewed"
    assert web.get(path).content == fixture.content
    fixture.calls.clear()
    monkeypatch.setattr(fixture, "didl", lambda *args: original(*args).replace(old, "Replacement"))
    assert web.get(path).status_code == 502
    assert not any(url == "/audio.mp3" for _, url in fixture.calls)
    # A new explicit selection opts in to the changed metadata.
    assert web.post(f"/api/dlna/servers/{server}/items",
                    json={"object_id": "song&1", "approve": True}).status_code == 200
    assert web.get(path).content == fixture.content


@pytest.mark.parametrize("action", ["forget", "disable"])
@pytest.mark.parametrize("operation", ["import", "relay"])
def test_authorization_changes_while_waiting_for_the_catalogue(web, fixture, monkeypatch, action, operation):
    server, path = imported_path(web) if operation == "relay" else (connect(web), None)
    handle = fixture.handle

    def change(request):
        if request.url.path == "/ctl/ContentDir":
            with database.SessionLocal() as db:
                if action == "forget":
                    dlna.forget(server, db)
                else:
                    dlna.settings(dlna.EnabledRequest(enabled=False), db)
        return handle(request)

    monkeypatch.setattr(fixture, "handle", change)
    response = (web.get(path) if path else web.post(f"/api/dlna/servers/{server}/items",
                                                    json={"object_id": "song&1", "approve": True}))
    assert response.status_code == (404 if action == "forget" else 409)
    assert ("GET", "/audio.mp3") not in fixture.calls
    with database.SessionLocal() as db:
        assert db.query(Station).count() == int(operation == "relay")
        if action == "forget":
            assert not any(row.key.startswith(dlna.ITEM_PREFIX) for row in db.query(Setting))
    assert dlna.relay_slots._value == 4


@pytest.mark.parametrize("value", ["bytes=8-5", "bytes=-5", "bytes=0-5,10-16", "", "bits=1-"])
def test_bad_seek_never_reaches_the_server(web, fixture, value):
    _, path = imported_path(web)
    fixture.calls.clear()
    assert web.get(path, headers={"Range": value}).status_code == 416
    assert fixture.calls == []


@pytest.mark.parametrize("head_status", [200, 405, 501])
def test_head_probe_is_empty_and_never_consumes_the_media(web, fixture, monkeypatch, head_status):
    _, path = imported_path(web)
    methods = []

    class NeverRead(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("HEAD must not download audio")
            yield b""

    def probe(request):
        methods.append(request.method)
        assert "cookie" not in request.headers
        status = head_status if request.method == "HEAD" else 200
        return httpx.Response(status, headers={"Content-Length": "1048576", "Content-Type": "audio/mpeg",
                                               "Set-Cookie": "probe=ignored",
                                               "Accept-Ranges": "bytes"}, stream=NeverRead())

    media_response(monkeypatch, fixture, probe)
    response = web.head(path)
    assert response.status_code == 200 and not response.content
    assert response.headers["Content-Length"] == "1048576"
    assert response.headers["Accept-Ranges"] == "bytes"
    assert methods == (["HEAD"] if head_status == 200 else ["HEAD", "GET"])
    assert dlna.relay_slots._value == 4


def test_out_of_bounds_seek_is_a_range_error_not_server_failure(web, fixture, monkeypatch):
    _, path = imported_path(web)
    media_response(monkeypatch, fixture, lambda req: httpx.Response(
        416, headers={"Content-Range": "bytes */25"}, content=b"upstream details"))
    response = web.get(path, headers={"Range": "bytes=25-"})
    assert response.status_code == 416 and response.headers["Content-Range"] == "bytes */25"
    assert b"upstream" not in response.content
    assert dlna.relay_slots._value == 4


@pytest.mark.parametrize("event", ["http.response.start", "http.response.body"])
def test_radio_disconnect_releases_slot_without_waiting_for_generator_gc(web, fixture, monkeypatch, event):
    server, path = imported_path(web)
    closed = []

    class Media(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"first"
            yield b"second"

        async def aclose(self):
            closed.append(True)

    media_response(monkeypatch, fixture, lambda req: httpx.Response(200, stream=Media()))

    async def disconnect():
        async def send(message):
            if message["type"] == event:
                raise BrokenPipeError

        async def receive():
            raise AssertionError("unexpected read")

        scope = {"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}
        with database.SessionLocal() as db:
            response = await dlna.audio(server, path.rsplit("/", 1)[1], Request(scope), db)
            with pytest.raises(ClientDisconnect):
                await response(scope, receive, send)
            assert closed and dlna.relay_slots._value == 4
            assert not db.in_transaction()

    asyncio.run(disconnect())


def test_legacy_import_uses_station_name_before_explicit_refresh(web, fixture, monkeypatch):
    server, path = imported_path(web)
    key = dlna.ITEM_PREFIX + server + ":" + path.rsplit("/", 1)[1]
    with database.SessionLocal() as db:
        entry = dlna.setting(db, key)
        entry.value = json.dumps({"object_id": "song&1", "format": "mp3"})
        db.commit()
    assert web.get(path).content == fixture.content
    before = fixture.didl
    monkeypatch.setattr(fixture, "didl", lambda *args: before(*args).replace("Example Artist", "New Artist"))
    assert web.get(path).status_code == 502
    assert web.post(f"/api/dlna/servers/{server}/items",
                    json={"object_id": "song&1", "approve": True}).status_code == 200
    assert web.get(path).content == fixture.content
    with database.SessionLocal() as db:
        assert "track_key" in json.loads(dlna.setting(db, key).value)
        assert db.query(Station).count() == 1


def test_new_mp3_transcode_does_not_displace_imported_aac(web, fixture, monkeypatch):
    fixture.mime = "audio/aac"
    _, path = imported_path(web)
    original = fixture.didl
    bonus = '<res protocolInfo="http-get:*:audio/mpeg:*">/converted.mp3</res>'
    monkeypatch.setattr(fixture, "didl", lambda *args: original(*args).replace("</item>", bonus + "</item>"))
    media_response(monkeypatch, fixture, lambda req: httpx.Response(
        200, headers={"Content-Type": "audio/aac"}, content=b"original aac bytes"))
    response = web.get(path)
    assert response.status_code == 200 and response.content == b"original aac bytes"
    assert response.headers["Content-Type"] == "audio/aac"


def test_real_server_adts_mime_and_empty_head_use_bounded_size_probe(web, fixture, monkeypatch):
    # Observed with a local Rygel 45 MediaExport service and a generated
    # stereo AAC/ADTS file. Its successful HEAD reports zero, unlike GET.
    fixture.mime = "audio/vnd.dlna.adts"
    original = fixture.didl
    monkeypatch.setattr(fixture, "didl", lambda *args: original(*args).replace(
        'adts:*"', 'adts:DLNA.ORG_PN=AAC_ADTS_320;DLNA.ORG_OP=01"'))
    _, path = imported_path(web)
    calls = []

    def adts(request):
        calls.append((request.method, request.headers.get("Range")))
        headers = {"Content-Type": fixture.mime}
        if request.method == "HEAD":
            return httpx.Response(200, headers={**headers, "Content-Length": "0"})
        if request.headers.get("Range") == "bytes=0-0":
            return httpx.Response(206, headers={**headers, "Content-Range": "bytes 0-0/2838"}, content=b"x")
        return httpx.Response(200, headers=headers, content=bytes(2838))

    media_response(monkeypatch, fixture, adts)
    result = web.head(path)
    assert result.status_code == 200 and result.headers["Content-Length"] == "2838"
    assert "Content-Range" not in result.headers and result.headers["Accept-Ranges"] == "bytes"
    assert calls == [("HEAD", None), ("GET", "bytes=0-0")]
    data = web.get(path)
    assert data.headers["Content-Type"] == "audio/aac" and data.content == bytes(2838)
    with database.SessionLocal() as db:
        station = db.query(Station).one()
        assert station.stream_mime == "audio/aac" and station.stream_format == "aac"


@pytest.mark.parametrize("op", ["01", "11"])
@pytest.mark.parametrize("partial", [False, True])
def test_byte_seek_server_must_deliver_the_whole_object(web, fixture, monkeypatch, op, partial):
    original = fixture.didl
    monkeypatch.setattr(fixture, "didl", lambda *args: original(*args).replace(
        'mpeg:*"', f'mpeg:DLNA.ORG_OP={op};DLNA.ORG_CI=0"'))
    _, path = imported_path(web)
    data = bytes(80988)

    def serve(request):
        if not request.headers.get("Range"):
            return httpx.Response(200, content=data[:65536])
        assert request.headers["Range"] == "bytes=0-"
        result = data[:65536] if partial else data
        interval = f"bytes 0-{len(result)-1}/{len(data)}"
        return httpx.Response(206, headers={"Content-Range": interval}, content=result)

    media_response(monkeypatch, fixture, serve)
    response = web.get(path)
    if partial:
        assert response.status_code == 502
    else:
        assert response.status_code == 200 and response.content == data
        assert "Content-Range" not in response.headers
        assert response.headers["Content-Length"] == str(len(data))


@pytest.mark.parametrize("failure", ["too_short", "too_long", "timeout"])
def test_interrupted_audio_is_not_a_clean_eof_and_next_player_can_start(web, fixture, monkeypatch, failure):
    server, path = imported_path(web)
    closed = []

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"1234"
            if failure == "timeout":
                raise httpx.ReadTimeout("stream interrupted")
            yield b"56789" if failure == "too_long" else b"56"

        async def aclose(self):
            closed.append(True)

    media_response(monkeypatch, fixture, lambda req: httpx.Response(
        200, headers={"Content-Length": "8"}, stream=Broken()))

    async def consume():
        events = []

        async def send(message):
            events.append(message)

        async def receive():
            raise AssertionError("unexpected read")

        scope = {"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}
        with database.SessionLocal() as db:
            response = await dlna.audio(server, path.rsplit("/", 1)[1], Request(scope), db)
            error = httpx.ReadTimeout if failure == "timeout" else dlna.DlnaError
            with pytest.raises(error):
                await response(scope, receive, send)
            assert events[-1]["more_body"] and events[1]["body"] == b"1234"
            assert all(event.get("body") != b"56789" for event in events)
            assert closed and dlna.relay_slots._value == 4
            assert not db.in_transaction()

    asyncio.run(consume())
    media_response(monkeypatch, fixture, lambda req: httpx.Response(200, content=fixture.content))
    assert web.get(path).content == fixture.content
