"""Loopback-only test peers; no real discovery, addresses or radio commands."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosedError
from websockets.typing import Subprotocol

from basswiesn.app import db
from basswiesn.app.adapters import radio_notifications as adapter
from basswiesn.app.models import Device, Setting

pytestmark = pytest.mark.integration
ADDRESS = "192.0.2.42"
IDENTITY = "NOTIFICATION-TEST"
LOOPBACK = "127.0.0.1"


def _forbidden(*args: object, **kwargs: object) -> None:
    pytest.fail("unexpected network operation")


@pytest.mark.parametrize("address", [
    "radio.local", "ws://192.0.2.42/", "192.0.2.42:8080", "192.0.2.42/path", "example.invalid",
    "127.0.0.1", "::ffff:192.0.2.42", "169.254.1.1", "224.0.0.1", "0.0.0.0", "8.8.8.8",
])
def test_only_literal_lan_ipv4_before_socket(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    monkeypatch.setattr(adapter, "socket", _forbidden)
    monkeypatch.setattr("socket.getaddrinfo", _forbidden)

    async def run() -> None:
        with pytest.raises(ValueError, match="LAN_IPV4"):
            await anext(adapter.listen(address, IDENTITY))
        with pytest.raises(ValueError, match="IDENTITY"):
            await anext(adapter.listen(ADDRESS, " "))

    asyncio.run(run())


@pytest.mark.parametrize("rule", ["protected_device_ips", "protected_device_ids", "changed_mapping"])
def test_live_policy_denies_before_socket(monkeypatch: pytest.MonkeyPatch, rule: str) -> None:
    monkeypatch.setattr(adapter, "socket", _forbidden)
    with db.SessionLocal() as session:
        if rule == "changed_mapping":
            session.add(Device(device_id=IDENTITY, name="Test", ip_address="192.0.2.43"))
        else:
            session.add(Setting(key=rule, value=ADDRESS if rule.endswith("ips") else IDENTITY.lower()))
        session.commit()

    async def run() -> None:
        with pytest.raises(HTTPException) as exc:
            await anext(adapter.listen(ADDRESS, IDENTITY))
        assert exc.value.status_code == 403

    asyncio.run(run())


@asynccontextmanager
async def _radio(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[ServerConnection], Awaitable[None]],
    *, protocol: bool = True,
) -> AsyncIterator[None]:
    async with serve(handler, LOOPBACK, 0, subprotocols=[Subprotocol("gabbo")] if protocol else None,
                     ping_interval=None, close_timeout=1) as server:
        assert adapter._PORT == 8080
        monkeypatch.setattr(adapter, "_PORT", server.sockets[0].getsockname()[1])
        monkeypatch.setattr(adapter, "is_safe_radio_host", lambda address: address == LOOPBACK)
        yield


_HELLO = '<SoundTouchSdkInfo serverVersion="4" serverBuild="trunk r12345 v4 test" />'
_UPDATE = '<updates deviceID="NOTIFICATION-TEST"><volumeUpdated/></updates>'


@pytest.mark.parametrize("message", [
    _UPDATE,
    _HELLO.replace(" />", ' deviceID="OTHER" />'),
    _HELLO.replace(" />", "><updates/></SoundTouchSdkInfo>"),
    _HELLO.replace(" />", ">text</SoundTouchSdkInfo>"),
    _HELLO.replace('"4"', '"9"'),
    _HELLO[:-2],
    "<!DOCTYPE SoundTouchSdkInfo>" + _HELLO,
    _HELLO.replace("test", "x" * 1024),
])
def test_non_greeting_must_reach_event_validation(message: str) -> None:
    assert not adapter._sdk_greeting(message)


@pytest.mark.parametrize("hello", [_HELLO, _HELLO.encode()])
def test_sdk_preface_is_not_a_radio_event(monkeypatch: pytest.MonkeyPatch, hello: str | bytes) -> None:
    async def peer(channel: ServerConnection) -> None:
        for frame in (hello, _UPDATE, hello):
            await channel.send(frame)

    async def run() -> None:
        async with _radio(monkeypatch, peer):
            # Only the initial greeting is special. A later one still reaches
            # the strict event validator, which rejects it as a non-update.
            assert [item async for item in adapter.listen(LOOPBACK, IDENTITY)] == [_UPDATE, hello]

    asyncio.run(run())


def test_real_handshake_passive_text_binary_and_clean_close(monkeypatch: pytest.MonkeyPatch) -> None:
    observed: list[object] = []

    async def peer(channel: ServerConnection) -> None:
        assert channel.request is not None
        observed.extend([channel.request.path, channel.subprotocol, channel.request.headers.get("Sec-WebSocket-Extensions")])
        await channel.send("<updates/>")
        await channel.send(b"x" * 65536)
        await channel.close()
        observed.extend([item async for item in channel])

    async def run() -> None:
        async with _radio(monkeypatch, peer):
            monkeypatch.setenv("ws_proxy", "http://example.invalid:8000")
            monkeypatch.setenv("no_proxy", "")
            monkeypatch.setattr("socket.getaddrinfo", _forbidden)
            received = [item async for item in adapter.listen(LOOPBACK, IDENTITY)]
            assert received == ["<updates/>", b"x" * 65536]
        assert observed == ["/", "gabbo", None]

    asyncio.run(run())


@pytest.mark.parametrize("preface", [(), (_HELLO,), (_HELLO, '<userActivityUpdate deviceID="NOTIFICATION-TEST"/>')])
def test_quiet_window_only_after_handshake(monkeypatch, preface) -> None:
    sent = []

    async def peer(channel: ServerConnection) -> None:
        for frame in preface:
            await channel.send(frame)
        sent.extend([item async for item in channel])

    async def run() -> None:
        async with _radio(monkeypatch, peer):
            monkeypatch.setattr(adapter, "_CHANGE_WINDOW_SECONDS", 0.3)
            received = []
            with pytest.raises(adapter.QuietWindow):
                async for frame in adapter.listen_for_change(LOOPBACK, IDENTITY):
                    received.append(frame)
            assert received == list(preface[1:])
        assert not sent

    asyncio.run(run())


@pytest.mark.parametrize("fragmented", [True, False])
def test_rejects_oversize_even_across_frames(monkeypatch: pytest.MonkeyPatch, fragmented: bool) -> None:
    async def peer(channel: ServerConnection) -> None:
        await channel.send([b"a" * 32768, b"b" * 32769] if fragmented else b"x" * 65537)
        await channel.wait_closed()

    async def run() -> None:
        async with _radio(monkeypatch, peer):
            with pytest.raises(ConnectionClosedError) as exc:
                await anext(adapter.listen(LOOPBACK, IDENTITY))
            assert exc.value.sent is not None and exc.value.sent.code == 1009

    asyncio.run(run())


def test_overdue_handshake_never_counts_as_quiet_window(monkeypatch) -> None:
    async def peer(channel: ServerConnection) -> None:
        await channel.wait_closed()

    async def run() -> None:
        async with _radio(monkeypatch, peer):
            monkeypatch.setattr(adapter, "_CHANGE_WINDOW_SECONDS", 0)
            with pytest.raises(TimeoutError) as exc:
                await anext(adapter.listen_for_change(LOOPBACK, IDENTITY))
            assert not isinstance(exc.value, adapter.QuietWindow)

    asyncio.run(run())


def test_no_gabbo_no_notifications(monkeypatch: pytest.MonkeyPatch) -> None:
    async def peer(channel: ServerConnection) -> None:
        await channel.send("<updates/>")
        await channel.wait_closed()

    async def run() -> None:
        async with _radio(monkeypatch, peer, protocol=False):
            with pytest.raises(OSError, match="PROTOCOL_MISMATCH"):
                await anext(adapter.listen(LOOPBACK, IDENTITY))

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["protected", "cancel", "idle"])
def test_silent_channel_closes_without_sending_or_reconnecting(
    monkeypatch: pytest.MonkeyPatch, reason: str,
) -> None:
    closed: list[int | None] = []
    sent: list[str | bytes] = []

    async def peer(channel: ServerConnection) -> None:
        if reason == "cancel":
            await channel.send("<first/>")
        if reason == "protected":
            with db.SessionLocal() as session:
                session.add(Setting(key="protected_device_ids", value=IDENTITY))
                session.commit()
            await channel.send("<updates/>")
        sent.extend([item async for item in channel])
        closed.append(channel.close_code)

    async def run() -> None:
        async with _radio(monkeypatch, peer):
            if reason == "idle":
                monkeypatch.setattr(adapter, "_IDLE_SECONDS", 0.05)
            stream = adapter.listen(LOOPBACK, IDENTITY)
            if reason == "cancel":
                # Cancel an established channel, not an incomplete handshake.
                assert await anext(stream) == "<first/>"
            pending = asyncio.ensure_future(anext(stream))
            if reason == "protected":
                with pytest.raises(HTTPException) as exc:
                    await pending
                assert exc.value.status_code == 403
            elif reason == "idle":
                with pytest.raises(TimeoutError):
                    await pending
            else:
                await asyncio.sleep(0)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
        assert not sent and closed == [1000]

    asyncio.run(run())


@pytest.mark.parametrize("where", ["/another-path", "ws://example.invalid:8080/"])
def test_redirect_never_connects_again(monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    attempts: list[str] = []

    async def redirect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            attempts.append(where)
            writer.write(f"HTTP/1.1 302 Found\r\nLocation: {where}\r\nContent-Length: 0\r\n\r\n".encode())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def run() -> None:
        async with await asyncio.start_server(redirect, LOOPBACK, 0) as server:
            monkeypatch.setattr(adapter, "_PORT", server.sockets[0].getsockname()[1])
            monkeypatch.setattr(adapter, "is_safe_radio_host", lambda address: address == LOOPBACK)
            monkeypatch.setattr("socket.getaddrinfo", _forbidden)
            with pytest.raises(ValueError, match="cannot follow redirect"):
                await anext(adapter.listen(LOOPBACK, IDENTITY))
        assert attempts == [where]

    asyncio.run(run())
