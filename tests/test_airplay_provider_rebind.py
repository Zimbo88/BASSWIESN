"""Use the real LAB HTTP listener only on a temporary loopback port."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import errno
from pathlib import Path
import sys

import pytest
from starlette.responses import PlainTextResponse

from basswiesn.app.services.airplay_bridge.pilot_runner import ProviderServer
from test_airplay_timed_provider_plan_500 import pilot

pytestmark = [pytest.mark.integration, pytest.mark.skipif(sys.platform != "linux", reason="Linux TCP lifecycle")]


@asynccontextmanager
async def _listener(root: Path, port: int = 0) -> AsyncIterator[int]:
    config = pilot(root, listen_host="127.0.0.1", listen_port=port)
    server = ProviderServer(PlainTextResponse("ok"), config)
    await server.start()
    try:
        assert server.live and server.socket is not None
        yield server.socket.getsockname()[1]
    finally:
        await server.close()


def test_live_provider_keeps_exclusive_listener(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with _listener(tmp_path) as port:
            with pytest.raises(OSError) as exc:
                async with _listener(tmp_path, port):
                    pytest.fail("two owners shared the live HTTP port")
            assert exc.value.errno == errno.EADDRINUSE

    asyncio.run(scenario())


def test_next_trial_can_bind_after_provider_closes_keepalive(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with asyncio.timeout(10):
            writer = None
            try:
                async with _listener(tmp_path) as port:
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive\r\n\r\n")
                    await writer.drain()
                    assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 200 ")
                    assert await reader.readexactly(2) == b"ok"
                # The server must close first, leaving its endpoint in TIME_WAIT.
                assert await reader.read() == b""
            finally:
                if writer is not None:
                    writer.close()
                    await writer.wait_closed()
            async with _listener(tmp_path, port) as rebound:
                assert rebound == port

    asyncio.run(scenario())
