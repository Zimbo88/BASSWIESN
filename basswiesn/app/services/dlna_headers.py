"""Bounded media identification, never a decoder or evidence of audible playback."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

from basswiesn.app.services.dlna_formats import AudioProperties


class InvalidAudio(ValueError):
    """Missing, ambiguous, truncated or unsupported stream metadata."""


def _require(condition: bool) -> None:
    if not condition:
        raise InvalidAudio()


def _uint(buf: bytes, pos: int, length: int, endian: Literal["little", "big"] = "little") -> int:
    _require(pos >= 0 and length > 0 and pos + length <= len(buf))
    return int.from_bytes(buf[pos:pos + length], endian)


def _flac(buf: bytes) -> AudioProperties:
    # First block must be a complete 34-byte STREAMINFO, regardless of cover size.
    _require(len(buf) >= 42 and buf[:4] == b"fLaC" and buf[4] & 127 == 0 and _uint(buf, 5, 3, "big") == 34)
    packed = _uint(buf, 18, 8, "big")
    return AudioProperties("flac", packed >> 44, ((packed >> 41) & 7) + 1, ((packed >> 36) & 31) + 1)


def _ogg(buf: bytes) -> AudioProperties:
    # Only the very first beginning-of-stream packet identifies Vorbis.
    # An .ogg extension or a Vorbis comment in Opus is not sufficient.
    _require(len(buf) >= 28 and buf[:6] == b"OggS\x00\x02" and buf[26] > 0 and buf[27] == 30)
    pos = 27 + buf[26]
    _require(pos + 30 <= len(buf) and buf[pos:pos+7] == b"\x01vorbis" and _uint(buf, pos+7, 4) == 0)
    return AudioProperties("vorbis", _uint(buf, pos+12, 4), buf[pos+11])


def _wav(buf: bytes) -> AudioProperties:
    _require(buf[:4] == b"RIFF" and buf[8:12] == b"WAVE")
    pos = 12
    while pos + 8 <= len(buf):
        length = _uint(buf, pos + 4, 4)
        if buf[pos:pos+4] == b"fmt ":
            _require(16 <= length <= len(buf) - pos - 8)
            header = buf[pos+8:pos+8+length]
            tag = _uint(header, 0, 2)
            if tag == 0xfffe:  # WAVE_FORMAT_EXTENSIBLE with the PCM subformat
                _require(length >= 40 and header[24:40] == bytes.fromhex("0100000000001000800000aa00389b71"))
            else:
                _require(tag == 1)
            channels, rate, bits = _uint(header, 2, 2), _uint(header, 4, 4), _uint(header, 14, 2)
            _require(_uint(header, 12, 2) * 8 == channels * bits)
            return AudioProperties("pcm", rate, channels, bits)
        pos += 8 + length + (length & 1)
    raise InvalidAudio()


def _wma(buf: bytes) -> AudioProperties:
    # ASF stream properties contain a WAVEFORMATEX descriptor. Do not route
    # ASF video, WMA Pro/Lossless/Voice or encrypted streams as WMA Standard.
    _require(buf[:16] == bytes.fromhex("3026b2758e66cf11a6d900aa0062ce6c"))
    size, count = _uint(buf, 16, 8), _uint(buf, 24, 4)
    _require(30 <= size <= len(buf) and count <= 256)
    pos = 30
    audio = None
    for _ in range(count):
        obj = buf[pos:pos+16]
        length = _uint(buf, pos+16, 8)
        _require(24 <= length <= size-pos)
        if obj == bytes.fromhex("9107dcb7b7a9cf118ee600c00c205365"):
            _require(audio is None and length >= 94)
            _require(buf[pos+24:pos+40] == bytes.fromhex("409e69f84d5bcf11a8fd00805f5c442b"))
            _require(not (_uint(buf, pos+72, 2) & 0x8000))
            _require(_uint(buf, pos+78, 2) in (0x160, 0x161))
            audio = AudioProperties("wma", _uint(buf, pos+82, 4), _uint(buf, pos+80, 2))
        elif obj in (bytes.fromhex("fbb3112223bdd211b4b700a0c955fc6e"),
                     bytes.fromhex("14e68a298226174cb935dae07ee9289c")):
            raise InvalidAudio()
        pos += length
    if audio is None or pos != size:
        raise InvalidAudio()
    return audio


def _box(data: bytes, pos: int) -> tuple[bytes, int, int]:
    size = _uint(data, pos, 4, "big")
    header = 8
    if size == 1:
        header, size = 16, _uint(data, pos+8, 8, "big")
    _require(size >= header and len(data) >= pos+header)
    return data[pos+4:pos+8], pos+header, pos+size


def movie_offset(buf: bytes) -> int | None:
    """Locate trailing MP4 metadata without reading the whole mdat payload."""
    _require(buf[4:8] == b"ftyp")
    pos = 0
    while pos < len(buf):
        if len(buf)-pos < 16:
            return pos
        label, start, end = _box(buf, pos)
        if label == b"moov":
            return None if end <= len(buf) else pos
        if end >= len(buf):
            _require(label == b"mdat")
            return end
        pos = end
    raise InvalidAudio()


def _children(buf: bytes, name: bytes) -> Iterator[bytes]:
    pos = 0
    while pos < len(buf):
        label, start, end = _box(buf, pos)
        _require(end <= len(buf))
        if label == name:
            yield buf[start:end]
        pos = end


def _one(buf: bytes, name: bytes) -> bytes:
    matches = _children(buf, name)
    match = next(matches, None)
    if match is None or next(matches, None) is not None:
        raise InvalidAudio()
    return match


def _descriptor(buf: bytes, pos: int, tag: int) -> bytes:
    _require(_uint(buf, pos, 1) == tag)
    length = 0
    for _ in range(4):
        pos += 1
        byte = _uint(buf, pos, 1)
        length = (length << 7) | (byte & 127)
        if not byte & 128:
            _require(pos+1+length <= len(buf))
            return buf[pos+1:pos+1+length]
    raise InvalidAudio()


_AAC_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)


def _aac_config(config: bytes, entry_rate: int, entry_channels: int) -> AudioProperties:
    # An MP4 sample entry can carry the AAC core rate, even when SBR doubles
    # the output rate. Parse only the defined AudioSpecificConfig positions:
    # looking for an arbitrary sync marker would allow unrelated data to match.
    _require(2 <= len(config) <= 64)
    data = int.from_bytes(config, "big")

    def read(offset: int, width: int) -> int:
        shift = len(config)*8 - offset - width
        _require(shift >= 0)
        return (data >> shift) & ((1 << width) - 1)

    def rate(offset: int) -> int:
        index = read(offset, 4)
        _require(index < len(_AAC_RATES))
        return _AAC_RATES[index]

    profile = read(0, 5)
    core = rate(5)
    channels = read(9, 4)
    _require(channels in (1, 2) and entry_channels in (1, 2))
    output, sbr, ps = core, False, False
    if profile in (5, 29):
        output, sbr, ps = rate(13), True, profile == 29
        _require(read(17, 5) == 2 and read(23, 2) == 0)
    else:
        _require(profile == 2 and read(14, 2) == 0)
        if len(config) >= 4 and read(16, 11) == 0x2B7:
            _require(read(27, 5) == 5)
            if read(32, 1):
                output, sbr = rate(33), True
                if len(config) >= 6 and read(37, 11) == 0x548:
                    ps = bool(read(48, 1))
    _require(output in (core, core*2) and entry_rate in (core, output))
    _require(not ps or channels == 1)
    return AudioProperties("he-aac" if sbr else "aac", output, 2 if ps else channels)


def _aac_profile(extra: bytes, entry_rate: int, entry_channels: int) -> AudioProperties:
    # mp4a alone can denote other MPEG codecs. Require a supported audio
    # object type in the elementary-stream descriptor, not a byte substring.
    es = _descriptor(_one(extra, b"esds"), 4, 3)
    _require(len(es) >= 3 and not (es[2] & 0xE0))
    decoder = _descriptor(es, 3, 4)
    _require(len(decoder) >= 13 and decoder[0] in (0x40, 0x67) and decoder[1] >> 2 == 5)
    config = _descriptor(decoder, 13, 5)
    return _aac_config(config, entry_rate, entry_channels)


def _m4a(buf: bytes) -> AudioProperties:
    pos = 0
    while True:
        label, start, end = _box(buf, pos)
        if label == b"moov":
            _require(end <= len(buf))
            break
        pos = end
    # A single audio track, one unprotected sample description. Deliberately
    # leave video, fragmented/encrypted and ambiguous multi-track files out.
    movie = buf[start:end]
    _require(not any(_children(movie, b"mvex")))
    media = _one(_one(movie, b"trak"), b"mdia")
    _require(_one(media, b"hdlr")[8:12] == b"soun")
    stsd = _one(_one(_one(media, b"minf"), b"stbl"), b"stsd")
    _require(_uint(stsd, 4, 4, "big") == 1)
    codec, offset, end = _box(stsd, 8)
    _require(end == len(stsd) and codec in {b"mp4a", b"alac"})
    entry = stsd[offset:end]
    _require(len(entry) >= 28 and entry[8:10] == b"\x00\x00")
    extra = entry[28:]
    _require(not any(_children(extra, b"sinf")))
    if codec == b"alac":
        config = _one(extra, b"alac")
        _require(len(config) == 28)
        return AudioProperties("alac", _uint(config, 24, 4, "big"), config[13], config[9])
    return _aac_profile(extra, _uint(entry, 24, 2, "big"), _uint(entry, 16, 2, "big"))


def identify(fmt: str, data: bytes) -> AudioProperties:
    reader = {"flac": _flac, "wav": _wav, "ogg": _ogg, "wma": _wma, "m4a": _m4a}.get(fmt)
    if reader is None:
        raise InvalidAudio()
    return reader(data)
