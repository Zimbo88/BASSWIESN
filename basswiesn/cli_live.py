"""Explicit LAB test of one public HTTPS source with in-process listeners."""
from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from contextlib import aclosing, suppress
import json
import sys
from typing import NoReturn


# A cancellation of loop.getaddrinfo() only releases its waiter. asyncio.run
# still joins the default executor, including a blocked system DNS lookup.
# Keep one disposable interpreter for this station, not one per HLS request.
# The fixed program receives only the admitted hostname (never the URL).
_LOOKUP = """
import socket
import sys

host = sys.stdin.buffer.readline(256).rstrip(b"\\n").decode("ascii")
while sys.stdin.buffer.read(1) == b"?":
    rows = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = sorted({str(row[4][0]) for row in rows})
    if not 1 <= len(addresses) <= 32:
        break
    print(" ".join(addresses), flush=True)
"""


class _StationResolver:
    """Single-consumer resolver. The transport still checks every fresh answer."""

    def __init__(self) -> None:
        self._host: str | None = None
        self._child: asyncio.subprocess.Process | None = None
        self._pending = False

    async def __call__(self, host: str, port: int) -> tuple[str, ...]:
        if (self._pending or port != 443 or not 1 <= len(host) <= 253 or not host.isascii()
                or not all(c.isalnum() or c in ".-" for c in host)
                or self._host not in (None, host)):
            raise ValueError("invalid resolver target")
        self._host = host
        self._pending = True
        try:
            if self._child is None:
                self._child = await asyncio.create_subprocess_exec(
                    sys.executable, "-I", "-S", "-B", "-c", _LOOKUP,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, env={"LC_ALL": "C"}, limit=2048,
                )
                assert self._child.stdin is not None
                self._child.stdin.write(host.encode("ascii") + b"\n")
            stdin, stdout = self._child.stdin, self._child.stdout
            assert stdin is not None and stdout is not None
            stdin.write(b"?")
            await stdin.drain()
            line = await stdout.readline()
            if not line.endswith(b"\n"):
                raise OSError("resolver unavailable")
            return tuple(line.decode("ascii").split())
        except BaseException:
            # A timed-out query must never reply to a later segment request.
            await self.aclose()
            raise
        finally:
            self._pending = False

    async def aclose(self) -> None:
        child, self._child = self._child, None
        if child is not None:
            if child.stdin is not None:
                child.stdin.close()
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    child.kill()
            await child.wait()


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Never echo an accidentally supplied URL or its credentials.
        self.exit(2, "Invalid live sample arguments. Use --help.\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(prog="python -m basswiesn.cli_live", allow_abbrev=False, description=__doc__,
                     epilog="Supply one credential-free HTTPS station URL on stdin. No radio or file output.")
    parser.add_argument("--allow-public-stream", required=True, action="store_true",
                        help="Allow this one Internet test, including same-origin station data")
    parser.add_argument("--format", choices=("mp3", "mp3-recode", "aac", "hls"), required=True)
    parser.add_argument("--readers", type=int, default=2, choices=range(1, 9))
    parser.add_argument("--frames", type=int, default=400, help="MP3 frames per reader (1–1500000)")
    args = parser.parse_args(argv)
    if not 1 <= args.frames <= 1500000:
        parser.error("frames")
    if sys.stdin.isatty():
        print("Public station HTTPS URL (no credentials or query):", file=sys.stderr)
    try:
        url = sys.stdin.readline(2050).rstrip("\r\n")
    except (OSError, UnicodeError):
        parser.error("url")
    if not url or len(url) > 2048:
        parser.error("url")

    from basswiesn.app.services.media_fanout import NoEntryPoint, SlowConsumer, SourceFailed
    from basswiesn.app.services.media_live import LiveSession, check_listeners
    from basswiesn.app.services.media_public import PublicStation, StationError

    session = None
    try:
        resolver = _StationResolver()
        session = LiveSession(PublicStation(url, resolver=resolver), args.format)

        async def sample() -> dict[str, int | str]:
            async with aclosing(resolver):
                return await check_listeners(session, readers=args.readers, frames=args.frames)

        report = asyncio.run(sample())
    except StationError as exc:
        reason = str(exc)
    except (NoEntryPoint, SlowConsumer, SourceFailed):
        reason = (session.failure or session.audio.state) if session else "SOURCE_FAILED"
    except KeyboardInterrupt:
        return 130
    except Exception:
        reason = "CHECK_FAILED"
    else:
        print(json.dumps({**report, "radio_contacted": False, "simulated_listeners": True}))
        return 0
    print(json.dumps({"status": "FAILED", "reason": reason, "radio_contacted": False}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
