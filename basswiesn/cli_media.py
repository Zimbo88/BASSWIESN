"""Local, opt-in LAB audio adaptation. No serving, catalogue mutation or device selection."""
from __future__ import annotations

import argparse
import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, Iterator, Sequence
from contextlib import ExitStack, aclosing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import BinaryIO, NoReturn

from basswiesn.app.services.media_lab import Delivery, DeliveryError, distribute
from basswiesn.app.services.media_mp3 import MAX_CHUNK_BYTES, MP3Error, mp3_frames
from basswiesn.app.services.media_playlist import PlaylistError, validated_vod
from basswiesn.app.services.media_rehearsal import JoinDelivery, rehearse_join
from basswiesn.app.services.media_transcode import TranscodeError, available, transcode_mp3
from basswiesn.app.services.media_windows import MAX_WINDOWS, WindowError, WindowPlan, plan_windows
from basswiesn.cli_contract import Check, OfflineError, Report
from basswiesn.cli_storage import _fingerprint, _pinned_directory, private_artifact

_KINDS = {".mp3": "mp3", ".wav": "wav", ".flac": "flac", ".aac": "aac", ".m3u8": "mpegts"}
_INPUT_LIMIT = 128 * 1024 * 1024
_PASSTHROUGH_LIMIT = 32 * 1024 * 1024
_MANIFEST_LIMIT = 64 * 1024
_WINDOW_NAME = re.compile(
    r"(?!(?:aux|con|nul|prn|com[1-9]|lpt[1-9])\.)[a-z0-9][a-z0-9_-]{0,95}\.m3u8",
    re.ASCII | re.IGNORECASE,
)


def _invalid() -> OfflineError:
    return OfflineError("media.input", "Unsupported or changed local input.",
                        "Select a stable raw MP3, FLAC, PCM WAV, ADTS AAC or local MPEG-TS playlist.")


def _window_names(first: str, following: Sequence[str]) -> tuple[str, ...]:
    # Never normalize an argument into a basename: reject any path syntax.
    # Validate the entire ordered list before opening even the first file.
    if isinstance(following, (str, bytes)) or len(following) >= MAX_WINDOWS:
        raise _invalid()
    if not following:
        return ()
    names = (first, *following)
    if any(type(name) is not str or not _WINDOW_NAME.fullmatch(name) for name in names):
        raise _invalid()
    if len({name.lower() for name in names}) != len(names):
        raise _invalid()
    return names


def _manifest(stream: BinaryIO, initial: os.stat_result) -> bytes:
    if initial.st_size > _MANIFEST_LIMIT:
        raise _invalid()
    data = stream.read(_MANIFEST_LIMIT + 1)
    if len(data) != initial.st_size:
        raise _invalid()
    return data


def _open(directory: int, name: str, stack: ExitStack) -> tuple[BinaryIO, os.stat_result]:
    # Do not open a FIFO or device node while checking a segment name.
    before = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or not 0 < before.st_size <= _INPUT_LIMIT:
        raise _invalid()
    fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    stream = stack.enter_context(os.fdopen(fd, "rb"))
    if _fingerprint(os.fstat(fd)) != _fingerprint(before):
        raise _invalid()
    return stream, before


def _flac_duration_us(stream: BinaryIO) -> int | None:
    # Native FLAC begins with a 34-byte STREAMINFO block. Reading from the
    # pinned file avoids reopening it; rewind so the encoder sees every byte.
    header = stream.read(42)
    stream.seek(0)
    if (len(header) != 42 or header[:4] != b"fLaC" or header[4] & 0x7F
            or int.from_bytes(header[5:8], "big") != 34):
        raise _invalid()
    # Packed as 20 bits sample rate, 3 channels, 5 sample depth, 36 total
    # samples per channel. A streaming encoder can leave the count unknown.
    fields = int.from_bytes(header[18:26], "big")
    rate = fields >> 44
    samples = fields & ((1 << 36) - 1)
    if not rate:
        raise _invalid()
    return samples * 1_000_000 // rate if samples else None


