"""Pipe-only conversion, with separate offline-file and isolated live profiles.

The optional FFmpeg binary and its codecs must be trusted. The ordinary
file profile is not a sandbox. Never use it to process a network response.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
from contextlib import suppress
import os
import shutil
from typing import Literal


_DECODERS = {
    "flac": "flac",
    "wav": "pcm_u8,pcm_s16le,pcm_s24le,pcm_s32le",
    "aac": "aac",  # ADTS only, not ISO BMFF / M4A
    "mpegts": "aac",  # concatenated, clear 188-byte TS packets, not a playlist
}
_CHUNK = 8192
_MAX_SOURCE_BYTES = 128 * 1024 * 1024
_MAX_OUTPUT_BYTES = 32 * 1024 * 1024
_SOURCE_TIMEOUT = 10.0
_TOTAL_TIMEOUT = 300.0
_LIVE_PROGRESS_TIMEOUT = 10.0

_Code = Literal[
    "UNSUPPORTED_KIND", "FFMPEG_UNAVAILABLE", "SOURCE_ERROR", "SOURCE_LIMIT",
    "OUTPUT_LIMIT", "TRANSCODE_TIMEOUT", "TRANSCODE_FAILED", "ISOLATION_UNAVAILABLE",
]


class TranscodeError(RuntimeError):
    """Fixed diagnostic only; never expose FFmpeg messages or source details."""

    def __init__(self, code: _Code) -> None:
        self.code = code
        super().__init__(code)


def available() -> bool:
    """Check executable presence without spawning a process or probing media."""
    return shutil.which("ffmpeg") is not None


def _isolated_command(kind: str) -> list[str]:
    # Do not mount the checkout, home, /etc, a host /proc or user data.
    # In particular FFmpeg has neither a URL nor the host network namespace.
    if kind not in {"aac", "mpegts", "mp3"}:
        raise TranscodeError("UNSUPPORTED_KIND")
    if os.geteuid() == 0 or not all(
        os.access(f"/usr/bin/{binary}", os.X_OK) for binary in ("prlimit", "bwrap", "ffmpeg")
    ):
        raise TranscodeError("ISOLATION_UNAVAILABLE")
    return [
        "/usr/bin/prlimit", "--as=1073741824", "--nofile=64", "--core=0", "--",
        "/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
        "--ro-bind", "/usr/bin/ffmpeg", "/usr/bin/ffmpeg", "--ro-bind", "/usr/lib", "/usr/lib",
        "--ro-bind-try", "/usr/lib64", "/usr/lib64", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--dev", "/dev",
        "/usr/bin/ffmpeg", *_command(kind, joinable=True, live=True)[1:],
    ]


def _command(kind: str, *, joinable: bool = False, live: bool = False) -> list[str]:
    decoder = "mp3float,mp3" if live and kind == "mp3" else _DECODERS.get(kind)
    if decoder is None:
        raise TranscodeError("UNSUPPORTED_KIND")
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-xerror", "-abort_on", "empty_output", "-max_error_rate", "0",
        "-max_alloc", "16777216", "-threads", "1", "-filter_threads", "1",
        "-protocol_whitelist", "pipe", "-format_whitelist", kind,
        "-codec_whitelist", decoder, "-max_streams", "1",
        "-probesize", "65536", "-analyzeduration", "1000000", "-max_probe_packets", "64",
        "-f", kind, "-i", "pipe:0", "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-map_metadata", "-1", "-map_chapters", "-1", "-threads", "1",
        # A relay may join without the first MP3 frames' reservoir. Discard
        # the decoder warm-up only in explicit MP3 compatibility mode.
        *(["-af", "atrim=start=0.25"] if kind == "mp3" else []),
        "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        # A late receiver has no data from the preceding bit reservoir.
        # Keep the encoder's normal settings for ordinary file conversion.
        *(["-reservoir", "0"] if joinable else []),
        "-write_xing", "0", "-id3v2_version", "0", "-write_id3v1", "0",
        "-f", "mp3", "pipe:1",
    ]


def _check_header(kind: str, prefix: bytes) -> None:
    if kind == "flac" and not prefix.startswith(b"fLaC"):
        raise TranscodeError("TRANSCODE_FAILED")
    if kind == "wav" and (prefix[:4] != b"RIFF" or prefix[8:12] != b"WAVE"):
        raise TranscodeError("TRANSCODE_FAILED")
    if kind == "aac" and (prefix[0] != 0xFF or prefix[1] & 0xF6 != 0xF0):
        raise TranscodeError("TRANSCODE_FAILED")


class _AdtsFrames:
    """Track file boundaries without retaining audio or trusting decoder EOF."""

    def __init__(self) -> None:
        self._header = bytearray()
        self._remaining = 0

    def consume(self, data: bytes) -> None:
        offset = 0
        while offset < len(data):
            if self._remaining:
                used = min(self._remaining, len(data) - offset)
                self._remaining -= used
                offset += used
                continue
            used = min(7 - len(self._header), len(data) - offset)
            self._header.extend(data[offset:offset + used])
            offset += used
            if len(self._header) == 7:
                header = self._header
                _check_header("aac", bytes(header))
                # ADTS encodes a 13-bit size including the header and optional CRC.
                size = ((header[3] & 3) << 11) | (header[4] << 3) | (header[5] >> 5)
                if size <= (7 if header[1] & 1 else 9):
                    raise TranscodeError("TRANSCODE_FAILED")
                self._remaining = size - 7
                self._header.clear()

    def finish(self) -> None:
        # Some decoders silently discard a truncated tail even with -xerror.
        if self._remaining or self._header:
            raise TranscodeError("TRANSCODE_FAILED")


def _check_transport(data: bytes, offset: int) -> None:
    # Header fields may straddle any two source chunks. Reject sync errors,
    # transport-error indicators and scrambling before FFmpeg can resync.
    for index in range(-offset % 188, len(data), 188):
        if data[index] != 0x47:
            raise TranscodeError("TRANSCODE_FAILED")
    for index in range((1 - offset) % 188, len(data), 188):
        if data[index] & 0x80:
            raise TranscodeError("TRANSCODE_FAILED")
    for index in range((3 - offset) % 188, len(data), 188):
        if data[index] & 0xC0:
            raise TranscodeError("TRANSCODE_FAILED")


def validate_ts_segment(data: bytes) -> None:
    """Whole-segment admission for windowed input, before its first byte is sent."""
    if type(data) is not bytes or not data or len(data) % 188:
        raise TranscodeError("TRANSCODE_FAILED")
    _check_transport(data, 0)


async def _chunks(source: AsyncIterable[bytes]) -> AsyncIterator[bytes]:
    try:
        iterator = aiter(source)
        while True:
            async with asyncio.timeout(_SOURCE_TIMEOUT):
                block = await anext(iterator)
            if not isinstance(block, bytes):
                raise TypeError
            yield block
    except StopAsyncIteration:
        return
    except TimeoutError:
        raise TranscodeError("TRANSCODE_TIMEOUT") from None
    except Exception:
        raise TranscodeError("SOURCE_ERROR") from None


async def _feed(
    source: AsyncIterable[bytes], kind: str, stdin: asyncio.StreamWriter, *, live: bool = False,
) -> None:
    count = 0
    prefix = b""
    adts = _AdtsFrames() if kind == "aac" and not live else None
    try:
        async for block in _chunks(source):
            # A synchronous iterable of empty/tiny chunks must not starve
            # the deadline watchdog or the task draining the output pipe.
            await asyncio.sleep(0)
            if (live and len(block) > 65536) or (not live and count + len(block) > _MAX_SOURCE_BYTES):
                raise TranscodeError("SOURCE_LIMIT")
            for start in range(0, len(block), _CHUNK):
                part = block[start:start + _CHUNK]
                if kind == "mpegts":
                    _check_transport(part, count)
                if adts is not None:
                    adts.consume(part)
                count += len(part)
                if len(prefix) < 12:
                    prefix += part[:12 - len(prefix)]
                    if len(prefix) == 12:
                        _check_header(kind, prefix)
                stdin.write(part)
                await stdin.drain()
        if adts is not None:
            adts.finish()
        if count < 12 or (kind == "mpegts" and count % 188):
            raise TranscodeError("TRANSCODE_FAILED")
        if kind == "wav" and int.from_bytes(prefix[4:8], "little") + 8 != count:
            raise TranscodeError("TRANSCODE_FAILED")
    finally:
        stdin.close()


class _Output(asyncio.Queue[bytes]):
    # A worker can already be unwinding an error while its last chunk is
    # queued. Its Task won't be done until the child has been reaped.
    cleaning = False


async def _convert(
    source: AsyncIterable[bytes], kind: str, command: list[str], output: _Output,
    *, live: bool = False,
) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=_CHUNK,
            # Do not inherit e.g. FFREPORT, which can create local files.
            env={"PATH": "/usr/bin" if live else os.environ.get("PATH", os.defpath), "LC_ALL": "C"},
        )
    except OSError:
        raise TranscodeError("FFMPEG_UNAVAILABLE") from None
    stdin, stdout = process.stdin, process.stdout
    assert stdin is not None and stdout is not None
    feed = asyncio.create_task(_feed(source, kind, stdin, live=live))
    count = 0
    try:
        # A healthy live source has no predetermined size. Bound progress on
        # both pipes (including the case of a stalled consumer) instead.
        while True:
            async with asyncio.timeout(_LIVE_PROGRESS_TIMEOUT if live else None):
                chunk = await stdout.read(_CHUNK)
                if not chunk:
                    break
                if live and feed.done():
                    # Do not keep draining stale encoder output after a
                    # known source failure, even when valid frames remain.
                    feed.result()
                count += len(chunk)
                if not live and count > _MAX_OUTPUT_BYTES:
                    raise TranscodeError("OUTPUT_LIMIT")
                await output.put(chunk)
        # A decoder can emit usable frames and still reject the tail.
        async with asyncio.timeout(_LIVE_PROGRESS_TIMEOUT if live else None):
            status = await process.wait()
        if not feed.done():
            raise TranscodeError("TRANSCODE_FAILED")
        feed.result()
        if status != 0 or count == 0:
            raise TranscodeError("TRANSCODE_FAILED")
    except TimeoutError:
        raise
    except OSError:
        raise TranscodeError("TRANSCODE_FAILED") from None
    finally:
        output.cleaning = True
        feed.cancel()
        stdin.close()
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
        await asyncio.gather(feed, return_exceptions=True)
        # wait() alone can hang with a paused StreamReader and a full pipe.
        while await stdout.read(_CHUNK):
            pass
        await process.wait()


async def _run(
    source: AsyncIterable[bytes], kind: str, command: list[str], output: _Output,
    deadline: float | None,
) -> None:
    # This task, not the consumer's task, owns the deadline. It remains
    # active even while the consumer is suspended between two pulls.
    try:
        if deadline is None:
            await _convert(source, kind, command, output, live=True)
        else:
            async with asyncio.timeout_at(deadline):
                await _convert(source, kind, command, output)
    except TimeoutError:
        raise TranscodeError("TRANSCODE_TIMEOUT") from None
    finally:
        # Wake a consumer already waiting in get(). A queued final chunk
        # is itself a wake-up: never evict it or wait for a stalled reader.
        if output.empty():
            output.put_nowait(b"")


def transcode_mp3(
    source: AsyncIterable[bytes], kind: str, *, joinable: bool = False,
) -> AsyncGenerator[bytes, None]:
    """Yield tagless 128 kbps, 44.1 kHz stereo MP3 in chunks of at most 8192 B.

    Only normal exhaustion confirms success. Discard partial results on error
    and close the generator on early exit. The caller owns the source.
    """
    return _stream(source, kind, joinable=joinable, live=False)


def transcode_live(source: AsyncIterable[bytes], kind: str) -> AsyncGenerator[bytes, None]:
    """Only for rate-limited live input. No fallback to a host decoder."""
    return _stream(source, kind, joinable=True, live=True)


async def _stream(
    source: AsyncIterable[bytes], kind: str, *, joinable: bool, live: bool,
) -> AsyncGenerator[bytes, None]:
    command = _isolated_command(kind) if live else _command(kind, joinable=joinable)
    if not live and not available():
        raise TranscodeError("FFMPEG_UNAVAILABLE")
    output = _Output(maxsize=1)
    loop = asyncio.get_running_loop()
    deadline = None if live else loop.time() + _TOTAL_TIMEOUT
    worker = asyncio.create_task(_run(source, kind, command, output, deadline))
    try:
        while True:
            if worker.done():
                worker.result()
                if output.empty():
                    return
            chunk = await output.get()
            if chunk:
                if live and (output.cleaning or worker.done()):
                    await asyncio.shield(worker)
                # The child may already have exited while the timed-out
                # worker is still draining pipes. Never release stale audio
                # or cancel that cleanup a second time via the finally below.
                if deadline is not None and loop.time() >= deadline:
                    await worker
                    raise TranscodeError("TRANSCODE_TIMEOUT")
                yield chunk
    finally:
        if not output.cleaning:
            worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
