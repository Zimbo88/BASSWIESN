"""Synthetic, fully in-memory FFmpeg media playlist tests."""

from __future__ import annotations

import builtins
import io
import socket
from pathlib import Path
from typing import NoReturn

import pytest

from basswiesn.app.services.media_playlist import PlaylistError, local_segments, validated_vod

pytestmark = pytest.mark.unit

# AAC 48 kHz, -hls_time 2 -hls_segment_type mpegts -hls_playlist_type vod.
# Text only; no segment fixture is needed or consulted.
_SAMPLE = b"""#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:0
#EXT-X-PLAYLIST-TYPE:VOD
#EXTINF:2.005333,
part000.ts
#EXTINF:0.516000,
part001.ts
#EXT-X-ENDLIST
"""


def _manifest(*durations: str, target: int = 1) -> bytes:
    lines = _SAMPLE.splitlines()[:5]
    lines[2] = f"#EXT-X-TARGETDURATION:{target}".encode()
    for i, duration in enumerate(durations):
        lines.extend((f"#EXTINF:{duration},".encode(), f"part{i:03d}.ts".encode()))
    lines.append(b"#EXT-X-ENDLIST")
    return b"\n".join(lines)


def _reject(manifest: bytes) -> None:
    for parse in (local_segments, validated_vod):
        with pytest.raises(PlaylistError) as caught:
            parse(manifest)
        assert caught.value.args == ("Invalid or unsupported local VOD playlist",)
        assert caught.value.__context__ is None


def test_declared_duration_is_the_exact_extinf_sum_not_a_rounded_target() -> None:
    assert validated_vod(_SAMPLE) == (("part000.ts", "part001.ts"), 2_521_333)
    names, total_us = validated_vod(_manifest("1", "0.5", "0.02", "0.000001"))
    assert names == ("part000.ts", "part001.ts", "part002.ts", "part003.ts")
    assert type(total_us) is int and total_us == 1_520_001
    assert validated_vod(_manifest(*(["0.000001"] * 100)))[1] == 100
    assert validated_vod(_manifest(*(["6"] * 100), target=6))[1] == 600_000_000


def test_order_and_short_ffmpeg_segments() -> None:
    assert local_segments(_SAMPLE) == ("part000.ts", "part001.ts")
    crlf = _SAMPLE.replace(b"\n", b"\r\n").replace(b"part000", b"Z9_part-0")
    assert local_segments(crlf) == ("Z9_part-0.ts", "part001.ts")
    assert local_segments(_manifest("1.002667", "1.002667", "0.021333")) == (
        "part000.ts",
        "part001.ts",
        "part002.ts",
    )
    for duration in ("0.821333", "1.221333", "1", "0.000001", "1.499999"):
        assert local_segments(_manifest(duration)) == ("part000.ts",)


def test_no_io_and_no_output_before_final_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("The parser must not open paths or use sockets")

    # Restrict patches to this call so pytest itself can still report failures.
    with monkeypatch.context() as scoped:
        scoped.setattr(builtins, "open", forbidden)
        scoped.setattr(io, "open", forbidden)
        scoped.setattr(Path, "stat", forbidden)
        scoped.setattr(socket, "socket", forbidden)
        scoped.setattr(socket, "getaddrinfo", forbidden)
        assert local_segments(_SAMPLE) == ("part000.ts", "part001.ts")
        _reject(_manifest(*(["1"] * 100)).replace(b"part099.ts", b"../secret.ts"))


def test_budgets_are_inclusive_and_use_exact_microseconds() -> None:
    full = _manifest(*(["6"] * 100), target=6)
    assert len(local_segments(full)) == 100
    assert local_segments(_manifest("600", target=600)) == ("part000.ts",)
    long_name = b"A" * 96 + b".ts"
    assert local_segments(_SAMPLE.replace(b"part000.ts", long_name))[0] == long_name.decode()
    _reject(_SAMPLE.replace(b"part000.ts", b"A" + long_name))
    _reject(_manifest(*(["1"] * 101)))
    _reject(full.replace(b"6,", b"6.000001,", 1))
    _reject(_manifest("600.000001", target=600))
    _reject(_manifest("1.5"))
    _reject(_manifest("0.001", target=0))
    _reject(_manifest("1", target=601))
    _reject(b"\n" * 65536)
    _reject(_SAMPLE + b"x" * 65536)
    _reject(_manifest("9" * 5000))


