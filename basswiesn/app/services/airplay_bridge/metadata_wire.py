"""Bounded Shairport XML FIFO decoder. No logs, network or secret retention."""
from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Callable, Iterator
from xml.etree import ElementTree as ET


DISPLAY_CODES = {("core", code) for code in ("minm", "asar", "asal", "asgn")}
LIFECYCLE_CODES = {("ssnc", code) for code in (
    "mdst", "mden", "pbeg", "pend", "pfls", "prsm", "paus", "pres", "abeg", "aend",
)}
VOLUME_CODE = ('ssnc', 'pvol')
ALLOWED = DISPLAY_CODES | LIFECYCLE_CODES | {VOLUME_CODE}
_END = b"</item>"

# The pinned pipe (7ce90d8) writes adjacent 76-character groups, not
# intervening newlines. A previous ordinary item may have left its final LF.
_PIPE_DATA = re.compile(
    rb'\n?<item><type>([0-9a-f]{8})</type><code>([0-9a-f]{8})</code>'
    rb'<length>([1-9][0-9]{0,9})</length>\n<data encoding="base64">\n'
)
_BINARY_CODES = {b"50494354", b"636f706c"}  # PICT, copl
_BINARY_LIMIT = 4 * 1024 * 1024  # Local drain budget, never an allocation size.
_TRAILER = b"</data></item>\n"
_BASE64 = re.compile(rb"[A-Za-z0-9+/]+")


