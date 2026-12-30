"""Exercise the actual HTTP/TLS stack against a disposable loopback broadcaster."""
import asyncio
from contextlib import aclosing
import shutil
import ssl
import subprocess

import anyio
import httpx
import pytest

from basswiesn.app.services.media_public import PublicStation, StationError
from test_media_public import IP, URL
from test_media_shared import frame

pytestmark = [pytest.mark.integration, pytest.mark.release]


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("OpenSSL command required for disposable test certificate")
    root = tmp_path_factory.mktemp("broadcaster")
    cert, key = root / "server.crt", root / "private.key"
    subprocess.run([
        openssl, "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        "-x509", "-nodes", "-days", "1", "-subj", "/CN=music.example.org",
        "-addext", "subjectAltName=DNS:music.example.org",
        "-out", str(cert), "-keyout", str(key),
    ], capture_output=True, check=True, timeout=10)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    return server, ssl.create_default_context(cafile=str(cert))


@pytest.mark.parametrize("wrong_name", [False, True])
def test_real_tls_requires_hostname_and_matching_socket_peer(certificate, monkeypatch, wrong_name):
    server_ctx, client_ctx = certificate
    names, requests, destinations = [], [], []
    server_ctx.set_servername_callback(lambda sock, name, ctx: names.append(name))
    url = URL.replace("music.", "wrong.") if wrong_name else URL

    async def sample(reader, writer):
        try:
            requests.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: audio/mpeg\r\n\r\n" + frame(1) * 4)
            await writer.drain()
        finally:
            writer.close()

    async def resolve(host, port):
        return (IP,)

    async def run():
        listener = await asyncio.start_server(sample, "127.0.0.1", 0, ssl=server_ctx)
        local_port = listener.sockets[0].getsockname()[1]
        connect = anyio.connect_tcp

        async def route(*, remote_host, remote_port, **kwargs):
            destinations.append((remote_host, remote_port))
            return await connect("127.0.0.1", local_port)

        # Only the test TCP destination changes. Certificate, SNI, Host
        # and socket peer must still be checked by the production stack.
        monkeypatch.setattr(anyio, "connect_tcp", route)
        station = PublicStation(url, resolver=resolve, transport=httpx.AsyncHTTPTransport(
            verify=client_ctx, trust_env=False,
        ))
        async with listener, aclosing(station), aclosing(station.direct("mp3")) as stream:
            with pytest.raises(StationError, match="CONNECTION_FAILED" if wrong_name else "PEER_REJECTED"):
                await anext(stream)

    asyncio.run(run())
    assert destinations == [(IP, 443)]
    assert names == ["wrong.example.org" if wrong_name else "music.example.org"]
    if wrong_name:
        assert not requests
    else:
        assert len(requests) == 1
        assert b"\r\nhost: music.example.org\r\n" in requests[0].lower()
        assert b"cookie:" not in requests[0].lower()
