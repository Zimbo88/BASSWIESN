"""Use the isolated fixture DB and local TestClient only."""
from datetime import UTC, datetime, timedelta
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, MetadataState, PlayHistory, RuntimeState, Setting
from basswiesn.app.routers.lab_diary import DiaryRequest, router
from basswiesn.app.services import lab_diary as diary

pytestmark = pytest.mark.unit
BASE = "/api/lab/diary"
NOW = datetime(2026, 10, 25, 16, tzinfo=UTC)


@pytest.fixture
def library():
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="D-A", name="Desk", ip_address="192.0.2.42"),
            Device(device_id="D-B", name="Office", ip_address="192.0.2.43"),
            Device(device_id="D-P", name="Private", ip_address="192.0.2.25"),
            Setting(key="protected_device_ips", value="192.0.2.25"),
            Setting(key="default_timezone", value="Europe/Berlin"),
            Setting(key="ui_mode", value="lab"),
        ])
        db.commit()
        yield db


def session(start, end, station="Classic", device_id="D-A", **kwargs):
    return PlayHistory(
        device_id=device_id, station_name=station, stream_url="https://example.invalid/never-leak",
        started_at=NOW + timedelta(seconds=start),
        ended_at=NOW + timedelta(seconds=end) if end is not None else None, **kwargs,
    )


def test_diary_only_counts_confirmed_intervals_and_splits_dst_hours(library):
    # Berlin's autumn rollback has two different local 02:00 hours.
    library.add_all([
        session(-16*3600, -14*3600),
        session(-15*3600, -14*3600, "Newer"),
        session(-15*3600, -14*3600, device_id="D-B"),
        session(-15*3600, -14*3600, device_id="D-P"),
        session(-1700, -1500, "Internal", internal_event=True),
        session(-1600, -1200, "Unconfirmed", is_confirmed=False),
        session(-1400, -600, "Hidden", trigger="background_probe"),
        session(-1200, -900, "Failed", success=0),
        session(-60, None, "Open"),
        session(-1000, None, "Old", last_confirmed_playing_at=NOW-timedelta(seconds=900)),
        session(-3600*24*63, -3600*24*62, "Expired"),
        MetadataState(device_id="D-A", source="LOCAL_INTERNET_RADIO", station_name="Classic",
                      provenance="STREAM", track="Étude", artist="Example Artist",
                      album="Album", updated_at=NOW, stale=False),
        MetadataState(device_id="D-B", source="LOCAL_INTERNET_RADIO", track="Stale title",
                      provenance="RADIO", updated_at=NOW - timedelta(seconds=301), stale=False),
    ])
    library.commit()
    view = diary.report(library, now=NOW)
    assert view["seconds"] == 3600 * 3 + 460
    assert view["count"] == 5
    assert [row["seconds"] for row in view["timeline"] if row["seconds"]] == [3600, 7200, 460]
    assert view["stations"] == ["Classic", "Newer", "Old"]
    assert view["by_radio"] == [{"name": "Desk", "seconds": 7660}, {"name": "Office", "seconds": 3600}]
    assert "never-leak" not in json.dumps(view) and "Private" not in json.dumps(view)
    assert diary.report(library, now=NOW, station="Newer")["seconds"] == 3600
    assert diary.report(library, now=NOW, search="CLASSIC", device_id="D-A")["seconds"] == 3600
    match = diary.report(library, now=NOW, search="e\u0301tude")
    assert match["count"] == 1 and match["seconds"] == 0
    assert match["entries"][0]["kind"] == "snapshot"
    assert match["entries"][0]["album"] == "Album"
    assert all("title" not in row for row in view["entries"] if row["kind"] == "session")
    assert diary.report(library, now=NOW, period="all")["count"] == view["count"]


