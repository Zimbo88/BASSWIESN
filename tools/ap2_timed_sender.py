"""Pinned inputs for isolated test senders. No discovery or downloads."""
from __future__ import annotations

from array import array
import math
from hashlib import sha256
from pathlib import Path
import struct
import sys

SAMPLE_SECONDS = 6
SAMPLE_BYTES = SAMPLE_SECONDS * 48_000 * 2 * 4

# github.com/music-assistant/airplay-cli/releases/tag/v0.5.11, Linux assets.
# v0.5.8 sends SSRC=0 for buffered PTP; the pinned receiver drops such audio.
_RELEASES = {'0.5.11': {
    'aarch64': 'a6d467ac638225d520435e6ee7328e15555646e84b99a3c882aac8c7ee96ca22',
    'x86_64': 'a85324aeb3d31c908c04a5ef0fff190ecd77328ab9594359b1bf430e617ff179',
}, '0.5.30': {
    'aarch64': '5d021171d0d43dda2377899102edfbc2a0af0b8dc9bb0cc412e03c9a173a2dc5',
    'x86_64': '28b431797d62691bea6846ee42650936313f00d9433764ea1d683b4e79f54c2d',
}}


def sender_version(path: Path, machine: str) -> str:
    if path.is_file() and path.stat().st_size <= 8 * 1024 * 1024:
        digest = sha256(path.read_bytes()).hexdigest()
        for version, hashes in _RELEASES.items():
            if digest == hashes.get(machine):
                return version
    raise ValueError('SENDER_BINARY_MISMATCH')


def signal(index: int, buffered: bool) -> tuple[bytes, int]:
    """Return one second and 20 ms chunk size. 24-bit CLI input uses s32le."""
    if index not in (0, 1):
        raise ValueError('FIXTURE_ROOM_REQUIRED')
    rate, fmt, scale = (48000, '<ii', 65536) if buffered else (44100, '<hh', 1)
    left, right = ((440, 660), (660, 440))[index]
    samples = bytearray()
    for n in range(rate):
        phase = 2 * math.pi * n / rate
        samples.extend(struct.pack(fmt, int(3276 * math.sin(left * phase)) * scale,
                                   int(3276 * math.sin(right * phase)) * scale))
    return bytes(samples), len(samples) // 50


class StereoEnvelope:
    """Keep 10 ms mean absolute levels, not the received audio or its metadata."""

    def __init__(self, rate: int) -> None:
        if rate not in (44_100, 48_000):
            raise ValueError('INVALID_SAMPLE_RATE')
        self.window = rate // 100
        self.channels: tuple[list[float], list[float]] = ([], [])
        self._sums = [0, 0]
        self._frames = 0

    def add(self, left: array, right: array) -> None:
        if len(left) != len(right):
            raise ValueError('UNPAIRED_CHANNELS')
        pos = 0
        while pos < len(left):
            end = min(len(left), pos + self.window - self._frames)
            for ch, samples in enumerate((left, right)):
                self._sums[ch] += sum(map(abs, samples[pos:end]))
            self._frames += end - pos
            pos = end
            if self._frames == self.window:
                for ch in range(2):
                    self.channels[ch].append(self._sums[ch] / self.window)
                self._frames = 0
                self._sums = [0, 0]


def sample_reference(pcm: bytes) -> StereoEnvelope:
    if len(pcm) != SAMPLE_BYTES:
        raise ValueError('SAMPLE_LENGTH_MISMATCH')
    samples = array('i', pcm)
    if sys.byteorder != 'little':
        samples.byteswap()
    result = StereoEnvelope(48_000)
    result.add(samples[::2], samples[1::2])
    if any(max(channel) - min(channel) < 1_000_000 for channel in result.channels):
        raise ValueError('SAMPLE_INSUFFICIENT_DYNAMICS')
    return result


def _correlation(reference: list[float], given: list[float]) -> float:
    # Gain and sample rate differ between the sender and the APRT pull.
    mean_a, mean_b = sum(reference) / len(reference), sum(given) / len(given)
    dot = aa = bb = 0.0
    for a, b in zip(reference, given, strict=True):
        a -= mean_a
        b -= mean_b
        dot += a * b
        aa += a * a
        bb += b * b
    return dot / math.sqrt(aa * bb) if aa and bb else 0.0


def cold_start_evidence(reference: StereoEnvelope, received: StereoEnvelope) -> dict[str, int | float]:
    """Estimate missing head from a middle section, never as a substitute for full verification."""
    # Align seconds 2–5. This keeps muted pre-roll out of the reference and
    # still yields evidence when the beginning never leaves the held output.
    first, end = 200, 500
    best, lag = 0.0, 0
    for i in range(min(len(c) for c in received.channels) - (end - first) + 1):
        score = min(_correlation(src[first:end], dst[i:i + end - first])
                    for src, dst in zip(reference.channels, received.channels, strict=True))
        if score > best:
            best, lag = score, i - first
    if best < .80:
        return {'middle_correlation': round(best, 3)}
    # Find the first non-silent window separately: a held output can
    # substitute zeros for an otherwise perfectly timed beginning.
    onset = next((i for i, pair in enumerate(zip(*received.channels)) if max(pair) > 2), None)
    if onset is None:
        return {}
    return {'middle_correlation': round(best, 3), 'alignment_ms': lag * 10,
            'first_signal_in_capture_ms': onset * 10, 'first_signal_source_position_ms': (onset - lag) * 10}


def sample_match(reference: StereoEnvelope, received: StereoEnvelope) -> tuple[int, float]:
    """Find a common offset; each channel must independently match the input."""
    # The first pull can start anywhere in a 10 ms bin. Compare rolling
    # 50 ms energy envelopes to avoid penalizing a half-bin phase offset.
    def smooth(levels: list[float]) -> list[float]:
        return [sum(levels[i:i + 5]) / 5 for i in range(len(levels) - 4)]

    refs = [smooth(c) for c in reference.channels]
    actual = [smooth(c) for c in received.channels]
    windows = SAMPLE_SECONDS * 100 - 4
    if any(len(channel) != windows for channel in refs):
        raise ValueError('SAMPLE_LENGTH_MISMATCH')
    best = (-1, 0.0)
    for offset in range(len(actual[0]) - windows + 1):
        score = min(_correlation(src, dst[offset:offset + windows])
                    for src, dst in zip(refs, actual, strict=True))
        if score > best[1]:
            best = (offset, score)
    if best[1] < .80:
        raise ValueError('SAMPLE_SIGNAL_MISMATCH')
    return best
