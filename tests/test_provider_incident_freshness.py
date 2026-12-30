"""A provider incident needs evidence from the right radio, source and episode."""

import asyncio
from datetime import timedelta

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ProviderHealthState, ReportingState
from basswiesn.app.services import provider_health_observation as observations
from basswiesn.app.services.device_state import load_runtime_state, save_runtime_state
from basswiesn.app.services.provider_health_observation import _provider_health_projection
from test_keepalive_longrun import Radio, SOURCE, START

pytestmark = [pytest.mark.integration, pytest.mark.release]

DOWN = f'<service source="{SOURCE}" available="false"/>'
UP = f'<service source="{SOURCE}" available="true"/>'


@pytest.mark.parametrize(
    ("readback", "availability"),
    [
        (None, "UNKNOWN"),
        ("<serviceAvailability>", "UNKNOWN"),
        (f'<serviceAvailability>{DOWN}{UP}</serviceAvailability>', "UNKNOWN"),
        (f'<serviceAvailability deviceID="OTHER">{DOWN}</serviceAvailability>', "UNKNOWN"),
        ('<serviceAvailability><service source="OTHER" available="false"/></serviceAvailability>', "UNKNOWN"),
        (f'<serviceAvailability>{UP}</serviceAvailability>', "AVAILABLE"),
        (f'<serviceAvailability deviceID="INCIDENT">{DOWN}</serviceAvailability>', "UNAVAILABLE"),
    ],
)
def test_invalid_source_never_backfills_a_live_observation_from_cached_availability(readback, availability):
    class IncidentRadio(Radio):
        async def get_xml(self, endpoint: str) -> str:
            if endpoint == "/serviceAvailability":
                self.reads.append(endpoint)
                if readback is None:
                    raise TimeoutError
                return readback
            return await super().get_xml(endpoint)

    radio = IncidentRadio("INCIDENT", "192.0.2.55")
    radio.register()
    asyncio.run(radio.poll(START))
    with app_db.SessionLocal() as db:
        stored = load_runtime_state(db, radio.identity)[1]
        # A previous build stored False even for contradictory observations.
        stored["providers"] = {SOURCE: {
            "available": False, "service_observed": True, "service_available": False,
            "last_seen": (START - timedelta(days=1)).isoformat(),
        }}
        save_runtime_state(db, radio.identity, stored)
    radio.source = "INVALID_SOURCE"
    incident = asyncio.run(radio.poll(START + timedelta(seconds=30)))
    down = availability == "UNAVAILABLE"
    assert incident["invalid_source_cause"] == ("PROVIDER_UNAVAILABLE" if down else "UNKNOWN")
    assert incident["invalid_source_confidence"] == (94 if down else 0)
    with app_db.SessionLocal() as db:
        row = db.query(ProviderHealthState).filter_by(device_id=radio.identity, provider_id=SOURCE).one()
        assert row.state == "SOURCE_INVALID"
        assert row.availability == availability
    assert radio.reads.count("/serviceAvailability") == 1
    assert radio.writes == []


@pytest.mark.parametrize(("changes", "state"), [
    ({"service_seen_at": None}, "UNKNOWN"),
    ({"service_seen_at": "bad-date"}, "UNKNOWN"),
    ({"service_seen_at": "0001-01-01T00:00:00+02:00"}, "UNKNOWN"),
    ({"service_seen_at": (START + timedelta(seconds=1)).isoformat()}, "UNKNOWN"),
    ({"service_seen_at": (START - timedelta(hours=1)).isoformat()}, "UNKNOWN"),
    ({"service_observed": "false"}, "UNKNOWN"),
    ({"service_available": "false"}, "UNKNOWN"),
    ({"service_available": None}, "UNKNOWN"),
    ({}, "SERVICE_UNAVAILABLE"),
    ({"service_available": True}, "HEALTHY"),
    ({"service_available": True, "source_available": None}, "UNKNOWN"),
    ({"service_available": True, "source_seen_at": (START - timedelta(hours=1)).isoformat()}, "UNKNOWN"),
    ({"service_available": True, "source_available": False}, "SERVICE_UNAVAILABLE"),
])
def test_provider_cache_uses_independent_source_and_service_timestamps(changes, state):
    observed = START.isoformat()
    stored = {
        "playback_keepalive": {"playback_started_at": (START - timedelta(hours=6)).isoformat()},
        "providers": {SOURCE: {
            "last_seen": observed, "visible_in_sources": True,
            "source_observed": True, "source_available": True, "source_seen_at": observed,
            "service_observed": True, "service_available": False, "service_seen_at": observed,
            **changes,
        }},
    }
    with app_db.SessionLocal() as db:
        projection = _provider_health_projection(
            db, "fixture", stored, current_source=SOURCE, previous_source=SOURCE, observed_at=START,
        )
    assert projection["assessment"].state == state
    if state == "UNKNOWN":
        assert projection["availability"] == "UNKNOWN"
    if state == "SERVICE_UNAVAILABLE":
        assert projection["availability"] == "UNAVAILABLE"
        assert projection["assessment"].cause == "SERVICE_OR_SOURCE_UNAVAILABLE"
        assert projection["assessment"].last_success is None


