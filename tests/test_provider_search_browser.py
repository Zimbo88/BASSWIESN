"""Use the real LAB page but never a provider, server or speaker outside the fixture."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_catalog_is_opt_in_ordered_and_tolerates_partial_failure(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(
            server.url + "/api/system/settings",
            json={
                "ui_mode": "lab",
                "web_language": language,
                "first_run_warning_required": "false",
                "show_startup_warning": "false",
            },
        ).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        page.set_default_timeout(7000)
        requests, errors = [], []

        def intercept(route):
            req = route.request
            if not req.url.startswith(server.url + "/"):
                return route.abort()
            path = req.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/providers":
                return route.fulfill(json={"providers": [
                    {"provider_id": provider, "enabled": True, "capabilities": {"search": True}}
                    for provider in ("local_stations", "music_assistant", "unexpected")
                ]})
            if path == "/api/lab/native-media/library" or path.startswith("/api/providers/"):
                requests.append((path, req.post_data_json))
                if path.endswith("/library"):
                    return route.fulfill(json={"items": [{"title": "Chapter", "artist": "Narrator"}]})
                provider = path.split("/")[3]
                if provider == "music_assistant" and req.post_data_json["query"] == "Offline":
                    return route.fulfill(status=503, json={"detail": "private-error"})
                item = {"provider_id": provider, "name": "<b>Radio</b>", "item_id": "private-item"}
                return route.fulfill(json={"items": [item]})
            return route.continue_()

        page.route("**/*", intercept)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#mobile-pages").select_option("lab")
        panel = page.locator("#provider-search")
        panel.locator("summary").click()
        choose_ma = panel.locator('input[value="music_assistant"]')
        expect(choose_ma).not_to_be_checked()
        expect(panel.locator('input[type="checkbox"]')).to_have_count(3)
        query = panel.locator("input[type=search]")
        search = panel.locator("button[type=submit]")
        query.fill("Private query")
        assert not requests
        search.click()
        expect(panel).to_contain_text("Chapter")
        expect(panel).to_contain_text("<b>Radio</b>")
        assert not panel.locator("b").count()
        assert len(requests) == 2 and not any("music_assistant" in path for path, _ in requests)
        choose_ma.check()
        panel.locator(".source-choice").last.locator("button").first.click()
        query.fill("Offline")
        search.click()
        sections = panel.locator("[data-source]")
        expect(sections.nth(1)).to_contain_text("Keine bestätigte" if language == "de" else "No confirmed")
        expect(sections.first).to_contain_text("<b>Radio</b>")
        expect(sections.last).to_contain_text("Narrator")
        assert "private-" not in panel.inner_text()
        assert panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        assert len(requests) == 5
        assert not page.evaluate("JSON.stringify(localStorage).includes('Private query')")
        panel.locator("summary").click()
        expect(sections).to_have_count(0)
        panel.locator("summary").click()
        expect(choose_ma).not_to_be_checked()
        expect(query).to_have_value("")
        expect(panel.locator(".source-choice").nth(1)).to_contain_text("Music Assistant")
        assert not errors
        browser.close()