async def _blocks(inputs: list[tuple[BinaryIO, os.stat_result]]) -> AsyncGenerator[bytes, None]:
    for stream, initial in inputs:
        remaining = initial.st_size
        while remaining:
            block = stream.read(min(remaining, MAX_CHUNK_BYTES))
            if not block:
                raise _invalid()
            remaining -= len(block)
            yield block


async def _passthrough(source: AsyncIterable[bytes]) -> AsyncGenerator[bytes, None]:
    async with aclosing(mp3_frames(source)) as frames:
        async for frame in frames:
            yield frame.data


async def _convert(
    inputs: list[tuple[BinaryIO, os.stat_result]], kind: str, readers: int, output: BinaryIO,
    *, join_after_frames: int | None = None,
) -> Delivery:
    async with aclosing(_blocks(inputs)) as blocks:
        if join_after_frames is not None:
            # Validate raw frames independently and preserve all original
            # reservoir dependencies. Do not re-encode raw audio for a join.
            if kind != "mp3" and not available():
                # The shared pump intentionally masks producer exceptions.
                raise TranscodeError("FFMPEG_UNAVAILABLE")
            encoded = _passthrough(blocks) if kind == "mp3" else transcode_mp3(blocks, kind, joinable=True)
            async with aclosing(encoded):
                try:
                    return await rehearse_join(encoded, readers, after_frames=join_after_frames, output=output)
                except MP3Error:
                    raise DeliveryError from None
        audio = _passthrough(blocks) if kind == "mp3" else transcode_mp3(blocks, kind)
        async with aclosing(audio):
            return await distribute(audio, readers, output=output)


def _check_copy(source: BinaryIO, output: BinaryIO, result: Delivery) -> None:
    # Verify both the staged bytes and the simulated distribution against
    # the original pinned input. No file is published before clean parser EOF.
    if not result.source_bytes or source.tell() != result.source_bytes:
        raise DeliveryError
    source.seek(0)
    output.seek(0)
    digest = hashlib.sha256()
    remaining = result.source_bytes
    while remaining:
        block = source.read(min(remaining, MAX_CHUNK_BYTES))
        if not block or output.read(len(block)) != block:
            raise DeliveryError
        digest.update(block)
        remaining -= len(block)
    if source.read(1) or output.read(1) or digest.digest() != result.digest:
        raise DeliveryError


def _check_file(output: BinaryIO, result: Delivery, declared_us: int | None) -> None:
    # Compare the staged inode to the single encoded stream. Check framing too:
    # MPEG-1 Layer III, 128 kbit/s, 44.1 kHz, stereo, no tags or partial tail.
    output.seek(0)
    digest = hashlib.sha256()
    frames = 0
    while header := output.read(4):
        if (len(header) != 4 or header[:2] != b"\xff\xfb" or header[2] & 0xFC != 0x90
                or header[3] & 0xC0 == 0xC0):
            raise DeliveryError
        frame_size = 144 * 128000 // 44100 + ((header[2] >> 1) & 1)
        payload = output.read(frame_size - 4)
        if len(payload) != frame_size - 4:
            raise DeliveryError
        digest.update(header)
        digest.update(payload)
        frames += 1
    if not result.source_bytes or output.tell() != result.source_bytes or digest.digest() != result.digest:
        raise DeliveryError
    # 1152 samples per frame. Allow encoder delay/padding and VOD rounding,
    # but never report a substantially shortened programme as complete.
    if declared_us is not None and abs(frames * 1152 * 1_000_000 - declared_us * 44100) > 150_000 * 44100:
        raise DeliveryError


@contextmanager
def _stage(destination: Path) -> Iterator[BinaryIO]:
    try:
        with private_artifact(destination) as stream:
            yield stream
    except OSError:
        raise OfflineError("media.output", "Output storage or publication could not be verified.",
                           "Check the destination, permissions, free space and existing files.") from None


