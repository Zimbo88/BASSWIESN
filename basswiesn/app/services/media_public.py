"""Opt-in LAB reader for one public HTTPS station. No listener or radio client."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager
import re
import time
from typing import Literal
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.services.protected_devices import immediate_policy_reads
from basswiesn.app.services.providers.contracts import ProviderError
from basswiesn.app.services.providers.transport import (
    Resolver, TargetPolicy, canonical_ip, resolve_addresses,
)

Kind = Literal["mp3", "mp3-recode", "aac", "hls"]
_Purpose = Literal["mp3", "aac", "hls", "ts"]
_MIME: dict[_Purpose, set[str]] = {
    "mp3": {"audio/mpeg", "audio/mp3"},
    "aac": {"audio/aac", "audio/aacp"},
    "hls": {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl"},
    "ts": {"video/mp2t", "audio/mp2t"},
}
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PATH = re.compile(r"/[a-zA-Z0-9._~/-]*")
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}\.ts")
_LIMIT = {"hls": 64 * 1024, "ts": 8 * 1024 * 1024}
_BURST = 8 * 1024 * 1024
_BYTES_PER_SECOND = 256 * 1024
_REQUEST_BURST = 16
_REQUESTS_PER_SECOND = 4


class StationError(RuntimeError):
    """Fixed diagnostic codes only; no URLs, locations, headers or resolver text."""


def _permitted(host: str) -> bool:
    from basswiesn.app.db import engine
    from basswiesn.app.db.database import immediate_sqlite_engine
    from basswiesn.app.services.offline_mode import external_request_decision

    try:
        with Session(immediate_sqlite_engine(engine, readonly=True), autoflush=False) as db:
            return external_request_decision(
                db, service="media_lab", url_or_host=host, reason="explicit live sample",
                stream_target=True,
            ).allowed
    except Exception:
        raise StationError("POLICY_UNAVAILABLE") from None


def _inventory() -> frozenset[str]:
    # The CLI must never create a fresh database to replace an absent policy.
    from basswiesn.app.db import engine
    from basswiesn.app.db.database import immediate_sqlite_engine
    from basswiesn.app.models import Device

    with immediate_sqlite_engine(engine, readonly=True).connect() as db:
        return frozenset(ip for ip in db.scalars(select(Device.ip_address)) if ip)


def _origin(url: str) -> str:
    if (type(url) is not str or len(url) > 2048 or not url.isascii()
            or any(ord(c) < 33 or ord(c) > 126 for c in url) or "?" in url or "#" in url):
        raise StationError("URL_REJECTED")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        labels = host.split(".")
        if (
            parts.scheme != "https" or parts.netloc.lower() not in {host, f"{host}:443"}
            or len(host) > 253 or len(labels) < 2 or not labels[-1].isalpha()
            or labels[-1] in {"lan", "local", "localhost", "internal", "home", "arpa", "box"}
            or not all(_LABEL.fullmatch(label) for label in labels)
            or not _PATH.fullmatch(parts.path or "/") or "//" in parts.path
            or {".", ".."}.intersection(parts.path.split("/"))
        ):
            raise StationError("URL_REJECTED")
        return host
    except ValueError:
        raise StationError("URL_REJECTED") from None


def _check_peer(response: httpx.Response, pinned: str) -> None:
    try:
        peer = response.extensions["network_stream"].get_extra_info("server_addr")
        expected = urlsplit(pinned).hostname
        if (not isinstance(peer, tuple) or len(peer) < 2 or peer[1] != 443 or not expected
                or canonical_ip(peer[0]) != canonical_ip(expected)):
            raise ValueError
    except Exception:
        raise StationError("PEER_REJECTED") from None


def _check_headers(response: httpx.Response, purpose: _Purpose) -> int | None:
    headers = response.headers
    mime = headers.get("content-type", "").partition(";")[0].strip().lower()
    if (response.status_code != 200 or len(headers.get_list("content-type")) != 1
            or mime not in _MIME[purpose] or "icy-metaint" in headers or "content-range" in headers
            or headers.get("content-encoding", "identity").lower() != "identity"):
        raise StationError("RESPONSE_REJECTED")
    size = headers.get("content-length")
    if size is None:
        return None
    if not re.fullmatch(r"[0-9]{1,12}", size) or int(size) < 1:
        raise StationError("INVALID_LENGTH")
    if purpose in _LIMIT and int(size) > _LIMIT[purpose]:
        raise StationError("BODY_LIMIT")
    return int(size)


class PublicStation:
    """One source, one origin, one consumer. Only the initial URL may redirect.

    A low-level transport never follows redirects, replays cookies, uses
    proxy settings or logs the full request URL through the HTTPX client.
    """

    def __init__(
        self, url: str, *, resolver: Resolver = resolve_addresses,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._host = _origin(url)
        self._url = url
        self._policy = TargetPolicy(blocked_addresses=_inventory, resolver=resolver)
        self._transport = transport
        self._established = False
        self._closed = False
        self.requests = 0
        self.received = 0
        self._credit = float(_BURST)
        self._updated = time.monotonic()
        self._request_credit = float(_REQUEST_BURST)
        self._last_request = self._updated
        self.failure: str | None = None

    def _charge(self, amount: int) -> None:
        # Account across repeated manifests, redirects and partial retries.
        # A tiny manifest must not turn a decoder into a bulk downloader.
        now = time.monotonic()
        self._credit = min(_BURST, self._credit + (now - self._updated) * _BYTES_PER_SECOND) - amount
        self._updated = now
        if self._credit < 0:
            raise StationError("INPUT_RATE")

    async def aclose(self) -> None:
        self._closed = True
        if self._transport is not None:
            await self._transport.aclose()
            self._transport = None

    async def _open(self, url: str) -> httpx.Response:
        if self._closed or _origin(url) != self._host:
            raise StationError("ORIGIN_REJECTED")
        # A long list of tiny segments can be cheap in bytes yet expensive
        # in DNS, policy checks, TLS and requests to the broadcaster.
        now = time.monotonic()
        self._request_credit = min(
            _REQUEST_BURST, self._request_credit + (now - self._last_request) * _REQUESTS_PER_SECOND,
        ) - 1
        self._last_request = now
        if self._request_credit < 0:
            raise StationError("REQUEST_RATE")
        if not _permitted(self._host):
            raise StationError("OFFLINE_POLICY")
        try:
            async with asyncio.timeout(3.0):
                with immediate_policy_reads():
                    target = await self._policy.prepare(url)
                # Resolving a host can take seconds. Never recreate a closed
                # transport or send under a permission revoked during that wait.
                if self._closed:
                    raise StationError("ORIGIN_REJECTED")
                if not _permitted(self._host):
                    raise StationError("OFFLINE_POLICY")
                if self._transport is None:
                    self._transport = httpx.AsyncHTTPTransport(
                        trust_env=False, retries=0, limits=httpx.Limits(max_connections=1),
                    )
                request = httpx.Request(
                    "GET", target.url,
                    headers={**target.headers, "Accept-Encoding": "identity", "Icy-MetaData": "0"},
                    extensions={**target.extensions, "timeout": httpx.Timeout(3).as_dict()},
                )
                self.requests += 1
                response = await self._transport.handle_async_request(request)
                try:
                    _check_peer(response, target.url)
                except StationError:
                    await response.aclose()
                    raise
                return response
        except ProviderError:
            raise StationError("TARGET_REJECTED") from None
        except (TimeoutError, httpx.TimeoutException):
            raise TimeoutError from None
        except (OSError, httpx.HTTPError, ValueError):
            raise StationError("CONNECTION_FAILED") from None

    @asynccontextmanager
    async def _response(self, purpose: _Purpose, url: str) -> AsyncIterator[tuple[httpx.Response, int | None]]:
        for hop in range(4):
            response = await self._open(url)
            async with aclosing(response):
                if response.status_code in {301, 302, 303, 307, 308}:
                    locations = response.headers.get_list("location")
                    if self._established or hop == 3 or len(locations) != 1:
                        raise StationError("REDIRECT_REJECTED")
                    location = locations[0]
                    if location.startswith("/") and not location.startswith("//"):
                        location = f"https://{self._host}{location}"
                    if _origin(location) != self._host:
                        raise StationError("REDIRECT_REJECTED")
                    url = location
                    continue
                size = _check_headers(response, purpose)
                if not self._established:
                    self._url = url
                    self._established = True
                yield response, size
                return
        raise StationError("REDIRECT_REJECTED")

    async def _body(self, purpose: _Purpose, url: str) -> AsyncGenerator[bytes, None]:
        seen = 0
        try:
            async with self._response(purpose, url) as (response, size):
                async for part in response.aiter_raw():
                    if not part:
                        continue
                    self._charge(len(part))
                    seen += len(part)
                    self.received += len(part)
                    if purpose in _LIMIT and seen > _LIMIT[purpose]:
                        raise StationError("BODY_LIMIT")
                    if size is not None and seen > size:
                        raise StationError("INVALID_LENGTH")
                    for offset in range(0, len(part), 65536):
                        yield part[offset:offset + 65536]
                if not seen or (size is not None and seen != size):
                    raise StationError("INCOMPLETE_BODY")
        except (TimeoutError, httpx.TimeoutException):
            raise TimeoutError from None
        except (OSError, httpx.HTTPError):
            raise StationError("CONNECTION_FAILED") from None

    async def _read(self, purpose: _Purpose, url: str) -> bytes:
        data = bytearray()
        try:
            async with asyncio.timeout(3), aclosing(self._body(purpose, url)) as chunks:
                async for chunk in chunks:
                    data.extend(chunk)
        except StationError as exc:
            # The generic window tracker deliberately hides exceptions from
            # arbitrary readers. Preserve only our own fixed codes here.
            self.failure = str(exc)
            raise
        return bytes(data)

    async def window(self) -> bytes:
        return await self._read("hls", self._url)

    async def segment(self, name: str) -> bytes:
        if not self._established or not _SEGMENT.fullmatch(name):
            raise StationError("SEGMENT_REJECTED")
        return await self._read("ts", urljoin(self._url, name))

    def direct(self, kind: Literal["mp3", "aac"]) -> AsyncGenerator[bytes, None]:
        return self._body(kind, self._url)
