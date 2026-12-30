from __future__ import annotations

from datetime import UTC, datetime
import base64

import pytest

from basswiesn.app.services.airplay_bridge.timed_receiver_events import (
    TimedReceiverEventAdapter,
    TimedReceiverEventError,
    TimedReceiverObservation,
)


SESSION = "a" * 32


def item(kind: str, code: str, value: bytes = b"", *, length: int | None = None) -> bytes:
    encoded = base64.b64encode(value).decode()
    return (
        "<item>"
        f"<type>{kind.encode().hex()}</type>"
        f"<code>{code.encode().hex()}</code>"
        f"<length>{len(value) if length is None else length}</length>"
        f'<data encoding="base64">{encoded}</data>'
        "</item>"
    ).encode()


def test_complete_metadata_volume_and_playback_projection() -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Sound Big")
    raw = (
        item("ssnc", "pbeg")
        + item("ssnc", "mdst")
        + item("core", "minm", "Example Song".encode())
        + item("core", "asar", "Example Artist".encode())
        + item("core", "asal", "Example Album".encode())
        + item("ssnc", "mden")
        + item("ssnc", "pvol", b"-15.0,-20.0,-96.0,0.0")
    )
    result = adapter.feed(
        raw,
        observed_monotonic=10.0,
        observed_at=datetime(2026, 12, 2, tzinfo=UTC),
    )
    assert result.playback_state == "PLAYING"
    assert result.fields == {
        "track": "Example Song",
        "artist": "Example Artist",
        "album": "Example Album",
    }
    assert result.airplay_db == -15
    assert result.volume_sequence == 1
    assert result.active and not result.terminal
    assert result.as_private_payload() == {
        "version": 1,
        "session": SESSION,
        "sequence": result.sequence,
        "observed_monotonic": 10.0,
        "active": True,
        "fields": result.fields,
    }


def test_initial_title_is_display_only_and_cannot_override_the_next_song() -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Receiver")
    assert adapter.prime_title({"minm": "München".encode(), "asar": b"Artist"})
    first = adapter.snapshot(observed_monotonic=1)
    assert first.fields == {"track": "München", "artist": "Artist"}
    assert first.playback_state == "WAITING" and first.airplay_db is None
    assert first.playback_sequence == first.volume_sequence == 0
    assert not adapter.prime_title({"minm": b"Duplicate"})
    second = adapter.feed(
        item("ssnc", "mdst") + item("core", "minm", b"Next") + item("ssnc", "mden"),
        observed_monotonic=2,
    )
    assert second.fields == {"track": "Next"}
    assert not adapter.prime_title({"minm": b"Old"})


@pytest.mark.parametrize("event", ["mdst", "mden", "pend"])
def test_late_initial_title_cannot_fill_a_new_batch_or_rearm_a_session(event: str) -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Receiver")
    adapter.feed(item("ssnc", event), observed_monotonic=1)
    assert not adapter.prime_title({"minm": b"Old"})
    assert adapter.snapshot(observed_monotonic=2).fields == {}


def test_pause_resume_preserves_complete_track_and_increments_epoch() -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Sideboard")
    first = adapter.feed(
        item("ssnc", "mdst")
        + item("core", "minm", b"Track")
        + item("ssnc", "mden")
        + item("ssnc", "pbeg"),
        observed_monotonic=1,
    )
    paused = adapter.feed(item("ssnc", "paus"), observed_monotonic=2)
    resumed = adapter.feed(item("ssnc", "pres"), observed_monotonic=3)
    assert first.fields == paused.fields == resumed.fields == {"track": "Track"}
    assert paused.playback_state == "PAUSED"
    assert paused.buffer_epoch == first.buffer_epoch + 1
    assert resumed.playback_state == "PLAYING"


