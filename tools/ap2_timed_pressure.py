"""Interleave two real timed providers on a virtual clock. No sockets or playback."""

from __future__ import annotations

import argparse
import json

from basswiesn.app.services.airplay_bridge.timed_provider import (
    TimedBosePullProvider,
    TimedProviderStateError,
)
from basswiesn.app.services.airplay_bridge.timed_provider_contract import (
    APRT_HEADER_BYTES,
    AprtPacket,
    AudioFlags,
    BackendEvent,
    BoseEnvelope,
    TimedAudioRecord,
    parse_fields,
    streaming_wav_header,
)
from tools.ap2_timed_virtual import pull_request

_STEP = 20_000_000
_FRAMES = 882
_SILENCE = bytes(_FRAMES * 4)
_HEADER = streaming_wav_header()
_PACKET = APRT_HEADER_BYTES + len(_SILENCE)
_SCENARIOS = ("stalls", "slow", "boundary", "future")


def _time(tick: int) -> int:
    return 1_000_000_000 + tick * _STEP


class _Room:
    def __init__(self, name: str) -> None:
        self.name = name
        self.tick = self.seq = self.offset = self.pulls = 0
        self.queue = 1
        self.provider = TimedBosePullProvider(
            instance_id=name, presentation_now_ns=lambda: _time(self.tick),
            aprt_now_ns=lambda: _time(self.tick),
        )
        self.control(BackendEvent.BEGIN)
        self.control(BackendEvent.CONFIG)
        self.peer = self.provider.open_connection()

    def control(self, event: BackendEvent) -> None:
        if event in (BackendEvent.PAUSE, BackendEvent.RESUME):
            self.queue += 1
        self.seq += 1
        record = TimedAudioRecord(event, self.name, 1, 1, self.queue, self.seq)
        if not self.provider.consume_packet(record.encode()):
            raise RuntimeError(f"{self.name}: {event.name} rejected at {self.tick}")

    def marker(self, tick: int) -> bytes:
        # A distinct stereo word per room and tick, even across a 24-hour run.
        return (self.name.encode("ascii") + (tick + 1).to_bytes(3, "little")) * _FRAMES

    def feed(
        self, *, ahead: int = 0, stale: bool = False, untimed: bool = False, ended: bool = False,
    ) -> None:
        self.seq += 1
        presentation = _time(self.tick) + self.provider.presentation_lead_ns + ahead
        record = TimedAudioRecord(
            BackendEvent.AUDIO, self.name, 1, 1, self.queue - int(stale), self.seq,
            flags=AudioFlags.SYNTHETIC_UNTIMED if untimed else AudioFlags.TIMED,
            frame_count=_FRAMES, rtp_timestamp=((self.tick - 100) * _FRAMES) & 0xFFFFFFFF,
            playtime_monotonic_ns=0 if untimed else presentation,
            payload=self.marker(self.tick) if not (stale or untimed) else b"late" * _FRAMES,
        )
        should_accept = not (stale or ended)
        if self.provider.consume_packet(record.encode()) != should_accept:
            raise RuntimeError(f"{self.name}: wrong record acceptance at {self.tick}")

    def request(self) -> bytes:
        # Exactly one APRT block: a slow room cannot accidentally catch up
        # just because a larger request would accommodate two packets.
        offset = None if self.name == "B" and self.pulls else self.offset
        return pull_request(self.pulls + 1, offset, count=_PACKET + (0 if self.pulls else len(_HEADER)))

    def pull(
        self, source: int, *, due: int | None = None, silence: bool = False, change: bool = False,
    ) -> None:
        wire = self.provider.answer_frame(self.peer, self.request())
        if wire is None:
            raise RuntimeError(f"{self.name}: missing pull at {self.tick}")
        response = BoseEnvelope.decode(wire)
        fields = parse_fields(response.contents)
        data = fields.get(5)
        expected = (_HEADER if not self.pulls else b"") + (_SILENCE if silence else self.marker(source))
        stamp = _time(source if due is None else due) // 1_000
        if (response.sequence != self.pulls + 1 or not isinstance(data, bytes)
                or fields != {5: data, 6: 0}
                or AprtPacket.decode(data) != AprtPacket(stamp, expected, int(change))):
            raise RuntimeError(f"{self.name}: wrong packet at {self.tick}, expected source {source}")
        self.offset += len(data)
        self.pulls += 1
        if (self.peer.cursor, self.peer.pull_count) != (self.offset, self.pulls):
            raise RuntimeError(f"{self.name}: cursor diverged at {self.tick}")

    def stalled_step(self) -> None:
        # One 420 ms stall drains in order. A second crosses PAUSE:
        # the same backlog must now be discarded instead of draining.
        phase = self.tick % 250
        if phase in (100, 125):
            self.control(BackendEvent.PAUSE if phase == 100 else BackendEvent.RESUME)
            self.feed(stale=True)
            if phase == 125:
                self.feed(untimed=True)
                if self.provider.prepare_frame(self.peer, self.request()) is not None:
                    raise RuntimeError("resume served untimed or pre-pause PCM")
        self.feed()
        if 100 <= phase < 125:
            self.pull(self.tick, silence=True, change=phase == 100)
            if self.provider.prepare_frame(self.peer, self.request()) is not None:
                raise RuntimeError("unpaced pause silence")
        elif not (50 <= phase < 71 or 79 <= phase < 100):
            for source in range(self.tick - (21 if phase == 71 else 0), self.tick + 1):
                self.pull(source, change=phase == 125)

    def stop(self, ahead: int) -> None:
        # Model the guarded owner's discard, not an ordinary EOF tail drain.
        self.feed(ahead=ahead)
        if not ahead:
            self.feed(ahead=_STEP)
        pending = self.provider.prepare_frame(self.peer, self.request())
        if pending is None:
            raise RuntimeError("stop must interrupt a reserved reply")
        self.control(BackendEvent.END)
        self.provider.discard_output()
        self.feed(ended=True)
        if (self.provider.fence.active or not self.peer.detached or self.peer.has_unread_bytes
                or self.provider.stats.queued_pcm_bytes or self.provider.stats.fatal_reason):
            raise RuntimeError("stop left queued PCM or an active session")
        try:
            pending.commit()
        except TimedProviderStateError:
            return
        raise RuntimeError("stop allowed a stale pull commit")

    def report(self) -> dict[str, object]:
        stats = self.provider.stats
        return {
            "pulls": self.pulls, "bytes": self.offset, "stale_rejected": stats.stale_records,
            "peak_preroll_bytes": stats.peak_preroll_bytes,
            "peak_connection_bytes": stats.peak_connection_bytes,
            "fatal_reason": stats.fatal_reason,
        }


