"""Reconstruct synthetic recordings from snapshots; no segment I/O."""
from __future__ import annotations

from dataclasses import dataclass

from hypothesis import given, settings, strategies as st
import pytest

from basswiesn.app.services.media_playlist import Segment
from basswiesn.app.services.media_windows import WindowError, WindowTracker, plan_windows

pytestmark = pytest.mark.unit


@dataclass(frozen=True)
class Recording:
    sequence: int
    track: tuple[Segment, ...]
    spans: tuple[tuple[int, int], ...]


@st.composite
def recordings(draw: st.DrawFn) -> Recording:
    # Define a track independently of the windows. The order of its unique
    # basenames is deliberately neither lexical nor a sequence number.
    lengths = draw(st.lists(st.integers(1, 6_000_000), min_size=4, max_size=100))
    track = tuple(Segment(f"clip{(53 * i + 7) % 101}.ts", us) for i, us in enumerate(lengths))
    last_start = 2**31 - len(track)
    sequence = draw(st.one_of(st.sampled_from([0, last_start]), st.integers(0, last_start)))
    cuts = draw(st.sets(st.integers(1, len(track) - 1), min_size=2, max_size=min(29, len(track) - 1)))
    # Every trace includes both a direct join and a genuine overlap.
    direct = draw(st.booleans())
    spans = []
    start = end = 0
    for stop in [*sorted(cuts), len(track)]:
        if end:
            start = end if direct else draw(st.integers(start, end - 1))
            direct = not direct
        spans.append((start, stop))
        end = stop
    return Recording(sequence, track, tuple(spans))


def _manifest(first: int, segments: tuple[Segment, ...], *, ended: bool) -> bytes:
    rows = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:6", f"#EXT-X-MEDIA-SEQUENCE:{first}"]
    for segment in segments:
        seconds, fraction = divmod(segment.duration_us, 1_000_000)
        rows.extend((f"#EXTINF:{seconds}.{fraction:06d},", segment.name))
    if ended:
        rows.append("#EXT-X-ENDLIST")
    return "\n".join(rows).encode("ascii")


@given(recordings(), st.booleans())
@settings(max_examples=100, deadline=None)
def test_window_partition_preserves_track_and_exact_duration(record: Recording, late_end: bool) -> None:
    spans = list(record.spans)
    if late_end:
        # A poll without progress followed by the same list with ENDLIST
        # must finish without emitting any part of the track a second time.
        spans.extend([spans[-1], spans[-1]])
    tracker = WindowTracker()
    manifests = []
    emitted: list[Segment] = []
    for i, (start, stop) in enumerate(spans):
        final = i == len(spans) - 1
        data = _manifest(record.sequence + start, record.track[start:stop], ended=final)
        manifests.append(data)
        emitted.extend(tracker.push(data))
        assert tuple(emitted) == record.track[:stop]
        assert tracker.ended is final
    plan = tracker.finish()
    assert plan == plan_windows(iter(manifests))
    assert plan.names == tuple(segment.name for segment in record.track)
    assert plan.duration_us == sum(segment.duration_us for segment in record.track)
    assert plan.repeated_segments == sum(stop - start for start, stop in spans) - len(record.track)


@given(recordings())
@settings(max_examples=60, deadline=None)
def test_swapping_progressing_windows_is_never_repaired_by_sorting(record: Recording) -> None:
    start, stop = record.spans[1]
    later = _manifest(record.sequence + start, record.track[start:stop], ended=False)
    earlier = _manifest(record.sequence, record.track[:record.spans[0][1]], ended=True)
    with pytest.raises(WindowError) as error:
        plan_windows([later, earlier])
    assert error.value.code == "WINDOW_REWIND"


@given(recordings(), st.sampled_from(["gap", "duration", "name", "alias"]))
@settings(max_examples=120, deadline=None)
def test_failed_window_is_atomic_and_terminal(record: Recording, fault: str) -> None:
    # Leave two unseen segments so the conflict can be *after* a valid
    # fresh segment, not only in the first entry of the rejected snapshot.
    cut = min(record.spans[1][1], len(record.track) - 2)
    join = min(record.spans[0][1], cut - 1)
    tracker = WindowTracker()
    tracker.push(_manifest(record.sequence, record.track[:join], ended=False))
    tracker.push(_manifest(record.sequence + join - 1, record.track[join - 1:cut], ended=False))
    before = tracker.snapshot()
    start = cut - 1
    overlap = record.track[start]
    if fault == "gap":
        start = cut + 1
        bad = record.track[start:]
    elif fault == "alias":
        start = cut
        alias = Segment(record.track[0].name.capitalize(), 1)
        bad = (*record.track[start:-1], alias)
    else:
        changed = (Segment(overlap.name, overlap.duration_us + 1)
                   if fault == "duration" else Segment("other.ts", overlap.duration_us))
        bad = (changed, *record.track[cut:])
    broken = _manifest(record.sequence + start, bad, ended=True)
    recovery = _manifest(record.sequence + cut, record.track[cut:], ended=True)
    reason = "WINDOW_GAP" if fault == "gap" else "WINDOW_CONFLICT"
    for attempt in (broken, recovery):
        with pytest.raises(WindowError) as error:
            tracker.push(attempt)
        assert error.value.code == reason
        assert tracker.snapshot() == before and not tracker.ended
    with pytest.raises(WindowError) as final:
        tracker.finish()
    assert final.value.code == reason
    assert tracker.snapshot() == before and not tracker.ended
