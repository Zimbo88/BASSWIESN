"""Short range reads for format checks, only after an explicit media selection."""
from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx

from basswiesn.app.services.dlna_formats import AudioProperties, declared_codec, rejection
from basswiesn.app.services.dlna_headers import InvalidAudio, identify, movie_offset
from basswiesn.app.services.dlna_library import (
    MAX_MEDIA,
    ContentDirectory,
    DlnaError,
    Server,
    check_not_radio,
    endpoint,
)
from basswiesn.app.services.dlna_relay import ByteRange, MediaReply


async def _window(
    client: ContentDirectory, address: str, fmt: str, start: int, limit: int,
) -> tuple[bytes, str]:
    if not 0 <= start < MAX_MEDIA:
        raise InvalidAudio()
    check_not_radio(address)
    seek = ByteRange(start, min(start + limit, MAX_MEDIA) - 1)
    headers = {"Accept-Encoding": "identity", "Range": seek.header()}
    async with client.http() as http, http.stream("GET", address, headers=headers) as response:
        client.verify_peer(response, address)
        reply = MediaReply.validate(response, fmt, seek)
        if response.status_code == 416 or start and response.status_code != 206:
            raise InvalidAudio()
        codec = declared_codec(fmt, response.headers.get("content-type", ""))
        if codec is None:
            raise InvalidAudio()
        data = bytearray()
        async for part in response.aiter_bytes(chunk_size=8192):
            data.extend(part)
            if len(data) >= limit:
                break  # A NAS may ignore Range. Never buffer the whole file.
        if reply.size is not None and len(data) < min(limit, reply.size):
            raise InvalidAudio()
        return bytes(data[:limit]), codec


async def inspect_audio(
    client: ContentDirectory, server: Server, resource: dict[str, str], revalidate: Callable[[], None],
) -> AudioProperties:
    """Check container, codec and layout without executing a media subprocess."""
    fmt = resource["format"]
    url = endpoint(resource["url"], origin=server.description_url)
    try:
        async with asyncio.timeout(10):
            data, reported = await _window(client, url, fmt, 0, 65536)
            if fmt == "m4a":
                offset = movie_offset(data)
                if offset is not None:
                    revalidate()
                    data, second = await _window(client, url, fmt, offset, 262144)
                    if second and reported and second != reported:
                        raise InvalidAudio()
                    reported = reported or second
        audio = identify(fmt, data)
        if rejection(fmt, audio.sample_rate_hz, audio.channels, audio.bits_per_sample):
            raise InvalidAudio()
        if any(value and value != audio.codec for value in (reported, resource.get("codec"))):
            raise InvalidAudio()
        for key, actual in (("channels", audio.channels), ("sample_rate_hz", audio.sample_rate_hz),
                            ("bits_per_sample", audio.bits_per_sample)):
            if actual is not None and key in resource and int(resource[key]) != actual:
                raise InvalidAudio()
        return audio
    except InvalidAudio:
        raise DlnaError("UNSUPPORTED_FORMAT") from None
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError):
        raise DlnaError("TRANSPORT_ERROR") from None
