"""Native sender plus one fake stock pull client. Never connects outside the lab."""
from __future__ import annotations

from array import array
import asyncio
from collections import Counter
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import re
import struct
import sys
import time

from ap2_timed_sender import (
    SAMPLE_SECONDS, StereoEnvelope, cold_start_evidence, sample_match, sample_reference, sender_version, signal,
)
from ap2_fixture_network import TIMED_HOST, TIMED_PEERS, require_timed_bridge
from timed_provider_contract import (
    APRT_HEADER_BYTES, MAX_ENVELOPE_BYTES, AprtPacket, BoseEnvelope,
    encode_varint, parse_fields, streaming_wav_header,
)


def request(sequence: int, offset: int) -> bytes:
    # Deliberately cut through PCM and APRT boundaries.
    fields = ((1, 2027), (3, offset), (5, 1), (6, 0))
    data = b''.join(encode_varint(k << 3) + encode_varint(v) for k, v in fields)
    return BoseEnvelope(2, 0, data, sequence, 'AudioServerMsgAcceptAudioDataRequest').encode()


@dataclass(frozen=True)
class Block:
    at: float
    frames: int
    left_peak: int
    crossings: int
    right_crossings: int = 0
    right_peak: int = 0
    aprt_us: int | None = None
    reply_at: float | None = None

    @property
    def peak(self) -> int:
        return max(self.left_peak, self.right_peak)

    @property
    def quieter_peak(self) -> int:
        return min(self.left_peak, self.right_peak)

    def in_band(self, low: float, high: float) -> bool:
        # A tiny tail can miss one sine crest. Never relax the upper bound
        # (in particular during mute); verify both gains over the window.
        return low <= self.peak <= high and (self.frames < 128 or self.quieter_peak >= low)


def stereo_tone(index: int, blocks: list[Block], frames: int, minimum: float) -> bool:
    if frames <= 0 or not any(b.quieter_peak >= minimum for b in blocks):
        return False
    return all(abs(counts * 44100 / frames - hz) <= 12 for counts, hz in (
        (sum(b.crossings for b in blocks), (440, 660)[index]),
        (sum(b.right_crossings for b in blocks), (660, 440)[index]),
    ))


class Consumer:
    def __init__(self) -> None:
        self.pending = bytearray()
        self.blocks: list[Block] = []
        self.last = 0
        self.last_right = 0
        self.sample: StereoEnvelope | None = None

    def feed(self, chunk: bytes, *, reply_at: float | None = None) -> None:
        self.pending.extend(chunk)
        while len(self.pending) >= APRT_HEADER_BYTES:
            size = APRT_HEADER_BYTES + struct.unpack_from('>I', self.pending, 12)[0]
            if size > MAX_ENVELOPE_BYTES:
                raise ValueError('EXCESSIVE_PACKET')
            if len(self.pending) < size:
                return
            packet = AprtPacket.decode(bytes(self.pending[:size]))
            data = packet.payload
            del self.pending[:size]
            if not self.blocks:
                header = streaming_wav_header()
                if not data.startswith(header):
                    raise ValueError('NO_WAV_HEADER')
                data = data[len(header):]
            if not data or len(data) % 4:
                raise ValueError('INVALID_PCM_FRAME')
            pcm = array('h', data)
            if sys.byteorder != 'little':
                pcm.byteswap()
            left = pcm[::2]
            crossings = sum(a <= 0 < b for a, b in zip([self.last, *left], left))
            self.last = left[-1]
            right = pcm[1::2]
            if self.sample is not None:
                self.sample.add(left, right)
            right_crossings = sum(a <= 0 < b for a, b in zip([self.last_right, *right], right))
            self.last_right = right[-1]
            self.blocks.append(Block(time.monotonic(), len(left), max(map(abs, left)), crossings,
                                     right_crossings, max(map(abs, right)), packet.timestamp, reply_at))

    async def pull(self, index: int) -> None:
        sequence, offset = 1, 0
        deadline = time.monotonic() + 22
        while True:
            reader, writer = await asyncio.open_connection(TIMED_HOST, 16200 + index)
            try:
                while True:
                    writer.write(request(sequence, offset))
                    await writer.drain()
                    prefix = await reader.readexactly(4)
                    size = int.from_bytes(prefix, 'big')
                    if not 1 <= size <= MAX_ENVELOPE_BYTES:
                        raise ValueError('BAD_LENGTH')
                    body = await reader.readexactly(size)
                    reply_at = time.monotonic()
                    frame = BoseEnvelope.decode(prefix + body)
                    fields = parse_fields(frame.contents)
                    data = fields[5]
                    if (frame.message_type != 3 or frame.sequence != sequence or not isinstance(data, bytes)
                            or not data or fields.get(6) or fields.get(9)):
                        raise ValueError('BAD_PULL_REPLY')
                    self.feed(data, reply_at=reply_at)
                    sequence += 1
                    offset += len(data)
            except (asyncio.IncompleteReadError, ConnectionError):
                # WAITING rejects pulls until a native producer is bound. Never
                # reconnect across an established session's disconnect.
                if offset or time.monotonic() > deadline:
                    raise
            finally:
                writer.close()
            await asyncio.sleep(.05)


