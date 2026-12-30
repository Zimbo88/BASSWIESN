"""The status overview must never retarget itself or trigger hardware reads."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer
from test_ui_consistency_browser import session

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_diagnostics_distinguish_loading_missing_and_empty_history(engine):
    with session("en", engine) as (page, url):
        page.route(url + "/api/devices", lambda route: route.fulfill(json=[
            {"device_id": "A", "name": "Office", "ip_address": "192.0.2.41", "reachable": False},
            {"device_id": "B", "name": "Kitchen", "ip_address": "192.0.2.42"},
        ]))
        event = {"event_id": "shared", "code": "TEST", "domain": "NETWORK", "severity": "warning",
                 "occurred_at": "2026-01-08T10:00:00Z", "redacted": True, "evidence": [{"http_status": 503}]}
        held = []
        requests = []
        delay = False

        def intercept(route):
            requests.append(route.request.method)
            device, path = route.request.url.split("/api/devices/")[1].split("/", 1)
            data = {"device_id": device}
            if path.startswith("diagnostics/timeline"):
                if delay:
                    held.append(route)
                    return
                data["items"] = [event]
            elif path == "metadata":
                data["track"] = "Stored track " + device
            route.fulfill(json=data)

        for room in ("A", "B"):
            page.route(url + "/api/devices/" + room + "/**", intercept)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#ui-mode-switch").select_option("lab")
        expect(page.locator("body.lab-mode")).to_be_visible()
        page.locator("#mobile-pages").select_option("health")
        timeline = page.locator("#diagnostics-timeline")
        count = page.locator("#timeline-count")
        timeline.locator("summary").click()
        expect(timeline.locator("pre")).to_be_visible()
        refresh = page.locator("#research-health-refresh")
        delay = True
        with page.expect_request("**/A/diagnostics/timeline?*"):
            refresh.click()
        expect(count).to_have_text("—")
        expect(timeline).not_to_contain_text("No diagnostic events")
        for area in ("provider", "restrictions", "reporting"):
            expect(page.locator(f"#{area}-health-details")).to_contain_text("Loading")
        expect(page.locator("#restrictions-health-badge")).not_to_have_text("ABSENT")
        held.pop().fulfill(json={"device_id": "A", "items": [event]})
        expect(timeline.locator("pre")).to_be_visible()
        delay = False
        page.locator("#health-device-select").select_option("B")
        expect(page.locator("#metadata-health-details")).to_contain_text("Stored track B")
        expect(timeline.locator("details[open]")).to_have_count(0)
        delay = True
        for extra, expected in (({}, "—"), ({"items": []}, "0 events")):
            with page.expect_request("**/B/diagnostics/timeline?*"):
                refresh.click()
            held.pop().fulfill(json={"device_id": "B", **extra})
            expect(page.locator("#metadata-health-details")).to_contain_text("Stored track B")
            expect(count).to_have_text(expected)
            expect(timeline).to_contain_text("Status unavailable" if not extra else "No diagnostic events")
            expect(page.locator("#restrictions-health-details")).to_contain_text("Status unavailable")
        assert requests and set(requests) == {"GET"}


@pytest.mark.parametrize("engine,language,width", [
    ("chromium", "de", 320), ("webkit", "en", 430), ("chromium", "fr", 390),
])
def test_cached_overview_is_bound_to_the_selected_radio(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "standard", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        calls, errors, summaries = [], [], []
        observation = {
            "device_id": "A", "status": "WARN", "cause": "METADATA", "observed_at": "2026-01-08T10:00:00Z",
            "checks": {"network": "OK", "provider": "UNKNOWN", "stream": "UNKNOWN",
                       "playback": "OK", "metadata": "WARN", "reporting": "ERROR"},
        }

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            if request.url.endswith("/api/devices"):
                return route.fulfill(json=[])
            if request.url.endswith("/api/health/center/latest"):
                summaries.append(request.method)
                return route.fulfill(json={"radios": [{"device_id": "B", "cause": "NETWORK"}, observation]})
            if "/api/devices/A/" in request.url or "/api/devices/B/" in request.url:
                target, resource = request.url.split("/api/devices/", 1)[1].split("/", 1)
                calls.append((request.method, target, resource))
                if resource == "playback-health":
                    return route.fulfill(json={"device_id": target, "state": "STOPPED",
                                               "observed_at": "2026-01-08T09:55:00Z"})
                if resource == "reporting":
                    return route.fulfill(json={"device_id": target, "state": "UNKNOWN", "providers": [{
                        "provider_id": "LOCAL_INTERNET_RADIO", "state": "UNKNOWN",
                        "last_success": "2026-01-08T10:00:00Z",
                        "evidence": [{"type": "HISTORICAL_RADIO_RECEIPT"}],
                    }]})
                return route.fulfill(json={"device_id": target, "track": "Sample song"})
            return route.continue_()

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function("Boolean(state.systemHealth)")
        page.locator("#mobile-pages").select_option("health")
        page.evaluate("""() => {
          state.devices = [{device_id:'A', name:'Office'}, {device_id:'B', name:'Kitchen'}];
          syncResearchHealthDeviceSelect();
        }""")
        picker = page.locator("#health-device-select")
        picker.select_option("A")
        expect(page.locator("#metadata-health-details")).to_contain_text("Sample song")
        # A newer station report is not a newer playback observation.
        playback = page.locator("#playback-health-details")
        when = page.evaluate("formatObservedAt('2026-01-08T09:55:00Z')")
        expect(playback).to_contain_text(when)
        expect(playback).to_contain_text("Keine Live-Abfrage" if language == "de" else "Not a live check")
        expect(page.locator("#playback-health-badge")).to_have_text("STOPPED")
        assert not any(resource.startswith("remote-state") for _, _, resource in calls)
        report = page.locator("#reporting-health-details")
        expect(report).to_contain_text("Status unbekannt" if language == "de" else "status unknown")
        expect(report).not_to_contain_text("Retry")
        overview = page.locator("#radio-health-summary")
        expect(overview).to_contain_text("Fehlende Titel" if language == "de" else "Missing titles")
        expect(overview.locator(".status-pill")).to_have_count(6)
        assert overview.evaluate("p => p.scrollWidth <= p.clientWidth + 1")
        observation["cause"] = "STALE"
        page.locator("#research-health-refresh").click()
        expect(overview).to_contain_text("zu alt" if language == "de" else "too old")
        observation["device_id"] = "X"
        page.locator("#research-health-refresh").click()
        expect(overview).to_contain_text("Einzelwerte" if language == "de" else "individual readings")
        expect(overview.locator(".status-pill")).to_have_count(0)
        page.evaluate("""() => {
          state.devices[0].protected = true;
          syncResearchHealthDeviceSelect();
          syncResearchHealthDeviceSelect();
        }""")
        expect(picker).to_have_value("")
        expect(playback).not_to_contain_text(when)
        expect(overview).to_be_hidden()
        expect(page.locator("#metadata-health-details")).not_to_contain_text("Sample song")
        expect(page.locator("#live-metadata-form button[type=submit]")).to_be_disabled()
        assert calls and all(method == "GET" and device == "A" for method, device, _ in calls)
        assert summaries and set(summaries) == {"GET"}
        assert not errors
        browser.close()
