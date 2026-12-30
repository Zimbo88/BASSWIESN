"""ContentDirectory wire variants; mock HTTP only, no discovery or real devices."""
from __future__ import annotations

import asyncio
from html import escape
from xml.etree import ElementTree as ET

import httpx
import pytest

from basswiesn.app.services import dlna_library as dlna
from test_dlna_library_300 import connect, fixture as fixture, web as web

pytestmark = pytest.mark.unit

ORIGIN = "http://192.0.2.48:8200"
ROOT = ORIGIN + "/devices/root.xml"
SERVICE = "urn:schemas-upnp-org:service:ContentDirectory:3"
SERVER = dlna.Server(ROOT, "uuid:example", "Library", SERVICE, ORIGIN + "/ctl")


def _description(base: str, control: str = "ctl") -> bytes:
    return f"""<root xmlns="{dlna.DEVICE}"><URLBase>{escape(base)}</URLBase>
      <device><deviceType>urn:schemas-upnp-org:device:MediaServer:3</deviceType>
        <UDN>{SERVER.udn}</UDN><friendlyName>Library</friendlyName>
        <serviceList><service><serviceType>{SERVICE}</serviceType>
          <controlURL>{escape(control)}</controlURL></service></serviceList>
      </device></root>""".encode()


def _track(resources: str = "", *, extra: str = "", identity: str = "1") -> str:
    return f"""<item id="{escape(identity)}" parentID="music">
        <dc:title>Frühling &amp; Herbst</dc:title>{extra}{resources}</item>"""


def _page(*entries: str, total: int = 1, namespaced: bool = False) -> bytes:
    didl = (f'<DIDL-Lite xmlns="{dlna.DIDL}" xmlns:dc="{dlna.DC}" xmlns:upnp="{dlna.UPNP}">'
            + "".join(entries) + "</DIDL-Lite>")
    tag = "BrowseResponse" if namespaced else "u:BrowseResponse"
    namespace = "xmlns" if namespaced else "xmlns:u"
    return f"""<s:Envelope xmlns:s="{dlna.SOAP}"><s:Body><{tag} {namespace}="{SERVICE}">
         <Result><![CDATA[{didl}]]></Result><NumberReturned>{len(entries)}</NumberReturned>
         <TotalMatches>{total}</TotalMatches><UpdateID>4294967295</UpdateID>
         </{tag}></s:Body></s:Envelope>""".encode()


def test_default_action_namespace_short_pages_and_metadata_resolution() -> None:
    """NAS page caps can be lower than RequestedCount; continue by NumberReturned."""
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert str(request.url) == ROOT
            return httpx.Response(200, content=_description(ORIGIN + "/nas/"))
        assert str(request.url) == ORIGIN + "/nas/ctl"
        assert request.headers["soapaction"] == f'"{SERVICE}#Browse"'
        action = ET.fromstring(request.content).find(f"{{{dlna.SOAP}}}Body/{{{SERVICE}}}Browse")
        assert action is not None
        flag = action.findtext("BrowseFlag")
        start = action.findtext("StartingIndex")
        seen.append((flag, action.findtext("ObjectID"), start, action.findtext("RequestedCount")))
        direct = flag == "BrowseDirectChildren"
        track = _track('<res protocolInfo="http-get:*:audio/mpeg:*">item.mp3?q=2&amp;n=1</res>',
                       identity="2&3" if direct and start == "0" else "4&5",
                       extra="<upnp:albumArtURI>cover.jpg</upnp:albumArtURI>")
        return httpx.Response(200, content=_page(track, total=2 if direct else 1, namespaced=True))

    async def exercise() -> None:
        client = dlna.ContentDirectory(transport=httpx.MockTransport(handle))
        server = await client.connect(ROOT, expected_udn=SERVER.udn)
        first = await client.browse(server, "music")
        assert first["next_start"] == 1 and first["update_id"] == 2**32 - 1
        second = await client.browse(server, "music", start=first["next_start"])
        assert second["next_start"] is None
        item = second["items"][0]
        assert item["title"] == "Frühling & Herbst"
        assert item["artwork_url"] == ORIGIN + "/nas/cover.jpg"
        fresh = await client.browse(server, item["id"], count=1, metadata=True)
        assert dlna.playable_resource(fresh["items"][0])["url"] == ORIGIN + "/nas/item.mp3?q=2&n=1"

    asyncio.run(exercise())
    assert seen == [
        ("BrowseDirectChildren", "music", "0", "50"),
        ("BrowseDirectChildren", "music", "1", "50"),
        ("BrowseMetadata", "4&5", "0", "1"),
    ]


@pytest.mark.parametrize("bad_ref", ["", " ", "http://[invalid", "http://192.0.2.49/file"])
def test_invalid_resource_is_neither_importable_nor_fatal_to_alternatives(bad_ref: str) -> None:
    broken = f'<res protocolInfo="http-get:*:audio/mpeg:*">{bad_ref}</res>'
    aac = '<res protocolInfo="http-get:*:audio/aac:*">/fallback.aac</res>'
    page = _page(_track(broken), _track(broken + aac, identity="2"), total=2)
    unavailable, fallback = dlna.browse_response(page, SERVER, 0, 2)["items"]
    assert unavailable["resources"] == [] and not unavailable["importable"]
    assert dlna.playable_resource(fallback)["url"] == ORIGIN + "/fallback.aac"