class _BinaryDrain:
    """Consume only a declared, bounded body. Never interpret embedded tags."""

    def __init__(self, length: int, *, rejected: bool) -> None:
        padding = -length % 3
        self.remaining = 4 * ((length + 2) // 3) - padding
        self.trailer = b"=" * padding + _TRAILER
        # Require zero unused bits in the last sextet without decoding data.
        self.last = (b"", b"AEIMQUYcgkosw048", b"AQgw")[padding]
        self.rejected = rejected

    def consume(self, data: bytearray) -> bool:
        count = min(self.remaining, len(data))
        if count:
            if not self.rejected:
                self.rejected = _BASE64.fullmatch(data, 0, count) is None or (
                    count == self.remaining and bool(self.last) and data[count - 1] not in self.last
                )
            # Even after rejection, keep the declared body opaque. A literal
            # </item> in malformed base64 cannot inject a control event.
            del data[:count]
            self.remaining -= count
        if self.remaining or (len(data) < len(self.trailer) and self.trailer.startswith(data)):
            return False
        if not data.startswith(self.trailer):
            raise ValueError("invalid binary metadata trailer")
        del data[:len(self.trailer)]
        return True


class MetadataWireDecoder:
    """Consume item fragments; return only approved decoded text/event tuples.

    Oversized items abort their pending track, except for strictly framed
    ssnc PICT/copl. Those opaque fields may occur between mdst and mden;
    draining one does not authorize emitting it. Unknown fields are never
    decoded. Raw buffers exist only while framing an item, never in diagnostics.
    """

    LIMIT = 16384

    def __init__(self, on_discard: Callable[[], None] | None = None):
        self._buffer = bytearray()
        self._skipping = False
        self._binary: _BinaryDrain | None = None
        self.discarded = 0
        self._on_discard = on_discard

    def _discard(self) -> None:
        self.discarded += 1
        if self._on_discard is not None:
            self._on_discard()

    def feed(self, chunk: bytes) -> list[tuple[str, str, bytes]]:
        return list(self.iter_events(chunk))

    def _drain_binary(self) -> bool:
        """Return true when streaming data consumed the start of the buffer."""
        if self._binary is None:
            header = _PIPE_DATA.match(self._buffer)
            if header is None:
                return False
            length = int(header[3])
            if header.end() + 4 * ((length + 2) // 3) + len(_TRAILER) <= self.LIMIT:
                return False
            if length > _BINARY_LIMIT:
                self._skipping = True
                self._discard()
                return False
            rejected = header[1] != b"73736e63" or header[2] not in _BINARY_CODES
            self._binary = _BinaryDrain(length, rejected=rejected)
            del self._buffer[:header.end()]
            if rejected:
                self._discard()
        binary = self._binary
        rejected = binary.rejected
        try:
            if binary.consume(self._buffer):
                self._binary = None
        except ValueError:
            binary.rejected = True
            self._binary = None
            self._skipping = True
        if binary.rejected and not rejected:
            self._discard()
        return not self._skipping

    def _frames(self, chunk: bytes) -> Iterator[bytes]:
        if len(chunk) > self.LIMIT:
            self._buffer.clear()
            self._skipping = False
            self._binary = None
            self._discard()
            return
        # A full FIFO read may complete a partial item and contain many more.
        # Drain complete frames before taking the rest; neither limit changes.
        while chunk:
            capacity = self.LIMIT - len(self._buffer)
            self._buffer.extend(chunk[:capacity])
            chunk = chunk[capacity:]
            while self._buffer:
                if not self._skipping and self._drain_binary():
                    if self._binary is not None:
                        break
                    continue
                marker = self._buffer.find(_END)
                if marker < 0:
                    break
                end = marker + len(_END)
                if self._skipping:
                    self._skipping = False
                    del self._buffer[:end]
                    continue
                raw = bytes(self._buffer[:end])
                del self._buffer[:end]
                yield raw
            if len(self._buffer) == self.LIMIT and not self._skipping:
                self._skipping = True
                self._discard()
            if self._skipping:
                # Discard one oversized item, not the next batch. Retain
                # only a possible split closing tag, never rejected payload.
                del self._buffer[:1 - len(_END)]
                while self._buffer and not _END.startswith(self._buffer):
                    del self._buffer[0]

    def iter_events(self, chunk: bytes) -> Iterator[tuple[str, str, bytes]]:
        """Yield in wire order so a framing error can abort its exact batch."""
        for raw in self._frames(chunk):
            start = raw.find(b"<item>")
            if start < 0 or b"<!" in raw:
                self._discard()
                continue
            try:
                node = ET.fromstring(raw[start:])
                kind = bytes.fromhex(node.findtext("type", "")).decode("ascii")
                code = bytes.fromhex(node.findtext("code", "")).decode("ascii")
                if (kind, code) not in ALLOWED:
                    continue
                if (kind, code) in LIFECYCLE_CODES:
                    # Timestamps and arbitrary event values are unnecessary
                    # here. The clock-aware session adapter owns alignment.
                    yield (kind, code, b"")
                    continue
                length = int(node.findtext("length", "-1"))
                if not 0 <= length <= 4096:
                    raise ValueError("metadata field too large")
                data_node = node.find("data")
                if data_node is None:
                    if length:
                        raise ValueError("missing data")
                    value = b""
                else:
                    if data_node.get("encoding") != "base64":
                        raise ValueError("unsupported encoding")
                    encoded = "".join((data_node.text or "").split())
                    value = base64.b64decode(encoded, validate=True)
                if len(value) != length:
                    raise ValueError("length mismatch")
                text = value.decode("utf8", errors="strict")
                if (kind, code) == VOLUME_CODE:
                    # Four numeric fields only; never return arbitrary event
                    # strings or backend-specific gain values. Source range
                    # and mute sentinel follow the upstream pvol contract.
                    fields = text.split(',')
                    if len(value) > 128 or len(fields) != 4 or any(
                            not re.fullmatch(r'\s*-?\d{1,3}(?:\.\d{1,8})?\s*', f) for f in fields):
                        raise ValueError('invalid volume event')
                    numbers = [float(f) for f in fields]
                    if any(not math.isfinite(n) or not -200 <= n <= 100 for n in numbers):
                        raise ValueError('invalid gain field')
                    source = numbers[0]
                    if not (-30 <= source <= 0 or source == -144):
                        raise ValueError('invalid source volume')
                    yield (kind, code, format(source, '.6f').encode('ascii'))
                    continue
                clean = "".join(c for c in text if c.isprintable()).strip()[:256]
                yield (kind, code, clean.encode("utf8"))
            except (ValueError, UnicodeError, ET.ParseError, binascii.Error):
                self._discard()
