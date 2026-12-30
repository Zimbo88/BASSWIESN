"""A manual status read is an observer, never the owner of the playing session."""

import asyncio
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, ProviderHealthState
from basswiesn.app.routers import api
from basswiesn.app.services import device_state as state, diagnostics

pytestmark = pytest.mark.integration
RADIO = "OBSERVED"


@pytest.fixture
def radio(monkeypatch):
    class Reader:
        responses = {
            "/info": f'<info deviceID="{RADIO}"><name>Observer</name></info>',
            "/sources": '<sources><sourceItem source="SPOTIFY" status="READY"/></sources>',
            "/serviceAvailability": '<services><service type="SPOTIFY" isAvailable="true"/></services>',
            "/now_playing": '<nowPlaying source="SPOTIFY"><playStatus>PLAY_STATE</playStatus></nowPlaying>',
            "/presets": "<presets/>",
        }

        def __init__(self, _address, **kwargs):
            pass

        async def get_xml(self, endpoint):
            return self.responses.get(endpoint, "<other/>")

    monkeypatch.setattr(state, "SoundTouchClient", Reader)
    monkeypatch.setattr(api, "SoundTouchClient", Reader)
    monkeypatch.setattr(diagnostics, "SoundTouchClient", Reader)
    with app_db.SessionLocal() as db:
        db.add(Device(device_id=RADIO, ip_address="192.0.2.65", name="Observer"))
        db.commit()
    return Reader


@pytest.mark.parametrize("operation", ["state", "provider-status", "support-bundle"])
def test_device_diagnostics_guard_before_constructing_a_client(radio, monkeypatch, operation):
    from basswiesn.app.services import protected_devices

    opened = []
    monkeypatch.setattr(protected_devices, "is_protected_device", lambda device: device.device_id == RADIO)
    monkeypatch.setattr(radio, "__init__", lambda self, address, **kw: opened.append(address))
    with TestClient(create_web_app(background_tasks=False)) as web:
        response = web.get(f"/api/devices/{RADIO}/{operation}")
        assert not opened and response.status_code == 403
    with app_db.SessionLocal() as db:
        assert not db.query(ProviderHealthState).all()


@pytest.mark.parametrize("kind", ["state", "providers", "bundle", "settings"])
def test_ongoing_playback_survives_interleaved_diagnostic(monkeypatch, radio, kind):
    initial = {"playback_keepalive": {"elapsed_seconds": 1000}, "current_station_id": 7}
    latest = {
        "current_source": "LOCAL_INTERNET_RADIO", "current_station_id": 8,
        "playback_pending": {"session": "next"}, "current_preset": 4,
        "playback_keepalive": {"elapsed_seconds": 1015}, "future_field": "untouched",
    }
    original = radio.get_xml
    written = []

    async def interleaved(self, endpoint):
        if endpoint == "/now_playing" and not written:
            with app_db.SessionLocal() as player:
                written.append(state.save_runtime_state(player, RADIO, latest).updated_at)
        return await original(self, endpoint)

    monkeypatch.setattr(radio, "get_xml", interleaved)
    with app_db.SessionLocal() as db:
        state.save_runtime_state(db, RADIO, initial)
        if kind == "bundle":
            device = db.query(Device).filter_by(device_id=RADIO).one()
            with zipfile.ZipFile(asyncio.run(diagnostics.build_support_bundle(device, db))) as archive:
                snapshot = json.loads(archive.read("runtime_state.json"))
        elif kind == "settings":
            result = asyncio.run(api.device_settings(RADIO, probe=True, db=db))
            assert result["current"]["source"] == "SPOTIFY"
            snapshot = result["now_playing"]
        else:
            read = api.device_provider_status if kind == "providers" else api.device_state
            snapshot = asyncio.run(read(RADIO, db))["runtime_state"]
        assert snapshot["source" if kind == "settings" else "current_source"] == "SPOTIFY"
        assert not {"playback_keepalive", "playback_pending", "current_station_id", "future_field"} & snapshot.keys()
    with app_db.SessionLocal() as db:
        row, actual = state.load_runtime_state(db, RADIO)
        assert actual == latest
        assert [row.updated_at] == written
        if kind != "settings":
            assert db.query(ProviderHealthState).filter_by(device_id=RADIO, provider_id="SPOTIFY").one()