def test_fleet_sources_are_batched_and_never_fetch_a_protected_archive(library):
    from sqlalchemy import event

    rooms = [f"R-{i}" for i in range(10)]
    for i, identity in enumerate(rooms):
        library.add(Device(device_id=identity, name=identity, ip_address=f"192.0.2.{100+i}"))
        library.add(MetadataState(device_id=identity, track=f"Song {i}", updated_at=NOW,
                                  source="LOCAL_INTERNET_RADIO", provenance="RADIO", stale=False))
    for identity in ("D-P", "D-B"):
        library.add(RuntimeState(key=diary._key(identity), value="bad-data"))
    library.commit()
    reads = []

    def observe(_conn, _cursor, statement, params, *_):
        if "FROM metadata_state" in statement or "FROM runtime_state" in statement:
            reads.append((statement, params))

    engine = library.get_bind()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        view = diary.report(library, now=NOW)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert view["archive_invalid"] and view["count"] == len(rooms)
    assert {row["radio"]: row["title"] for row in view["entries"]} == {
        key: f"Song {i}" for i, key in enumerate(rooms)}
    assert not any("D-P" in params or diary._key("D-P") in params for _, params in reads)
    assert len(reads) <= 4  # At most two batches of eight rooms for each source.
    assert not diary.report(library, now=NOW, device_id="R-1")["archive_invalid"]


def test_periods_across_local_midnight_and_paging(library):
    midnight = 18 * 3600
    library.add(session(-midnight-60, -midnight+30))
    library.commit()
    for period, offset, expected in (("day", 0, 30), ("day", 1, 60), ("week", 0, 90), ("month", 0, 90)):
        view = diary.report(library, now=NOW, period=period, offset=offset)
        assert view["seconds"] == expected
        assert sum(entry["seconds"] for entry in view["timeline"]) == expected
    library.add_all(session(-i*60, -i*60+20, f"Song {i}") for i in range(1, 26))
    library.commit()
    page = diary.report(library, now=NOW, page=999)
    assert page["page"] == 1 and page["count"] == 26 and len(page["entries"]) == 1
    assert page["entries"][0]["station"] == "Classic"


def test_identical_room_names_never_pool_statistics_or_expose_ids(library):
    library.query(Device).update({"name": "Desk"})
    library.add_all([
        Device(device_id="D-C", name="Desk · 1", ip_address="192.0.2.44"),
        Device(device_id="D-D", name="", model="Portable", ip_address="192.0.2.45"),
        Device(device_id="D-E", name="", model="Portable", ip_address="192.0.2.46"),
    ])
    for i, identity in enumerate(["D-A", "D-B", "D-C", "D-D", "D-E", "D-P"], start=1):
        library.add(session(-60*i, 0, f"Music {i}", device_id=identity))
    library.commit()
    view = diary.report(library, now=NOW)
    labels = {row["name"]: row["seconds"] for row in view["by_radio"]}
    assert labels == {"Desk · 2": 60, "Desk · 3": 120, "Desk · 1": 180, "Portable · 1": 240, "Portable · 2": 300}
    assert view["seconds"] == sum(labels.values()) == 900
    for entry in view["entries"]:
        assert labels[entry["radio"]] == entry["seconds"]
    assert "D-" not in json.dumps(view) and "192.0.2." not in json.dumps(view)
    assert diary.report(library, now=NOW, station="Music 2")["by_radio"] == [{"name":"Desk · 3", "seconds":120}]
    single = diary.report(library, now=NOW, device_id="D-B")
    assert single["room_label"] == single["entries"][0]["radio"] == "Desk · 3"


def test_open_sessions_require_confirmation_within_the_observed_period(library):
    library.add_all([
        session(-800, None, "Future", last_confirmed_playing_at=NOW+timedelta(seconds=5)),
        session(-500, None, "Before start", last_confirmed_playing_at=NOW-timedelta(seconds=501)),
        session(-120, None, "Current", last_confirmed_playing_at=NOW-timedelta(seconds=120)),
    ])
    library.commit()
    report = diary.report(library, now=NOW)
    assert report["stations"] == ["Current"] and report["seconds"] == 120
    assert sum(row["seconds"] for row in report["timeline"]) == 120