def exercise_pair(seconds: int, *, scenario: str) -> dict[str, object]:
    """Run one independent pair; an expected terminal failure is never retried."""
    if scenario not in _SCENARIOS:
        raise ValueError("unknown pressure scenario")
    minimum = 600 if scenario == "slow" else 6
    if type(seconds) is not int or not minimum <= seconds <= 86400:
        raise ValueError(f"{scenario} duration must be {minimum}..86400 virtual seconds")
    healthy, other = _Room("A"), _Room("B")
    ticks = seconds * 50
    last_tick = ticks - 50
    expected_failure = None
    # Compute failure boundaries from byte budgets, not observed queue lengths.
    capacity = other.provider.maximum_preroll_bytes // len(_SILENCE)
    if scenario == "slow":
        last_tick = (other.provider.maximum_connection_bytes // _PACKET) * 100
        expected_failure = "connection_buffer_overflow"
    elif scenario == "future":
        last_tick = capacity
        expected_failure = "preroll_overflow"

    survivor_pulls = 0
    for tick in range(ticks):
        healthy.tick = tick
        healthy.feed()
        healthy.pull(tick)
        if healthy.peer.has_unread_bytes or healthy.provider.stats.queued_pcm_bytes:
            raise RuntimeError(f"healthy room fell behind at {tick}")
        if tick > last_tick:
            survivor_pulls += 1
            continue
        other.tick = tick
        if tick == last_tick and not expected_failure:
            other.stop(capacity * _STEP if scenario == "boundary" else 0)
            continue
        if scenario == "stalls":
            other.stalled_step()
        elif scenario == "slow":
            other.feed()
            if tick < last_tick and (tick + 1) % 100:
                other.pull(other.pulls)
        else:
            # At the boundary the first block becomes eligible exactly as
            # another arrives. One ns further ahead is genuine exhaustion.
            other.feed(ahead=capacity * _STEP + int(scenario == "future"))
            if scenario == "boundary" and tick >= capacity:
                other.pull(tick - capacity, due=tick)
            elif tick < capacity and other.provider.prepare_frame(other.peer, other.request()) is not None:
                raise RuntimeError("future PCM escaped before eligibility")
        if tick == last_tick:
            wire = other.provider.answer_frame(other.peer, other.request())
            if (other.provider.stats.fatal_reason != expected_failure or not other.peer.terminal
                    or other.peer.has_unread_bytes or other.provider.stats.queued_pcm_bytes
                    or wire is None
                    or parse_fields(BoseEnvelope.decode(wire).contents) != {5: b"", 6: 0, 9: 1}):
                raise RuntimeError(f"wrong terminal response at {tick}")
        elif other.provider.stats.fatal_reason:
            raise RuntimeError(f"unexpected room B failure at {tick}")

    healthy.control(BackendEvent.END)
    if (not survivor_pulls or healthy.pulls != ticks
            or not healthy.peer.end_of_stream or healthy.provider.fence.active
            or healthy.provider.stats.fatal_reason or healthy.provider.stats.stale_records):
        raise RuntimeError("healthy room did not finish cleanly")
    return {
        "scope": "VIRTUAL_PROVIDER_PAIR_ONLY", "hardware": "NOT_RUN", "scenario": scenario,
        "virtual_seconds": seconds, "healthy": healthy.report(), "challenged": other.report(),
        "challenged_stop_ms": last_tick * 20, "healthy_pulls_after_stop": survivor_pulls,
        "result": "PASS",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--scenario", choices=_SCENARIOS, required=True)
    args = parser.parse_args()
    print(json.dumps(exercise_pair(args.seconds, scenario=args.scenario)))
