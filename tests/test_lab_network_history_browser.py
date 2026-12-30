"""Room comparisons must match the selected time window, even after a retry."""
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_network_history_and_comparisons_reject_unrelated_results(engine):
    with session("en", engine) as (page, url):
        page.route(url + "/api/lab/workbench/devices", lambda route: route.fulfill(json={"devices": [
            {"id": "A", "name": "Office"}, {"id": "B", "name": "Kitchen"},
        ]}))
        held = []
        requests = []
        errors = {"HTTP": 1}
        page.on("request", lambda request: requests.append((request.method, urlsplit(request.url).path))
                if "/api/lab/tools/" in request.url else None)

        def intercept(route):
            request = route.request
            path = urlsplit(request.url)
            room = path.path.split("/")[-2]
            query = parse_qs(path.query)
            hours = int(query["hours"][0])
            data = {"device_id": room, "source": "DEVICE_INTERACTIONS", "radio_contacted": False,
                    "hours": hours, "limited": False, "sample_count": 1, "failures": 1}
            if "summary" in query:
                # The first radio keeps returning a narrow window even after
                # switching back to comparing the whole period.
                data["latest_at"] = 1234
                if room == "A" or "around" in query:
                    data.update(around=1234, replies=1, partial=False)
            elif hours == 6:
                held.append((route, data))
                return
            elif hours == 1:
                data.update(sample_count=0, failures=0, errors={}, timeline=[])
            elif hours == 168:
                data.update(failures=0, errors={}, timeline=[{"at": 1234, "status": 503, "ok": True}])
            else:
                data.update(errors=errors, timeline=[{"at": 1234, "status": 503, "ok": False, "ms": 55}])
            route.fulfill(json=data)

        page.route(url + "/api/lab/tools/**/network?*", intercept)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#ui-mode-switch").select_option("lab")
        expect(page.locator("body.lab-mode")).to_be_visible()
        page.locator("#mobile-pages").select_option("lab")
        page.locator("#lab-tools-panel > summary").click()
        host = page.locator("#lab-tools")
        expect(host.locator("#lab-tools-room")).to_have_value("A")
        host.locator("#lab-tools-section").select_option("network")
        history = host.locator("[data-history]")
        expect(history).to_contain_text("1 / 0")
        compare = host.locator("[data-overview]")
        rows = host.locator("[data-comparison] dd")
        compare.click()
        expect(rows.first).to_contain_text("HTTP replies: 1")
        host.locator("[data-around]").select_option(index=0)
        compare.click()
        expect(rows.last).to_contain_text("Requests: 1")
        expect(rows.first).to_have_text("Unavailable")
        errors.clear()
        host.locator("[data-refresh-history]").click()
        expect(history).to_contain_text("History unconfirmed")
        expect(rows).to_have_count(0)
        selector = host.locator("[data-hours]")
        with page.expect_request("**/A/network?hours=6"):
            selector.select_option("6")
        expect(history).to_contain_text("Loading")
        selector.select_option("1")
        expect(history).to_contain_text("No completed requests")
        pending, old = held.pop()
        pending.fulfill(json={**old, "errors": {"HTTP": 1},
                              "timeline": [{"at": 1234, "ok": False, "status": 503}]})
        compare.click()
        expect(rows.last).to_contain_text("Requests: 1")
        expect(history).to_contain_text("No completed requests")
        selector.select_option("168")
        expect(history).to_contain_text("History unconfirmed")
        assert requests and all(method == "GET" and not path.endswith("/observe") for method, path in requests)
