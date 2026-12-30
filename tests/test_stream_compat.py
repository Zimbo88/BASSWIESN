import asyncio

import httpx
import pytest
from fastapi import HTTPException

from basswiesn.app.services.network_security import UrlValidation, pinned_http_target
from basswiesn.app.services.stream_compat import (
    ProtectedStreamTarget,
    analyze_stream_url,
    is_hls_stream,
    probe_stream_reachability,
    resolve_stream_url,
)


@pytest.mark.parametrize("suffix", ["flac", "OPUS?rate=64", "WMA#live"])
def test_blocked_radio_suffix_beats_path_hint_before_network_or_save(monkeypatch, suffix):
    from basswiesn.app.routers import stations_presets as router

    async def forbidden(*args, **kwargs):
        pytest.fail("No network resolution should be attempted for a blocked station")

    monkeypatch.setattr(router, "resolve_stream_url", forbidden)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(router.add_station({"stream_url": f"https://stream.example/mp3/live.{suffix}"}, db=None))
    assert exc.value.status_code == 400
    assert exc.value.detail["media"]["type"] == "unsupported"
    assert exc.value.detail["media"]["status"] == "blocked"


def test_hls_detection_by_url_path_and_mime_and_content():
    assert is_hls_stream("https://example.test/live.m3u8")
    assert is_hls_stream("https://example.test/hls/192/seglist")
    assert is_hls_stream("https://example.test/live", "application/vnd.apple.mpegurl")
    assert is_hls_stream("https://example.test/live", body_preview="#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1")


def test_direct_audio_scores_above_hls():
    assert analyze_stream_url("https://example.test/live.mp3").compatibility_score > analyze_stream_url("https://example.test/live.m3u8").compatibility_score
    assert analyze_stream_url("https://example.test/live.aac").compatibility_score > analyze_stream_url("https://example.test/hls/192/seglist.m3u8").compatibility_score


def test_high_bitrate_aac_is_warned_but_not_blocked():
    restricted = analyze_stream_url("https://example.test/live/aac/256")
    high = analyze_stream_url("https://example.test/live/aac/320")
    mp3_high = analyze_stream_url("https://example.test/live/mp3/320")

    assert restricted.stream_format == "aac"
    assert restricted.compatibility_score < analyze_stream_url("https://example.test/live/aac/128").compatibility_score
    assert "hohe AAC-Bitrate" in restricted.compatibility_warning
    assert high.compatibility_score < restricted.compatibility_score
    assert "AAC 320 kbps" in high.compatibility_warning
    assert mp3_high.stream_format == "mp3"
    assert mp3_high.is_direct_audio is True
    assert "Hohe Bitrate" in mp3_high.compatibility_warning


def test_dispatcher_path_segments_are_detected_as_direct_audio():
    mp3 = analyze_stream_url("https://dispatcher.rndfnk.com/br/br1/obb/mp3/mid")
    aac = analyze_stream_url("https://dispatcher.example/radio/aac/high")
    ogg = analyze_stream_url("https://dispatcher.example/radio/ogg/high")

    assert mp3.stream_format == "mp3"
    assert mp3.compatibility_score == 100
    assert mp3.is_direct_audio is True
    assert aac.stream_format == "aac"
    assert ogg.stream_format == "ogg"


def _simulated_station(monkeypatch, headers, blocks, *, status=200):
    observed = []
    real = httpx.AsyncClient

    class Station(httpx.AsyncByteStream):
        async def __aiter__(self):
            for block in blocks:
                observed.append("read")
                yield block
            observed.append("overread")
            raise AssertionError("a live station never reaches EOF")

        async def aclose(self):
            observed.append("close")

    def open_station(request):
        observed.append(request.url.host)
        return httpx.Response(status, headers=headers, stream=Station())

    monkeypatch.setattr("basswiesn.app.services.network_security.socket.getaddrinfo",
                        lambda *_a, **_kw: [(2, 1, 6, "", ("93.184.216.34", 0))])
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(open_station), **kw))
    return observed


