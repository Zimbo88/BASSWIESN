"""Passive SoundTouch events for one explicitly approved LAB session."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from socket import AF_INET, SOCK_STREAM, socket
from xml.etree.ElementTree import ParseError

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedOK
from websockets.typing import Subprotocol

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.protected_devices import immediate_policy_reads, reject_protected_device_access

_PORT = 8080
_PROTOCOL = Subprotocol("gabbo")
_OPEN_SECONDS = 3.0
_IDLE_SECONDS = 15.0
_CHANGE_WINDOW_SECONDS = 8.0


class QuietWindow(TimeoutError):
    """The observation deadline elapsed while waiting on an open gabbo channel."""


def listen_for_change(address: str, device_id: str) -> AsyncGenerator[str | bytes, None]:
    # Leave room for /info and closing the socket inside the LAB's 12 s budget.
    # Greetings and activity markers must not start a fresh waiting period.
    deadline = asyncio.get_running_loop().time() + _CHANGE_WINDOW_SECONDS
    return listen(address, device_id, deadline=deadline)


def _sdk_greeting(message: str | bytes) -> bool:
    # 27.0.6 (SoundTouch 30 and Portable) announces the SDK before the
    # first update. This anonymous banner is never an identity or event.
    if len(message) > 1024:
        return False
    try:
        root = parse_xml(message)
    except (ParseError, LookupError, ValueError):
        return False
    return (
        root.tag == "SoundTouchSdkInfo"
        and not len(root)
        and not (root.text or "").strip()
        and set(root.attrib) == {"serverVersion", "serverBuild"}
        and root.attrib["serverVersion"] == "4"
        and bool(root.attrib["serverBuild"].strip())
    )


def _guard(address: str, device_id: str) -> None:
    if not isinstance(address, str) or not is_safe_radio_host(address):
        raise ValueError("RADIO_NOTIFICATIONS_LAN_IPV4_REQUIRED")
    if not isinstance(device_id, str) or not device_id.strip():
        raise ValueError("RADIO_NOTIFICATIONS_IDENTITY_REQUIRED")
    with immediate_policy_reads():
        reject_protected_device_access(
            address, device_id=device_id, action="radio_notifications",
            requester="lab", method="WEBSOCKET", endpoint="/",
        )


async def listen(address: str, device_id: str, *, deadline: float | None = None) -> AsyncGenerator[str | bytes, None]:
    """Receive one bounded stream. The caller owns consent and /info verification.

    No automatic reconnect. Use contextlib.aclosing if stopping between events.
    """
    _guard(address, device_id)
    target = (address, _PORT)
    with socket(AF_INET, SOCK_STREAM) as peer:
        peer.setblocking(False)
        async with asyncio.timeout(_OPEN_SECONDS):
            await asyncio.get_running_loop().sock_connect(peer, target)
        if peer.getpeername() != target:
            raise OSError("RADIO_NOTIFICATIONS_PEER_MISMATCH")
        _guard(address, device_id)
        # A supplied socket disables redirects, even to a path on the same host.
        # Keep the URI internal; there is no user-defined path, DNS or proxy.
        async with connect(
            f"ws://{address}:{_PORT}/", sock=peer, proxy=None, subprotocols=[_PROTOCOL],
            compression=None, ping_interval=None, open_timeout=_OPEN_SECONDS, close_timeout=1,
            max_size=64 * 1024, max_queue=4,
        ) as channel:
            if channel.subprotocol != _PROTOCOL:
                raise OSError("RADIO_NOTIFICATIONS_PROTOCOL_MISMATCH")
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError  # An overdue handshake is not a quiet observation.
            first = True
            while True:
                window = asyncio.timeout_at(deadline) if deadline is not None else asyncio.timeout(_IDLE_SECONDS)
                try:
                    async with window:
                        message = await channel.recv()
                except TimeoutError:
                    if deadline is not None and window.expired():
                        _guard(address, device_id)
                        raise QuietWindow from None
                    raise
                except ConnectionClosedOK:
                    return
                _guard(address, device_id)
                if first:
                    first = False
                    if _sdk_greeting(message):
                        continue
                yield message
