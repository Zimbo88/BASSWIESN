"""Validate provider reporting origins and deliver to a pinned, non-radio destination."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Any, Awaitable, Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.models import Device
from basswiesn.app.services.protected_devices import canonical_ip, first_protected_ip

ReportResolver = Callable[[str, int], Awaitable[tuple[str, ...]]]


async def _resolve_report_host(hostname: str, port: int) -> tuple[str, ...]:
    """Resolve once so the validated address can be pinned for the request."""

    infos = await asyncio.to_thread(
        socket.getaddrinfo,
        hostname,
        port,
        type=socket.SOCK_STREAM,
    )
    addresses: list[str] = []
    for info in infos:
        try:
            address = str(ipaddress.ip_address(info[4][0]))
        except (IndexError, TypeError, ValueError):
            continue
        if address not in addresses:
            addresses.append(address)
    return tuple(addresses)


def _url_origin(value: str) -> tuple[str, str, int] | None:
    """Return a credential-free normalized HTTP origin."""

    try:
        parsed = urlsplit(str(value or "").strip())
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except (TypeError, ValueError):
        return None
    return parsed.scheme, parsed.hostname.casefold(), port


def _is_configured_local_origin(origin: tuple[str, str, int]) -> bool:
    """Block accidental outbound scheduling against BASSWIESN itself."""

    settings = get_settings()
    local_origins = {
        candidate
        for candidate in (
            _url_origin(settings.local_base_url),
            _url_origin(settings.web_base_url),
            _url_origin(settings.debug_base_url),
            ("http", "localhost", settings.cloud_port),
            ("http", "127.0.0.1", settings.cloud_port),
            ("http", "::1", settings.cloud_port),
        )
        if candidate is not None
    }
    if settings.lan_host:
        local_origins.add(("http", settings.lan_host.casefold(), settings.cloud_port))
        local_origins.add(("https", settings.lan_host.casefold(), settings.cloud_port))
    return origin in local_origins


def _is_local_provider_reporting_route(value: str) -> bool:
    """Recognize the facade's own reporting routes on its service ports."""

    try:
        parsed = urlsplit(value)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except (TypeError, ValueError):
        return False
    settings = get_settings()
    return port in {settings.cloud_port, settings.web_port} and parsed.path.startswith(
        (
            "/bmx/orion/reporting",
            "/bmx/tunein/v1/reporting",
            "/bmx/radiobrowser/v1/reporting",
        )
    )


def validate_reporting_origin(provider_origin: str, report_url: str) -> None:
    response_origin = _url_origin(provider_origin)
    report_origin = _url_origin(report_url or "")
    if response_origin is None or report_origin is None:
        raise ValueError("external provider response has no valid reporting origin")
    if response_origin != report_origin:
        raise ValueError("dynamic reporting link changed provider origin")
    if _is_configured_local_origin(response_origin) or _is_local_provider_reporting_route(
        report_url
    ):
        raise ValueError("local BASSWIESN provider links are inbound-only")


class ReportDelivery:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        resolver: ReportResolver | None,
        transport: httpx.AsyncBaseTransport | None,
    ) -> None:
        self._session_factory = session_factory
        self._report_resolver = resolver or _resolve_report_host
        self._reporting_transport = transport

    async def post(self, url: str, payload: Mapping[str, Any]) -> httpx.Response:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
            raise PermissionError("reporting target URL is not allowed")
        host = (parsed.hostname or "").strip()
        if not host:
            raise PermissionError("reporting target has no hostname")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            addresses = await self._report_resolver(host, port)
        except Exception as exc:
            raise PermissionError("reporting target could not be safely resolved") from exc
        if not addresses:
            raise PermissionError("reporting target could not be safely resolved")

        normalized: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
        try:
            normalized = [ipaddress.ip_address(value) for value in addresses]
        except (TypeError, ValueError) as exc:
            raise PermissionError("reporting target resolution was invalid") from exc
        db = self._session_factory()
        try:
            radio_ips = {
                canonical_ip(value)
                for (value,) in db.query(Device.ip_address).all()
                if value
            }
        except (TypeError, ValueError) as exc:
            # An invalid/failed device inventory cannot be used to prove that
            # an outbound reporting destination is not a radio.
            raise PermissionError("radio target inventory could not be validated") from exc
        finally:
            db.close()
        candidates = {canonical_ip(str(address)) for address in normalized}
        if candidates & radio_ips or first_protected_ip(candidates) is not None:
            raise PermissionError("reporting target is a radio or protected device")

        address = normalized[0]
        address_text = f"[{address.compressed}]" if address.version == 6 else address.compressed
        explicit_port = parsed.port
        pinned_netloc = f"{address_text}:{explicit_port}" if explicit_port is not None else address_text
        hostname = host.encode("idna").decode("ascii")
        default_port = 443 if parsed.scheme == "https" else 80
        # Literal IPv6 authorities need brackets in Host, but not in TLS SNI.
        authority = f"[{hostname}]" if ":" in hostname else hostname
        host_header = authority if explicit_port in {None, default_port} else f"{authority}:{explicit_port}"
        pinned_url = urlunsplit(
            (parsed.scheme, pinned_netloc, parsed.path or "/", parsed.query, "")
        )
        extensions = {"sni_hostname": hostname} if parsed.scheme == "https" else {}
        async with httpx.AsyncClient(
            timeout=8.0,
            follow_redirects=False,
            transport=self._reporting_transport,
            trust_env=False,
        ) as client:
            return await client.post(
                pinned_url,
                headers={"Host": host_header},
                extensions=extensions,
                json=dict(payload),
            )