def test_live_station_ignoring_range_never_needs_eof(monkeypatch):
    observed = _simulated_station(monkeypatch, {"Content-Type": "audio/mpeg"}, [b"m" * 8192])
    result = asyncio.run(resolve_stream_url("https://example.test/live"))
    assert result.stream_format == "mp3"
    assert "overread" not in observed and observed[-1] == "close"


def test_playlist_ignoring_range_must_not_select_a_truncated_url(monkeypatch):
    observed = _simulated_station(monkeypatch, {"Content-Type": "audio/x-mpegurl"},
                                  [b"\xef\xbb\xbf#EXTM3U\r", b"\n../live.aac\nhttps://cdn.example/" + b"x"*5000])
    result = asyncio.run(resolve_stream_url("https://example.test/dir/channel.m3u"))
    assert result.stream_url_resolved == "https://example.test/live.aac"
    assert observed == ["93.184.216.34", "read", "read", "close"]


@pytest.mark.parametrize("status", [404, 503])
def test_error_page_is_not_a_station(monkeypatch, status):
    observed = _simulated_station(monkeypatch, {"Content-Type": "audio/mpeg"}, [b"error"], status=status)
    result = asyncio.run(resolve_stream_url("https://example.test/list.pls"))
    assert not result.is_direct_audio
    assert observed == ["93.184.216.34", "close"]


def _playlist_response(monkeypatch, content, mime, *, status=200, **headers):
    class Playlist(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield content

    def serve(_request):
        return httpx.Response(status, headers={"content-type": mime, **headers}, stream=Playlist())

    real = httpx.AsyncClient
    monkeypatch.setattr("basswiesn.app.services.network_security.socket.getaddrinfo",
                        lambda *_a, **_kw: [(2, 1, 6, "", ("93.184.216.34", 0))])
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(serve), **kw))


def test_m3u_playlist_resolves_to_mp3(monkeypatch):
    _playlist_response(monkeypatch, b"#EXTM3U\nhttp://cdn.example/live.mp3\n", "audio/x-mpegurl")
    result = asyncio.run(resolve_stream_url("http://example.test/list.m3u"))

    assert result.stream_url_resolved == "http://cdn.example/live.mp3"
    assert result.stream_format == "mp3"


def test_playlist_prefers_eligible_address_over_explicitly_blocked_file(monkeypatch):
    _playlist_response(monkeypatch, b"#EXTM3U\nhttps://cdn.example/live.flac\nhttps://cdn.example/live\n",
                       "audio/x-mpegurl")
    result = asyncio.run(resolve_stream_url("https://example.test/list.m3u"))
    assert result.stream_url_resolved == "https://cdn.example/live"


def test_only_blocked_playlist_destination_is_not_saved_or_exposed(monkeypatch):
    from basswiesn.app.routers import stations_presets as router
    _playlist_response(monkeypatch, b"[playlist]\nFile1=https://cdn.example/live.opus?token=PRIVATE\n",
                       "audio/x-scpls")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(router.add_station({"stream_url":"https://example.test/radio.pls"}, db=None))
    assert exc.value.status_code == 400
    assert exc.value.detail["media"]["status"] == "blocked"
    assert "PRIVATE" not in str(exc.value.detail)


def test_pls_playlist_resolves_to_aac(monkeypatch):
    _playlist_response(monkeypatch, b"[playlist]\nFile1=http://cdn.example/live.aac\n", "audio/x-scpls")
    result = asyncio.run(resolve_stream_url("http://example.test/list.pls"))

    assert result.stream_url_resolved == "http://cdn.example/live.aac"
    assert result.stream_format == "aac"