@pytest.mark.parametrize("operation", ["state", "provider-status", "support-bundle"])
@pytest.mark.parametrize("changed", ["moved", "replaced", "removed", "conflict"])
def test_stop_diagnostics_as_soon_as_the_room_changes(monkeypatch, radio, operation, changed):
    observed = []
    original = radio.get_xml

    async def delayed(self, path):
        observed.append(path)
        if len(observed) == 1:
            with app_db.SessionLocal() as foreground:
                target = foreground.query(Device).one()
                if changed == "replaced":
                    target.device_id = "ANOTHER"
                elif changed == "removed":
                    foreground.delete(target)
                elif changed == "conflict":
                    state.invalidate_live_identity(target)
                else:
                    target.ip_address = "192.0.2.109"
                foreground.commit()
        return await original(self, path)

    monkeypatch.setattr(radio, "get_xml", delayed)
    with TestClient(create_web_app(background_tasks=False)) as web:
        response = web.get(f"/api/devices/{RADIO}/{operation}")
        assert len(observed) == 1
        assert response.status_code == 409
    with app_db.SessionLocal() as db:
        assert db.query(ProviderHealthState).count() == 0


@pytest.mark.parametrize("existing", [False, True])
def test_older_diagnostic_does_not_clear_newer_provider_alert(monkeypatch, radio, existing):
    original = radio.get_xml

    async def delayed(self, path):
        if path == "/presets":
            with app_db.SessionLocal() as foreground:
                status = foreground.query(ProviderHealthState).one_or_none()
                if status is None:
                    status = ProviderHealthState(device_id=RADIO, provider_id="SPOTIFY")
                    foreground.add(status)
                status.cause = "more recent provider alert"
                status.updated_at = state.utc_now()
                foreground.commit()
        return await original(self, path)

    radio.responses["/sources"] = '<sources><source source="SPOTIFY"/><source source="AUX"/></sources>'
    monkeypatch.setattr(radio, "get_xml", delayed)
    with app_db.SessionLocal() as db:
        if existing:
            db.add(ProviderHealthState(device_id=RADIO, provider_id="SPOTIFY", cause="old"))
            db.commit()
        asyncio.run(api.device_state(RADIO, db))
        assert db.query(ProviderHealthState).filter_by(provider_id="SPOTIFY").one().cause == "more recent provider alert"
        assert db.query(ProviderHealthState).filter_by(provider_id="AUX").one()


@pytest.mark.parametrize("source", [True, False, None])
@pytest.mark.parametrize("service", [True, False, None])
def test_distinct_source_and_service_observations(radio, source, service):
    source_status = {True: "READY", False: "UNAVAILABLE", None: "FUTURE"}[source]
    service_status = {True: "true", False: "false", None: "unknown"}[service]
    radio.responses["/sources"] = f'<sources><sourceItem source="SPOTIFY_CONNECT" status="{source_status}"/></sources>'
    radio.responses["/serviceAvailability"] = f'<services><service type="SPOTIFY" isAvailable="{service_status}"/></services>'
    with app_db.SessionLocal() as db:
        result = asyncio.run(api.device_provider_status(RADIO, db))
        provider = next(row for row in result["providers"] if row["name"] == "SPOTIFY")
        expected = False if False in (service, source) else True if service and source else None
        assert provider["source_status"] == source_status
        assert provider["source_available"] is source
        assert provider["service_available"] is service
        assert provider["available"] is service
        assert provider["ready"] is expected
        assert result["runtime_state"]["providers"]["SPOTIFY"]["ready"] is expected
        if source is False or service is False:
            health = db.query(ProviderHealthState).filter_by(device_id=RADIO, provider_id="SPOTIFY").one()
            assert health.cause == "SERVICE_OR_SOURCE_UNAVAILABLE"
        assert state.load_runtime_state(db, RADIO) == (None, {})


@pytest.mark.parametrize("identity", ["", "OTHER"])
def test_invalid_room_identity_does_not_supply_either_signal(radio, identity):
    radio.responses["/sources"] = f'<sources deviceID="{identity}"><source source="SPOTIFY" status="READY"/></sources>'
    radio.responses["/serviceAvailability"] = (
        f'<services><service deviceID="{identity}" type="SPOTIFY" isAvailable="true"/></services>'
    )
    with app_db.SessionLocal() as db:
        result = asyncio.run(api.device_provider_status(RADIO, db))
        provider = next(row for row in result["providers"] if row["name"] == "SPOTIFY")
        for field in ("registered", "visible_in_sources", "service_available", "source_available", "ready"):
            assert provider[field] is None
        assert not db.query(ProviderHealthState).filter_by(device_id=RADIO).all()
