"""Two native, buffered streams on one shared PTP clock, isolated fixture only."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import platform
import re
import tempfile
import time

from ap2_fixture_network import TIMED_HOST, TIMED_SENDER, require_timed_bridge
from ap2_timed_sender import sender_version, signal


class FixtureError(Exception):
    """Only these fixed diagnostic codes may leave the fixture."""


@dataclass
class Room:
    room: int
    delayed_ms: int = 0
    connected: bool = False
    ptp_attached: bool = False
    buffered: bool = False
    clock_ready: bool = False
    clock_state: str = 'unknown'
    requested_unix_ms: int | None = None
    started_unix_ms: int | None = None
    ack_ms: float | None = None
    metadata_ms: float | None = None
    stop_ms: float | None = None
    pause_ms: float | None = None
    play_ms: float | None = None
    worst_feed_lag_ms: float = 0
    worst_feed_at_ms: float = 0
    stopped: bool = False


def block(samples: bytes, chunk: int, n: int) -> bytes:
    # 20 ms frames, not wall time: the notches survive scheduler jitter.
    if 150 <= n < 175 or 300 <= n < 325 or 1 <= n // 3000 <= 10 and 150 <= n % 3000 < 175:
        return bytes(chunk)
    offset = n % 50 * chunk
    return samples[offset:offset + chunk]


class Group:
    def __init__(self) -> None:
        self.join = os.environ.get('PROBE_MODE') == 'join'
        self.mix = os.environ.get('PROBE_MODE') == 'mix'
        self.pause = os.environ.get('PROBE_MODE') == 'pause'
        self.rooms = [Room(0), Room(1, delayed_ms=5000 if self.join else 0)]
        self.daemon_up = False
        self.clocks: set[bytes] = set()
        self.children: list[asyncio.subprocess.Process] = []
        self.tasks: list[asyncio.Task[None]] = []
        self.pipes: list[int] = []
        self.start_ns = 0
        self.start_ms = 0
        self.stage = 'isolation'

    def elapsed(self) -> float:
        return round((time.monotonic_ns() - self.start_ns) / 1e6, 2)

    def record(self, room: Room | None, line: bytes) -> None:
        if room is None:
            if b'[PTP] daemon up: engine on 319/320' in line:
                self.daemon_up = True
            return
        if b'using in-process engine' in line or b'Falling back to NTP' in line:
            raise FixtureError('PTP_FALLBACK')
        if b'[PTP] Attached shared daemon clock' in line:
            match = re.search(rb'timeline=([0-9a-f]{16}), not binding 319/320', line)
            if not match or not int(match[1], 16):
                raise FixtureError('INVALID_TIMELINE')
            self.clocks.add(match[1])
            room.ptp_attached = True
        elif line.startswith(b'[STATUS] route '):
            room.buffered = b'buffered=1' in line
            if not room.buffered or b'timing=ptp' not in line:
                raise FixtureError('NATIVE_BUFFERED_PTP_REQUIRED')
        elif line.startswith(b'[STATUS] connected'):
            room.connected = True
        elif line.startswith(b'[STATUS] clock_ready '):
            clock = re.search(rb'\bmode=ptp state=(ready|probing|cold|stalled)\b', line)
            if not clock:
                raise FixtureError('INVALID_PTP_STATUS')
            room.clock_state = clock[1].decode('ascii')
            room.clock_ready = room.clock_state == 'ready'
        elif line.startswith(b'[STATUS] started '):
            start = re.match(rb'\[STATUS\] started requested_unix_ms=(\d+) at_unix_ms=(\d+)', line)
            if not start or not self.start_ms or room.ack_ms is not None:
                raise FixtureError('UNEXPECTED_START')
            room.requested_unix_ms = int(start[1])
            room.started_unix_ms = int(start[2])
            room.ack_ms = self.elapsed()
            if room.requested_unix_ms != self.start_ms + room.delayed_ms or not room.started_unix_ms:
                raise FixtureError('WRONG_START_ACK')
        elif line.startswith(b'[STATUS] stopped'):
            if room.stop_ms is None:
                raise FixtureError('EARLY_STOP')
            room.stopped = True
        elif line.startswith(b'[STATUS] error'):
            raise FixtureError('SENDER_ERROR')

    async def collect(self, room: Room | None, reader: asyncio.StreamReader) -> None:
        while line := await reader.readline():
            self.record(room, line)

    async def audio(self, room: Room, writer: asyncio.StreamWriter, samples: bytes, size: int) -> None:
        n = 0
        while room.stop_ms is None:
            # Supply initial PCM immediately; do not accumulate waiting time
            # in one sender's pre-roll while the other completes its handshake.
            if n >= 25:
                while not self.start_ns:
                    await asyncio.sleep(.01)
                await asyncio.sleep(max(0, (self.start_ns - time.monotonic_ns()) / 1e9
                                        + room.delayed_ms / 1000 + n * .02 - .5))
                now = self.elapsed()
                lag_ms = now - (room.delayed_ms + n * 20 - 500)
                if lag_ms > room.worst_feed_lag_ms:
                    room.worst_feed_lag_ms, room.worst_feed_at_ms = round(lag_ms, 2), now
            if room.stop_ms is not None:
                return
            # A late receiver must join the live timeline, not replay the
            # first five seconds. Both rooms get the same two future edges.
            frame = n + room.delayed_ms // 20 - (450 if self.join or self.mix else 0)
            if self.pause:
                # Freeze input during the ten-second pause. A sender that
                # buffers live PCM behind a pause models a different test.
                if 175 <= n < 675:
                    n = 675
                    continue
                frame = n - 700
            writer.write(block(samples, size, frame))
            try:
                await writer.drain()
            except ConnectionError:
                if room.stop_ms is None:
                    raise FixtureError('PCM_CLOSED') from None
                return
            n += 1

    async def launch(self, room: Room | None, *args: str) -> asyncio.subprocess.Process:
        child = await asyncio.create_subprocess_exec(
            '/cliairplay', '--if', TIMED_SENDER, '--debug', '5', *args,
            stdin=asyncio.subprocess.DEVNULL if room is None else asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env={'CLIAIRPLAY_BUFFERED': '1', 'PATH': '/usr/bin:/bin'})
        self.children.append(child)
        assert child.stdout
        self.tasks.append(asyncio.create_task(self.collect(room, child.stdout)))
        return child

    def check(self) -> None:
        for task in self.tasks:
            if task.done():
                task.result()
        if self.children[0].returncode is not None:
            raise FixtureError('DAEMON_EXITED')
        for room, proc in zip(self.rooms, self.children[1:]):
            if proc.returncode is not None and (room.stop_ms is None or proc.returncode):
                raise FixtureError('SENDER_EXITED')

    def command(self, room: Room, text: str) -> float:
        sent = self.elapsed()
        data = (text + '\n').encode('ascii')
        if os.write(self.pipes[room.room], data) != len(data):
            raise FixtureError('COMMAND_PARTIAL')
        return sent

    async def until(self, ms: int) -> None:
        while (remaining := ms - self.elapsed()) > 0:
            self.check()
            await asyncio.sleep(min(.02, remaining / 1000))
        self.check()

    async def run(self, root: Path) -> None:
        if os.getuid() != 10001 or require_timed_bridge() != TIMED_SENDER:
            raise FixtureError('WRONG_NAMESPACE')
        self.stage = 'binary'
        if sender_version(Path('/cliairplay'), platform.machine()) != os.environ['PROBE_SENDER']:
            raise FixtureError('SENDER_HASH')
        audio = [signal(room.room, True) for room in self.rooms]
        self.stage = 'daemon'
        await self.launch(None, '--ptp-daemon')
        async with asyncio.timeout(4):
            while not self.daemon_up:
                self.check()
                await asyncio.sleep(.02)
        await asyncio.sleep(.3)
        for room in self.rooms:
            if room.delayed_ms:
                await self.until(2650)
            self.stage = 'connect'
            pipe = root / str(room.room)
            os.mkfifo(pipe, 0o600)
            self.pipes.append(os.open(pipe, os.O_RDWR | os.O_NONBLOCK))
            initial_volume = ('80', '30')[room.room] if self.mix else '50'
            proc = await self.launch(
                room, '--protocol', 'airplay2', '--ap2-native', '--ptp', '--ptp-shared',
                '--buffered', '--port', str(7000 + room.room), '--volume', initial_volume,
                '--samplerate', '48000', '--bitdepth', '24', '--channels', '2',
                '--cmdpipe', str(pipe), TIMED_HOST)
            assert proc.stdin
            self.tasks.append(asyncio.create_task(self.audio(room, proc.stdin, *audio[room.room])))
            if self.join:
                async with asyncio.timeout(12):
                    while not (room.connected and room.ptp_attached):
                        self.check()
                        await asyncio.sleep(.02)
                await self.start_rooms([room])
        if not self.join:
            async with asyncio.timeout(12):
                while not all(r.connected and r.ptp_attached for r in self.rooms):
                    self.check()
                    await asyncio.sleep(.02)
            await self.start_rooms(self.rooms)
        if len(self.clocks) != 1:
            raise FixtureError('SEPARATE_CLOCKS')
        if self.mix:
            await self.mix_controls()
        extension = 600000 if os.environ['PROBE_MODE'] == 'soak' else (9000 if self.join or self.mix else 0)
        if self.pause:
            extension = 14000
            self.stage = 'pause'
            await self.until(3000)
            for room in self.rooms:
                room.pause_ms = self.command(room, 'ACTION=PAUSE')
            self.stage = 'resume'
            await self.until(13000)
            for room in self.rooms:
                room.play_ms = self.command(room, 'ACTION=PLAY')
        await self.until(9000 + extension)
        self.stage = 'leave'
        self.rooms[1].stop_ms = self.command(self.rooms[1], 'ACTION=STOP')
        await self.until(13000 + extension)
        self.stage = 'stop'
        self.rooms[0].stop_ms = self.command(self.rooms[0], 'ACTION=STOP')
        async with asyncio.timeout(7):
            await asyncio.gather(*(proc.wait() for proc in self.children[1:]))
            await asyncio.gather(*self.tasks[1:])
        self.stage = 'verify'
        self.check()
        if not all(r.clock_state != 'unknown' and r.ack_ms is not None and r.buffered for r in self.rooms):
            raise FixtureError('MISSING_NATIVE_EVIDENCE')
        if not all(r.stopped for r in self.rooms) or len(self.clocks) != 1:
            raise FixtureError('GROUP_STOP_UNVERIFIED')
        self.stage = 'done'

    async def mix_controls(self) -> None:
        self.stage = 'independent_gain'
        for at, index, level in ((3000, 1, 0), (5000, 1, 30), (7000, 0, 60),
                                 (9000, 0, 80), (10500, 1, 90)):
            await self.until(at)
            self.command(self.rooms[index], f'VOLUME={level}')
        self.stage = 'second_title'
        for room in self.rooms:
            self.command(room, f'TITLE=Next {room.room}\nARTIST=Synthetic\nACTION=SENDMETA')

    async def start_rooms(self, rooms: list[Room]) -> None:
        # A shared daemon's clock attachment and the sender's own readiness
        # verdict are separate. A later START must not reset the shared epoch.
        self.stage = 'start'
        if not self.start_ns:
            self.start_ms = time.time_ns() // 1_000_000 + 1500
            self.start_ns = time.monotonic_ns() + self.start_ms * 1_000_000 - time.time_ns()
        for room in rooms:
            if room.delayed_ms and self.elapsed() > room.delayed_ms - 500:
                raise FixtureError('LATE_HANDSHAKE')
            self.command(room, f'TITLE=Initial {room.room}\nARTIST=Synthetic\n'
                              f'START_UNIX_MS={self.start_ms + room.delayed_ms}\nACTION=START')
        await self.until(1700 + rooms[0].delayed_ms)
        self.stage = 'metadata'
        for room in rooms:
            room.metadata_ms = self.command(room, f'TITLE=Calibration {room.room}\nARTIST=Synthetic\nACTION=SENDMETA')

    async def cleanup(self) -> None:
        for proc in reversed(self.children):
            if proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), 1)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
                except ProcessLookupError:
                    pass
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for fd in self.pipes:
            os.close(fd)

    def report(self, error: str | None) -> dict[str, object]:
        a, b = self.rooms
        skew = abs(a.ack_ms - b.ack_ms) if not self.join and a.ack_ms is not None and b.ack_ms is not None else None
        return {'result': 'FAIL' if error else 'PASS', 'stage': self.stage, 'error': error,
                'scope': 'NATIVE_TRANSPORT_ONLY',
                'clock_verification': 'READY' if a.clock_ready and b.clock_ready else 'UNVERIFIED',
                'shared_clock': len(self.clocks) == 1 and a.ptp_attached and b.ptp_attached,
                'start_unix_ms': self.start_ms, 'start_monotonic_ns': self.start_ns,
                'ack_skew_ms': round(skew, 2) if skew is not None else None,
                'rooms': [asdict(r) for r in self.rooms]}


async def main() -> int:
    group = Group()
    error = None
    try:
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            try:
                await group.run(Path(root))
            finally:
                await group.cleanup()
    except FixtureError as exc:
        error = str(exc)
    except asyncio.TimeoutError:
        error = 'TIMEOUT'
    except Exception:
        error = 'FIXTURE_ERROR'
    print(json.dumps(group.report(error)), flush=True)
    return 1 if error else 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