def measure_group(index: int, blocks: list[Block], *, soak: bool = False,
                  paused: bool = False) -> dict[str, object]:
    # The stream has two 500 ms notches between three sustained tones.
    # Ignore partial transition blocks; measure packet edges, not speaker time.
    if not blocks or blocks[0].peak or len(blocks) > (125000 if soak else 4000):
        raise ValueError('EXPECTED_HELD_PREROLL')
    runs: list[tuple[bool, list[Block]]] = []
    weak_frames = 0
    for block in blocks:
        if block.peak > 4 and block.quieter_peak < 2600:
            # A partial codec transition may straddle a marker. A sustained
            # level drop must not disappear merely because both clocks agree.
            weak_frames += block.frames
            if weak_frames > 4410:  # same 100 ms cutoff as short runs below
                raise ValueError('SUSTAINED_WEAK_PCM')
            continue
        weak_frames = 0
        tone = block.peak > 4
        if not runs or runs[-1][0] != tone:
            runs.append((tone, []))
        runs[-1][1].append(block)
    segments = [(tone, run, sum(b.frames for b in run)) for tone, run in runs
                if sum(b.frames for b in run) > 4410]
    while segments and not segments[0][0]:
        segments.pop(0)
    while segments and not segments[-1][0]:
        segments.pop()
    if [tone for tone, _, _ in segments] != [True] + [False, True] * (12 if soak else 3 if paused else 2):
        raise ValueError('NOTCH_SEQUENCE_CHANGED')
    for pos, (tone, run, frames) in enumerate(segments):
        if tone:
            if frames < 44100 or not stereo_tone(index, run, frames, 2600):
                raise ValueError('GROUP_TONE_MISMATCH')
        elif paused and pos == 1:
            if not (9.5 <= frames / 44100 <= 12.5 and 9.5 <= run[-1].at - run[0].at <= 12.5):
                raise ValueError('PAUSE_AUDIO_GAP')
            if any(b.peak > 2 for b in blocks if run[0].at + .15 <= b.at <= run[-1].at - .15):
                raise ValueError('PAUSE_LEAK')
        elif not .43 < frames / 44100 < .57:
            raise ValueError('UNEXPECTED_NOTCH_LENGTH')
    edges = [run[0] for _, run, _ in segments[1:]]
    indices = {id(first) for first in edges}
    positions: list[int] = []
    frames = 0
    largest_gap = 0.
    gap_at = previous = blocks[0].at
    for b in blocks:
        if id(b) in indices:
            positions.append(frames)
        if b.at - previous > largest_gap:
            largest_gap, gap_at = b.at - previous, b.at
        previous = b.at
        frames += b.frames
    return {'room': index, 'markers': [b.at for b in edges],
            'edge_frames': positions, 'max_pull_gap_ms': round(largest_gap * 1000, 3),
            'max_pull_gap_at': gap_at,
            'first_tone': segments[0][1][0].at,
            'last_tone': segments[-1][1][-1].at, 'end': time.monotonic(),
            'blocks': len(blocks), 'frames': sum(b.frames for b in blocks)}