def test_playlist_candidates_need_valid_dns_and_protected_entries_stop_selection(monkeypatch):
    protected = False

    def lookup(host, *_args, **_kw):
        if host == "unresolved.example":
            raise OSError("no address")
        ip = "192.168.50.25" if protected and host == "protected.example" else "93.184.216.34"
        return [(2, 1, 6, "", (ip, 0))]

    _playlist_response(monkeypatch, b"#EXTM3U\nhttps://unresolved.example/dead.mp3\n"
                       b"https://valid.example/music.aac\nhttps://protected.example/stream\n",
                       "audio/x-mpegurl")
    monkeypatch.setattr("basswiesn.app.services.network_security.socket.getaddrinfo", lookup)
    source = "https://example.test/playlist.m3u"
    result = asyncio.run(resolve_stream_url(source))
    assert result.stream_url_resolved == "https://valid.example/music.aac"
    protected = True
    with pytest.raises(ProtectedStreamTarget):
        asyncio.run(resolve_stream_url(source))


def test_range_requires_a_complete_entry(monkeypatch):
    source = "https://example.test/list.m3u"
    content = b"#EXTM3U\nhttps://cdn.example/radio.mp3"
    size = len(content)
    for offset, total in ((0, size), (0, size + 8), (1, size + 1), (0, "*")):
        with monkeypatch.context() as context:
            _playlist_response(context, content, "audio/x-mpegurl", status=206,
                               **{"content-range": f"bytes {offset}-{size - 1 + offset}/{total}"})
            result = asyncio.run(resolve_stream_url(source))
            expected = "https://cdn.example/radio.mp3" if total == size else source
            assert result.stream_url_resolved == expected


def test_playlist_does_not_choose_segments_or_unrelated_pls_fields(monkeypatch):
    with monkeypatch.context() as context:
        _playlist_response(context, b"\xef\xbb\xbf#EXTM3U\n#EXT-X-TARGETDURATION:5\nsegment.aac\n", "audio/x-mpegurl")
        result = asyncio.run(resolve_stream_url("http://example.test/live.m3u"))
        assert result.is_hls and not result.is_direct_audio
    with monkeypatch.context() as context:
        _playlist_response(context, b"[playlist]\nFilename=wrong.mp3\n File2 = real.aac", "audio/x-scpls")
        result = asyncio.run(resolve_stream_url("http://example.test/live.pls"))
        assert result.stream_url_resolved == "http://example.test/real.aac"


def test_resolver_timeout_does_not_crash(monkeypatch):
    class Client:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, *args, **kwargs):
            raise TimeoutError("slow")

    monkeypatch.setattr("basswiesn.app.services.stream_compat.httpx.AsyncClient", Client)
    result = asyncio.run(resolve_stream_url("http://example.test/live.mp3"))

    assert result.stream_url_resolved == "http://example.test/live.mp3"
    assert result.stream_format == "mp3"


def test_pinned_target_prefers_validated_ipv4_but_supports_ipv6_only():
    dual = UrlValidation(
        True,
        "ok",
        hostname="radio.example",
        addresses=("2001:db8::42", "93.184.216.34"),
        scheme="https",
        port=443,
    )
    ipv6 = UrlValidation(
        True,
        "ok",
        hostname="radio.example",
        addresses=("2001:db8::42",),
        scheme="https",
        port=443,
    )

    dual_url, dual_headers, _extensions = pinned_http_target(
        "https://radio.example/live.mp3", dual
    )
    ipv6_url, _, _ = pinned_http_target(
        "https://radio.example/live.mp3", ipv6
    )

    assert dual_url == "https://93.184.216.34/live.mp3"
    assert dual_headers["Host"] == "radio.example"
    assert ipv6_url == "https://[2001:db8::42]/live.mp3"


