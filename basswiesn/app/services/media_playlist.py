"""Passive parsers for local MPEG-TS audio VOD and single live windows.

Accept only ASCII, LF or CRLF, version 3, target 1..600 and media sequence.
VOD requires sequence 0, explicit VOD and a final ENDLIST. Live snapshots
forbid PLAYLIST-TYPE and may optionally end with ENDLIST. Each
EXTINF has a positive decimal duration with at most six fractional digits, an
empty title and one unique local .ts basename.
No other tags, comments, blank lines, escapes or URI syntax are supported.

This validates only the manifest. It never opens a segment, detects a codec,
verifies actual duration or proves that the underlying bytes are unencrypted.
The caller must separately constrain the file set, file types and byte budget.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

_MAX_BYTES = 64 * 1024
_MAX_SEGMENTS = 100
_MAX_SECONDS = 600
_MAX_SEQUENCE = 2_147_483_647
_SECOND_US = 1_000_000
_TARGET = re.compile(rb"#EXT-X-TARGETDURATION:([1-9][0-9]{0,2})")
_SEQUENCE = re.compile(rb"#EXT-X-MEDIA-SEQUENCE:(0|[1-9][0-9]{0,9})")
_DURATION = re.compile(rb"#EXTINF:(0|[1-9][0-9]{0,2})(?:\.([0-9]{1,6}))?,")
_NAME = re.compile(rb"[A-Za-z0-9][A-Za-z0-9_-]{0,95}\.ts")
_DEVICE = re.compile(rb"(?:aux|con|nul|prn|com[1-9]|lpt[1-9])\.ts", re.IGNORECASE)


class PlaylistError(ValueError):
    """Single public rejection reason. Never include a filename or tag value."""

    def __init__(self) -> None:
        super().__init__("Invalid or unsupported local VOD playlist")


class WindowError(ValueError):
    """Fixed local window rejection, independent of the VOD API."""

    def __init__(self) -> None:
        super().__init__("Invalid or unsupported local HLS window")


@dataclass(frozen=True, slots=True)
class Segment:
    name: str
    duration_us: int


@dataclass(frozen=True, slots=True)
class PlaylistWindow:
    sequence: int
    target_seconds: int
    segments: tuple[Segment, ...]
    ended: bool


def parse_window(manifest: bytes) -> PlaylistWindow:
    """Validate one bounded snapshot. Never fetch, poll or compare sequences."""
    return _parse(manifest, vod=False)[0]


def local_segments(manifest: bytes) -> tuple[str, ...]:
    """Return all basenames in manifest order or reject the entire input."""
    return validated_vod(manifest)[0]


def validated_vod(manifest: bytes) -> tuple[tuple[str, ...], int]:
    """Return ordered basenames and the exact sum of EXTINF durations in microseconds.

    The sum is declared, not measured. Limits: 64 KiB, 1..100 segments, 600 s. Stems
    contain 1..96 ASCII letters/digits, underscores or hyphens, beginning
    with a letter/digit. Reject case aliases and reserved device basenames.
    """
    window, total_us = _parse(manifest, vod=True)
    return tuple(segment.name for segment in window.segments), total_us


def _parse(manifest: bytes, *, vod: bool) -> tuple[PlaylistWindow, int]:
    reject = PlaylistError if vod else WindowError
    if type(manifest) is not bytes or len(manifest) > _MAX_BYTES or not manifest.isascii():
        raise reject()

    # Never strip lines or interpret arbitrary control bytes as line breaks.
    # Cap even the number of short strings created by an all-newline input.
    eol = b"\r\n" if b"\r" in manifest else b"\n"
    header = 5 if vod else 4
    max_lines = header + 2 * _MAX_SEGMENTS + 1
    lines = manifest.removesuffix(eol).split(eol, max_lines)
    ended = lines[-1] == b"#EXT-X-ENDLIST"
    stop = len(lines) - int(ended)
    count, remainder = divmod(stop - header, 2)
    if not 1 <= count <= _MAX_SEGMENTS or remainder:
        raise reject()
    target = _TARGET.fullmatch(lines[2])
    sequence = _SEQUENCE.fullmatch(lines[3])
    if (
        lines[0] != b"#EXTM3U"
        or lines[1] != b"#EXT-X-VERSION:3"
        or target is None
        or sequence is None
        or (vod and (not ended or sequence[1] != b"0" or lines[4] != b"#EXT-X-PLAYLIST-TYPE:VOD"))
    ):
        raise reject()
    target_seconds = int(target[1])
    first = int(sequence[1])
    if target_seconds > _MAX_SECONDS or first + count - 1 > _MAX_SEQUENCE:
        raise reject()

    total_us = 0
    segments: list[Segment] = []
    seen: set[bytes] = set()
    for index in range(header, stop, 2):
        duration = _DURATION.fullmatch(lines[index])
        name = lines[index + 1]
        if duration is None or not _NAME.fullmatch(name) or _DEVICE.fullmatch(name):
            raise reject()
        fraction = (duration[2] or b"").ljust(6, b"0")
        micros = int(duration[1]) * _SECOND_US + int(fraction)
        total_us += micros
        # A nominal one-second segment may span 1.002667 s at AAC frame
        # boundaries. Compare the rounded target, but sum exact microseconds.
        rounded = (micros + _SECOND_US // 2) // _SECOND_US
        if micros == 0 or rounded > target_seconds or total_us > _MAX_SECONDS * _SECOND_US:
            raise reject()
        key = name.lower()
        if key in seen:
            raise reject()
        seen.add(key)
        segments.append(Segment(name.decode("ascii"), micros))
    return PlaylistWindow(first, target_seconds, tuple(segments), ended), total_us
