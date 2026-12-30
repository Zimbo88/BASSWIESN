"""Use the real dashboard; telemetry, failures and the two other ports are simulated."""

import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session


pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_preview_is_not_an_authority_for_service_health(engine):
    with session("en", engine) as (page, url):
        requests, reports = [], []
        health = {"cloud": {"online": True}, "debug": {"online": True}, "session_preview": True}
        preview = {"registry": {"bmx_services": []}, "requests": []}
        page.on("request", lambda r: requests.append(r.url))
        page.route(url + "/api/system/service-health", lambda r: r.fulfill(json=health))
        page.route(url + "/api/system/service-preview", lambda r: r.fulfill(json=preview))

        def capture(route):
            reports.append(route.request.post_data_json["service"])
            route.fulfill(json={})

        page.route(url + "/api/setup/wizard/service-status", capture)
        page.goto(url, wait_until="networkidle")
        count = page.locator("#request-count")
        registry = page.locator("#registry-preview")
        expect(count).to_have_text("0")
        expect(registry).to_contain_text("bmx_services")
        assert sorted(reports) == ["cloud", "debug"]

        preview["requests"] = [{"service": "test", "method": "GET", "path": "/<img src=x>", "status_code": 204}]
        page.evaluate("refreshServiceStatus()")
        expect(count).to_have_text("1")
        expect(page.locator("#dashboard-requests")).to_contain_text("/<img src=x>")
        expect(page.locator("#dashboard-requests img")).to_have_count(0)

        # A malformed optional request must not turn a verified listener
        # into an outage or suppress the independent service registry.
        preview["requests"] = [None]
        page.evaluate("refreshServiceStatus()")
        expect(count).to_have_text("–")
        expect(page.locator("#dashboard-requests")).not_to_contain_text("/<img src=x>")
        expect(registry).to_contain_text("bmx_services")
        expect(page.locator("#cloud-summary")).to_have_text("Online")
        expect(page.locator("#debug-summary")).to_have_text("Online")
        assert all(path.startswith(url + "/") for path in requests)


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_unconfirmed_service_loses_its_preview_while_the_other_service_is_loading(engine):
    with session("en", engine) as (page, url):
        health = {"cloud": {"online": True}, "debug": {"online": True}, "session_preview": True}
        preview = {"registry": {"bmx_services": ["cached"]}, "requests": [{"method": "GET", "path": "/cached"}]}
        page.route(url + "/api/system/service-health", lambda route: route.fulfill(json=health))
        page.route(url + "/api/system/service-preview", lambda route: route.fulfill(json=preview))
        page.goto(url, wait_until="networkidle")
        count = page.locator("#request-count")
        registry = page.locator("#registry-preview")
        expect(count).to_have_text("1")
        expect(registry).to_contain_text("cached")
        held = []
        page.route(url + "/api/system/service-preview", lambda route: held.append(route))
        for missing in ("debug", "cloud"):
            health["cloud"] = {"online": missing != "cloud"}
            health["debug"] = {} if missing == "debug" else {"online": True}
            with page.expect_request(url + "/api/system/service-preview"):
                page.evaluate("() => { window.pendingHealth = refreshServiceStatus() }")
            try:
                if missing == "debug":
                    expect(page.locator("#debug-summary")).to_have_text("Unknown")
                    expect(count).to_have_text("–")
                    for area in ("#dashboard-requests", "#debug-requests"):
                        expect(page.locator(area)).not_to_contain_text("/cached")
                else:
                    expect(page.locator("#cloud-summary")).to_have_text("Offline")
                    expect(registry).not_to_contain_text("cached")
            finally:
                held.pop().fulfill(json=preview)
                page.evaluate("window.pendingHealth")
        expect(registry).not_to_contain_text("cached")
        expect(count).to_have_text("1")


def test_healthcheck_invalid_rows_and_retry_keep_summary_honest():
    with session("en", "chromium") as (page, url):
        body = {"status": "red", "checks": [{"name": "database_alive", "status": "red", "message": "Unavailable"}]}
        page.route(url + "/api/system/healthcheck", lambda route: route.fulfill(json=body))
        page.goto(url, wait_until="networkidle")
        panel = page.locator("#system-health")
        retry = page.locator("#reload-health")
        expect(panel.locator("details[open]")).to_contain_text("Unavailable")
        body.update(status="green", checks=[{"name": "manifest_valid", "status": "green", "message": "private-path"}])
        retry.click()
        expect(panel.locator("details[open]")).to_contain_text("Package check passed.")
        expect(panel).not_to_contain_text("private-path")
        for invalid in ([None], [{"name": "database_alive", "status": "unexpected"}], [],
                        [{"name": "database_alive", "status": "red", "message": "Unavailable"}]):
            body["checks"] = invalid
            retry.click()
            expect(panel).to_contain_text("System status unavailable")
            expect(retry).to_be_enabled()
            assert page.evaluate("state.systemHealth") is None


def test_service_failure_does_not_prevent_dashboard_start_or_claim_full_refresh():
    with session("de", "chromium") as (page, url):
        page.route(url + "/api/system/service-health", lambda route: route.abort())
        page.goto(url, wait_until="networkidle")
        expect(page.locator("#cloud-summary")).to_have_text("Unbekannt")
        expect(page.locator("#debug-summary")).to_have_text("Unbekannt")
        assert page.evaluate("document.body.dataset.initialViewReady") == "true"
        assert page.evaluate("loadAll()") is False
        page.evaluate("refreshAll()")
        expect(page.locator("#app-toast.error")).to_be_visible()