@pytest.mark.parametrize(
    "name",
    [
        b"",
        b".ts",
        b"-flag.ts",
        b"part000.ts",
        b"PART000.ts",
        b"x.TS",
        b"1.aac",
        b"x.m4s",
        b"part.m3u8",
        b".hidden.ts",
        b"..",
        b"./part.ts",
        b"../part.ts",
        b"a/b.ts",
        b"/part.ts",
        b"C:\\x.ts",
        b"\\\\share\\x.ts",
        b"//host/part.ts",
        b"https://host/part.ts",
        b"file:priv.ts",
        b"data:text/plain,x.ts",
        b"www.example.ts",
        b"example.org/video.ts",
        b"a:b.ts",
        b"part.ts?token=raw",
        b"part.ts#raw",
        b"a%2fb.ts",
        b"%2e%2e.ts",
        b"x\0.ts",
        b"part .ts",
        b"part.ts ",
        b"\tpart.ts",
        b"<tag>.ts",
        b'"quoted.ts"',
        b"a\xc3\xbc.ts",
        b"CON.ts",
        b"aux.ts",
        b"lpT1.ts",
        b"nul.ts",
    ],
)
def test_reject_unsafe_names_and_aliases(name: bytes) -> None:
    _reject(_SAMPLE.replace(b"part001.ts", name))


@pytest.mark.parametrize(
    "duration",
    [
        "",
        "-1",
        "0",
        "0.000000",
        "01",
        ".5",
        "1.",
        "0.0000001",
        "1e1",
        "+1",
        " 1",
        "NaN",
        "inf",
        "1,",
        "1\t",
        "1,Title",
        "1.0,https://example.invalid/path",
    ],
)
def test_reject_titles_and_malformed_durations(duration: str) -> None:
    _reject(_manifest(duration))


@pytest.mark.parametrize(
    "tag",
    [
        b'#EXT-X-KEY:METHOD=AES-128,URI="https://invalid.example/key?raw"',
        b"#EXT-X-KEY:METHOD=NONE",
        b'#EXT-X-SESSION-KEY:METHOD=SAMPLE-AES,URI="secret"',
        b"#EXT-X-STREAM-INF:BANDWIDTH=160000",
        b'#EXT-X-MEDIA:TYPE=AUDIO,URI="other.m3u8"',
        b"#EXT-X-BYTERANGE:123@456",
        b"#EXT-X-DISCONTINUITY",
        b"#EXT-X-DISCONTINUITY-SEQUENCE:0",
        b'#EXT-X-MAP:URI="init.mp4"',
        b"#EXT-X-INDEPENDENT-SEGMENTS",
        b"#EXT-X-PROGRAM-DATE-TIME:2026-01-01T10:00:00Z",
        b"#EXT-X-GAP",
        b'#EXT-X-PART:DURATION=0.1,URI="part.ts"',
        b"#EXT-X-ENDLIST",
        b"#EXTM3U",
        b"#EXT-X-TARGETDURATION:1",
        b"#opaque",
    ],
)
def test_unlisted_directives_are_rejected_even_between_valid_pairs(tag: bytes) -> None:
    # Preserve the line count parity: rejection must not rely on an odd length.
    injection = tag + b"\nextra.ts\n"
    _reject(_SAMPLE.replace(b"#EXTINF:0.", injection + b"#EXTINF:0."))


def test_reject_broken_structure_and_non_bytes() -> None:
    rows = _SAMPLE.splitlines()
    for i in range(len(rows)):
        _reject(b"\n".join(rows[:i] + rows[i + 1 :]))
    for broken in (
        b"",
        _manifest(),
        b"\xef\xbb\xbf" + _SAMPLE,
        b"\n" + _SAMPLE,
        _SAMPLE + b"\n",
        _SAMPLE + _SAMPLE,
        _SAMPLE + b"#EXTINF:1,\nx.ts\n",
        _SAMPLE.replace(b"\n", b"\r"),
        _SAMPLE.replace(b"\n", b"\r\n", 1),
        _SAMPLE.replace(b"\n", b"\v"),
        _SAMPLE.replace(b"VOD", b"EVENT"),
        _SAMPLE.replace(b"VERSION:3", b"VERSION:7"),
        _SAMPLE.replace(b"SEQUENCE:0", b"SEQUENCE:1"),
        _SAMPLE.replace(b"2.005333,", b"2"),
        _SAMPLE.replace(b"#EXTINF:0.516000,\npart001.ts", b"part001.ts\n#EXTINF:0.516000,"),
        b"\n".join([rows[0], rows[2], rows[1], *rows[3:]]),
    ):
        _reject(broken)
    for wrong_type in (None, "not bytes", bytearray(_SAMPLE), memoryview(_SAMPLE)):
        _reject(wrong_type)  # type: ignore[arg-type]