def test_newer_session_supersedes_an_older_row_even_if_a_day_boundary_hides_it(library):
    midnight = -18 * 3600
    library.add_all([
        session(midnight-120, midnight+180, "Older"),
        session(midnight-60, midnight, "Newer"),
    ])
    library.commit()
    before = diary.report(library, now=NOW, offset=1)
    today = diary.report(library, now=NOW)
    week = diary.report(library, now=NOW, period="week")
    assert before["seconds"] == week["seconds"] == 120
    assert today["seconds"] == 0 and not today["entries"]


def test_track_shows_the_same_session_end_as_the_clipped_interval(library):
    diary.recording(library, "D-A", "enable", NOW - timedelta(days=1))
    library.add_all([session(-450, -100, "Radio"), session(-200, -50, "Later")])
    library.commit()
    assert _observe(library, -350)
    library.commit()
    view = diary.report(library, now=NOW, station="Radio")
    track, interval = view["entries"]
    assert track["session_ended"] == interval["ended"] == int(NOW.timestamp()) - 200


def test_earliest_partial_day_after_a_spring_clock_change_is_reachable(library):
    # Berlin 00:30 CEST, but the same UTC instant 62 days earlier is 23:30 CET.
    now = datetime(2026, 3, 31, 22, 30, tzinfo=UTC)
    cutoff = now - timedelta(seconds=diary.WINDOW)
    library.add(PlayHistory(device_id="D-A", station_name="First",
                            started_at=cutoff-timedelta(hours=1), ended_at=cutoff+timedelta(hours=1)))
    library.commit()
    latest = diary.report(library, now=now, period="day", offset=62)
    assert latest["can_go_back"] and latest["seconds"] == 1800
    request = DiaryRequest(period="day", offset=63)
    earliest = diary.report(library, now=now, **request.model_dump())
    assert not earliest["can_go_back"] and earliest["seconds"] == 1800
    assert earliest["start"] == int(cutoff.timestamp()) and earliest["end"] == latest["start"]
    assert diary.report(library, now=now, period="all")["seconds"] == 3600


def test_expiry_preserves_only_the_recent_endpoint_without_inventing_a_boundary():
    now = int(NOW.timestamp())
    cutoff = now - diary.WINDOW
    item = diary._Track(at=cutoff - 10, last=cutoff + 30, station="Local", source="RADIO",
                        title="Title", artist="", album="")
    original = diary._Archive(tracks=[item], since=cutoff - 90).model_dump_json()
    expired = diary.expire(original, now)
    assert expired and diary.expire(expired, now) is None
    remaining = diary._Archive.model_validate_json(expired)
    assert remaining.since == cutoff - 90
    assert remaining.tracks[0].at == remaining.tracks[0].last == cutoff + 30


def _observe(library, delta, identity="D-A", artist="Artist", station="Radio", title="Étude"):
    now = NOW + timedelta(seconds=delta)
    sample = {"observed_at": int(now.timestamp()), "station": station, "title": title,
              "artist": artist, "source": "LOCAL_INTERNET_RADIO", "playing": True}
    return diary.record_observation(library, identity, observation=sample, now=now)