def mix_delivery(blocks: list[Block], lo: float, hi: float) -> dict[str, int] | None:
    """Compare only complete observed blocks, using the original window and clock."""
    # In this same-kernel fixture APRT timestamps are provider serialization
    # times (monotonic µs), not sender timestamps or scheduled playtimes.
    # reply_at is the pull carrying the final byte, before peer-side analysis.
    start = blocks[0].at
    aprt_frames = reply_frames = late_reply = late_analysis = 0
    previous_us, previous_reply = 0, 0.
    for b in blocks:
        if (b.aprt_us is None or b.reply_at is None or b.aprt_us <= 0
                or b.aprt_us < previous_us or b.reply_at < previous_reply
                or b.aprt_us > round(b.reply_at * 1e6) or b.reply_at > b.at):
            return None  # missing/inconsistent clocks are not evidence of zero delay
        previous_us, previous_reply = b.aprt_us, b.reply_at
        if lo <= b.aprt_us / 1e6 - start <= hi:
            aprt_frames += b.frames
            if b.reply_at - start > hi:
                late_reply += b.frames
        if lo <= b.reply_at - start <= hi:
            reply_frames += b.frames
            if b.at - start > hi:
                late_analysis += b.frames
    return {'aprt_window_frames': aprt_frames, 'reply_window_frames': reply_frames,
            'late_reply_frames': late_reply, 'late_analysis_frames': late_analysis}


def measure_mix(index: int, blocks: list[Block]) -> dict[str, object]:
    # No wall time from the sender process is needed. Leave margins around
    # each command and require both channels throughout every steady interval.
    if not blocks or blocks[0].peak or not any(b.peak > 2700 for b in blocks):
        raise ValueError('MISSING_GAIN_REFERENCE')
    # Anchor on the first *non-quiet* sample block, never on a volume
    # threshold near the expected result. The first block can be partial.
    # Inspect the first 0.5 s by sample count even when pulls are batched.
    leading = next(i for i, b in enumerate(blocks) if b.peak > 1)
    start = blocks[leading].at
    initial_peak = frames = 0
    initial_tone = []
    for b in blocks[leading:]:
        if frames >= 22050:
            break
        initial_peak = max(initial_peak, b.peak)
        if b.peak > 3604 or (frames >= 1764 and b.frames >= 128 and b.quieter_peak < 2948):
            raise ValueError('INITIAL_GAIN_CHANGED')
        if frames >= 1764:
            initial_tone.append(b)
        frames += b.frames
    if frames < 22050 or initial_peak < 2948:
        raise ValueError('INITIAL_GAIN_UNVERIFIED')
    if not stereo_tone(index, initial_tone, sum(b.frames for b in initial_tone), 2948):
        raise ValueError('MIX_CHANNEL_MISMATCH')
    peaks = []
    for lo, hi, target in ((.5, 2.4, 3276), (3.5, 4.5, 0 if index else 3276),
                           (5.5, 6.5, 3276), (7.5, 8.5, 3276 if index else 1642),
                           (9.5, 10.1, 3276), (11, 11.6, 3276)):
        window = [b for b in blocks if lo <= b.at - start <= hi]
        frames = sum(b.frames for b in window)
        if frames < (hi - lo) * 44100 * .8:
            # A missing window can be either an early stop or late delivery.
            # Retain only timing and counts, never the received samples.
            edges = [lo, *(b.at - start for b in window), hi]
            # Reaching the nominal PCM cursor later does not prove which
            # samples arrived, and never turns a late window into a pass.
            observed = blocks[leading:]
            cursor = 0
            reached_ms = None
            for block in observed:
                cursor += block.frames
                if cursor >= round(hi * 44100):
                    reached_ms = round((block.at - start) * 1000)
                    break
            print(json.dumps({
                'mix_window_ms': [round(lo * 1000), round(hi * 1000)],
                'mix_room': index, 'received_frames': frames,
                'expected_frames': round((hi - lo) * 44100),
                'pcm_target_reached_ms': reached_ms,
                'mix_delivery': mix_delivery(observed, lo, hi),
                'last_block_ms': round((blocks[-1].at - start) * 1000),
                'longest_gap_ms': round(max(b - a for a, b in zip(edges, edges[1:])) * 1000),
            }), flush=True)
            raise ValueError('MIX_WINDOW_INCOMPLETE')
        low, high = (target * .9, target * 1.1) if target else (0, 1)
        if any(not b.in_band(low, high) for b in window):
            raise ValueError('MIX_LEVEL_CHANGED')
        if target and not stereo_tone(index, window, frames, low):
            raise ValueError('MIX_CHANNEL_MISMATCH')
        peaks.append(max(b.peak for b in window))
    # The only scheduled gaps *after* the mix controls are the common
    # markers. Keep enough signal either side for the duration checks.
    tail = [b for b in blocks if b.at - start >= 9.5]
    # The window before the common markers is intentionally omitted by
    # this analysis. Do not report those skipped 9.5 seconds as a data gap.
    markers = measure_group(index, [blocks[0], *tail])
    for metric in ('max_pull_gap_ms', 'max_pull_gap_at', 'edge_frames'):
        markers.pop(metric)
    return {**markers, 'mix_peaks': peaks, 'initial_peak_s16': initial_peak,
            'first_tone': start, 'blocks': len(blocks),
            'frames': sum(b.frames for b in blocks)}


