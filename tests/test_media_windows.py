"""Synthetic, in-memory tests for single HLS windows. No segment files."""
from __future__ import annotations

import builtins
from dataclasses import FrozenInstanceError
import io
from pathlib import Path
import socket
from typing import NoReturn, cast

import pytest

from basswiesn.app.services.media_playlist import (
    PlaylistError, PlaylistWindow, Segment, WindowError, parse_window, validated_vod,
)

pytestmark = pytest.mark.unit

_HEADER = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:"
_PAIRS = b"\n#EXTINF:2.005333,\npart_7.ts\n#EXTINF:0.000001,\nB-8.ts"
_LIVE = _HEADER + b"7" + _PAIRS
_END = b"\n#EXT-X-ENDLIST"


def _reject(manifest: object) -> None:
    with pytest.raises(WindowError) as caught:
        parse_window(cast(bytes, manifest))
    assert caught.value.args == ("Invalid or unsupported local HLS window",)
    assert caught.value.__context__ is None


@pytest.mark.parametrize("ended", [True, False])
@pytest.mark.parametrize("ending", [b"\n", b"\r\n"])
def test_snapshot_is_ordered_immutable_and_exact(ended: bool, ending: bytes) -> None:
    data = (_LIVE + (_END if ended else b"")).replace(b"\n", ending)
    result = parse_window(data)
    assert result == parse_window(data + ending) == PlaylistWindow(
        7, 2, (Segment("part_7.ts", 2_005_333), Segment("B-8.ts", 1)), ended,
    )
    with pytest.raises(FrozenInstanceError):
        setattr(result, "sequence", 0)
    with pytest.raises(FrozenInstanceError):
        setattr(result.segments[0], "duration_us", 0)


def test_live_and_explicit_vod_are_distinct_even_if_sequence_zero_and_ended() -> None:
    ended = _HEADER + b"0" + _PAIRS + _END
    vod = _HEADER + b"0\n#EXT-X-PLAYLIST-TYPE:VOD" + _PAIRS + _END
    assert parse_window(ended).sequence == 0
    with pytest.raises(PlaylistError) as error:
        validated_vod(ended)
    assert str(error.value) == "Invalid or unsupported local VOD playlist"
    assert validated_vod(vod) == (("part_7.ts", "B-8.ts"), 2_005_334)
    _reject(vod)
    _reject(vod.replace(b":VOD", b":EVENT"))


def test_last_segment_number_and_exact_budgets_are_inclusive() -> None:
    assert parse_window(_HEADER + b"2147483647\n#EXTINF:1,\nlast.ts").sequence == 2_147_483_647
    _reject(_HEADER + b"2147483647" + _PAIRS)
    _reject(_HEADER + b"2147483647" + _PAIRS + _END)
    header = _HEADER.replace(b"DURATION:2", b"DURATION:6")
    pairs = b"".join(f"\n#EXTINF:6,\ns{i}.ts".encode() for i in range(100))
    full = header + b"2147483548" + pairs
    assert len(parse_window(full).segments) == len(parse_window(full + _END).segments) == 100
    _reject(header + b"2147483549" + pairs)
    _reject(full.replace(b"6,", b"6.000001,", 1))
    _reject(header + b"0" + pairs.replace(b"6,", b"1,") + b"\n#EXTINF:1,\ns101.ts")
    _reject(header + b"0")
    _reject(header + b"0" + _END)


@pytest.mark.parametrize("value", [b"", b"01", b"00", b"+7", b"-1", b" 1", b"1.0", b"2147483648", b"9" * 5000])
def test_media_sequence_is_bounded_canonical_decimal(value: bytes) -> None:
    _reject(_HEADER + value + _PAIRS)


def test_strict_structure_and_names_without_echoing_input() -> None:
    rows = _LIVE.splitlines()
    for bad in (
        None, bytearray(_LIVE), memoryview(_LIVE), "not bytes", b"", b"\n" * 65537, b"\xef\xbb\xbf" + _LIVE,
        _LIVE.replace(b"\n", b"\r\n", 1), _LIVE + _END + b"\n\n", _LIVE + _END + _END,
        _LIVE.replace(b"VERSION:3", b"VERSION:4"), b"\n".join([rows[0], rows[2], rows[1], *rows[3:]]),
        _LIVE.replace(b"2.005333,", b"2.5,"), _LIVE.replace(b"0.000001,", b"0,"),
        _LIVE.replace(b"0.000001,", b"1,private-title"), _LIVE.replace(b"TARGETDURATION:2", b"TARGETDURATION:601"),
    ):
        _reject(bad)
    for tag in (b'#EXT-X-KEY:METHOD=AES-128,URI="private"', b"#EXT-X-KEY:METHOD=NONE",
                b"#EXT-X-DISCONTINUITY", b"#EXT-X-PLAYLIST-TYPE:EVENT", b"#EXT-X-ENDLIST",
                b"#EXT-X-MEDIA-SEQUENCE:8", b"#EXT-X-BYTERANGE:4@0", b"#other"):
        _reject(_LIVE.replace(b"#EXTINF:0", tag + b"\nextra.ts\n#EXTINF:0"))
    for name in (b"../secret.ts", b"file:secret.ts", b"https://example.invalid/secret.ts", b"part%20.ts",
                 b"PaRt_7.ts", b"Nul.ts", b"p.ts?secret", b"a" * 97 + b".ts", b"\xc3\xa4.ts"):
        _reject(_LIVE.replace(b"B-8.ts", name))


def test_no_io_for_valid_or_rejected_snapshots(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("manifest parsing must not access the filesystem or network")

    with monkeypatch.context() as scoped:
        scoped.setattr(builtins, "open", forbidden)
        scoped.setattr(io, "open", forbidden)
        scoped.setattr(Path, "stat", forbidden)
        scoped.setattr(socket, "socket", forbidden)
        scoped.setattr(socket, "getaddrinfo", forbidden)
        assert parse_window(_LIVE).segments[1].name == "B-8.ts"
        _reject(_LIVE + b"\n#EXTINF:1,\nhttps://example.invalid/private.ts")
