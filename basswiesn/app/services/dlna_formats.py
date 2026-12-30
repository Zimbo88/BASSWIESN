"""DLNA catalogue policy. A server declaration is not a decoded media file."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

ITEM_PREFIX = "dlna_item:"

# Preserve the old automatic choice. An explicit format never falls through.
PREFERENCE = ("mp3", "aac", "flac", "wav", "m4a", "ogg", "wma")
INSPECT = frozenset({"flac", "wav", "m4a", "ogg", "wma"})
FORMATS = {
    "audio/mpeg": "mp3", "audio/mp3": "mp3",
    "audio/aac": "aac", "audio/aacp": "aac", "audio/x-aac": "aac", "audio/vnd.dlna.adts": "aac",
    "audio/flac": "flac", "audio/x-flac": "flac",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/vnd.wave": "wav",
    "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a",
    "audio/ogg": "ogg", "application/ogg": "ogg", "audio/vorbis": "ogg",
    "audio/x-ms-wma": "wma", "audio/wma": "wma",
}
_MIME = {"mp3": "audio/mpeg", "aac": "audio/aac", "flac": "audio/flac", "wav": "audio/wav",
         "m4a": "audio/mp4", "ogg": "audio/ogg", "wma": "audio/x-ms-wma"}
_DEFAULTS = {"mp3": "mp3", "aac": "aac", "flac": "flac", "wav": "pcm", "ogg": "vorbis", "wma": "wma"}
_CODECS = {
    "mp3": {"mp3", "mp4a.6b", "mp4a.69"}, "aac": {"aac", "mp4a.40.2", "aac-lc"},
    "he-aac": {"he-aac", "heaac", "aac+", "mp4a.40.5", "mp4a.40.29"},
    "flac": {"flac"}, "pcm": {"pcm", "1", "pcm_s16le", "pcm_s24le"},
    "alac": {"alac"}, "vorbis": {"vorbis"}, "wma": {"wma", "wmav1", "wmav2"},
}


@dataclass(frozen=True)
class AudioProperties:
    codec: str
    sample_rate_hz: int
    channels: int
    bits_per_sample: int | None = None

    def signature(self) -> str:
        return f"{self.codec}:{self.sample_rate_hz}:{self.channels}:{self.bits_per_sample or 0}"


def rejection(fmt: str, rate: int | None, channels: int | None, bits: int | None) -> str:
    if channels is not None and (channels not in (1, 2) or (fmt == "flac" and channels != 2)):
        return "CHANNELS"
    # Firmware 27.0.6 enters the unsupported-rate path at 96000, not 96001.
    if rate is not None and not 7350 <= rate < 96000:
        return "SAMPLE_RATE"
    if bits is not None and fmt in {"flac", "wav", "m4a"} and bits not in (16, 24):
        return "BIT_DEPTH"
    return ""


def declared_codec(fmt: str, content_type: str) -> str | None:
    """Return None for an incompatible explicit codec, '' for an unspecified one."""
    params = [part.partition("=") for part in content_type.split(";")[1:]]
    values = [value.strip().strip('"').lower() for key, _, value in params
              if key.strip().lower() in {"codec", "codecs"}]
    if not values:
        return ""
    if len(values) != 1:
        return None
    codec = next((name for name, labels in _CODECS.items() if values[0] in labels), "")
    allowed = {"aac": {"aac", "he-aac"}, "m4a": {"aac", "he-aac", "alac"}}
    return codec if codec and codec in allowed.get(fmt, {_DEFAULTS.get(fmt, "")}) else None


def _number(attrs: Mapping[str, str], key: str) -> int | None:
    value = attrs.get(key, "").strip()
    if not value or value == "0":
        return None  # Many servers use zero for an unknown optional property.
    return int(value) if re.fullmatch(r"[0-9]{1,9}", value) else -1


def catalogue_format(content_type: str, flags: str, attrs: Mapping[str, str]) -> dict[str, str]:
    mime = content_type.partition(";")[0].strip().lower()
    fmt = FORMATS.get(mime, "")
    details = {"mime": _MIME.get(fmt, mime), "format": fmt}
    if not fmt:
        return details
    rate = _number(attrs, "sampleFrequency")
    channels = _number(attrs, "nrAudioChannels")
    bits = _number(attrs, "bitsPerSample")
    bitrate = _number(attrs, "bitrate")
    codec = declared_codec(fmt, content_type)
    reason = rejection(fmt, rate, channels, bits)
    profile = next((flag.strip().upper().partition("=")[2] for flag in flags.split(";")
                    if flag.strip().upper().startswith("DLNA.ORG_PN=")), "")
    if codec is None or profile.startswith(("WMAPRO", "WMALSL", "WMALOSSLESS", "OPUS")):
        reason = "CODEC"
    if attrs.get("protection", "").strip() or "DTCP1HOST" in flags.upper():
        reason = "PROTECTED"
    if reason:
        details.update(format="", reason=reason)
    if codec:
        details["codec"] = codec
    elif fmt == "aac" and (mime == "audio/aacp" or "DLNA.ORG_PN=HEAAC" in flags.upper()):
        details["codec"] = "he-aac"
    for key, number in (("sample_rate_hz", rate), ("channels", channels), ("bits_per_sample", bits),
                        ("bitrate_bps", bitrate * 8 if bitrate else None)):
        if number and number > 0:
            details[key] = str(number)
    return details


def summary(resource: Mapping[str, str]) -> dict[str, str | int | None]:
    fmt = resource["format"]
    result: dict[str, str | int | None] = {"format": fmt, "codec": resource.get("codec", _DEFAULTS.get(fmt))}
    for key in ("sample_rate_hz", "channels", "bits_per_sample", "bitrate_bps"):
        result[key] = int(resource[key]) if key in resource else None
    return result