def convert_local(
    source: Path, destination: Path, readers: int, *, join_after_frames: int | None = None,
    next_windows: Sequence[str] = (),
) -> Report:
    kind = _KINDS.get(source.suffix.lower())
    if kind is None or type(readers) is not int or not 1 <= readers <= 8:
        raise _invalid()
    if join_after_frames is not None and (
        type(join_after_frames) is not int or not 1 <= join_after_frames <= 100000 or readers < 2
    ):
        raise OfflineError("media.join", "Invalid late-reader settings.",
                           "Choose 2 to 8 readers and a join point between 1 and 100000 frames.")
    if destination.suffix.lower() != ".mp3":
        raise OfflineError("media.output", "Expected a new MP3 file.", "Choose an unused .mp3 filename.")
    windows = _window_names(source.name, next_windows)
    plan: WindowPlan | None = None
    try:
        with _pinned_directory(source.parent) as folder, ExitStack() as stack:
            fd = folder.descriptor
            main, info = _open(fd, source.name, stack)
            if kind == "mp3" and info.st_size > _PASSTHROUGH_LIMIT:
                raise _invalid()
            tracked = {source.name: (main, info)}
            declared_us = _flac_duration_us(main) if kind == "flac" else None
            if kind == "mpegts":
                if windows:
                    for name in windows[1:]:
                        tracked[name] = _open(fd, name, stack)
                    # Pin every explicit snapshot until publication. Plan
                    # the complete sequence before opening any TS segment.
                    plan = plan_windows(_manifest(*tracked[name]) for name in windows)
                    names, declared_us = plan.names, plan.duration_us
                else:
                    names, declared_us = validated_vod(_manifest(main, info))
                for name in names:
                    part, segment_info = _open(fd, name, stack)
                    if segment_info.st_size % 188:
                        raise _invalid()
                    tracked[name] = (part, segment_info)
                sources = [tracked[name] for name in names]
            else:
                sources = [(main, info)]
            input_bytes = sum(initial.st_size for _, initial in sources)
            if input_bytes > _INPUT_LIMIT:
                raise _invalid()
            with _stage(destination) as staged:
                result = asyncio.run(_convert(sources, kind, readers, staged, join_after_frames=join_after_frames))
                if join_after_frames is not None and (
                    not isinstance(result, JoinDelivery) or result.join_after_frames != join_after_frames
                    or result.readers != readers or result.complete != readers or result.dropped
                    or result.skipped_frames < 0 or result.late_frames <= 0 or not 0 < result.late_bytes < result.source_bytes
                    or result.delivered_bytes != (readers - 1) * result.source_bytes + result.late_bytes
                ):
                    raise DeliveryError
                if kind == "mp3":
                    _check_copy(main, staged, result)
                else:
                    _check_file(staged, result, declared_us)
                folder.validate()
                try:
                    for name, (stream, initial) in tracked.items():
                        if (stream.tell() != initial.st_size
                                or _fingerprint(os.fstat(stream.fileno())) != _fingerprint(initial)
                                or _fingerprint(os.stat(name, dir_fd=fd, follow_symlinks=False)) != _fingerprint(initial)):
                            raise _invalid()
                except OSError:
                    raise _invalid() from None
    except WindowError as exc:
        raise OfflineError("media." + exc.code.lower(), "The local playlist sequence could not be verified.",
                           "Use ordered, consistent snapshots ending in a complete final window.") from None
    except (OSError, PlaylistError):
        raise _invalid() from None
    except MP3Error:
        raise OfflineError("media.mp3_framing", "Unsupported or incomplete raw MP3 stream.",
                           "Use tag-free MPEG-1 Layer III with a stable sample rate and channel count.") from None
    except TranscodeError as exc:
        if exc.code == "FFMPEG_UNAVAILABLE":
            raise OfflineError("media.ffmpeg_unavailable", "FFmpeg is missing.",
                               "Use a local host with FFmpeg and libmp3lame; no installation was attempted.") from None
        raise OfflineError("media." + exc.code.lower(), "Conversion did not complete.",
                           "Check the input codec, file integrity, encoder availability and size limits.") from None
    except DeliveryError:
        if join_after_frames is not None:
            raise OfflineError("media.mismatch", "The late-reader rehearsal could not be verified.",
                               "No file published. Try an earlier join or a longer, intact stream.") from None
        raise OfflineError("media.mismatch", "The output could not be verified.",
                           "No file published. Check storage and retry with a known good local recording.") from None
    check = (
        Check("media.passthrough", "PASS", "MP3 frames checked and copied byte-for-byte; no audio decoded.")
        if kind == "mp3" else Check("media.convert", "PASS", "New MP3 verified against the encoded stream.")
    )
    message = (
        "Full streams and the late reader's suffix verified separately; no radio tested."
        if isinstance(result, JoinDelivery)
        else "All simulated readers received identical bytes; no radio tested."
    )
    report = Report("media-lab", [
        check,
        Check("media.distribution", "PASS", message),
    ], {
        "kind": kind, "input_bytes": input_bytes, "input_files": len(sources),
        "mode": "PASSTHROUGH" if kind == "mp3" else "TRANSCODE",
        "output_bytes": result.source_bytes, "delivered_bytes": result.delivered_bytes,
        "readers": result.readers, "complete": result.complete, "radio_contacted": False,
        "maturity": "LAB", "receivers": "SIMULATED",
    })
    if isinstance(result, JoinDelivery):
        report.data.update({
            "join_after_frames": result.join_after_frames,
            "skipped_frames": result.skipped_frames,
            "late_frames": result.late_frames,
            "late_bytes": result.late_bytes,
        })
    if plan is not None:
        report.data.update({
            "windows": plan.windows,
            "repeated_segments": plan.repeated_segments,
            "unchanged_windows": plan.unchanged_windows,
            "duration_us": plan.duration_us,
        })
    return report


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Do not echo paths or accidental URLs from the argument list.
        self.exit(2, "Invalid media-lab arguments. Use --help.\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(prog="python -m basswiesn.cli_media", allow_abbrev=False,
                     description="LAB: copy raw MP3 or convert trusted local audio with FFmpeg; no radio or network.")
    parser.add_argument("--input", type=Path, required=True,
                        help="local tag-free MPEG-1 Layer III, PCM WAV, FLAC, ADTS AAC or MPEG-TS audio .m3u8")
    parser.add_argument("--next-window", action="append", default=[], metavar="NAME.m3u8",
                        help="next local HLS snapshot in the input directory; repeat 1..31 times in order. "
                             "The final snapshot must end the stream; omit for a single VOD list.")
    parser.add_argument("--output", type=Path, required=True, help="new .mp3 in a private 0700 directory")
    parser.add_argument("--readers", type=int, default=3, choices=range(1, 9), help="simulated receivers")
    parser.add_argument("--join-after-frames", type=int, metavar="N",
                        help="simulate one late reader after N frames (1..100000; requires 2..8 readers); "
                             "wait for a frame with no main-data back-reference; save the full stream")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = convert_local(
            args.input, args.output, args.readers,
            join_after_frames=args.join_after_frames, next_windows=args.next_window,
        )
    except OfflineError as exc:
        report = Report("media-lab")
        report.failure(exc)
    except KeyboardInterrupt:
        return 130
    if args.json:
        print(json.dumps(report.as_dict(), sort_keys=True))
    else:
        print(f"BASSWIESN · LAB · {report.status} · OFFLINE")
        for check in report.checks:
            print(check.code, check.message, check.remediation)
        if report.data:
            print(f"{report.data['complete']}/{args.readers} simulated readers, {report.data['output_bytes']} bytes.")
            if "windows" in report.data:
                print(f"{report.data['windows']} local snapshots, {report.data['input_files']} unique segments, "
                      f"{report.data['repeated_segments']} repeated entries, "
                      f"{report.data['unchanged_windows']} unchanged snapshots.")
            if "late_bytes" in report.data:
                print(f"Late reader: {report.data['late_frames']} frames, {report.data['late_bytes']} bytes.")
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
