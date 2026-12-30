"""Slow catalogues must not discard edits or block unrelated controls."""

import pytest
from playwright.sync_api import Route, expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_slow_diagnostic_counts_do_not_block_setup(engine: str) -> None:
    with session("de", engine) as (page, url):
        storage: list[Route] = []
        health: list[Route] = []
        storage_path = url + "/api/maintenance/storage"
        health_path = url + "/api/system/healthcheck"
        page.route(storage_path, lambda route: storage.append(route))
        page.route(health_path, lambda route: health.append(route))
        with page.expect_request(storage_path), page.expect_request(health_path):
            page.goto(url, wait_until="domcontentloaded")
        status = page.locator("#system-health")
        reload_health = page.locator("#reload-health")
        try:
            page.wait_for_function("document.body.dataset.initialViewReady === 'true'", timeout=6000)
            page.locator("#mobile-pages").select_option("setup")
            expect(page.locator("#view-setup")).to_be_visible()
            expect(status).to_have_attribute("aria-busy", "true")
            expect(reload_health).to_be_disabled()
            expect(page.locator("#storage-check")).to_be_disabled()
            expect(page.locator("#cleanup-run")).to_be_disabled()
            page.evaluate("refreshSystemHealth()")
        finally:
            for route in health:
                route.fulfill(json={"status": "red", "checks": [
                    {"status": "red", "name": "database_alive", "message": "DB unavailable"},
                ]})
            for route in storage:
                route.fulfill(json={"pressure": {"db_bytes": 3 * 1024**3}})
        assert len(health) == len(storage) == 1
        expect(status.locator("details[open]")).to_contain_text("DB unavailable")
        expect(reload_health).to_be_enabled()
        expect(page.locator("#storage-cleanup")).to_contain_text("3 GiB")
        expect(page.locator("#storage-check")).to_be_enabled()
        expect(page.locator("#cleanup-run")).to_be_disabled()
        expect(page.locator("#view-setup")).to_be_visible()


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_catalog_loading_keeps_edits_and_isolates_failures(engine: str, language: str) -> None:
    with session(language, engine) as (page, url):
        stations = [
            {"id": 1, "name": "Office", "stream_url": "https://example.invalid/a"},
            {"id": 2, "name": "Kitchen", "stream_url": "https://example.invalid/b"},
            {"id": 3, "name": "Studio", "stream_url": "https://example.invalid/c"},
        ]
        page.route(url + "/api/stations", lambda r: r.fulfill(json=stations))
        page.route(url + "/api/multiroom/recent-stations", lambda r: r.fulfill(json=stations[:1]))
        page.route(url + "/api/telnet/commands", lambda r: r.fulfill(status=503, json={}))
        page.route(url + "/api/display/metadata-modes", lambda r: r.fulfill(json={"invalid": True}))
        page.add_init_script("""{
            const paths = new Set([
                "/api/media-types", "/api/keys", "/api/display/metadata-modes", "/api/telnet/commands",
                "/api/media-library/capabilities", "/api/services/catalog",
                "/api/stereo-pairing/research", "/api/settings/catalog"
            ]);
            const metrics = window.catalog = {active:0, peak:0, paths:[]};
            const send = window.fetch.bind(window);
            window.fetch = async (...args) => {
                const path = new URL(args[0].url || args[0], location.href).pathname;
                if (!paths.has(path)) return send(...args);
                metrics.paths.push(path);
                metrics.peak = Math.max(metrics.peak, ++metrics.active);
                try {
                    if (path === "/api/media-types") {
                        await new Promise(resolve => { window.releaseCatalog = resolve; });
                    }
                    return await send(...args);
                } finally {
                    metrics.active--;
                }
            };
        }""")
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("typeof window.releaseCatalog === 'function'")
        page.locator("#profile-slot-2").select_option("2", force=True)
        page.locator("#scenario-station").select_option("1", force=True)
        multiroom = page.locator("#multiroom-station")
        multiroom.select_option("2", force=True)
        page.evaluate("""() => {
            window.firstOption = document.querySelector("#settings-device-select option");
            window.releaseCatalog();
        }""")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        metrics = page.evaluate("window.catalog")
        assert page.locator("#profile-slot-2").input_value() == "2"
        assert page.locator("#scenario-station").input_value() == "1"
        assert page.evaluate("window.firstOption?.isConnected")
        assert multiroom.input_value() == "2"
        assert multiroom.locator("option").all_text_contents()[1:] == ["Office", "Kitchen"]
        assert page.locator("#key-command-grid button[data-key-command='PLAY_PAUSE']").count() == 1
        assert page.locator("#telnet-command-list .empty").count() == 1
        assert page.locator("#display-mode-list .empty").count() == 1
        assert len(metrics["paths"]) == len(set(metrics["paths"])) == 8
        assert metrics["peak"] == 4

        # A fresh catalogue can remove the selected and the most recent item.
        # Neither the previous selection nor playback history is authoritative.
        del stations[:2]
        page.evaluate("refreshStations()")
        assert multiroom.input_value() == ""
        assert multiroom.locator("option").all_text_contents()[1:] == ["Studio"]


def test_late_catalog_response_cannot_replace_the_latest_controls() -> None:
    with session("de", "chromium") as (page, url):
        stalled: list[Route] = []

        def commands(route: Route) -> None:
            if not stalled:
                stalled.append(route)
            else:
                route.fulfill(json=[{"key": "PLAY_PAUSE", "label": "Play"}])

        page.route(url + "/api/keys", commands)
        with page.expect_request(url + "/api/keys"):
            page.goto(url, wait_until="domcontentloaded")
        # A newer refresh finishes while the initial key catalogue is delayed.
        page.evaluate("loadAll()")
        stalled[0].fulfill(json=[{"key": "MUTE", "label": "Mute"}])
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        controls = page.locator("#key-command-grid button")
        assert controls.count() == 1
        assert controls.get_attribute("data-key-command") == "PLAY_PAUSE"