async def receive_group(index: int) -> None:
    probe = Consumer()
    soak = os.environ['PROBE_MODE'] == 'soak'
    try:
        async with asyncio.timeout(645 if soak else 45):
            await probe.pull(index)
    except (asyncio.IncompleteReadError, ConnectionError):
        # A separate native END on the receiver must confirm this socket close.
        result = (measure_mix(index, probe.blocks) if os.environ['PROBE_MODE'] == 'mix'
                  else measure_group(index, probe.blocks, soak=soak, paused=os.environ['PROBE_MODE'] == 'pause'))
        print(json.dumps(result))


@dataclass
class Sample:
    pcm: bytes
    ready: bool = False
    start: float | None = None
    lead_ms: int = 0


async def feed_sender(writer: asyncio.StreamWriter, data: bytes, chunk: int, sample: Sample | None = None) -> None:
    while True:
        for pos in range(0, len(data), chunk):
            if sample and sample.ready and sample.start is None:
                for _ in range(sample.lead_ms // 20):
                    writer.write(bytes(chunk))
                    await writer.drain()
                    await asyncio.sleep(.020)
                sample.start = time.monotonic()
                for cursor in range(0, len(sample.pcm), chunk):
                    writer.write(sample.pcm[cursor:cursor + chunk])
                    await writer.drain()
                    await asyncio.sleep(.020)
            writer.write(data[pos:pos+chunk])
            await writer.drain()
            await asyncio.sleep(.020)


async def collect(reader: asyncio.StreamReader, statuses: Counter[str]) -> None:
    while line := await reader.readline():
        match = re.match(rb'^\[STATUS\] (connected|clock_ready|started|stopped|flushed|eof)\b', line)
        if match:
            statuses[match[1].decode()] += 1


async def run() -> None:
    src = require_timed_bridge()
    index = TIMED_PEERS.index(src)
    if os.environ['PROBE_MODE'] in {'group', 'join', 'mix', 'soak', 'pause'}:
        await receive_group(index)
        return
    binary = Path('/cliairplay')
    if sender_version(binary, platform.machine()) != os.environ['PROBE_SENDER']:
        raise ValueError('SENDER_HASH')
    sample = None
    if os.environ.get('PROBE_LOCAL_SAMPLE') == '1':
        if index or os.environ['PROBE_MODE'] != 'buffered' or os.environ['PROBE_ROOMS'] != '1':
            raise ValueError('ONE_BUFFERED_SAMPLE_ROOM_REQUIRED')
        sample = Sample(Path('/probe/sample.s32').read_bytes())
        reference = sample_reference(sample.pcm)
    pipe = Path('/tmp/control')
    os.mkfifo(pipe, 0o600)
    fd = os.open(pipe, os.O_RDWR | os.O_NONBLOCK)
    statuses: Counter[str] = Counter()
    consumer = Consumer()
    result: dict[str, object] = {'room': index, 'events': statuses}
    mode = {'buffered': '1', 'realtime': '0'}[os.environ['PROBE_MODE']]
    data, chunk = signal(index, mode == '1')
    rate, bits = ('48000', '24') if mode == '1' else ('44100', '16')
    launch = time.monotonic()
    p = await asyncio.create_subprocess_exec(
        str(binary), '--protocol', 'airplay2', '--ap2-native', '--ptp', '--if', src, '--port',
        str(7000+index), '--volume', '50', '--samplerate', rate, '--bitdepth', bits,
        '--channels', '2', '--debug', '0', '--cmdpipe', str(pipe), TIMED_HOST,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={**os.environ, 'CLIAIRPLAY_BUFFERED': mode})
    assert p.stdin and p.stdout and p.stderr
    cold = os.environ.get('PROBE_COLD_SAMPLE') == '1'
    tasks = [asyncio.create_task(collect(p.stdout, statuses)), asyncio.create_task(collect(p.stderr, statuses))]
    if not cold:
        tasks.append(asyncio.create_task(feed_sender(p.stdin, data, chunk, sample)))

    def command(value: str) -> float:
        raw = (value+'\n').encode()
        sent = time.monotonic()
        if os.write(fd, raw) != len(raw):
            raise RuntimeError('PARTIAL_COMMAND')
        return sent

    async def expect(stage: str, sent: float, low: int, high: int, duration: float = .22) -> None:
        result['stage'] = stage
        checkpoint = len(consumer.blocks)
        async with asyncio.timeout(12):
            while True:
                for task in tasks:
                    if task.done():
                        task.result()
                        raise RuntimeError('PREMATURE_EXIT')
                new = consumer.blocks[checkpoint:]
                if new and not new[-1].in_band(low, high):
                    checkpoint += len(new)
                elif new:
                    for i, block in enumerate(new):
                        if not block.in_band(low, high):
                            checkpoint += i + 1
                            break
                    else:
                        frames = sum(b.frames for b in new)
                        if frames >= 44100 * duration:
                            if low and not stereo_tone(index, new, frames, low):
                                raise RuntimeError('WRONG_TONE')
                            result[stage + '_ms'] = round((new[0].at-sent)*1000, 1)
                            return
                await asyncio.sleep(.01)

    async def capture_sample() -> None:
        assert sample is not None
        result['stage'] = 'sample'
        checkpoint = len(consumer.blocks)
        consumer.sample = StereoEnvelope(44_100)
        sample.ready = True
        if cold:
            sample.lead_ms = int(os.environ.get('PROBE_LEAD_MS', '0'))
            result['sender_silence_ms'] = sample.lead_ms
            tasks.append(asyncio.create_task(feed_sender(p.stdin, data, chunk, sample)))
        # The buffered sender can have >5 s of already-queued calibration
        # after pause. Capture the full excerpt and a return to the tone;
        # the offset is measured from the pull, not assumed from the queue.
        async with asyncio.timeout(19):
            while len(consumer.sample.channels[0]) < (SAMPLE_SECONDS + (3 if cold else 8)) * 100:
                for task in tasks:
                    if task.done():
                        task.result()
                        raise RuntimeError('PREMATURE_EXIT')
                await asyncio.sleep(.05)
        received, consumer.sample = consumer.sample, None
        if cold:
            evidence = await asyncio.to_thread(cold_start_evidence, reference, received)
            result.update(evidence)
            first = next((b for b in consumer.blocks[checkpoint:] if b.peak >= 33), None)
            if first is not None:
                result['start_to_first_signal_ms'] = round((first.at - start) * 1000)
            # A matching middle is diagnostic only. Do not certify a
            # sample whose opening fell into the receiver's silent hold.
            if (first is None or 'alignment_ms' not in evidence
                    or abs(evidence['alignment_ms'] - sample.lead_ms) > 20
                    or abs(evidence['first_signal_source_position_ms']) > 20):
                raise ValueError('COLD_SAMPLE_START_UNCONFIRMED')
        offset, score = await asyncio.to_thread(sample_match, reference, received)
        if sample.start is None:
            raise RuntimeError('SAMPLE_NOT_SENT')
        frames = 0
        for block in consumer.blocks[checkpoint:]:
            frames += block.frames
            if frames > offset * 441:
                result['sample_to_pull_ms'] = round((block.at - sample.start) * 1000)
                break
        if result.get('sample_to_pull_ms', -1) < 0:
            raise RuntimeError('SAMPLE_CLOCK_INVALID')
        await expect('post_sample_tone', time.monotonic(), 2700, 4200)
        result.update(sample_verified=True, sample_seconds=SAMPLE_SECONDS,
                      min_channel_correlation=round(score, 3))

    try:
        result['stage'] = 'connect'
        async with asyncio.timeout(14):
            while not statuses['connected']:
                if p.returncode is not None:
                    raise RuntimeError('CONNECT_FAILED')
                await asyncio.sleep(.02)
        result['connect_ms'] = round((time.monotonic()-launch)*1000, 1)
        # Set an identifiable track before START. Otherwise the sender's
        # generic "AirPlay" title is indistinguishable across test rooms.
        start = command(f'TITLE=Initial {index}\nARTIST=Synthetic\nSTART_UNIX_MS=0\nACTION=START')
        tasks.append(asyncio.create_task(consumer.pull(index)))
        # Close the entire three-second diagnostic window with known
        # program material before changing the sender gain.
        if cold:
            await capture_sample()
            result['cold_music_verified'] = True
        else:
            await expect('start', start, 2700, 4200, 3.1)
        command(f'TITLE=Calibration {index}\nARTIST=Synthetic\nACTION=SENDMETA')
        if consumer.blocks[0].peak != 0:
            raise RuntimeError('NO_SILENT_PREROLL')
        if os.environ.get('PROBE_RADIO_VOLUME') == '1':
            # The receiver checks the actual BWVL observation separately.
            # Distinct slider movements prove room isolation. The stream
            # itself must remain full-level, not be attenuated a second time.
            await expect('unity', command('VOLUME=40' if index else 'VOLUME=30'), 2700, 4200, 1)
        else:
            await expect('attenuate', command('VOLUME=30'), 1300, 2100)
        # A native conversion can dither digital zero by a single S16 LSB.
        # The guarded pre-roll, in contrast, must be bit-exact silence.
        await expect('mute', command('VOLUME=0'), 0, 1)
        await expect('unmute', command('VOLUME=50'), 2700, 4200)
        pause = command('ACTION=PAUSE')
        await expect('pause', pause, 0, 2, .5)
        quiet = len(consumer.blocks)
        await asyncio.sleep(max(0, pause + 10 - time.monotonic()))
        if not consumer.blocks[quiet:] or any(b.peak > 2 for b in consumer.blocks[quiet:]):
            raise RuntimeError('PAUSE_NOT_SUSTAINED')
        await expect('resume', command('ACTION=PLAY'), 2700, 4200)
        if sample and not cold:
            await capture_sample()
        result['stage'] = 'stop'
        command('ACTION=STOP')
        await asyncio.wait_for(p.wait(), 10)
        if p.returncode:
            raise RuntimeError('SENDER_EXIT')
        result['stage'] = 'done'
    finally:
        result['blocks'] = len(consumer.blocks)
        result['recent_peaks'] = Counter(b.peak for b in consumer.blocks[-100:]).most_common(4)
        print(json.dumps(result))
        for task in tasks:
            task.cancel()
        if p.returncode is None:
            p.kill()
        await asyncio.gather(*tasks, return_exceptions=True)
        await p.wait()
        os.close(fd)


if __name__ == '__main__':
    try:
        asyncio.run(run())
    except Exception as exc:
        print(json.dumps({'peer_error': type(exc).__name__, 'reason':
              str(exc) if re.fullmatch('[A-Z_]{1,60}', str(exc)) else 'INCOMPLETE_PROBE'}))
        raise
