"""Mobile LAB: explicit single-room consent, real catalogue, simulated updates."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_watch_catalog_change_and_stop(engine: str, language: str, width: int) -> None:
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        calls, errors = [], []
        sample = "/api/lab/radio-watch/ROOM/sample"

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                calls.append("list")
                return route.fulfill(json={"devices": [{"id": "ROOM", "name": "Office"},
                                                       {"id": "OTHER", "name": "Kitchen"},
                                                       {"id": "BLOCKED", "protected": True}]})
            if path == "/api/lab/radio-watch/catalog":
                calls.append("catalog")
            elif path.startswith("/api/lab/radio-watch/"):
                calls.append((request.method, path, request.post_data_json))
                return route.fulfill(json={
                    "hints": ["info", "language"], "language": "de" if len(calls) == 3 else "en",
                    "configuration": None, "playback": "STANDBY", "ambiguous": [1004],
                    "name_changed": True, "messages": [], "reception": "WINDOW",
                })
            return route.continue_()

        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", intercept)
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.wait_for_function('document.body.classList.contains("lab-mode")')
        page.locator("#mobile-pages").select_option("lab")
        panel = page.locator("#radio-watch.lab-only")
        expect(panel).to_be_visible()
        assert calls == []
        panel.locator("summary").click()
        panel.locator("#radio-watch-catalog").click()
        query = panel.locator("#radio-watch-query")
        expect(query).to_be_enabled()
        expect(panel).to_contain_text("1–10 / 337")
        query.fill("3908")
        expect(panel).to_contain_text("SIRIUSXM_PRESETS_REQUEST_ERROR")
        expect(panel).to_contain_text("SIRIUSXM_FAVORITES_REQUEST_ERROR")
        assert panel.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
        panel.locator("summary").click()
        panel.locator("#radio-watch-load").click()
        room = panel.locator("#radio-watch-room")
        start = panel.locator("#radio-watch-start")
        expect(start).to_be_disabled()
        expect(room.locator("option")).to_have_count(3)
        room.select_option("ROOM")
        assert calls == ["catalog", "list"]
        start.click()
        expect(panel).to_contain_text("1004 · " + ("Mehrdeutig" if language == "de" else "Ambiguous"))
        expect(panel).to_contain_text("DE → EN", timeout=8500)
        panel.locator("#radio-watch-stop").click()
        expect(start).to_be_enabled()
        assert calls[2:] == [("POST", sample, {"confirm": True})] * 2

        # A browser can deliver an old response even after the selection has changed.
        page.evaluate("""() => {
            const api = window.BasswiesnApi, send = api.postJson;
            api.postJson = async (...args) => {
                const report = await send(...args);
                await new Promise(resolve => { window.releaseSample = resolve; });
                return report;
            };
        }""")
        start.click()
        page.wait_for_function("typeof window.releaseSample === 'function'")
        room.select_option("OTHER")
        page.evaluate("window.releaseSample()")
        expect(start).to_be_enabled()
        expect(panel.locator("h4")).to_have_count(0)
        assert calls[4:] == [("POST", sample, {"confirm": True})] and not errors
        browser.close()