def test_mixed_resources_and_creator_fallback() -> None:
    creators = "<dc:creator>Änne</dc:creator><dc:creator>Guest</dc:creator>"
    alternatives = (
        '<res protocolInfo="rtsp-rtp-udp:*:audio/mpeg:*">/no.mp3</res>'
        '<res protocolInfo="http-get:*:audio/flac:*">/original.flac</res>'
        '<res protocolInfo="http-get:*:audio/aac:*">/also.aac</res>'
        '<res protocolInfo="HTTP-GET:*:Audio/MPEG ;rate=44100:DLNA.ORG_PN=MP3" '
        'duration="0:02:13.12">/song.mp3</res>'
    )
    page = _page(_track(alternatives, extra=creators),
                 _track(extra=creators + "<upnp:artist>Band</upnp:artist>", identity="2"), total=2)
    first, second = dlna.browse_response(page, SERVER, 0, 2)["items"]
    assert first["artist"] == "Änne, Guest" and second["artist"] == "Band"
    assert dlna.playable_resource(first) == {
        "url": ORIGIN + "/song.mp3", "mime": "audio/mpeg", "format": "mp3", "duration": "0:02:13.12",
    }


@pytest.mark.parametrize("entry", [
    '<container id="1">{}</container>',
    '<item id="1"><upnp:class>object.item.videoItem.movie</upnp:class>{}</item>',
])
def test_non_audio_objects_cannot_be_selected_as_tracks(entry: str) -> None:
    page = _page(entry.format('<res protocolInfo="http-get:*:audio/mpeg:*">/preview.mp3</res>'))
    item = dlna.browse_response(page, SERVER, 0, 1)["items"][0]
    assert not item["importable"]
    with pytest.raises(dlna.DlnaError, match="UNSUPPORTED_FORMAT"):
        dlna.playable_resource(item)


@pytest.mark.parametrize(("old", "new", "code"), [
    ("</s:Body>", "<s:Fault><faultstring>private</faultstring></s:Fault></s:Body>", "SOAP_FAULT"),
    ("</s:Body>", "</s:Body><s:Body/>", "INVALID_RESPONSE"),
    ("</u:BrowseResponse>", "<u:UpdateID>0</u:UpdateID></u:BrowseResponse>", "INVALID_RESPONSE"),
    ("</UpdateID>", "<more>0</more></UpdateID>", "INVALID_RESPONSE"),
    ("4294967295", "4294967296", "INVALID_RESPONSE"),
    ("<TotalMatches>1", "<TotalMatches>-1", "INVALID_RESPONSE"),
])
def test_ambiguous_fault_or_counters_do_not_look_like_a_success(old: str, new: str, code: str) -> None:
    raw = _page(_track()).replace(old.encode(), new.encode())
    with pytest.raises(dlna.DlnaError, match=f"^{code}$"):
        dlna.browse_response(raw, SERVER, 0, 1)


@pytest.mark.parametrize(("base", "control"), [
    ("http://[invalid", "/ctl"),
    (ORIGIN + "/", "http://[invalid"),
])
def test_invalid_server_references_use_only_fixed_error_codes(base: str, control: str) -> None:
    with pytest.raises(dlna.DlnaError, match="^INVALID_ENDPOINT$"):
        dlna.description(_description(base, control), ROOT)


def test_back_to_first_page_honours_update_id_even_if_zero(web, fixture, monkeypatch) -> None:
    path = f"/api/dlna/servers/{connect(web)}/browse"
    original = fixture.soap
    monkeypatch.setattr(fixture, "soap", lambda *args: original(*args).replace(b"<UpdateID>7", b"<UpdateID>0"))
    request = {"object_id": "music", "start": 0, "expected_update_id": 0}
    assert web.post(path, json=request).json()["update_id"] == 0
    monkeypatch.setattr(fixture, "soap", original)
    response = web.post(path, json=request)
    assert response.status_code == 409 and response.json()["detail"]["code"] == "ITEM_CHANGED"
    assert not any(url.endswith("mp3") for _, url in fixture.calls)


@pytest.mark.parametrize(("payload", "status", "code"), [
    (None, 500, "HTTP_ERROR"),
    (b"<Browse/>", 500, "SOAP_FAULT"),
    (b"<Browse/>", 503, "HTTP_ERROR"),
    (b"<Browse/>", 302, "HTTP_ERROR"),
])
def test_http_faults_are_not_description_soap_faults(payload: bytes | None, status: int, code: str) -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(status, content=b"internal details", headers={"location": ORIGIN + "/other"})

    client = dlna.ContentDirectory(transport=httpx.MockTransport(handle))
    with pytest.raises(dlna.DlnaError, match=f"^{code}$"):
        asyncio.run(client.exchange(ROOT, body=payload, service_type=SERVICE))
    assert calls == ["POST" if payload else "GET"]
