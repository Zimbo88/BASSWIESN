"""The active selection, not the number of cached rows, scopes a provider timer."""
from datetime import UTC, datetime, timedelta

import pytest

from basswiesn.app import db
from basswiesn.app.models import MetadataState, RestrictionState
from basswiesn.app.services import playback_keepalive as monitor

pytestmark = pytest.mark.unit
NOW = datetime(2026, 12, 27, 8, tzinfo=UTC)


def test_precedence_and_casefolded_deduplication():
    with db.SessionLocal() as session:
        session.add(MetadataState(device_id="A", station_id="ATLAS"))
        session.commit()
        selected = {"selected_content_item": {"location": "/reporting/station/Atlas"}}
        assert monitor._restriction_selection_identities(session, "A", selected, {
            "playback_pending": {"station_id": "Other"}, "current_station_id": "atlas",
        }) == [("playback_pending.station_id", "Other"), ("radio_content_item.location", "Atlas")]
        assert monitor._restriction_observation(session, "A", "BMX", NOW)["state"] == "UNKNOWN"


@pytest.mark.parametrize("value", [None, False, [], 2**70, -1, 1.5])
def test_bad_pending_key_is_never_an_explicit_station(value):
    with db.SessionLocal() as session:
        assert monitor._restriction_selection_identities(session, "A", {}, {
            "playback_pending": {"station_id": value},
        }) == []


def test_newest_matching_evidence_wins_before_legacy_fallback():
    with db.SessionLocal() as session:
        for index, source in enumerate(("BMX:ABC", "bmx:abc", "BMX")):
            session.add(RestrictionState(
                device_id="A",
                source_key=source,
                received_at=NOW - timedelta(seconds=3 - index),
                timer_started_at=NOW - timedelta(seconds=60),
                effective_until=NOW,
                timer_enabled=True,
                inactivity_timeout_s=60,
                origin=f"observation-{index}",
            ))
        session.commit()
        result = monitor._restriction_observation(session, "A", "BMX", NOW,
            selection_identities=[("metadata.station_id", "abc")])
        assert result["origin"] == "observation-1"
        assert result["state"] == "EXPIRED"
        legacy = monitor._restriction_observation(session, "A", "BMX", NOW)
        assert legacy["origin"] == "observation-2"
        assert legacy["identity_source"] == "legacy_unscoped_source"
