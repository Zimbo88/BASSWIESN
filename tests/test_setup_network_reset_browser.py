"""Exercise the LAB control and simulated responses with no device transport."""

from typing import Any

import pytest
from playwright.sync_api import Route, expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@pytest.mark.parametrize("engine,lang,source,stop", [
    ("chromium", "de", "firmware", False),
    ("webkit", "en", "backup", True),
    ("webkit", "de", "reference", False),
    ("chromium", "en", "reference", True),
])
def test_preview_then_reset_selected_routes_serially(engine: str, lang: str, source: str, stop: bool) -> None:
    radios = [
        {"name": name, "device_id": f"02DE0000{i:04X}", "eligible": True}
        for i, name in enumerate(("Living", "Kitchen", "Office", "Bath"), start=1)
    ]
    ids = [row["device_id"] for row in radios]
    revisions = {name: str(i) * 64 for i, name in enumerate(ids)}
    actions: list[dict[str, Any]] = []
    previews: list[dict[str, Any]] = []
    unexpected: list[str] = []
    pending: list[Route] = []
    scope = {"scope": "ROUTING_ONLY", "automatic_retry": False, "source": source}

    def setup(route: Route) -> None:
        path = route.request.url.split("/api/setup/rebuild/")[-1]
        if path == "devices":
            route.fulfill(json=radios)
        elif path == "jobs/latest":
            route.fulfill(json={"status": "none"})
        elif path == "server-targets":
            route.fulfill(json={"candidates": []})
        elif path == "network-reset/preview":
            previews.append(route.request.post_data_json)
            origin = previews[-1]["source"]
            route.fulfill(json={"ready": True, "source": origin, "devices": [
                {"device_id": name, "source": origin, "source_job_id": "job-" + name if origin == "backup" else "",
                 "revision": revisions[name], "status": "READY"}
                for name in reversed(ids)
            ]})
        elif path == "network-reset/apply":
            request = route.request.post_data_json
            actions.append(request)
            if len(actions) == 1:
                pending.append(route)
                return
            route.fulfill(json=scope | {
                "device_id": request["device_id"], "verified": not stop,
                "status": "DIVERGED" if stop else "VERIFIED", "reason": "NETWORK_RESET_READBACK_FAILED" if stop else "",
            })
        else:
            unexpected.append(path)
            route.abort()

    with session(lang, engine) as (page, url):
        def guard(route: Route) -> None:
            path = route.request.url.removeprefix(url)
            if route.request.method != "GET" and path not in {
                "/api/system/settings", "/api/setup/wizard/service-status",
            }:
                unexpected.append(path)
                route.abort()
            else:
                route.fallback()

        page.route(url + "/api/**", guard)
        page.route(url + "/api/setup/rebuild/**", setup)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#mobile-pages").select_option("setup")
        panel = page.locator("#setup-network-reset")
        expect(panel).to_be_hidden()
        page.locator("#ui-mode-switch").select_option("lab")
        panel.locator("summary").click()
        check = panel.locator("[data-reset-preview]")
        apply = panel.locator("[data-reset-apply]")
        phrase = panel.locator("input")
        origin = panel.locator("select")
        expect(origin).to_have_value("backup")
        expect(panel.locator("[data-reset-firmware]")).to_be_hidden()
        expect(check).to_be_disabled()
        rooms = page.locator("[data-setup-rebuild-device]")
        for room in rooms.all():
            room.check()
        assert not previews and not actions
        confirmation = "RESET SETUP"
        check.click()
        expect(phrase).to_be_visible()
        expect(apply).to_be_disabled()
        phrase.fill("RESET")
        expect(apply).to_be_disabled()
        phrase.fill("RESET SETUP EXTRA")
        expect(apply).to_be_disabled()
        phrase.fill(confirmation)
        expect(apply).to_be_enabled()
        rooms.first.uncheck()
        expect(phrase).to_be_hidden()
        rooms.first.check()
        expect(apply).to_be_hidden()
        assert not actions
        check.click()
        expect(phrase).to_be_visible()
        origin.select_option("firmware")
        expect(panel.locator("[data-reset-firmware]")).to_be_visible()
        assert panel.evaluate("(node) => node.scrollWidth <= node.clientWidth + 1")
        expect(phrase).to_be_hidden()
        if source == "reference":
            check.click()
            phrase.fill(confirmation)
            expect(apply).to_be_enabled()
        origin.select_option(source)
        if source == "reference":
            expect(phrase).to_be_hidden()
            expect(panel.locator("[data-reset-firmware]")).to_contain_text(
                "Keine Firmware" if lang == "de" else "No firmware", ignore_case=True,
            )
            assert panel.evaluate("(node) => node.scrollWidth <= node.clientWidth + 1")
        check.click()
        if source == "reference":
            expect(panel.locator("li").first).to_contain_text(
                "Firmwarearchiv" if lang == "de" else "Firmware archive"
            )
        expect(phrase).to_have_value("")
        phrase.fill(confirmation)
        with page.expect_request(url + "/api/setup/rebuild/network-reset/apply"):
            apply.click()
        expect(panel.locator("li").first.locator("strong")).to_contain_text(
            "Wird zurückgesetzt" if lang == "de" else "Resetting"
        )
        expect(apply).to_be_hidden()
        expect(check).to_be_disabled()
        assert len(actions) == 1
        pending.pop().fulfill(json=scope | {"device_id": ids[0], "verified": True, "status": "VERIFIED"})
        expect(panel.locator("[data-reset-status]")).to_contain_text("1/4" if stop else "4/4")
        expect(panel.locator("li").last).to_contain_text("Not started" if stop else "Serverziele bestätigt")
        expect(phrase).to_be_hidden()
        origins = ["backup", "backup"] + (["firmware"] if source == "reference" else []) + [source]
        assert previews == [{"device_ids": ids, "source": value} for value in origins]
        assert actions == [
            {"device_id": name, "revision": revisions[name], "confirmation": confirmation, "source": source}
            for name in (ids[:2] if stop else ids)
        ]
        assert not unexpected
