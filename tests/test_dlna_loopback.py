"""Run a synthetic NAS and the actual cloud listener on loopback TCP only."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import ipaddress
import socket

from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse
import httpx
import pytest
import uvicorn

from basswiesn.app import db as database, main
from basswiesn.app.models import Station
from basswiesn.app.routers import dlna
from basswiesn.app.services import dlna_library as library
from test_dlna_library_300 import MediaFixture, fixture as fixture, web as web

pytestmark = pytest.mark.integration


@asynccontextmanager
async def listener(app: FastAPI, host: str) -> AsyncIterator[str]:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as sock:
        sock.bind((host, 0))
        port = sock.getsockname()[1]
        options = uvicorn.Config(app, access_log=False, log_level="error", lifespan="off",
                                 proxy_headers=False, ws="none", timeout_graceful_shutdown=2)
        server = uvicorn.Server(options)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    if task.done():
                        task.result()
                        raise RuntimeError("local server did not start")
                    await asyncio.sleep(.01)
            yield f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=5)


class Nas:
    """Hold four listeners after the first packet; never contact another address."""

    def __init__(self, track: MediaFixture) -> None:
        self.track = track
        self.open = asyncio.Event()
        self.requests = 0
        self.app = FastAPI()
        self.app.add_api_route("/root.xml", self.describe)
        self.app.add_api_route("/ctl/ContentDir", self.browse, methods=["POST"])
        self.app.add_api_route("/audio", self.media, methods=["GET", "HEAD"])

    async def describe(self) -> Response:
        return Response(self.track.description(), media_type="text/xml")

    async def browse(self, request: Request) -> Response:
        body = await request.body()
        assert request.headers["soapaction"].endswith('#Browse"')
        assert b"<ObjectID>song&amp;1</ObjectID>" in body
        return Response(self.track.soap(), media_type="text/xml")

    async def media(self, request: Request) -> Response:
        data = self.track.content
        size = len(data)
        headers = {"Accept-Ranges": "bytes"}
        if request.method == "HEAD":
            headers["Content-Length"] = str(size)
            return Response(headers=headers, media_type=self.track.mime)
        if "range" in request.headers:
            start = int(request.headers["range"].split("=")[1].split("-")[0])
            if start >= size:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            headers["Content-Range"] = f"bytes {start}-{size - 1}/{size}"
            return Response(data[start:], status_code=206, headers=headers, media_type=self.track.mime)

        async def chunks() -> AsyncIterator[bytes]:
            self.requests += 1
            yield data[:3]
            await asyncio.wait_for(self.open.wait(), timeout=12)
            yield data[3:]

        return StreamingResponse(chunks(), headers=headers, media_type=self.track.mime)


async def exercise(cloud_url: str, path: str, nas: Nas) -> None:
    data = nas.track.content
    async with httpx.AsyncClient(base_url=cloud_url, trust_env=False, timeout=8) as clients:
        head = await clients.head(path)
        assert head.status_code == 200 and head.content == b""
        assert head.headers["Content-Length"] == str(len(data))
        assert head.headers["Accept-Ranges"] == "bytes"
        seek = await clients.get(path, headers={"Range": "bytes=17-"})
        assert seek.status_code == 206 and seek.content == data[17:]
        assert seek.headers["Content-Range"] == f"bytes 17-{len(data) - 1}/{len(data)}"
        beyond = await clients.get(path, headers={"Range": f"bytes={len(data)}-"})
        assert beyond.status_code == 416
        assert beyond.headers["Content-Range"] == f"bytes */{len(data)}"

        started = asyncio.Queue()

        async def listener_bytes() -> bytes:
            async with clients.stream("GET", path) as reply:
                assert reply.status_code == 200
                parts = reply.aiter_bytes()
                first = await anext(parts)
                await started.put(first)
                return first + b"".join([chunk async for chunk in parts])

        readers = [asyncio.create_task(listener_bytes()) for _ in range(4)]
        try:
            for _ in readers:
                assert await asyncio.wait_for(started.get(), timeout=5) == data[:3]
            assert database.engine.pool.checkedout() == 0
            busy = await clients.get(path)
            assert busy.status_code == 429 and busy.json()["detail"]["code"] == "RELAY_BUSY"
            assert nas.requests == 4
        finally:
            nas.open.set()
            results = await asyncio.gather(*readers, return_exceptions=True)
        assert results == [data] * 4
        assert (await clients.get(path)).content == data
        assert nas.requests == 5


@pytest.mark.parametrize("host,mime", [("127.0.0.1", "audio/mpeg"), ("::1", "audio/aac")])
def test_local_tcp_audio_and_parallel_players(web, fixture, monkeypatch, tmp_path, host, mime):
    if host == "::1" and not socket.has_ipv6:
        pytest.skip("IPv6 loopback unavailable")
    # Replace the LAN list in this test only. The real peer comparison still
    # runs; the suite independently forbids all non-loopback connections.
    monkeypatch.setattr(library, "LAN", (ipaddress.ip_network(host),))
    monkeypatch.setattr(dlna, "client_factory", library.ContentDirectory)
    settings = main.get_settings().model_copy(update={"data_dir": tmp_path})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    fixture.mime = mime
    fixture.content = bytes(range(256)) * 513  # byte fidelity, no decoder assumption

    async def simulate() -> None:
        nas = Nas(fixture)
        async with listener(nas.app, host) as url, listener(main.create_cloud_app(), "127.0.0.1") as cloud:
            fixture.resource = f"{url}/audio?rev=1&object=2"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app),
                                         base_url="http://testserver") as admin:
                (await admin.post("/api/dlna/settings", json={"enabled": True})).raise_for_status()
                result = await admin.post("/api/dlna/servers",
                                          json={"description_url": url + "/root.xml", "approve": True})
                identity = result.raise_for_status().json()["id"]
                imported = await admin.post(f"/api/dlna/servers/{identity}/items",
                                            json={"object_id": "song&1", "approve": True})
                station = imported.raise_for_status().json()["station_id"]
            with database.SessionLocal() as db:
                path = httpx.URL(db.get(Station, station).stream_url).path
            await exercise(cloud, path, nas)

    asyncio.run(simulate())


def test_discovery_uses_one_datagram_and_never_opens_the_advertised_server(web, fixture, monkeypatch):
    from basswiesn.app.services import dlna_discovery as search
    from test_dlna_discovery_safety import packet

    # Route only the multicast destination to a local responder. Exercise
    # actual UDP receiving and de-duplication, without any LAN packets.
    monkeypatch.setattr(library, "LAN", (ipaddress.ip_network("127.0.0.1"),))
    monkeypatch.setattr(search, "_last_search", float("-inf"))
    monkeypatch.setattr(search, "MAX_PACKETS", 3)
    location = "http://127.0.0.1:8200/root.xml"

    async def simulate():
        loop = asyncio.get_running_loop()
        sent = []
        sendto = loop.sock_sendto
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as nas:
            nas.bind(("127.0.0.1", 0))
            nas.setblocking(False)

            async def route(sock, data, dest):
                assert dest == ("239.255.255.250", 1900)
                assert sock.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL) == 1
                sent.append(data)
                return await sendto(sock, data, nas.getsockname())

            async def respond():
                query, sender = await loop.sock_recvfrom(nas, 2048)
                assert query == search.SEARCH_REQUEST
                for item in (b"not a response", packet(LOCATION=location), packet(LOCATION=location)):
                    await sendto(nas, item, sender)

            monkeypatch.setattr(loop, "sock_sendto", route)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app),
                                         base_url="http://testserver") as admin:
                await admin.post("/api/dlna/settings", json={"enabled": True})
                async with asyncio.timeout(5):
                    result, _ = await asyncio.gather(
                        admin.post("/api/dlna/library/discover", json={"approve": True}), respond())
                data = result.raise_for_status().json()
                assert [row["description_url"] for row in data["candidates"]] == [location]
                assert data["verification"] == "UNVERIFIED" and not data["description_fetched"]
                assert not (await admin.get("/api/dlna/servers")).json()["servers"]
                assert sent == [search.SEARCH_REQUEST] and not fixture.calls

    asyncio.run(simulate())
