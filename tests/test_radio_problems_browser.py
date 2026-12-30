"""Use the real shell with a synthetic local history; never contact a speaker."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from browser_dashboard import open_dashboard
from test_mobile_release import _LiveServer
from test_ui_consistency_browser import session

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,mode,lang,width", [
    ("chromium", "easy", "de", 390),
    ("webkit", "standard", "fr", 430),
    ("chromium", "lab", "en", 1440),
])
def test_radio_problems_are_read_only_localized_and_discard_late_results(engine, mode, lang, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": mode, "web_language": lang, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=width < 500,
                                has_touch=width < 500, timezone_id="Europe/Berlin")
        page.set_default_timeout(5000)
        calls, errors = [], []
        items = [
            {"device_id": "A", "device_name": "<b>Room A</b>", "occurred_at": "2026-02-02T18:50:00+02:00",
             "severity": "warning", "code": "AIRPLAY_SOURCE_MISMATCH", "issue": "source",
             "airplay_readback": {"phase": "CORRECTION", "source": "INVALID_SOURCE", "xml": "private-value"}},
            {"device_id": "B", "device_name": "Room B", "occurred_at": "2026-02-02T17:15:00.123456Z",
             "severity": "error", "code": "STREAM_FAILED", "issue": "stream",
             "airplay_readback": {"phase": "CORRECTION", "source": "INVALID_SOURCE"}},
        ]

        def intercept(route):
            req = route.request
            if not req.url.startswith(server.url + "/"):
                return route.abort()
            if req.url == server.url + "/api/radio-problems":
                calls.append(req.method)
                if len(calls) == 2:
                    return route.fulfill(status=503, json={"detail": "private-value"})
                return route.fulfill(json={"items": items})
            return route.continue_()

        page.route("**/*", intercept)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        open_dashboard(page, server.url, mode=mode)
        copy = page.evaluate("async lang => (await import('/static/js/radio-problems-copy.mjs')).problemCopy(lang)", lang)
        assert not calls
        tab = page.locator('.nav-button[data-view="radio-problems"]')
        expect(tab).to_have_text(copy["title"])
        if width < 500:
            page.locator("#mobile-pages").select_option("radio-problems")
        else:
            tab.click()
        view = page.locator("#view-radio-problems")
        rows = view.locator("li")
        expect(rows).to_have_count(2)
        expect(rows.first).to_contain_text(copy["issues"]["stream"][0])
        expect(rows.first).to_contain_text(copy["issues"]["stream"][1])
        expect(rows.first).to_contain_text(copy["error"])
        expect(rows.first.locator("time")).to_have_attribute("datetime", "2026-02-02T17:15:00.123Z")
        # Berlin is one hour ahead of UTC in February; the clock must not show server time.
        local_time = page.evaluate("""lang => new Intl.DateTimeFormat(lang, {
            dateStyle: "medium", timeStyle: "medium"
        }).format(new Date(2026, 1, 2, 18, 15))""", lang)
        expect(rows.first.locator("time")).to_have_text(local_time)
        expect(rows.last).to_contain_text("<b>Room A</b>")
        assert not rows.locator("b").count() and "private-value" not in view.text_content()
        expect(rows.first.locator("code")).to_be_hidden()
        rows.first.locator("summary").click()
        expect(rows.first.locator("code")).to_have_text("STREAM_FAILED")
        expect(rows.first.locator("details p")).to_have_count(0)
        page.locator("#problem-room").select_option("A")
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text(copy["warning"])
        rows.first.locator("summary").click()
        details = page.evaluate("""async lang =>
            (await import('/static/js/radio-problems-copy.mjs')).airplayReadbackCopy(lang)""", lang)
        expect(rows.first.locator("details p")).to_have_text(
            details["CORRECTION"] + " · " + details["INVALID_SOURCE"])
        assert "private-value" not in view.text_content()
        assert calls == ["GET"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        refresh = page.locator("#problem-refresh")
        refresh.click()
        expect(view.get_by_role("status")).to_have_text(copy["failed"])
        expect(rows).to_have_count(0)
        assert "private-value" not in view.text_content()

        # A late result must not overwrite a newer visit, even if a transport
        # ignores AbortSignal. No new request is allowed on filter changes.
        page.evaluate("""() => {
          const api = window.BasswiesnApi, original = api.getJson;
          api.getJson = (url, opts) => {
            if (url !== '/api/radio-problems') return original(url, opts);
            api.getJson = original;
            window.pendingSignal = opts.signal;
            return new Promise(resolve => { window.completeOld = resolve; });
          };
        }""")
        refresh.click()
        expect(refresh).to_be_disabled()
        page.locator(".brand button").click()
        assert page.evaluate("window.pendingSignal.aborted")
        items.clear()
        tab.click()
        expect(view.get_by_role("status")).to_have_text(copy["empty"])
        page.evaluate("window.completeOld({items: null})")
        expect(view.get_by_role("status")).to_have_text(copy["empty"])
        assert calls == ["GET"] * 3 and not errors
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_room_filter_does_not_fall_back_to_another_room_on_refresh(engine):
    with session("en", engine) as (page, url):
        items = [{"device_id": room, "device_name": "Office", "severity": "warning",
                  "issue": "source", "occurred_at": "2026-02-02T18:50:00Z", "code": "SOURCE_" + room}
                 for room in ("A", "B")]
        calls = []

        def problems(route):
            calls.append(route.request.method)
            if len(calls) == 2:
                return route.fulfill(status=503, json={"detail": "Unavailable"})
            return route.fulfill(json={"items": items})

        page.route(url + "/api/radio-problems", problems)
        open_dashboard(page, url, mode="standard")
        page.locator("#ui-mode-switch").select_option("lab")
        expect(page.locator("body.lab-mode")).to_be_visible()
        page.locator("#mobile-pages").select_option("radio-problems")
        picker = page.locator("#problem-room")
        refresh = page.locator("#problem-refresh")
        feed = page.locator("#problem-feed")
        expect(picker.locator("option[value=A]")).to_have_text("Office · A")
        expect(picker.locator("option[value=B]")).to_have_text("Office · B")
        expect(feed.locator("li header strong")).to_have_text(["Office · A", "Office · B"])
        picker.select_option(label="Office · A")
        expect(feed.locator("code")).to_have_text("SOURCE_A")
        refresh.click()
        expect(refresh).to_be_enabled()
        expect(feed).to_be_empty()
        original = items.pop(0)
        refresh.click()
        expect(refresh).to_be_enabled()
        expect(picker).to_have_value("A")
        expect(feed).to_be_empty()
        items.append(original)
        refresh.click()
        expect(feed.locator("code")).to_have_text("SOURCE_A")
        picker.select_option("")
        expect(feed.locator("li")).to_have_count(2)
        assert calls == ["GET"] * 4