def test_explicit_stream_probe_reports_direct_audio(monkeypatch):
    monkeypatch.setattr(
        "basswiesn.app.services.stream_compat._validate_stream_target",
        lambda _url: UrlValidation(
            True,
            "ok",
            hostname="radio.example",
            addresses=("93.184.216.34",),
            scheme="http",
            port=80,
        ),
    )

    class Response:
        status_code = 206
        headers = {"content-type": "audio/mpeg"}
        content = b"ID3"
        text = "ID3"
        async def aiter_bytes(self):
            yield self.content

    class StreamContext:
        async def __aenter__(self):
            return Response()
        async def __aexit__(self, *args):
            return False

    class Client:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        def stream(self, *args, **kwargs):
            return StreamContext()

    monkeypatch.setattr(
        "basswiesn.app.services.stream_compat.httpx.AsyncClient", Client
    )
    result = asyncio.run(
        probe_stream_reachability("http://radio.example/live.mp3")
    )

    assert result["status"] == "VALID"
    assert result["reachable"] is True
    assert result["codec"] == "mp3"


def test_explicit_stream_probe_stops_after_first_chunk_when_range_is_ignored(monkeypatch):
    monkeypatch.setattr(
        "basswiesn.app.services.stream_compat._validate_stream_target",
        lambda _url: UrlValidation(True, "ok", hostname="radio.example", addresses=("93.184.216.34",), scheme="http", port=80),
    )
    chunks_requested = []

    class Response:
        status_code = 200
        headers = {"content-type": "audio/mpeg"}
        async def aiter_bytes(self):
            chunks_requested.append(1)
            yield b"ID3" + (b"x" * 8192)
            raise AssertionError("the checker must close an endless stream after the preview")

    class StreamContext:
        async def __aenter__(self):
            return Response()
        async def __aexit__(self, *args):
            return False

    class Client:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        def stream(self, *args, **kwargs): return StreamContext()

    monkeypatch.setattr("basswiesn.app.services.stream_compat.httpx.AsyncClient", Client)
    result = asyncio.run(probe_stream_reachability("http://radio.example/live.mp3"))

    assert result["status"] == "VALID"
    assert chunks_requested == [1]


def test_explicit_stream_probe_blocks_protected_target_before_transport(monkeypatch):
    def protected(_url):
        raise ProtectedStreamTarget("stream URL resolves to a protected device")

    class ForbiddenClient:
        def __init__(self, *args, **kwargs):
            raise AssertionError("protected stream must be blocked before HTTP")

    monkeypatch.setattr(
        "basswiesn.app.services.stream_compat._validate_stream_target", protected
    )
    monkeypatch.setattr(
        "basswiesn.app.services.stream_compat.httpx.AsyncClient", ForbiddenClient
    )
    result = asyncio.run(
        probe_stream_reachability("http://protected.example/live.mp3")
    )

    assert result["status"] == "BROKEN"
    assert result["reachable"] is False
    assert result["protected"] is True
import pytest as _pytest_marker
pytestmark = _pytest_marker.mark.unit


def test_public_only_probe_never_follows_redirect_into_lan(monkeypatch):
    from basswiesn.app.services import stream_compat as module
    validated, opened = [], []
    def validation(url, **kwargs):
        assert kwargs == {"public_only": True}
        validated.append(url)
        return UrlValidation(not url.startswith("http://192."), "blocked" if url.startswith("http://192.") else "ok",
                             hostname="radio.example", addresses=("93.184.216.34",), scheme="http", port=80)
    monkeypatch.setattr(module, "validate_outbound_http_url", validation)

    class Response:
        status_code = 302
        headers = {"location": "http://192.0.2.42/private"}
    class Context:
        async def __aenter__(self): return Response()
        async def __aexit__(self, *args): pass
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def stream(self, method, url, **kwargs):
            opened.append(url)
            return Context()
    monkeypatch.setattr(module.httpx, "AsyncClient", Client)
    result = asyncio.run(module.probe_stream_reachability("http://radio.example/live.mp3", public_only=True))
    assert result["status"] == "BROKEN"
    assert len(opened) == 1
    assert validated[-1] == "http://192.0.2.42/private"
