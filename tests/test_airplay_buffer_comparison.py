"""Offline sensitivity study: pytest -q -s tests/test_airplay_buffer_comparison.py.

Real BWAP input, timed provider scheduling and APRT/WAV pulls, then a *model*
of ordered delivery and clocked consumption. There is no Apple receiver, XML
setup, socket, radio, audio output, loss, clock drift or rebuffer policy here.
The radio thresholds are observations, not controls exposed by this test.
See docs/AIRPLAY_LATENCY_BUDGET.md, "Separating buffer profiles".
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import json

import pytest

from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_provider_contract import (
    APRT_HEADER_BYTES,
    CONFIRMED_CHANNELS,
    CONFIRMED_RATE,
    AprtPacket,
    BackendEvent,
    streaming_wav_header,
)
from test_airplay_timed_provider_500 import Clock, record, request, response_fields

pytestmark = pytest.mark.unit

MS = 1_000_000
STEP = 10
FRAMES = CONFIRMED_RATE * STEP // 1000
BLOCK_BYTES = FRAMES * CONFIRMED_CHANNELS * 2
BLOCKS = 800
LOOKAHEAD = 200  # synthetic presentation timestamp, not an Apple measurement
THRESHOLDS = (30, 180, 1500, 4500)  # first two are emulator-only


@dataclass(frozen=True)
class Trace:
    pulled_ms: list[int]
    peak_connection_bytes: int


def _trace(*, ingress_pause_ms: int = 0, pull_pause_ms: int = 0, lead_ms: int | None = None) -> Trace:
    """Deliver non-musical, sequence-marked blocks; record provider pull times."""
    origin = 1_000_000_000
    clock = Clock(origin)
    options = {} if lead_ms is None else {"presentation_lead_ns": lead_ms * MS}
    provider = TimedBosePullProvider(
        instance_id="sound-big", presentation_now_ns=clock, aprt_now_ns=clock, **options,
    )
    assert provider.consume_packet(record(BackendEvent.BEGIN, 1).encode())
    assert provider.consume_packet(record(BackendEvent.CONFIG, 2).encode())
    peer = provider.open_connection()
    header = streaming_wav_header()
    sent = 0
    pulled: list[int] = []
    # A pause at the 6 s mark with ordered catch-up. Feeding every late
    # block in one tick exercises a real burst through the provider.
    for now in range(STEP, BLOCKS * STEP + LOOKAHEAD + ingress_pause_ms + STEP, STEP):
        clock.value = origin + now * MS
        while sent < BLOCKS:
            at = (sent + 1) * STEP
            if at > now or (at >= 6000 and now < 6000 + ingress_pause_ms):
                break
            item = record(BackendEvent.AUDIO, sent + 3, frames=FRAMES,
                          fill=1 + sent % 251, playtime=origin + (at + LOOKAHEAD) * MS)
            assert provider.consume_packet(replace(item, rtp_timestamp=sent * FRAMES).encode())
            sent += 1
        if 6000 <= now < 6000 + pull_pause_ms:
            continue
        # A waiting peer asks for one complete packet at a time.
        # A pending pull is not itself a downstream playout underrun.
        while len(pulled) < sent:
            index = len(pulled)
            prefix = header if not index else b""
            size = APRT_HEADER_BYTES + len(prefix) + BLOCK_BYTES
            wire = provider.answer_frame(
                peer, request(sequence=index + 1, count=size, minimum=size, offset=peer.cursor),
            )
            if wire is None:
                break
            data = response_fields(wire)[5]
            assert isinstance(data, bytes)
            packet = AprtPacket.decode(data)
            assert packet.payload == prefix + bytes([1 + index % 251]) * BLOCK_BYTES
            # Withheld pulls preserve the original APRT enqueue timestamp,
            # not the later time at which the simulated peer reads the bytes.
            due = (index + 1) * STEP + LOOKAHEAD - provider.presentation_lead_ns // MS
            expected_stamp = origin + due * MS if pull_pause_ms else clock.value
            assert packet.timestamp * 1000 == expected_stamp
            pulled.append(now)
        if len(pulled) == BLOCKS:
            break
    assert provider.consume_packet(record(BackendEvent.END, BLOCKS + 3).encode())
    assert peer.end_of_stream and not peer.has_unread_bytes
    assert provider.stats.fatal_reason is None and provider.stats.queued_pcm_bytes == 0
    assert len(pulled) == peer.pull_count == BLOCKS
    return Trace(pulled, provider.stats.peak_connection_bytes)


@dataclass(frozen=True)
class Budget:
    threshold_ms: int
    ready_ms: int
    late_blocks: int
    peak_deficit_ms: int


def _budget(arrivals: list[int], threshold: int) -> Budget:
    # Start when the threshold is filled. Each 10 ms block must then arrive
    # before its scheduled start. The peak deficit is the minimum additional
    # initial delay needed to avoid *all* late blocks, not audible dropout time.
    ready = arrivals[threshold // STEP - 1]
    lateness = [arrival - (ready + index * STEP) for index, arrival in enumerate(arrivals)]
    return Budget(threshold, ready, sum(ms > 0 for ms in lateness), max(0, max(lateness)))


@pytest.fixture(scope="module")
def steady() -> list[int]:
    return _trace().pulled_ms  # production default: release up to 150 ms before presentation


@pytest.mark.parametrize(("scenario", "link_ms", "jitter_ms", "gap_ms", "deficits"), [
    ("steady", 10, 0, 0, [0, 0, 0, 0]),
    ("fixed_delay", 80, 0, 0, [0, 0, 0, 0]),
    ("variable_delay", 10, 70, 0, [50, 0, 0, 0]),
    ("brief_stall", 10, 70, 800, [780, 630, 0, 0]),
    ("long_stall", 10, 70, 1900, [1880, 1730, 410, 0]),
])
def test_downstream_buffer_tradeoff(
    steady: list[int], scenario: str, link_ms: int, jitter_ms: int, gap_ms: int, deficits: list[int],
) -> None:
    # Model ordered post-APRT delivery, not physical APServer backpressure.
    # Jitter repeats once per second; a separate stall starts 6 s into the
    # stream, i.e. *after* even the longest buffer has had time to fill.
    arrivals: list[int] = []
    previous = 0
    for index, released in enumerate(steady, start=1):
        extra = jitter_ms if index % 100 == 41 else 0
        if index * STEP == 6000:
            extra = gap_ms
        previous = max(previous, released + link_ms + extra)
        arrivals.append(previous)

    budgets = [_budget(arrivals, threshold) for threshold in THRESHOLDS]
    assert [b.ready_ms for b in budgets] == [threshold + link_ms + 50 for threshold in THRESHOLDS]
    assert [b.peak_deficit_ms for b in budgets] == deficits
    if scenario == "variable_delay":
        assert budgets[0].late_blocks == 40  # eight spikes, five missed deadlines each
    print(json.dumps({"scenario": scenario, "link_ms": link_ms, "jitter_ms": jitter_ms,
                      "gap_ms": gap_ms, "model": [asdict(b) for b in budgets],
                      "hardware": "NOT_RUN", "acoustic_latency": "NOT_MEASURED"}))


@pytest.mark.parametrize(("lead_ms", "expected"), [
    (0, Budget(30, 230, 0, 0)),
    (None, Budget(30, 80, 3, 30)),
    (200, Budget(30, 30, 8, 80)),
])
def test_earlier_release_trades_ingress_margin_for_startup_time(
    lead_ms: int | None, expected: Budget,
) -> None:
    # Unlike link jitter, a 100 ms producer stall can be absorbed in part
    # by the provider's pending timestamp queue before the modeled player.
    trace = _trace(ingress_pause_ms=100, lead_ms=lead_ms)
    budget = _budget(trace.pulled_ms, 30)
    assert budget == expected
    print(json.dumps({"scenario": "ingress_stall", "gap_ms": 100, "lookahead_ms": LOOKAHEAD,
                      "lead_ms": "default" if lead_ms is None else lead_ms, "model": asdict(budget),
                      "hardware": "NOT_RUN", "acoustic_latency": "NOT_MEASURED"}))


def test_slow_consumer_queues_real_packets_without_hiding_playout_risk() -> None:
    trace = _trace(pull_pause_ms=1900)
    # 190 packets queue during the gap and one is due on the resume tick.
    # Keeping all of them on the bridge cannot meet deadlines downstream.
    assert trace.peak_connection_bytes == 191 * (BLOCK_BYTES + APRT_HEADER_BYTES)
    short = _budget(trace.pulled_ms, 1500)
    long = _budget(trace.pulled_ms, 4500)
    assert short == Budget(1500, 1550, 41, 410)
    assert long == Budget(4500, 4550, 0, 0)
    print(json.dumps({"scenario": "withheld_pulls", "gap_ms": 1900,
                      "peak_connection_bytes": trace.peak_connection_bytes,
                      "model": [asdict(short), asdict(long)],
                      "hardware": "NOT_RUN", "acoustic_latency": "NOT_MEASURED"}))
