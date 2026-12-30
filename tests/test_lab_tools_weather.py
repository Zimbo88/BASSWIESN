"""Exercise the clock and weather table against an isolated DB, never a provider."""
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting
from basswiesn.app.services import lab_weather as weather

NOW = datetime(2026, 3, 29, 0, 59, tzinfo=UTC)
VALUES = dict(temperature_c=7.6, observed_at=int(NOW.timestamp()), condition="rain")


def test_weather_is_admin_only_temporary_and_uses_application_timezone():
    with app_db.SessionLocal() as db:
        db.add(Setting(key="default_timezone", value="Europe/Berlin"))
        db.commit()
        weather.publish(db, NOW, 0, weather.Observation(**VALUES))
        before = weather.dashboard(db, NOW, authorized=False)
        assert before["server_local"].endswith("01:59:00+01:00")
        assert before["revision"] is None and before["weather"] is None
        after = weather.dashboard(db, NOW + timedelta(minutes=2), authorized=True)
        assert after["server_local"].endswith("03:01:00+02:00")
        assert after["weather"]["temperature_c"] == 7.6
        assert not after["radio_contacted"] and not after["external_request"]
        for seconds in (-1, 3600):
            assert weather.dashboard(db, NOW + timedelta(seconds=seconds), authorized=True)["weather"] is None


def test_clear_does_not_allow_stale_resurrection():
    with app_db.SessionLocal() as db:
        sample = weather.Observation(**VALUES)
        weather.publish(db, NOW, 0, sample)
        weather.publish(db, NOW, 1, None)
        with pytest.raises(weather.Conflict):
            weather.publish(db, NOW, 0, sample)
        assert weather.dashboard(db, NOW, authorized=True)["weather"] is None


@pytest.mark.parametrize("bad", [{"temperature_c": float("nan")}, {"temperature_c": False},
                                 {"latitude": 12.0}, {"condition": "https://example.invalid"}])
def test_no_free_text_coordinates_or_invalid_temperatures(bad):
    with pytest.raises(ValidationError):
        weather.Observation.model_validate(VALUES | bad)


@pytest.mark.integration
def test_weather_api_session_csrf_and_revision(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from basswiesn.app.config import get_settings
    from basswiesn.app.core.admin_store import AdminStore
    from basswiesn.app.main import create_web_app

    with app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value="lab"))
        db.commit()
    url = "/api/lab/weather"
    settings = get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "admin_auth_mode", "required")
    monkeypatch.setattr(settings, "admin_origins", ("https://testserver",))
    store = AdminStore(tmp_path / "secrets" / "admin" / "auth.sqlite3")
    password = "only an isolated test passphrase"
    store.bootstrap("operator", password)
    with TestClient(create_web_app(background_tasks=False), base_url="https://testserver") as client:
        assert client.get(url).status_code == 401
        headers = {"Origin": "https://testserver"}
        login = client.post("/auth/login", json={"username": "operator", "password": password}, headers=headers)
        now = client.get(url).json()
        body = VALUES | {"observed_at": now["server_ms"] // 1000, "revision": 0}
        assert client.post(url, json=body, headers=headers).status_code == 403
        headers["X-Basswiesn-CSRF"] = login.json()["csrf_token"]
        response = client.post(url, headers=headers, json=body)
        assert response.status_code == 200 and response.json()["weather"]["temperature_c"] == 7.6
        assert client.post(url, json=body, headers=headers).status_code == 409
        assert client.post(url+"/clear", json={"revision": 1}, headers=headers).json()["weather"] is None


@pytest.mark.browser
@pytest.mark.integration
def test_browser_environment_renders_only_current_target_without_transmitting():
    from playwright.sync_api import expect, sync_playwright

    source = Path(__file__).parents[1] / "basswiesn/app/static/js/lab-tools/environment.mjs"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(offline=True)
        page.set_default_timeout(3000)
        page.set_content('<article></article>')
        page.evaluate("""async source => {
          const mod = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(source));
          const element = document.querySelector("article"), id = "020000000030";
          window.read = device_id => mod.updateDisplay(element, {device_id, observed_at:1700000000,
            radio_write:false, title:"Title <img>", artist:"Artist", station:"Station", playing:true});
          window.mount = async model => {
            window.controller?.abort();
            window.controller = new AbortController();
            const data = {server_ms:1700000000000, timezone:"Europe/Berlin",
              weather_enabled:true, weather:null, revision:0, radio_contacted:false, external_request:false};
            const api = {
              getJson:async url => data,
              postJson:async (url,body) => {
                if (url !== "/api/lab/weather") throw Error();
                return {...data,revision:1,weather:{...body,source:"LOCAL_OBSERVATION",
                  expires_at:body.observed_at + 3600}};
              }
            };
            await mod.renderEnvironment({id,rooms:[{device_id:id, model}],t:(de,en)=>en,
              signal:controller.signal,api}, element);
          };
          await window.mount("SoundTouch 30");
        }""", source.read_text())
        page.evaluate("window.read('020000000030')")
        expect(page.locator("[data-room-display]")).to_contain_text("Artist · Title <img>")
        expect(page.locator("img")).to_have_count(0)
        page.evaluate("window.read('other')")
        expect(page.locator("[data-room-display]")).not_to_contain_text("Artist")
        page.locator("summary").click()
        page.locator("[name=temperature]").fill("12")
        page.get_by_role("button", name="Save").click()
        expect(page.locator("[data-weather]")).to_contain_text("12 °C")
        page.evaluate("window.mount('SoundTouch 10')")
        expect(page.locator("[data-room-display]")).to_have_count(0)
        expect(page.locator("[data-clock]")).to_contain_text("Europe/Berlin")
        browser.close()


def test_weather_expires_locally_with_a_revision_tombstone():
    from basswiesn.app.models import RuntimeState
    from basswiesn.app.services.lab_room_state import expire_samples

    with app_db.SessionLocal() as db:
        weather.publish(db, NOW, 0, weather.Observation(**VALUES))
        assert not expire_samples(NOW + timedelta(seconds=3599))
        assert expire_samples(NOW + timedelta(seconds=3600)) == 1
        db.rollback()
        row = db.query(RuntimeState).filter_by(key=weather.KEY).one()
        assert weather.Record.model_validate_json(row.value) == weather.Record(revision=2, observation=None)
        assert not expire_samples(NOW + timedelta(hours=5))
        with pytest.raises(weather.Conflict):
            weather.publish(db, NOW, 1, None)


def test_old_weather_expiry_never_clears_a_more_recent_observation(monkeypatch):
    from basswiesn.app.services.lab_room_state import expire_samples

    later = NOW + timedelta(hours=2)
    with app_db.SessionLocal() as db:
        weather.publish(db, NOW, 0, weather.Observation(**VALUES))
        original = weather.expire

        def concurrent(raw, timestamp):
            sample = weather.Observation(**(VALUES | {"observed_at": int(later.timestamp()), "temperature_c": -2}))
            weather.publish(db, later, 1, sample)
            return original(raw, timestamp)

        monkeypatch.setattr(weather, "expire", concurrent)
        assert not expire_samples(later)
        assert weather.dashboard(db, later, authorized=True)["weather"]["temperature_c"] == -2
