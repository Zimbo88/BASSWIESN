"""Accelerated timed-provider endurance probe. No I/O beyond a JSON result."""
from __future__ import annotations

import argparse
import json
import time

from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_provider_contract import (
    AprtPacket, AudioFlags, BackendEvent, BoseEnvelope, TimedAudioRecord, encode_varint,
    parse_fields, streaming_wav_header,
)


def pull_request(seq: int, offset: int | None, *, count: int = 8192) -> bytes:
    # Field 4 is a full 64-bit cursor. Do not silently accept truncated or
    # conflicting offsets from an unverified radio protocol variant.
    fields = [(1, count), (5, 1)]
    if offset is not None:
        fields.append((4, offset))
    data = b''.join(encode_varint(k << 3) + encode_varint(v) for k, v in fields)
    return BoseEnvelope(2, 0, data, seq, 'AudioServerMsgAcceptAudioDataRequest').encode()


def exercise(seconds: int, *, implicit: bool, interrupted: bool) -> dict[str, object]:
    if type(seconds) is not int or not 1 <= seconds <= 86400:
        raise ValueError('duration must be 1..86400 virtual seconds')
    start = time.perf_counter()
    now = 1_000_000_000
    provider = TimedBosePullProvider(instance_id='lab', presentation_now_ns=lambda: now,
                                    aprt_now_ns=lambda: now, presentation_lead_ns=0)
    queue, seq, offset = 1, 0, 0
    paused = False

    def control(kind: BackendEvent) -> None:
        nonlocal queue, seq
        seq += 1
        if kind in (BackendEvent.FLUSH, BackendEvent.PAUSE, BackendEvent.RESUME):
            queue += 1
        encoded = TimedAudioRecord(kind, 'lab', 1, 1, queue, seq).encode()
        if not provider.consume_packet(encoded):
            raise RuntimeError('CONTROL_REJECTED')

    control(BackendEvent.BEGIN)
    control(BackendEvent.CONFIG)
    peer = provider.open_connection()
    header = streaming_wav_header()
    silence = bytes(882 * 4)
    # Force a real 32-bit RTP wrap two seconds into even short simulations.
    timestamp = (1 << 32) - 88200
    wraps = 0
    for tick in range(seconds * 50):
        if interrupted:
            within = tick % 3000
            if within == 1500:
                control(BackendEvent.PAUSE)
                paused = True
            elif within == 2000:
                control(BackendEvent.RESUME)
                paused = False
            elif within in (750, 1550):
                control(BackendEvent.FLUSH)
                # Delayed PCM from before this seek must stay discarded.
                late = TimedAudioRecord(BackendEvent.AUDIO, 'lab', 1, 1, queue-1, seq+1,
                                         flags=AudioFlags.TIMED, frame_count=882, payload=silence,
                                         rtp_timestamp=timestamp, playtime_monotonic_ns=now)
                if provider.consume_packet(late.encode()):
                    raise RuntimeError('STALE_FRAME_ACCEPTED')
        expected = silence
        if not paused:
            seq += 1
            expected = (tick+1).to_bytes(4, 'little') * 882
            record = TimedAudioRecord(BackendEvent.AUDIO, 'lab', 1, 1, queue, seq,
                flags=AudioFlags.TIMED, frame_count=882, rtp_timestamp=timestamp,
                playtime_monotonic_ns=now, payload=expected)
            if not provider.consume_packet(record.encode()):
                raise RuntimeError('AUDIO_REJECTED')
            timestamp += 882
            if timestamp >= 1 << 32:
                wraps += 1
                timestamp &= 0xffffffff
        request = pull_request(tick+1, None if implicit and tick else offset)
        wire = provider.answer_frame(peer, request)
        if wire is None:
            raise RuntimeError('MISSING_REPLY')
        response = BoseEnvelope.decode(wire)
        data = parse_fields(response.contents)[5]
        if not isinstance(data, bytes) or response.sequence != tick+1:
            raise RuntimeError('REPLY_MISMATCH')
        packet = AprtPacket.decode(data)
        if packet.timestamp != now // 1000 or packet.payload != (expected if tick else header + expected):
            raise RuntimeError('PCM_OR_TIME_DIVERGED')
        offset += len(data)
        if peer.cursor != offset or peer.has_unread_bytes or provider.stats.queued_pcm_bytes:
            raise RuntimeError('CURSOR_OR_QUEUE_DIVERGED')
        now += 20_000_000
    control(BackendEvent.END)
    if not peer.end_of_stream or provider.fence.active or provider.stats.fatal_reason is not None:
        raise RuntimeError('END_UNCONFIRMED')
    return {'scope': 'VIRTUAL_PROVIDER_ONLY', 'hardware': 'NOT_RUN', 'virtual_seconds': seconds,
            'elapsed_seconds': round(time.perf_counter()-start, 3), 'implicit': implicit,
            'interrupted': interrupted, 'rtp_wraps': wraps, 'bytes': offset, 'pulls': peer.pull_count,
            'stale_rejected': provider.stats.stale_records, 'result': 'PASS'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', required=True, type=int)
    parser.add_argument('--implicit', action='store_true')
    parser.add_argument('--interrupted', action='store_true')
    args = parser.parse_args()
    print(json.dumps(exercise(args.seconds, implicit=args.implicit, interrupted=args.interrupted)))
