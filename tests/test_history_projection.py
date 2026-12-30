"""Request-local identity reuse, with unchanged historical field precedence."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

from basswiesn.app import db as database
from basswiesn.app.models import Device, PlayHistory, Station
from basswiesn.app.routers import api
from basswiesn.app.services import history_projection, listening_stats
from basswiesn.app.services.playback_identity import PlaybackIdentity

pytestmark = pytest.mark.unit


@contextmanager
def capture_queries() -> Iterator[list[str]]:
    queries: list[str] = []

    def observe(_conn: object, _cursor: object, statement: str, *_: object) -> None:
        queries.append(statement)

    event.listen(database.engine, "before_cursor_execute", observe)
    try:
        yield queries
    finally:
        event.remove(database.engine, "before_cursor_execute", observe)


def test_stats_streams_across_batches_without_losing_conflicts_or_last_zero(monkeypatch):
    from sqlalchemy import insert
    from basswiesn.app.services import playback_statistics as stats

    moment = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(api, "utc_now", lambda: moment)
    batch = stats.HISTORY_BATCH
    high_water = 0
    inspect = stats.PlaybackReport.add

    def observe(report, row):
        nonlocal high_water
        high_water = max(high_water, len(report.db.identity_map))
        inspect(report, row)

    monkeypatch.setattr(stats.PlaybackReport, "add", observe)
    with database.SessionLocal() as db:
        db.add(Device(device_id="ONE", name="Room", ip_address="192.0.2.42"))
        count = batch * 6
        db.execute(insert(PlayHistory), [
            {"device_id": "ONE", "station_name": "Radio", "volume": 0 if i == 0 else 12,
             "started_at": moment - timedelta(minutes=i+1), "ended_at": moment - timedelta(minutes=i)}
            for i in range(count)
        ])
        db.commit()
        with capture_queries() as statements:
            data = asyncio.run(api.playback_stats(db=db, timezone="UTC"))
        reads = [q for q in statements if "FROM play_history" in q]
        assert len(reads) == 1
        assert 0 < high_water < 3 * batch
        assert data["lifetime"]["total_seconds"] == count * 60
        assert data["by_device"][0]["volume_last"] == 0
        assert data["by_station"][0]["plays"] == count
        assert not db.new and not db.dirty

        report = stats.PlaybackReport(db, moment, stats.ZoneInfo("UTC"))
        for i in range(10):
            report.add(PlayHistory(id=i, device_id="ONE", internal_event=True))
        assert len(report.opened["ONE"]) == 2 and not report.candidates


def test_negative_limit_never_expands_to_unbounded_sqlite_history():
    with database.SessionLocal() as db:
        db.add(PlayHistory(device_id="OLD", station_name="Radio", is_confirmed=True))
        db.commit()
        for internal in (True, False):
            assert asyncio.run(api.play_history(limit=-1, include_internal=internal, db=db)) == []


def test_recent_plays_apply_limit_after_excluding_internal_rows_and_break_ties_by_id():
    moment = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
    with database.SessionLocal() as db:
        db.add_all([PlayHistory(device_id="ONE", station_name=name, started_at=moment)
                    for name in ("First", "Second")])
        db.add_all(PlayHistory(device_id="ONE", station_name="Internal", started_at=moment,
                               internal_event=True) for _ in range(300))
        db.add(PlayHistory(device_id="ONE", station_name="Newer", started_at=moment, is_confirmed=False))
        db.commit()
        with capture_queries() as queries:
            plays = asyncio.run(api.play_history(limit=1, include_internal=False, db=db))
        assert [play["station_name"] for play in plays] == ["Second"]
        assert len([q for q in queries if "FROM play_history" in q]) == 1
        latest = asyncio.run(api.play_history(limit=1, include_internal=True, db=db))
        assert latest[0]["station_name"] == "Newer"


def test_failed_room_is_visible_without_inventing_a_play_or_counting_pending_starts(monkeypatch):
    moment = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(api, "utc_now", lambda: moment)
    with database.SessionLocal() as db:
        db.add(Device(device_id="ONE", name="Room", ip_address="192.0.2.42"))
        for key, error in (("ONE", "NO_SOURCE"), ("TWO", "PLAYBACK_PENDING_READBACK")):
            db.add(PlayHistory(device_id=key, station_name="News", success=0, started_at=moment,
                               trigger="scheduler", trigger_type="timer", error_message=error))
        db.commit()
        report = asyncio.run(api.playback_stats(db=db, timezone="UTC"))
        assert report["today"] == {"starts": 0, "stops": 0, "errors": 1}
        assert report["timer"]["pending"] == report["timer"]["failures"] == 1
        assert report["device_history"] == {"linked": [], "removed": []}
        assert report["by_station"] == []
        room, = report["by_device"]
        assert (room["device_id"], room["device_name"], room["failures"]) == ("ONE", "Room", 1)
        assert room["plays"] == room["seconds"] == room["avg_session_seconds"] == 0
        assert room["last_played_at"] == "" and room["last_source"] == ""


def test_repeated_history_identity_has_bounded_database_queries():
    with database.SessionLocal() as db:
        db.add_all([PlayHistory(device_id="EXAMPLE", station_name="Example station",
            station_display_name="Example station", stream_url="https://example.invalid/radio.mp3",
            source="LOCAL_INTERNET_RADIO", is_confirmed=True) for _ in range(100)])
        db.commit()
        with capture_queries() as queries:
            result = asyncio.run(api.play_history(limit=100, include_internal=True, db=db))
        assert len(result) == 100
        assert all(row["station_display_name"] == "Example station" for row in result)
        assert len(queries) <= 8


def test_stats_reuses_identity_not_session_times_or_filter_results(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 9, 23, 0, 30, tzinfo=UTC)
    monkeypatch.setattr(api, "utc_now", lambda: now)

    def session(minutes_ago: int, **kwargs: object) -> PlayHistory:
        end = now - timedelta(minutes=minutes_ago)
        return PlayHistory(
            device_id="REMOVED", device_name="Old room", station_name="Example station",
            stream_url="https://example.invalid/radio.mp3", preset_button=2,
            started_at=end - timedelta(minutes=1), ended_at=end, **kwargs,
        )

    with database.SessionLocal() as db:
        db.add(session(0))
        db.commit()
        with capture_queries() as single:
            first = asyncio.run(api.playback_stats(db=db, timezone="UTC"))
        assert first["lifetime"]["total_seconds"] == 60

        db.add_all(session(i) for i in range(1, 100))
        db.add_all([session(0, internal_event=True), session(0, is_confirmed=False), session(0, success=0)])
        db.commit()
        measured = []
        original = listening_stats.observed_interval

        def observe(row: PlayHistory, *, now: datetime, tolerance: int) -> tuple[datetime, datetime]:
            measured.append(row.id)
            return original(row, now=now, tolerance=tolerance)

        monkeypatch.setattr(listening_stats, "observed_interval", observe)
        with capture_queries() as repeated:
            stats = asyncio.run(api.playback_stats(db=db, timezone="UTC"))

    assert stats["lifetime"] == {"total_plays": 100, "total_seconds": 6000, "internal_events_excluded": 3}
    assert stats["listening"]["periods"]["today"]["seconds"] == 1800
    assert stats["by_station"][0]["plays"] == 100
    assert stats["device_history"]["removed"][0]["current_name"] == "Old room"
    assert stats["active"] == []
    assert len(repeated) <= len(single)
    assert len(measured) == len(set(measured)) == 100


def test_stats_distinguishes_rooms_and_counts_repeated_local_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    # Berlin midnight is 22:00 UTC; the local hour from 02:00 to 03:00 occurs twice.
    now = datetime(2026, 10, 25, 1, 45, tzinfo=UTC)
    monkeypatch.setattr(api, "utc_now", lambda: now)
    with database.SessionLocal() as db:
        db.add_all([
            PlayHistory(device_id="ONE", device_name="Room", station_name="Radio",
                        started_at=now - timedelta(hours=4, minutes=15),
                        ended_at=now - timedelta(hours=3, minutes=15), end_reason="manual"),
            PlayHistory(device_id="TWO", device_name="Room", station_name="Radio",
                        started_at=now - timedelta(minutes=75), last_confirmed_playing_at=now),
        ])
        db.commit()
        stats = asyncio.run(api.playback_stats(db=db, timezone="Europe/Berlin"))
    today = stats["listening"]["periods"]["today"]
    assert today["window_start_utc"] == "2026-10-24T22:00:00+00:00"
    assert today["seconds"] == 6300 and today["sessions"] == 2 and today["open_sessions"] == 1
    assert today["observed_end_reasons"] == {"manual": 1}
    assert today["by_station"] == [{"name": "Radio", "seconds": 6300, "sessions": 2}]
    assert today["by_device"] == [
        {"name": "Room", "seconds": 4500, "sessions": 1},
        {"name": "Room", "seconds": 1800, "sessions": 1},
    ]
    assert stats["listening"]["periods"]["all"]["seconds"] == stats["lifetime"]["total_seconds"] == 8100
    assert stats["aggregate"]["today_hours"] == 1.75
    assert not stats["active"]  # An open historical interval is not a live room observation.


def test_last_volume_uses_newest_known_value_including_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(api, "utc_now", lambda: now)
    with database.SessionLocal() as db:
        for minutes, volume in [(6, 32), (4, 0), (2, None)]:
            start = now - timedelta(minutes=minutes)
            db.add(PlayHistory(device_id="ROOM", station_name="Radio", volume=volume,
                               started_at=start, ended_at=start + timedelta(minutes=1)))
        db.commit()
        stats = asyncio.run(api.playback_stats(db=db, timezone="UTC"))
    assert stats["by_device"][0]["volume_last"] == 0


@pytest.mark.parametrize(("end", "yearly", "today", "year"), [
    # Berlin midnight is 23:00 UTC. Count the start only in December.
    (datetime(2025, 12, 31, 23, 30, tzinfo=UTC), [(2026, 0, 1800), (2025, 1, 1800)], 0.5, 0.5),
    (datetime(2025, 12, 31, 23, 0, tzinfo=UTC), [(2025, 1, 3600)], 0, 0),
    # Berlin midnight is 22:00 UTC during the summer.
    (datetime(2026, 6, 30, 22, 30, tzinfo=UTC), [(2026, 1, 3600)], 0.5, 1),
])
def test_calendar_breakdown_preserves_one_start_and_all_seconds(monkeypatch, end, yearly, today, year):
    monkeypatch.setattr(api, "utc_now", lambda: end)
    with database.SessionLocal() as db:
        db.add(PlayHistory(device_id="ROOM", station_name="Radio",
                           started_at=end - timedelta(hours=1), ended_at=end))
        db.commit()
        stats = asyncio.run(api.playback_stats(db=db, timezone="Europe/Berlin"))
    assert [(item["year"], item["plays"], item["seconds"]) for item in stats["yearly"]] == yearly
    assert stats["aggregate"]["month_hours"] == stats["aggregate"]["today_hours"] == today
    assert stats["aggregate"]["year_hours"] == year
    assert stats["lifetime"]["total_seconds"] == 3600
    assert stats["listening"]["periods"]["all"]["sessions"] == 1


def test_new_request_does_not_reuse_stale_station_identity() -> None:
    with database.SessionLocal() as db:
        station = Station(name="Before", stream_url="https://example.invalid/live.mp3")
        device = Device(device_id="EXAMPLE", name="Room", ip_address="192.0.2.42")
        db.add_all([station, device])
        db.flush()
        db.add(PlayHistory(device_id="EXAMPLE", device_name="Room", station_id=station.id, station_name="Snapshot",
                           stream_url=station.stream_url))
        db.commit()
        first = asyncio.run(api.play_history(limit=100, include_internal=True, db=db))
        before = asyncio.run(api.playback_stats(db=db, timezone="UTC"))
        station.name = "After"
        device.name = "Renamed"
        db.commit()
        second = asyncio.run(api.play_history(limit=100, include_internal=True, db=db))
        after = asyncio.run(api.playback_stats(db=db, timezone="UTC"))
    assert first[0]["station_display_name"] == "Before"
    assert second[0]["station_display_name"] == "After"
    assert before["by_station"][0]["station"] == "Before"
    assert after["by_station"][0]["station"] == "After"
    assert after["device_history"]["linked"][0]["current_name"] == "Renamed"
    assert after["device_history"]["linked"][0]["known_names"] == ["Room"]


@pytest.mark.parametrize("field,value", [
    ("station_id", 5), ("station_display_name", "Different snapshot"), ("stream_url", "https://example.invalid/other"),
    ("source", "AUX"), ("source_account", "other-account"), ("content_item_name", "Other item"),
    ("device_id", "OTHER"), ("preset_button", 2), ("internal_event", True), ("is_confirmed", False),
])
def test_every_identity_input_participates_in_request_cache(field, value, monkeypatch):
    calls = []
    def resolve(_db, **kwargs):
        calls.append(kwargs)
        return PlaybackIdentity("Example", None, "snapshot", 92, "radio", "example.invalid", False, True, "example")
    monkeypatch.setattr(history_projection, "resolve_playback_identity", resolve)
    with database.SessionLocal() as db:
        row = PlayHistory(device_id="EXAMPLE", station_display_name="Original", is_confirmed=True)
        view = history_projection.HistoryIdentityProjection(db)
        view.resolve(row)
        view.resolve(row)
        assert len(calls) == 1
        setattr(row, field, value)
        view.resolve(row)
        assert len(calls) == 2


def test_projection_is_bounded_without_losing_rows(monkeypatch):
    calls = []
    def resolve(_db, **kwargs):
        calls.append(kwargs)
        return PlaybackIdentity(kwargs["station_name"], None, "snapshot", 92, "radio", "", False, True, "example")
    monkeypatch.setattr(history_projection, "resolve_playback_identity", resolve)
    with database.SessionLocal() as db:
        view = history_projection.HistoryIdentityProjection(db)
        for index in range(514):
            row = PlayHistory(device_id="EXAMPLE", station_display_name=f"Station {index}")
            assert view.resolve(row).station_display_name == f"Station {index}"
        assert len(view._resolved) == 512
        assert len(calls) == 514


@pytest.mark.parametrize("cycle", [False, True])
def test_full_projection_keeps_resolving_recurring_identities(monkeypatch: pytest.MonkeyPatch, cycle: bool) -> None:
    calls = 0

    def resolve(key: history_projection.HistoryIdentityInput, db: object) -> PlaybackIdentity:
        nonlocal calls
        calls += 1
        return PlaybackIdentity(key.station_name, None, "snapshot", 92, "radio", "", False, True, "example")

    monkeypatch.setattr(history_projection.HistoryIdentityInput, "resolve", resolve)
    with database.SessionLocal() as db:
        projection = history_projection.HistoryIdentityProjection(db)
        row = PlayHistory(device_id="ROOM")
        # A plain LRU misses on every cyclic access one above capacity. The
        # other case exposes the opposite failure: freezing the first 512.
        for i in range(15_000):
            number = i % 513 if cycle else (i if i < 512 else 512 + i % 24)
            row.station_display_name = f"Station {number}"
            assert projection.resolve(row).station_display_name == row.station_display_name
        assert len(projection._resolved) == 512
        assert calls < 600


def test_equal_hashes_never_substitute_a_different_station(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(history_projection.HistoryIdentityInput, "__hash__", lambda _key: 1)
    with database.SessionLocal() as db:
        projection = history_projection.HistoryIdentityProjection(db)
        for i in [*range(515), 514, 513, 0]:
            row = PlayHistory(device_id="ROOM", station_name=f"Station {i}")
            assert projection.resolve(row).station_display_name == row.station_name
        assert len(projection._resolved) == 512