def test_duplicate_or_foreign_provider_keys_do_not_supply_a_service_failure():
    negative = {"service_observed": True, "service_available": False, "last_seen": START.isoformat()}
    for entries in (
        {"OTHER": negative},
        {SOURCE: negative, SOURCE.lower(): {**negative, "service_available": True}},
    ):
        with app_db.SessionLocal() as db:
            result = _provider_health_projection(
                db, "fixture", {"providers": entries},
                current_source=SOURCE, previous_source="OTHER", observed_at=START,
            )
        assert result["availability"] == "UNKNOWN"
        assert result["assessment"].state == "UNKNOWN"


def test_known_wire_alias_uses_one_provider_but_never_a_prefix_match():
    negative = {"service_observed": True, "service_available": False, "last_seen": START.isoformat()}
    with app_db.SessionLocal() as db:
        result = _provider_health_projection(
            db, "fixture", {"providers": {"SPOTIFY": negative}},
            current_source="SPOTIFY_CONNECT", previous_source="", observed_at=START,
        )
        other = _provider_health_projection(
            db, "fixture", {"providers": {"SPOTIFY": negative}},
            current_source="SPOTIFY_NEW", previous_source="", observed_at=START,
        )
    assert result["provider_id"] == "SPOTIFY"
    assert result["availability"] == "UNAVAILABLE"
    assert other["availability"] == "UNKNOWN"


def test_cached_sample_uses_the_configured_window_and_never_borrows_a_sibling_timestamp(monkeypatch):
    settings = observations.get_settings().model_copy(update={"playback_state_stale_after_seconds": 30})
    monkeypatch.setattr(observations, "get_settings", lambda: settings)
    sample = {
        "service_observed": True,
        "source_observed": True,
        "last_seen": START.isoformat(),
        "source_seen_at": START.isoformat(),
    }
    limit = START + timedelta(seconds=30)
    assert observations.fresh_provider_sample(sample, "source", limit, START) == START
    assert observations.fresh_provider_sample(sample, "service", limit, START) is None
    assert observations.fresh_provider_sample(sample, "other", limit, START) is None
    assert observations.fresh_provider_sample(sample, "source", limit + timedelta(microseconds=1), START) is None


@pytest.mark.parametrize(("offset", "provider", "expected"), [
    (-1, SOURCE, "UNKNOWN"),  # Previous playback, even though only 31 seconds old.
    (31, SOURCE, "UNKNOWN"),
    (25, "OTHER", "UNKNOWN"),
    (25, SOURCE, "REPORTING_DEGRADED"),
])
def test_an_old_unrelated_or_future_reporting_error_is_not_an_incident_cause(offset, provider, expected):
    class NoServiceRadio(Radio):
        async def get_xml(self, endpoint: str) -> str:
            if endpoint == "/serviceAvailability":
                return "<serviceAvailability/>"
            return await super().get_xml(endpoint)

    radio = NoServiceRadio("REPORT", "192.0.2.56")
    radio.register()
    asyncio.run(radio.poll(START))
    with app_db.SessionLocal() as db:
        db.add(ReportingState(
            device_id=radio.identity, provider_id=provider, state="FAILED",
            last_http_status=404, updated_at=START + timedelta(seconds=offset),
        ))
        db.commit()
    radio.source = "INVALID_SOURCE"
    incident = asyncio.run(radio.poll(START + timedelta(seconds=30)))
    assert incident["invalid_source_cause"] == expected
    assert radio.writes == []