def test_pend_is_terminal_and_late_events_cannot_rearm_or_restore_text() -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Radio")
    adapter.feed(
        item("ssnc", "pbeg")
        + item("ssnc", "mdst")
        + item("core", "minm", b"Old")
        + item("ssnc", "mden")
        + item("ssnc", "pvol", b"-6,0,0,0"),
        observed_monotonic=1,
    )
    ended = adapter.feed(item("ssnc", "pend"), observed_monotonic=2)
    late = adapter.feed(
        item("ssnc", "prsm")
        + item("ssnc", "mdst")
        + item("core", "minm", b"Late")
        + item("ssnc", "mden")
        + item("ssnc", "pvol", b"0,0,0,0"),
        observed_monotonic=3,
    )
    assert ended.terminal and late.terminal
    assert ended.playback_state == late.playback_state == "ENDED"
    assert late.fields == {}
    assert late.airplay_db is None
    assert late.volume_sequence == 1


def test_activity_end_does_not_destroy_paused_session() -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Radio")
    result = adapter.feed(
        item("ssnc", "pbeg")
        + item("ssnc", "paus")
        + item("ssnc", "aend"),
        observed_monotonic=1,
    )
    assert result.active
    assert result.playback_state == "PAUSED"


def test_malformed_batch_is_discarded_without_reusing_partial_track() -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Radio")
    result = adapter.feed(
        item("ssnc", "mdst")
        + item("core", "minm", b"Incomplete")
        + item("core", "asar", b"bad", length=1)
        + item("ssnc", "mden")
        + item("ssnc", "mdst")
        + item("core", "minm", b"Good")
        + item("ssnc", "mden"),
        observed_monotonic=1,
    )
    assert result.fields == {"track": "Good"}
    assert result.metadata_discarded == 1


def test_manual_close_is_irreversible_and_clears_state() -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Radio")
    adapter.feed(item("ssnc", "pvol", b"-10,0,0,0"), observed_monotonic=1)
    adapter.close()
    closed = adapter.heartbeat(observed_monotonic=2)
    assert closed.terminal and not closed.active
    assert closed.playback_state == "ENDED"
    assert closed.airplay_db is None


def test_manual_close_advances_the_playback_cursor() -> None:
    from basswiesn.app.services.airplay_bridge.lifecycle import PlaybackCursor

    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Radio")
    before = adapter.heartbeat(observed_monotonic=1)
    cursor = PlaybackCursor()
    assert cursor.accept(
        {
            "state": before.playback_state,
            "sequence": before.playback_sequence,
            "buffer_epoch": before.buffer_epoch,
        }
    )
    adapter.close()
    after = adapter.heartbeat(observed_monotonic=2)
    assert cursor.accept(
        {
            "state": after.playback_state,
            "sequence": after.playback_sequence,
            "buffer_epoch": after.buffer_epoch,
        }
    )


@pytest.mark.parametrize(
    ("session", "name"),
    [
        ("b" * 31, "AP2 Radio"),
        ("B" * 32, "AP2 Radio"),
        ("b" * 32, ""),
        ("b" * 32, "bad\nname"),
    ],
)
def test_identity_fails_closed(session: str, name: str) -> None:
    with pytest.raises(TimedReceiverEventError):
        TimedReceiverEventAdapter(session=session, receiver_name=name)


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), "1"])
def test_observation_time_fails_closed(value: object) -> None:
    adapter = TimedReceiverEventAdapter(session=SESSION, receiver_name="AP2 Radio")
    with pytest.raises(TimedReceiverEventError):
        adapter.heartbeat(observed_monotonic=value)  # type: ignore[arg-type]


def test_observation_rejects_terminal_state_that_retains_fields() -> None:
    value = TimedReceiverObservation(
        session=SESSION,
        sequence=1,
        observed_monotonic=1,
        active=False,
        terminal=True,
        playback_state="ENDED",
        playback_sequence=1,
        buffer_epoch=1,
        fields={"track": "stale"},
        volume_sequence=0,
        airplay_db=None,
        metadata_discarded=0,
    )
    with pytest.raises(TimedReceiverEventError):
        value.validate()