def test_paging_keeps_cross_room_ties_late_tracks_and_all_filtered_totals(library):
    # More than one full page in each room. A song shares its timestamp
    # with both radios, and must still contribute to statistics on page 0.
    diary.recording(library, "D-A", "enable", NOW - timedelta(days=1))
    for identity in ("D-A", "D-B"):
        library.add_all(session(-i*60, -i*60+20, "Radio", identity,
                                end_reason="offline" if i == 30 else "manual_stop")
                        for i in range(1, 31))
    library.add(session(-2000, -1990, "Other", source="AUX"))
    library.commit()
    assert _observe(library, -1800)
    library.commit()
    pages = [diary.report(library, now=NOW, search="radio", page=i) for i in (0, 1, 999)]
    for report in pages:
        assert report["count"] == 61 and report["seconds"] == 1200
        assert report["stations"] == ["Other", "Radio"]
        assert report["by_radio"] == [{"name": "Desk", "seconds": 600}, {"name": "Office", "seconds": 600}]
        assert report["station_history"] == [{"name": "Radio", "sessions": 60, "seconds": 1200,
                                              "longest_seconds": 20, "offline_ends": 2}]
        assert report["by_artist"] == [{"name": "Artist", "count": 1}]
        assert report["concurrency"] == {"unique_seconds": 600, "overlap_seconds": 600, "peak_radios": 2}
    assert pages[-1]["page"] == 2
    entries = [item for report in pages for item in report["entries"]]
    assert [entry["radio"] for entry in entries[:58]] == ["Desk", "Office"] * 29
    assert [(entry["radio"], entry["kind"]) for entry in entries[58:]] == [
        ("Desk", "session"), ("Desk", "track"), ("Office", "session")]
    track = entries[-2]
    assert track["session_started"] == track["metadata_at"] == int(NOW.timestamp()) - 1800
    assert track["session_ended"] == track["metadata_at"] + 20
    assert diary.report(library, now=NOW, station="Other")["seconds"] == 10


def test_fleet_row_limit_is_not_a_page_limit(library, monkeypatch):
    monkeypatch.setattr(diary, "MAX_ROWS", 53)
    for identity in ("D-A", "D-B"):
        library.add_all(session(-i*60, -i*60+20, identity, identity) for i in range(1, 28))
    library.commit()
    with pytest.raises(ValueError, match="DIARY_NARROW"):
        diary.report(library, now=NOW)
    single = diary.report(library, now=NOW, station="D-B")
    assert single["count"] == 27 and len(single["entries"]) == diary.PAGE_SIZE


def test_sightings_cross_local_midnight_without_inventing_track_time(library):
    midnight = -18 * 3600
    diary.recording(library, "D-A", "enable", NOW - timedelta(days=2))
    library.commit()
    assert _observe(library, midnight - 8)
    assert not _observe(library, midnight + 4)
    assert not _observe(library, midnight + 4)
    library.commit()
    boundary = int(NOW.timestamp()) + midnight
    for period, offset, visible in (("day", 0, 4), ("day", 1, -8), ("week", 0, 4), ("month", 0, 4)):
        view = diary.report(library, now=NOW, period=period, offset=offset)
        assert view["track_observations"] == view["count"] == 1
        assert view["seconds"] == sum(x["seconds"] for x in view["timeline"]) == 0
        track, = view["entries"]
        assert "seconds" not in track and track["metadata_at"] == boundary + visible
        assert (track["first_seen"], track["last_seen"]) == (boundary - 8, boundary + 4)
    assert not diary.report(library, now=NOW, offset=2)["track_observations"]


def test_track_breakdowns_are_filtered_unpaged_and_exclude_snapshots(library):
    for identity in ("D-A", "D-B"):
        diary.recording(library, identity, "enable", NOW - timedelta(days=1))
    library.commit()
    for i in range(26):
        assert _observe(library, -3500 + i * 120)
    assert _observe(library, -500, "D-B", station="Office Radio", artist="Other")
    assert _observe(library, -380, "D-B", station="Elsewhere", artist="Artist", title="Other song")
    library.add(MetadataState(device_id="D-A", station_name="Radio", source="LOCAL_INTERNET_RADIO",
                              track="Snapshot only", artist="Artist", provenance="RADIO", updated_at=NOW, stale=False))
    library.commit()
    view = diary.report(library, now=NOW, page=1)
    assert view["count"] == 29 and view["track_observations"] == 28 and view["page"] == 1
    assert view["by_artist"] == [{"name": "Artist", "count": 27}, {"name": "Other", "count": 1}]
    assert len(view["by_title"]) == 3
    assert {"name": "Étude", "artist": "Artist", "count": 26} in view["by_title"]
    assert {"name": "Étude", "artist": "Other", "count": 1} in view["by_title"]
    assert diary.report(library, now=NOW, search="e\u0301tude")["track_observations"] == 27
    assert diary.report(library, now=NOW, device_id="D-B")["track_observations"] == 2
    assert diary.report(library, now=NOW, station="Office Radio")["track_observations"] == 1
    snapshot = diary.report(library, now=NOW, search="snapshot")
    assert snapshot["count"] == 1 and not snapshot["track_observations"] and not snapshot["by_artist"]


