"""Exercise the local LAB queue over the real, isolated catalog endpoint."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app import db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import MediaItem
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@pytest.mark.parametrize("engine,language,width", [
    ("chromium", "de", 390), ("webkit", "en", 430), ("chromium", "fr", 1366),
])
def test_local_media_queue_uses_index_not_paths_and_keeps_order_across_refresh(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    endpoint = "/api/media/library/search?limit=500"
    de = language == "de"
    with db.SessionLocal() as session:
        session.add_all([
            MediaItem(id=17, root_id=2, relative_path="private-folder/one.mp3", title="Evening", artist="A"),
            MediaItem(id=18, root_id=2, relative_path="private-folder/two.mp3", title="Evening", artist="B"),
            MediaItem(id=19, root_id=2, relative_path="private-folder/three.mp3", title="Sunrise", album="Dawn"),
        ])
        session.commit()
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language,
            "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 932})
        errors, calls, external, replies = [], [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                external.append(request.resource_type)
                return route.abort()
            path = request.url[len(server.url):]
            calls.append((request.method, path))
            if path == endpoint and replies:
                return route.fulfill(json=replies.pop(0))
            return route.continue_()

        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.locator(".advanced-nav > summary").click()
        page.locator('[data-view="media"]').click()
        panel = page.locator("#local-media-queue")
        summary = panel.locator("summary")
        expect(summary).to_have_text("Lokale Warteschlange" if de else "Local queue")
        expect(panel).to_have_attribute("lang", "de" if de else "en")
        summary.click()
        load = panel.locator("#media-queue-load")
        choices = panel.locator("#media-queue-choices")
        add = panel.locator("#media-queue-add")
        search = panel.locator("#media-queue-filter")
        titles = panel.locator("li strong")
        status = panel.locator("#media-queue-status")
        expect(choices).to_be_hidden()
        assert ("GET", endpoint) not in calls
        storage = "() => JSON.stringify([localStorage, sessionStorage])"
        initial = page.evaluate(storage)
        calls.clear()
        load.press("Enter")
        expect(choices.locator("option")).to_have_count(3)
        assert "private-folder" not in panel.inner_html()
        for key in ["2:17", "2:18"]:
            choices.select_option(key)
            add.press("Enter")
            expect(choices).to_be_focused()
            expect(add).to_be_disabled()
        search.fill("missing-album")
        expect(choices).to_be_disabled()
        expect(add).to_be_disabled()
        expect(panel.locator("#media-queue-match")).to_contain_text(
            "Kein Treffer" if de else "No matches")
        expect(titles).to_have_count(2)
        search.fill("dAwN")
        expect(choices).to_be_enabled()
        expect(panel.locator("#media-queue-match")).to_be_empty()
        expect(choices.locator("option")).to_have_count(1)
        add.press("Space")
        expect(titles).to_have_text(["1. Evening · A · #17", "2. Evening · B · #18", "3. Sunrise · Dawn · #19"])
        expect(panel.locator("li small")).to_have_count(0)
        expect(panel.locator("#queued-0-up")).to_be_disabled()
        expect(panel.locator("#queued-2-down")).to_be_disabled()
        panel.locator("#queued-2-up").press("Enter")
        expect(panel.locator("#queued-1-up")).to_be_focused()
        panel.locator("#queued-1-up").press("Enter")
        expect(panel.locator("#queued-0-down")).to_be_focused()
        panel.locator("#queued-0-down").press("Space")
        expect(titles).to_have_text(["1. Evening · A · #17", "2. Sunrise · Dawn · #19", "3. Evening · B · #18"])
        assert calls == [("GET", endpoint)]
        assert page.evaluate(storage) == initial

        # A renamed track keeps its identity. An ID in a different root cannot
        # take over even if its display name is the same. No queue item vanishes.
        with db.SessionLocal() as session:
            session.get(MediaItem, 17).title = "Renamed"
            session.get(MediaItem, 18).root_id = 3
            session.delete(session.get(MediaItem, 19))
            session.commit()
        load.click()
        expect(titles.first).to_have_text("1. Renamed · A · #17")
        missing = "Nicht im geladenen Katalog" if de else "Not in the loaded catalog"
        expect(panel.locator("li small")).to_have_text([missing, missing])
        panel.locator("#queued-1-remove").press("Enter")
        expect(panel.locator("#queued-1-remove")).to_be_focused()
        expect(titles).to_have_text(["1. Renamed · A · #17", "2. Evening · B · #18"])

        record = {"root_id": 2, "id": 17, "artist": "", "album": "", "title": "<img src=x>",
                  "relative_path": "private-folder/one.mp3", "url": "https://example.invalid/?token=test"}
        replies.append({"items": [dict(record, id=n) for n in range(1, 502) if n != 18]})
        load.click()
        expect(status).to_contain_text("500")
        expect(titles.first).to_have_text("1. <img src=x> · #17")
        expect(panel.locator("img")).to_have_count(0)
        assert not any(text in panel.inner_html() for text in ["private-folder", "example.invalid", "token="])
        expect(panel.locator("li small")).to_have_text([missing])
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.evaluate(storage) == initial

        # A malformed response is not a valid catalog with missing tracks.
        for records in [[record, record], [dict(record, id="17")], [record] * 501]:
            replies.append({"items": records})
            with page.expect_response(server.url + endpoint):
                load.click()
            expect(load).to_be_enabled()
            expect(status).to_contain_text("nicht geladen" if de else "unavailable")
            expect(choices).to_be_hidden()
            expect(titles).to_have_count(2)
            expect(panel.locator("li small").first).to_have_text("Noch nicht abgeglichen" if de else "Not checked")
        assert calls == [("GET", endpoint)] * 6
        # A late response from a closed panel must never replace a newer read,
        # even if the body was buffered before its abort reached the transport.
        page.evaluate("""() => {
            const api = window.BasswiesnApi, get = api.getJson;
            api.getJson = (url, opts) => {
                if (!url.startsWith('/api/media/library/search')) return get(url, opts);
                api.getJson = get;
                window.oldSignal = opts.signal;
                return new Promise(resolve => { window.completeOld = resolve; });
            };
        }""")
        load.click()
        expect(load).to_be_disabled()
        summary.click()
        page.wait_for_function("window.oldSignal.aborted")
        summary.click()
        load.click()
        search.fill("")
        expect(choices.locator("option")).to_have_count(2)
        page.evaluate("() => window.completeOld({items: []})")
        expect(titles.first).to_have_text("1. Renamed · A · #17")
        expect(choices.locator("option")).to_have_count(2)
        expect(panel.locator("li small")).to_have_text([missing])
        replies.append({"items": []})
        load.click()
        expect(status).to_contain_text("Keine gespeicherten Titel" if de else "No indexed tracks")
        expect(panel.locator("li small")).to_have_text([missing, missing])
        assert calls == [("GET", endpoint)] * 8
        mode = page.locator("#ui-mode-switch")
        mode.select_option("standard")
        expect(panel).to_be_hidden()
        expect(titles).to_have_count(0)
        expect(search).to_have_value("")
        expect(choices.locator("option")).to_have_count(0)
        assert not errors and not external
        browser.close()
