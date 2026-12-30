"""Incremental, structural parsing of raw MPEG-1 Layer III streams.

The file parser requires a frame at byte zero. Only the live adapter can
seek a bounded initial boundary. Neither path skips tags during playback.
CRC-protected, free-format, dual-channel and emphasis modes are outside this
profile. Bitrate/padding and stereo vs joint stereo may vary, but sample rate
and channel count must not. This checks framing, not audio decoding, payload
integrity, arbitrary ancillary data or the duration of a complete programme.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterable
from dataclasses import dataclass

MAX_CHUNK_BYTES = 65536
MAX_FRAME_BYTES = 1441  # 320 kbps at 32 kHz, with one padding byte
_RATES = (44100, 48000, 32000)
_BITRATES = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)


class MP3Error(ValueError):
    def __init__(self) -> None:
        super().__init__("Invalid or unsupported raw MPEG-1 Layer III stream")


class NoIndependentEntry(MP3Error):
    """A relay joining an existing broadcast may lack the bit reservoir."""


@dataclass(frozen=True, slots=True)
class MP3Frame:
    data: bytes
    sample_rate: int
    channels: int
    bitrate_kbps: int
    main_data_begin: int

    @property
    def reservoir_reset(self) -> bool:
        """No main-data back-reference; not a guarantee of decoder readiness."""
        return self.main_data_begin == 0


def _header(data: bytes) -> tuple[int, int, int, int]:
    # All sync bits, MPEG-1, Layer III, protection bit 1 (no CRC).
    bitrate_index = data[2] >> 4
    rate_index = (data[2] >> 2) & 3
    mode = data[3] >> 6
    if (
        data[:2] != b"\xff\xfb" or bitrate_index in (0, 15) or rate_index == 3
        or mode == 2 or data[3] & 3
    ):
        raise MP3Error
    bitrate = _BITRATES[bitrate_index]
    rate = _RATES[rate_index]
    channels = 1 if mode == 3 else 2
    length = 144000 * bitrate // rate + ((data[2] >> 1) & 1)
    return length, rate, channels, bitrate


def _side_info(data: bytes, channels: int, reservoir: int) -> tuple[int, int]:
    start = 4 + (17 if channels == 1 else 32)
    if data[start:start + 4] in (b"Xing", b"Info") or data[36:40] == b"VBRI":
        raise MP3Error
    # MPEG-1 uses a 9-bit main_data_begin, in bytes. At byte zero the
    # reservoir is empty. Later frames may only borrow unused payload.
    back = (data[4] << 1) | (data[5] >> 7)
    if back > reservoir:
        raise MP3Error
    bits = int.from_bytes(data[4:start], "big")
    available = 8 * (back + len(data) - start)
    # The final 2 * channels records are 59 bits each. Walk backwards to
    # avoid any dependency on the mono/stereo private-bit and scfsi widths.
    for _ in range(2 * channels):
        record = bits & ((1 << 59) - 1)
        bits >>= 59
        available -= record >> 47  # part2_3_length
        big_values = (record >> 38) & 0x1FF
        switched = (record >> 25) & 1
        block_type = (record >> 23) & 3
        if available < 0 or big_values > 288 or (switched and not block_type):
            raise MP3Error
    return back, min(511, available // 8)


async def live_entry(source: AsyncIterable[bytes]) -> AsyncGenerator[bytes, None]:
    """Find a bounded entry when a broadcaster starts mid-frame, once only.

    Two complete consecutive frames must agree, the first without a reservoir
    dependency. Never seek past corruption after that point. The ordinary file
    parser remains strict from byte zero.
    """
    pending = bytearray()
    start = 0
    admitted = False
    async for chunk in source:
        if type(chunk) is not bytes or len(chunk) > MAX_CHUNK_BYTES:
            raise MP3Error
        if admitted:
            yield chunk
            continue
        pending.extend(chunk)
        if pending.startswith(b"ID3"):
            raise MP3Error
        while start + 4 <= len(pending):
            start = pending.find(b"\xff\xfb", start)
            if start == -1:
                start = len(pending) - 1
                break
            if start >= 32768:
                raise NoIndependentEntry
            if len(pending) < start + 4:
                break
            try:
                size, rate, channels, _ = _header(bytes(pending[start:start + 4]))
                second = start + size
                if len(pending) < second + 4:
                    break
                back, reservoir = _side_info(bytes(pending[start:second]), channels, 0)
                size2, rate2, channels2, _ = _header(bytes(pending[second:second + 4]))
                if back or (rate, channels) != (rate2, channels2):
                    raise MP3Error
                if len(pending) < second + size2:
                    break
                _side_info(bytes(pending[second:second + size2]), channels, reservoir)
            except MP3Error:
                start += 1
                continue
            admitted = True
            for offset in range(start, len(pending), MAX_CHUNK_BYTES):
                yield bytes(pending[offset:offset + MAX_CHUNK_BYTES])
            pending.clear()
            break
        if not admitted and start >= 32768:
            raise NoIndependentEntry
    if not admitted:
        raise NoIndependentEntry


async def mp3_frames(source: AsyncIterable[bytes]) -> AsyncGenerator[MP3Frame, None]:
    """Yield each complete checked frame immediately, without looking ahead.

    Caller owns source lifetime, deadlines and any total byte limit. Reject
    empty input, broken boundaries and unfinished tails. Only normal exhaustion
    validates the whole stream; do not publish partial files on late errors.
    """
    pending = b""
    previous: tuple[int, int] | None = None
    reservoir = 0
    async for chunk in source:
        if type(chunk) is not bytes or len(chunk) > MAX_CHUNK_BYTES:
            raise MP3Error
        if not chunk:
            await asyncio.sleep(0)
            continue
        data = pending + chunk
        offset = 0
        while len(data) - offset >= 4:
            length, rate, channels, bitrate = _header(data[offset:offset + 4])
            if previous is not None and previous != (rate, channels):
                raise MP3Error
            if len(data) - offset < length:
                break
            raw = data[offset:offset + length]
            back, reservoir = _side_info(raw, channels, reservoir)
            previous = (rate, channels)
            offset += length
            yield MP3Frame(raw, rate, channels, bitrate, back)
        pending = data[offset:]
    if previous is None or pending:
        raise MP3Error
