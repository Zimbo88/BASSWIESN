"""Exercise the actual HTTP request and policy with in-memory streams only."""
import asyncio
from contextlib import aclosing
from unittest.mock import patch

import httpx
import pytest

from basswiesn.app import db
from basswiesn.app.models import Device, Setting
from basswiesn.app.services.media_public import PublicStation, StationError

pytestmark = [pytest.mark.integration, pytest.mark.release]
IP = "93.184.216.34"
URL = "https://music.example.org/live"


class Peer:
    def __init__(self, value=(IP, 443)):
        self.value = value

    def get_extra_info(self, key):
        assert key == "server_addr"
        return self.value


class Body(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    async def aclose(self):
        self.closed = True


def response(mime, *parts, status=200, peer=(IP, 443), **headers):
    return httpx.Response(
        status, stream=Body(*parts), headers={"Content-Type": mime, **headers},
        extensions={"network_stream": Peer(peer)},
    )


class Sender:
    def __init__(self, *replies, answers=None, url=URL):
        self.requests = []
        self.pending = iter(replies)
        self.answers = None if answers is None else iter(answers)
        self.reader = PublicStation(url, resolver=self.resolve, transport=httpx.MockTransport(self.send))

    async def resolve(self, host, port):
        assert host == "music.example.org" and port == 443
        return (IP,) if self.answers is None else next(self.answers)

    async def send(self, request):
        self.requests.append(request)
        assert request.method == "GET"
        assert request.url.host == IP
        assert request.headers["Host"] == "music.example.org"
        assert request.extensions["sni_hostname"] == "music.example.org"
        assert "Cookie" not in request.headers and "Authorization" not in request.headers
        assert request.headers["Accept-Encoding"] == "identity"
        assert request.headers["Icy-MetaData"] == "0"
        return next(self.pending)


@pytest.mark.parametrize("url", [
    "https://localhost/radio", "http://music.example.org/live", "https://music.local/a",
    "https://music.example.org:8090/a", URL + "?key=private", URL + "#fragment",
    "https://name:password@music.example.org/a", "https://127.0.0.1/a", URL + "/../escape",
    "https://music.example.org//example.org/a", URL + "/%20", URL + "\n", "https://[::1]",
])
def test_unapproved_url_is_rejected_before_io(url):
    with pytest.raises(StationError, match="URL_REJECTED"):
        PublicStation(url)


def test_same_origin_redirect_pins_final_directory_and_rechecks_dns():
    first = response("text/plain", status=302, location="/new/index.m3u8", **{"Set-Cookie": "auth=no"})
    second = response("application/vnd.apple.mpegurl; charset=utf-8", b"#EXT", b"M3U")
    third = response("video/mp2t", b"part", **{"Content-Length": "4"})
    source = Sender(first, second, third, answers=[(IP,), (IP,), (IP,), (IP, "10.0.0.1")])

    async def session():
        async with aclosing(source.reader):
            assert await source.reader.window() == b"#EXTM3U"
            for name in ("../part.ts", "//other.org/part.ts", "/part.ts", "part.ts?key", "part.aac"):
                with pytest.raises(StationError, match="SEGMENT_REJECTED"):
                    await source.reader.segment(name)
            assert await source.reader.segment("part.ts") == b"part"
            with pytest.raises(StationError, match="TARGET_REJECTED"):
                await source.reader.window()

    asyncio.run(session())
    assert [r.url.path for r in source.requests] == ["/live", "/new/index.m3u8", "/new/part.ts"]
    assert all(r.stream.closed for r in (first, second, third))


@pytest.mark.parametrize("target", [
    "https://other.example.org/song", "http://music.example.org/a", "//127.0.0.1/path",
    "/path?secret=hidden", "https://music.example.org@evil.example.org/a",
])
def test_redirect_only_within_original_https_origin(target):
    redirect = response("text/html", status=307, location=target)
    source = Sender(redirect)
    with pytest.raises(StationError) as error:
        asyncio.run(source.reader.window())
    assert redirect.stream.closed and len(source.requests) == 1
    assert "hidden" not in str(error.value)


def test_no_redirect_loop_or_directory_change_after_establishment():
    one = Sender(*(response("text/html", status=301, location="/x") for _ in range(4)))
    with pytest.raises(StationError, match="REDIRECT_REJECTED"):
        asyncio.run(one.reader.window())
    assert len(one.requests) == 4
    for purpose in ("manifest", "segment"):
        two = Sender(response("application/x-mpegurl", b"x"), response("text/html", status=302, location="/b"))
        asyncio.run(two.reader.window())
        with pytest.raises(StationError, match="REDIRECT_REJECTED"):
            asyncio.run(two.reader.window() if purpose == "manifest" else two.reader.segment("x.ts"))
        assert len(two.requests) == 2


@pytest.mark.parametrize("peer", [None, (), (IP, 8443), ("127.0.0.1", 443), ("93.184.216.35", 443)])
def test_wrong_or_missing_socket_peer_is_terminal(peer):
    bad = response("audio/mpegurl", b"never", peer=peer)
    source = Sender(bad)
    with pytest.raises(StationError, match="PEER_REJECTED"):
        asyncio.run(source.reader.window())
    assert bad.stream.closed and source.reader.received == 0


@pytest.mark.parametrize("failure", ["inventory", "policy", "known-radio", "blocked"])
def test_failed_or_changed_policy_never_constructs_default_transport(failure, monkeypatch):
    sender = Sender()
    source = PublicStation(URL, resolver=sender.resolve)
    if failure == "known-radio":
        with db.SessionLocal() as session:
            session.add(Device(device_id="EXAMPLE", name="Example", ip_address=IP))
            session.commit()
    elif failure == "blocked":
        monkeypatch.setenv("PROTECTED_DEVICE_IPS", IP)
        from basswiesn.app.config import get_settings
        get_settings.cache_clear()
    else:
        def fail(*args):
            raise OSError("private")
        name = "media_public._inventory" if failure == "inventory" else "providers.transport.first_protected_ip"
        monkeypatch.setattr("basswiesn.app.services." + name, fail)
        source = PublicStation(URL, resolver=sender.resolve)
    with patch.object(httpx, "AsyncHTTPTransport") as constructor:
        with pytest.raises(StationError, match="TARGET_REJECTED"):
            asyncio.run(source.window())
        constructor.assert_not_called()


@pytest.mark.parametrize("reply,code", [
    (response("text/html", b"error"), "RESPONSE_REJECTED"),
    (response("audio/mpegurl", b"error", status=404), "RESPONSE_REJECTED"),
    (response("audio/mpegurl", b"x", **{"Content-Encoding": "gzip"}), "RESPONSE_REJECTED"),
    (response("audio/mpegurl", b"x", **{"Content-Length": "5"}), "INCOMPLETE_BODY"),
    (response("audio/mpegurl", b"x", **{"Content-Length": "65537"}), "BODY_LIMIT"),
    (response("audio/mpegurl", b"x" * 65536, b"y"), "BODY_LIMIT"),
    (response("audio/mpegurl", b"x", httpx.ReadError("hidden")), "CONNECTION_FAILED"),
])
def test_bounded_and_sanitized_returns(reply, code):
    source = Sender(reply)
    with pytest.raises(StationError) as error:
        asyncio.run(source.reader.window())
    assert str(error.value) == code and reply.stream.closed


def test_direct_audio_early_exit_closes_without_reading_tail():
    reply = response("audio/mpeg", b"x" * 70000, AssertionError("unnecessary read"))
    source = Sender(reply)

    async def session():
        async with aclosing(source.reader), aclosing(source.reader.direct("mp3")) as blocks:
            assert len(await anext(blocks)) == 65536

    asyncio.run(session())
    assert reply.stream.closed and source.reader.requests == 1


def test_strict_offline_policy_precedes_dns_and_is_rechecked_before_segments():
    with db.SessionLocal() as catalog:
        catalog.add(Setting(key="offline_mode", value="strict"))
        catalog.commit()
        sender = Sender(response("audio/mpegurl", b"list"), answers=[(IP,)])
        with pytest.raises(StationError, match="OFFLINE_POLICY"):
            asyncio.run(sender.reader.window())
        assert not sender.requests
        allowed = Setting(key="offline_allowed_stream_hosts", value="music.example.org")
        catalog.add(allowed)
        catalog.commit()
        assert asyncio.run(sender.reader.window()) == b"list"
        allowed.value = "other.example.org"
        catalog.commit()
        with pytest.raises(StationError, match="OFFLINE_POLICY"):
            asyncio.run(sender.reader.segment("one.ts"))
        assert len(sender.requests) == 1


@pytest.mark.parametrize("change", ["revoke", "close"])
def test_cancelled_or_revoked_while_resolution_is_pending_never_dispatches(change):
    sender = Sender(response("audio/mpegurl", b"list"))

    async def resolve(host, port):
        if change == "revoke":
            with db.SessionLocal() as catalog:
                catalog.add(Setting(key="offline_mode", value="strict"))
                catalog.commit()
        else:
            await reader.aclose()
        return (IP,)

    reader = PublicStation(URL, resolver=resolve, transport=httpx.MockTransport(sender.send))
    code = "OFFLINE_POLICY" if change == "revoke" else "ORIGIN_REJECTED"
    with patch("httpx.AsyncHTTPTransport", side_effect=AssertionError("reopened")), pytest.raises(StationError, match=code):
        asyncio.run(reader.window())
    assert not sender.requests and reader.requests == 0


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectTimeout, TimeoutError])
def test_header_timeout_is_retryable_only_before_the_window_is_exposed(error):
    from basswiesn.app.services.media_window_stream import RollingWindowStream
    from basswiesn.app.services.media_windows import WindowError

    calls = []
    async def send(request):
        calls.append(request)
        if len(calls) == 1:
            raise error("do not expose")
        return response("audio/mpegurl", b"broken")
    async def delay(seconds):
        assert seconds == 0.5
    async def run():
        reader = PublicStation(URL, resolver=Sender().resolve, transport=httpx.MockTransport(send))
        windows = RollingWindowStream(reader.window, reader.segment, sleep=delay)
        async with aclosing(reader), aclosing(windows.packets()) as packets:
            with pytest.raises(WindowError, match="WINDOW_INVALID"):
                await anext(packets)
        assert windows.retries == 1 and len(calls) == 2
    asyncio.run(run())


def test_tiny_segments_and_redirects_have_a_request_budget_before_dns(monkeypatch):
    monkeypatch.setattr("basswiesn.app.services.media_public._REQUESTS_PER_SECOND", 0)
    sender = Sender(response("text/plain", status=302, location="/station"),
                    response("audio/mpegurl", b"x"),
                    *(response("video/mp2t", b"tiny") for _ in range(14)), answers=[(IP,)] * 16)
    async def verify():
        async with aclosing(sender.reader):
            await sender.reader.window()
            for n in range(14):
                assert await sender.reader.segment(f"part{n}.ts") == b"tiny"
            with pytest.raises(StationError, match="REQUEST_RATE"):
                await sender.reader.segment("excess.ts")
        assert sender.reader.requests == 16 and sender.reader.failure == "REQUEST_RATE"
    asyncio.run(verify())
