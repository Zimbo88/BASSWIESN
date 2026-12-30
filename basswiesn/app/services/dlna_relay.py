"""Restricted, byte-preserving HTTP relay for finite DLNA audio resources."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
import re

import anyio
import httpx

from basswiesn.app.services.dlna_formats import FORMATS, declared_codec
from basswiesn.app.services.dlna_library import DlnaError, MAX_MEDIA


@dataclass(frozen=True)
class ByteRange:
    first: int
    last: int | None

    @classmethod
    def parse(cls, value: str) -> ByteRange:
        match = re.fullmatch(r"bytes=([0-9]{1,12})-([0-9]{0,12})", value, re.ASCII | re.I)
        if not match:
            raise ValueError("INVALID_RANGE")
        first, last = int(match[1]), int(match[2]) if match[2] else None
        if first >= MAX_MEDIA or last is not None and last < first:
            raise ValueError("INVALID_RANGE")
        return cls(first, last)

    def header(self) -> str:
        return f"bytes={self.first}-{self.last if self.last is not None else ''}"

    def response_size(self, raw_range: str, size: int | None) -> int:
        match = re.fullmatch(r"bytes ([0-9]{1,12})-([0-9]{1,12})/([0-9]{1,12})", raw_range)
        if not match:
            raise DlnaError("MEDIA_RESPONSE_REJECTED")
        first, last, total = map(int, match.groups())
        if (not first <= last < total <= MAX_MEDIA or first != self.first
                or self.last is not None and last > self.last
                or size is not None and size != last - first + 1):
            raise DlnaError("MEDIA_RESPONSE_REJECTED")
        return last - first + 1


@dataclass(frozen=True)
class MediaReply:
    headers: dict[str, str]
    size: int | None

    @staticmethod
    def needs_probe(response: httpx.Response) -> bool:
        # Rygel 45 returns HEAD 200 and a length of zero for non-empty
        # tracks. Never treat a zero-length *GET* as a playable resource.
        return response.status_code in (405, 501) or (
            response.status_code == 200 and response.headers.get("content-length") == "0"
        )

    def full_headers(self) -> dict[str, str]:
        headers = self.headers.copy()
        if "Content-Range" in headers:
            headers["Content-Length"] = headers.pop("Content-Range").rsplit("/", 1)[1]
        return headers

    def as_complete_object(self) -> MediaReply:
        """Undo an internal full-range request only for a complete representation."""
        headers = self.full_headers()
        if "Content-Range" in self.headers and headers["Content-Length"] != str(self.size):
            raise DlnaError("MEDIA_INCOMPLETE")
        return MediaReply(headers, self.size)

    @staticmethod
    def _length(response: httpx.Response) -> int | None:
        length = response.headers.get("content-length")
        if length is None:
            return None
        if not re.fullmatch("[0-9]{1,12}", length) or not 0 < int(length) <= MAX_MEDIA:
            raise DlnaError("MEDIA_RESPONSE_REJECTED")
        return int(length)

    @classmethod
    def validate(
        cls, response: httpx.Response, codec: str, seek: ByteRange | None, *, expected_codec: str = "",
    ) -> MediaReply:
        """Only forward metadata that describes the bytes we can actually serve."""
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        raw_range = response.headers.get("content-range", "")
        if response.status_code == 416 and seek:
            failed = re.fullmatch(r"bytes \*/([0-9]{1,12})", raw_range)
            if failed and int(failed[1]) <= seek.first:
                headers["Content-Range"] = raw_range
                return cls(headers, 0)
        content_type = response.headers.get("content-type", "")
        mime = content_type.partition(";")[0].strip().lower()
        declared = declared_codec(codec, content_type)
        if declared is None or expected_codec and declared and declared != expected_codec:
            raise DlnaError("MEDIA_RESPONSE_REJECTED")
        if (response.status_code not in (200, 206)
                or response.headers.get("content-encoding", "identity").lower() != "identity"
                or mime not in {"application/octet-stream", ""} and FORMATS.get(mime) != codec):
            raise DlnaError("MEDIA_RESPONSE_REJECTED")
        size = cls._length(response)
        if response.status_code == 206:
            if not seek:
                raise DlnaError("MEDIA_RESPONSE_REJECTED")
            size = seek.response_size(raw_range, size)
            headers["Content-Range"] = raw_range
        elif raw_range:
            raise DlnaError("MEDIA_RESPONSE_REJECTED")
        if size is not None:
            headers["Content-Length"] = str(size)
        if response.status_code == 206 or response.headers.get("accept-ranges", "").lower() == "bytes":
            headers["Accept-Ranges"] = "bytes"
        return cls(headers, size)

    async def chunks(self, response: httpx.Response) -> AsyncIterator[bytes]:
        # Forward the first available bytes without a 64 KiB prebuffer. A
        # short read must abort the downstream stream, not look like clean EOF.
        received = 0
        limit = self.size if self.size is not None else MAX_MEDIA
        async with asyncio.timeout(3 * 3600):
            async for chunk in response.aiter_bytes():
                received += len(chunk)
                if received > limit:
                    raise DlnaError("MEDIA_TOO_LARGE")
                yield chunk
            if not received or self.size is not None and received != self.size:
                raise DlnaError("MEDIA_INCOMPLETE")


@dataclass
class RelayLease:
    """Release one acquired slot even if an interrupted NAS cannot close."""

    slots: asyncio.Semaphore
    http: httpx.AsyncClient | None = None
    response: httpx.Response | None = None
    released: bool = False

    async def close(self) -> None:
        if self.released:
            return
        self.released = True
        try:
            with anyio.move_on_after(2, shield=True):
                try:
                    if self.response is not None:
                        await self.response.aclose()
                finally:
                    if self.http is not None:
                        await self.http.aclose()
        finally:
            self.slots.release()
