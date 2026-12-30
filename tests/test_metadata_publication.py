"""Coalesced metadata and the provider listener share one SQLite snapshot."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import DiagnosticEvent, MetadataState
from basswiesn.app.repositories.research_state_repository import (
    LOCAL_PROVIDER_ID, ResearchStateRepository, aware_utc,
)
from basswiesn.app.services.clock_metadata import remember_clock_projection
from basswiesn.app.services.metadata_engine import MetadataProvenance, MetadataSnapshot
from basswiesn.app.services.research_runtime import ResearchRuntime

pytestmark = pytest.mark.integration
ROOM = "METADATA-ROOM"
START = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


def _selection(station, at, title=None):
    with app_db.SessionLocal() as db:
        ResearchStateRepository(db).upsert_metadata(ROOM, MetadataSnapshot(
            station_id=station, station_name=f"Station {station}", track=title,
            provider=LOCAL_PROVIDER_ID, source=LOCAL_PROVIDER_ID, stale=False,
            updated_at=at, provenance=MetadataProvenance.PROVIDER,
        ))
        db.commit()


@pytest.mark.parametrize("station,title", [("A", "New song"), ("B", None)])
def test_delayed_radio_publication_defers_to_newer_listener_and_rebases_partial_update(station, title):
    _selection("A", START, "Initial song")
    newer = START + timedelta(seconds=2)

    async def scenario():
        runtime = ResearchRuntime(app_db.SessionLocal, metadata_coalesce_seconds=0, clock=lambda: START)
        runtime.enable_event_tasks()
        try:
            await runtime.ingest_metadata(
                ROOM, {"track": "Old song", "artist": "Old artist", "album": "Old album"},
                observed_at=START + timedelta(seconds=1), provenance=MetadataProvenance.RADIO,
            )
            # Commit in a second session before yielding to the coalescer.
            _selection(station, newer, title)
            await runtime.metadata_coalescer._tasks[ROOM]
            with app_db.SessionLocal() as db:
                row = db.query(MetadataState).one()
                assert (row.station_id, row.track, row.artist, row.album) == (station, title, None, None)
                assert row.provenance == "PROVIDER" and aware_utc(row.updated_at) == newer
                assert db.query(DiagnosticEvent).filter_by(code="METADATA_UPDATED").count() == 2

            partial = await runtime.ingest_metadata(ROOM, {"artist": "New artist"}, observed_at=newer)
            assert (partial.station_id, partial.track, partial.album) == (station, title, None)
            await runtime.metadata_coalescer._tasks[ROOM]
            with app_db.SessionLocal() as db:
                row = db.query(MetadataState).one()
                assert (row.station_id, row.track, row.artist) == (station, title, "New artist")
            assert set(runtime.metadata._tasks) == {f"metadata-stale::{ROOM}"}
        finally:
            await runtime.shutdown()

    asyncio.run(scenario())


def test_coalesced_clock_echo_cannot_reopen_expired_observation():
    _selection("A", START, "Song")
    with app_db.SessionLocal() as db:
        remember_clock_projection(db, ROOM, "A", "Song 12:00")
        db.commit()

    async def scenario():
        runtime = ResearchRuntime(app_db.SessionLocal, metadata_coalesce_seconds=0, clock=lambda: START)
        runtime.enable_event_tasks()
        try:
            echo = await runtime.ingest_metadata(
                ROOM, {"track": "Song 12:01"}, station_id="A", source=LOCAL_PROVIDER_ID,
                observed_at=START + timedelta(seconds=359), provenance=MetadataProvenance.RADIO,
            )
            assert echo.updated_at == START and not echo.stale
            with app_db.SessionLocal() as db:
                assert ResearchStateRepository(db).mark_metadata_stale_if_current(
                    ROOM, last_observed=START, detected_at=START + timedelta(minutes=6),
                )
                db.commit()
            await runtime.metadata_coalescer._tasks[ROOM]
            assert not runtime.metadata._tasks
            with app_db.SessionLocal() as db:
                row = db.query(MetadataState).one()
                assert row.stale and row.track == "Song" and aware_utc(row.updated_at) == START
                assert db.query(DiagnosticEvent).filter_by(code="METADATA_UPDATED").count() == 1
                assert db.query(DiagnosticEvent).filter_by(code="METADATA_STALE").count() == 1
        finally:
            await runtime.shutdown()

    asyncio.run(scenario())