def test_temporal_context_requires_one_matching_source_station_and_session(library):
    diary.recording(library, "D-A", "enable", NOW - timedelta(days=1))
    library.add_all([session(-400, -220, "Radio"), session(-400, -220, "Radio", "D-B")])
    library.commit()
    assert _observe(library, -330)
    assert _observe(library, -220, artist="Other")
    assert _observe(library, -200, station="Different")
    library.add(session(-220, -100, "Radio", source="SPOTIFY"))
    library.commit()
    mismatched, other, track = diary.report(library, now=NOW, search="étude")["entries"]
    assert track["session_started"] == int(NOW.timestamp()) - 400
    assert track["session_ended"] == int(NOW.timestamp()) - 220
    assert "session_started" not in other and "session_started" not in mismatched
    library.add(session(-340, -320, "Radio"))
    library.commit()
    view = diary.report(library, now=NOW, search="étude")
    assert all("session_started" not in item for item in view["entries"])
    assert view["seconds"] == 0


def test_archiving_needs_device_consent_and_real_fresh_metadata(library):
    def observe(second, identity="D-A", **overrides):
        instant = NOW + timedelta(seconds=second)
        observation = {"observed_at": int(instant.timestamp()), "station": "Radio",
                       "source": "LOCAL_INTERNET_RADIO", "title": "Title", "playing": True,
                       "artist": "Artist", "album": "Collection", "art": "never-leak"} | overrides
        return diary.record_observation(library, identity, observation=observation, now=instant)

    assert not observe(0)
    diary.recording(library, "D-A", "enable", NOW)
    library.commit()
    scope = diary.report(library, now=NOW, device_id="D-A")["consent_revision"]
    assert not observe(-1)
    assert not observe(0, device_id="D-B")
    assert not observe(0, "D-B")
    assert not observe(0, playing=False)
    assert not observe(0, title="radio")
    assert not observe(0, title="17:00")
    assert not observe(0, observed_at=int(NOW.timestamp())+1)
    assert not observe(100, observed_at=int(NOW.timestamp()))
    assert observe(0)
    assert not observe(15) and not observe(30) and not observe(110)
    assert observe(120, title="Different")
    assert scope == diary.report(library, now=NOW + timedelta(seconds=120), device_id="D-A")["consent_revision"]
    diary.recording(library, "D-A", "disable", NOW + timedelta(seconds=121), scope)
    library.commit()
    assert not observe(125)
    with app_db.SessionLocal() as reopened:
        view = diary.report(reopened, now=NOW+timedelta(seconds=150), device_id="D-A")
        assert not view["recording"] and view["seconds"] == 0
        assert [row["title"] for row in view["entries"]] == ["Different", "Title"]
        assert all(row["kind"] == "track" and row["album"] == "Collection" for row in view["entries"])
        assert "never-leak" not in reopened.query(RuntimeState).filter_by(key=diary._key("D-A")).one().value
        assert not diary.report(reopened, now=NOW+timedelta(days=63), period="all")["entries"]


