"""Incomplete post-command XML is not permission to invent a selected station."""
from datetime import UTC, datetime, timedelta, timezone

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import MetadataState, ReportingState
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.provider_health_observation import _provider_health_projection


@pytest.mark.parametrize("item", ["", "<ContentItem/>"])
@pytest.mark.parametrize("reported", ["", "<playStatus>PLAY_STATE</playStatus>", "<playStatus>BUFFERING_STATE</playStatus>"])
def test_sparse_post_command_never_claims_playing_or_requested_identity(item, reported):
    xml = f'<nowPlaying source="LOCAL_INTERNET_RADIO">{item}{reported}</nowPlaying>'
    observed = Selection.read(xml, "AA11BB22CC33", allow_pending=True)
    assert observed == Selection("LOCAL_INTERNET_RADIO", "", "", "UNCONFIRMED_STATE")
    assert not observed.same_content(Selection("LOCAL_INTERNET_RADIO", "", "http://example.invalid/station"))


@pytest.mark.parametrize("item", ["", "<ContentItem/>"])
def test_pre_write_read_still_rejects_sparse_xml(item):
    with pytest.raises(ValueError):
        Selection.read(f'<nowPlaying source="LOCAL_INTERNET_RADIO">{item}</nowPlaying>', "AA11BB22CC33")


@pytest.mark.parametrize("xml", [
    '<nowPlaying source="LOCAL_INTERNET_RADIO"><ContentItem source="AUX"/></nowPlaying>',
    '<nowPlaying source="LOCAL_INTERNET_RADIO"><ContentItem/><ContentItem/></nowPlaying>',
    '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus/></nowPlaying>',
    '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus><playStatus>STOP_STATE</playStatus></nowPlaying>',
    '<nowPlaying source="AUX"/>', '<nowPlaying/>',
])
def test_pending_does_not_hide_conflicting_or_unknown_evidence(xml):
    with pytest.raises(ValueError):
        Selection.read(xml, "AA11BB22CC33", allow_pending=True)


@pytest.mark.parametrize("keepalive", [None, ["not a record"], {}, {"playback_started_at": "bad-date"}])
def test_missing_or_unparseable_start_never_invents_a_playback_boundary(keepalive):
    provider = "LOCAL_INTERNET_RADIO"
    stored = {"playback_keepalive": keepalive, "providers": {provider: {"last_seen": "bad-date"}}}
    with app_db.SessionLocal() as db:
        observed = _provider_health_projection(
            db, "fixture", stored, current_source="INVALID_SOURCE", previous_source=provider,
            observed_at=datetime(2030, 1, 2, tzinfo=UTC),
        )
    evidence = {row["type"]: row for row in observed["evidence"]}
    assert evidence["PLAYBACK_BINDING_BOUNDARY"]["started_at"] is None
    assert evidence["PLAYBACK_BINDING_BOUNDARY"]["firmware_process_generation"] == "NOT_ESTABLISHED"
    for kind in ("PERSISTED_RADIO_PROVIDER_READBACK", "METADATA_HEALTH", "REPORTING_HEALTH"):
        assert evidence[kind]["current_playback_binding"] is None
    assert observed["assessment"].state == "SOURCE_INVALID"
    assert observed["availability"] == "UNKNOWN" and observed["source_visible"] is None


@pytest.mark.parametrize("seconds", [-1, 0])
def test_provider_boundary_compares_instants_not_local_clock_values(seconds):
    provider = "LOCAL_INTERNET_RADIO"
    start = datetime(2030, 1, 2, 1, tzinfo=timezone(timedelta(hours=2)))
    # SQLite stores bare UTC datetimes. The start and observation even have
    # different calendar dates here, including when both instants coincide.
    sample = start.astimezone(UTC).replace(tzinfo=None) + timedelta(seconds=seconds)
    stored = {
        "playback_keepalive": {"playback_started_at": start},
        "providers": {provider: {"last_seen": sample, "service_observed": True,
                                   "service_available": False, "visible_in_sources": True}},
    }
    with app_db.SessionLocal() as db:
        db.add_all([
            MetadataState(device_id="fixture", source=provider, updated_at=sample, stale=True),
            ReportingState(device_id="fixture", provider_id=provider, updated_at=sample, state="FAILED"),
        ])
        db.commit()
        observed = _provider_health_projection(
            db, "fixture", stored, current_source=provider, previous_source="",
            observed_at=start.astimezone(UTC) + timedelta(minutes=1),
        )
    evidence = {row["type"]: row for row in observed["evidence"]}
    assert evidence["PLAYBACK_BINDING_BOUNDARY"]["started_at"] == "2030-01-01T23:00:00+00:00"
    for kind in ("PERSISTED_RADIO_PROVIDER_READBACK", "METADATA_HEALTH", "REPORTING_HEALTH"):
        assert evidence[kind]["current_playback_binding"] is (seconds == 0)
    assert observed["source_visible"] is True
    assert observed["availability"] == ("UNAVAILABLE" if seconds == 0 else "UNKNOWN")
    assert observed["metadata_health"] == ("STALE" if seconds == 0 else "UNKNOWN")
    assert observed["reporting_health"] == ("FAILED" if seconds == 0 else "UNKNOWN")
    assert observed["assessment"].state == ("SERVICE_UNAVAILABLE" if seconds == 0 else "UNKNOWN")


@pytest.mark.parametrize("current,previous", [("STANDBY", ""), ("INVALID_SOURCE", "")])
def test_absent_provider_identity_never_creates_a_health_assessment(current, previous):
    with app_db.SessionLocal() as db:
        assert _provider_health_projection(
            db, "fixture", {}, current_source=current, previous_source=previous,
            observed_at=datetime(2030, 1, 2, tzinfo=UTC),
        ) is None


def test_dated_provider_sample_cannot_timestamp_an_undated_metadata_row():
    provider = "LOCAL_INTERNET_RADIO"
    stored = {
        "playback_keepalive": {"playback_started_at": "2030-01-02T01:00:00+02:00"},
        "providers": {provider: {"last_seen": "2030-01-01T23:00:15Z"}},
    }
    with app_db.SessionLocal() as db:
        db.add(MetadataState(device_id="fixture", source=provider, updated_at=None))
        db.commit()
        observed = _provider_health_projection(
            db, "fixture", stored, current_source=provider, previous_source="",
            observed_at=datetime(2030, 1, 2, tzinfo=UTC),
        )
    evidence = {row["type"]: row for row in observed["evidence"]}
    assert evidence["PERSISTED_RADIO_PROVIDER_READBACK"]["current_playback_binding"] is True
    metadata = evidence["METADATA_HEALTH"]
    assert metadata["matching_contract"] is True
    assert metadata["updated_at"] is None and metadata["current_playback_binding"] is None
