"""Exercise the actual remote page against the local API, with synthetic radios only."""
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device
from basswiesn.app.routers import research_state
from basswiesn.app.services import display_options
from basswiesn.app.services.clock_metadata import save_clock_metadata_preference
from basswiesn.app.services.display_evidence import DisplayEvidence
from basswiesn.app.services.station_metadata import DisplayPreference, save_display_preference

pytestmark = [pytest.mark.browser, pytest.mark.integration]
ORIGIN = "http://127.0.0.1:8765"
ID = "AA11BB22CC33"
PATH = f"/api/devices/{ID}/metadata/display"


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_patched_remote_no_accidental_writes(monkeypatch, engine, language, width):
    model = "SoundTouch 30"
    calls, errors = [], []
    evidence = DisplayEvidence("patched", "receipt", True)
    inspector = AsyncMock(return_value=DisplayEvidence("patched", "live", True))
    monkeypatch.setattr(display_options, "display_evidence", lambda *_: evidence)
    monkeypatch.setattr(research_state, "inspect_display", inspector)
    with app_db.SessionLocal() as db:
        db.add(Device(device_id=ID, name="Test", model=model, ip_address="192.0.2.42"))
        save_display_preference(db, ID, DisplayPreference("TRACK_ARTIST"))
        save_clock_metadata_preference(db, ID, enabled=False, mode="OFF")
    with TestClient(create_web_app(background_tasks=False)) as client, sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844})
        page.set_default_timeout(4000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        stale = False
        def route(r):
            req = r.request
            path = urlsplit(req.url).path
            if not req.url.startswith(ORIGIN + "/"):
                errors.append("outside")
                return r.abort()
            if req.method != "GET":
                calls.append((req.method, path))
            if path == "/api/system/settings":
                return r.fulfill(json={"ui_mode": "lab", "web_language": language, "safe_startup_volume": 1})
            if path == "/api/devices":
                return r.fulfill(json=[{"device_id": ID, "name": "Room", "model": model}])
            if path in {"/api/stations", f"/api/presets/{ID}"}:
                return r.fulfill(json=[])
            if path.endswith("/remote-state"):
                return r.fulfill(json={"device_id": ID, "verified": True, "volume": 21, "source": "STANDBY"})
            if path.endswith("/live-reconnect"):
                return r.fulfill(json={"enabled": False})
            if path == "/auth/session":
                return r.fulfill(json={"enabled": False})
            if not path.startswith(("/remote/", "/static/", PATH)):
                errors.append(path)
                return r.abort()
            if stale and req.method == "PUT":
                return r.fulfill(status=409, json={"detail": "stale"})
            response = client.request(req.method, path, content=req.post_data_buffer,
                                      headers={"Content-Type": "application/json"})
            return r.fulfill(status=response.status_code, body=response.content,
                             content_type=response.headers.get("content-type", "text/plain"))

        page.route("**/*", route)
        url = f"{ORIGIN}/remote/{ID}#remote-display-panel"
        page.goto(url)
        profile = page.locator("#remote-patch-profile")
        save = page.locator("#remote-patch-save")
        preview = page.locator(".display-example")
        expect(profile).to_have_value("song")
        expect(page.locator("#remote-classic-display")).to_be_hidden()
        expect(page.locator("#remote-display-profiles")).to_be_hidden()
        expect(page.locator("#remote-native-display a")).to_have_attribute("href", "/#device-settings=" + ID)
        expect(save).to_be_disabled()
        expect(page.locator("#remote-native-display")).to_contain_text("[M]")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#remote-patch-gap").check()
        expect(preview).to_have_attribute("data-large", "")
        expect(preview.locator("strong")).to_be_hidden()
        page.locator("#remote-patch-gap").uncheck()
        profile.select_option("title")
        expect(preview.locator("span")).to_have_text("")
        expect(preview.locator("strong")).not_to_have_text("")
        assert calls == []
        inspector.assert_not_awaited()
        save.click()
        expect(page.locator("#remote-native-display [role=status]")).to_contain_text(
            "gespeichert" if language == "de" else "Saved")
        assert calls == [("PUT", PATH + "/profile")]
        page.reload()
        expect(profile).to_have_value("title")
        page.locator("#remote-patch-reset").click()
        expect(profile).to_have_value("song")
        expect(save).to_be_enabled()
        assert len(calls) == 1
        save.click()
        expect(page.locator("#remote-native-display [role=status]")).not_to_have_text("")
        page.locator("#remote-patch-check").click()
        expect(page.locator("#remote-native-display > strong")).to_contain_text(
            "am Radio bestätigt" if language == "de" else "verified on radio")
        inspector.assert_awaited_once()
        stale = True
        profile.select_option("station")
        expect(preview).to_have_attribute("data-large", "")
        save.click()
        expect(profile).to_be_disabled()
        expect(page.locator("#remote-native-display [role=status]")).to_contain_text(
            "geändert" if language == "de" else "changed")
        assert calls == [("PUT", PATH + "/profile")] * 2 + [
            ("POST", PATH + "/inspect"), ("PUT", PATH + "/profile")]
        evidence = DisplayEvidence("bootlogo", "receipt")
        page.reload()
        expect(page.locator("#remote-display-title")).to_be_enabled()
        expect(profile).to_be_hidden()
        inspector.return_value = DisplayEvidence("unknown", "invalid")
        page.locator("#remote-patch-check").click()
        expect(page.locator("#remote-classic-display")).to_be_hidden()
        expect(page.locator("#remote-patch-check")).to_be_enabled()
        model = "SoundTouch 10"
        page.reload()
        expect(page.locator("#remote-volume-label")).to_have_text("21%")
        expect(page.locator("#remote-display-panel")).to_be_hidden()
        assert not errors
        browser.close()