def test_lab_api_is_read_only_until_enabled_and_clear_does_not_remove_history(library):
    now = datetime.now(UTC)
    library.add(PlayHistory(device_id="D-A", station_name="Recent", started_at=now-timedelta(seconds=300),
                            ended_at=now-timedelta(seconds=150)))
    library.commit()
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        target = {"device_id": "D-A", "period": "all"}
        count = library.query(RuntimeState).count()
        response = client.post(BASE, json=target)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json()["seconds"] == 150 and not response.json()["recording"]
        assert count == library.query(RuntimeState).count()
        assert client.post(BASE, json={"device_id": "D-P"}).status_code == 422
        invalid = client.post(BASE, json={"title": "private"})
        assert invalid.status_code == 422 and "private" not in invalid.text
        for identity in ("D-P", "unknown"):
            assert client.post(BASE+"/recording", json={"device_id": identity, "action": "enable"}).status_code == 409
        consent = {"device_id": "D-A", "action": "enable"}
        assert client.post(BASE+"/recording", json=consent).json()["recording"]
        assert client.post(BASE, json=target).json()["recording"]
        library.query(RuntimeState).filter_by(key=diary._key("D-A")).update({"value": "{bad"})
        library.commit()
        bad = client.post(BASE, json=target).json()
        assert bad["archive_invalid"] and bad["count"] == 1 and not bad["recording"]
        assert client.post(BASE+"/recording", json=consent).status_code == 409
        assert client.post(BASE+"/recording", json=consent | {
            "action": "clear", "consent_revision": bad["consent_revision"],
        }).json()["cleared"]
        assert count == library.query(RuntimeState).count()
        assert client.post(BASE, json=target).json()["count"] == 1
        library.query(Setting).filter_by(key="ui_mode").update({"value": "standard"})
        library.commit()
        assert client.post(BASE, json=target).status_code == 409
        assert client.post(BASE+"/recording", json=consent).status_code == 409


def test_diary_stale_browser_cannot_restore_passive_consent_or_clear_newer_archive(library):
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        def revision(room="D-A"):
            return client.post(BASE, json={"device_id": room}).json()["consent_revision"]

        def change(action, expected):
            return client.post(BASE + "/recording", json={
                "device_id": "D-A", "action": action, "consent_revision": expected,
            }).status_code

        before = revision()
        assert change("enable", revision("D-B")) == 409
        assert change("enable", before) == 200
        first = revision()
        assert change("enable_passive", first) == 200
        passive = revision()
        assert change("clear", passive) == 200
        assert change("enable", passive) == 409  # old tab's "manual only" button
        assert not diary._read(library, "D-A")[1].since
        assert change("enable", revision()) == 200
        assert revision() != first
        assert change("enable_passive", first) == 409
        assert change("clear", first) == 409
        current = client.post(BASE, json={"device_id": "D-A"}).json()
        assert current["recording"] and not current["passive"]


@pytest.mark.parametrize("action", ["enable", "enable_passive", "clear"])
def test_room_renamed_during_consent_write_does_not_change_archive(library, action):
    from sqlalchemy import event

    if action != "enable":
        diary.recording(library, "D-A", "enable", NOW)
        library.commit()
    before = diary._read(library, "D-A")[0]
    revision = diary.report(library, now=NOW, device_id="D-A")["consent_revision"]
    app = FastAPI()
    app.include_router(router)
    changed = []

    def move(_conn, _cursor, sql, *_):
        if not changed and sql.startswith(("INSERT INTO runtime_state", "UPDATE runtime_state", "DELETE FROM runtime_state")):
            with app_db.SessionLocal() as other:
                other.query(Device).filter_by(device_id="D-A").update({"name": "Bedroom"})
                other.commit()
                changed.append(True)

    engine = library.get_bind()
    event.listen(engine, "before_cursor_execute", move)
    try:
        with TestClient(app) as client:
            response = client.post(BASE + "/recording", json={
                "device_id": "D-A", "action": action, "consent_revision": revision,
            })
    finally:
        event.remove(engine, "before_cursor_execute", move)
    assert changed and response.status_code == 409
    assert diary._read(library, "D-A")[0] == before
