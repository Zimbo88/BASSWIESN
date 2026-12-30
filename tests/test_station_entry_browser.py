"""A user adding a stream has not consented to a preset write or a second save."""

from typing import Any

import httpx
import pytest
from playwright.sync_api import Page, Route, expect
from test_ui_consistency_browser import session

from basswiesn.app.routers import stations_presets
from basswiesn.app.services.stream_compat import analyze_stream_url

pytestmark = [pytest.mark.browser, pytest.mark.integration]

STREAM = "https://example.invalid/stream.mp3"


def _open_builder(page: Page, url: str) -> list[str]:
    page.goto(url, wait_until="networkidle")
    page.locator("#mobile-pages").select_option("presets")
    page.evaluate("""() => {
        state.devices = [{device_id:'DEMO', name:'Office', ip_address:'192.0.2.41'}];
        renderDevices();
    }""")
    page.locator("details:has(#quick-station-add) > summary").click()
    page.locator("#quick-station-name").fill("Second name")
    page.locator("#quick-station-url").fill(STREAM)
    writes: list[str] = []

    def radio(route: Route) -> None:
        writes.append(route.request.url)
        route.fulfill(status=409, json={"detail": "no preset write expected"})

    page.route(url + "/api/presets/DEMO/*", radio)
    return writes


@pytest.fixture
def offline_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(url: str) -> Any:
        return analyze_stream_url(url, mime="audio/mpeg")

    monkeypatch.setattr(stations_presets, "resolve_stream_url", resolve)


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_enter_in_quick_add_never_writes_a_radio_slot(engine, offline_stream):
    with session("en", engine) as (page, url):
        existing = httpx.post(url + "/api/stations", json={"name": "First name", "stream_url": STREAM})
        existing.raise_for_status()
        writes = _open_builder(page, url)
        with page.expect_response(lambda r: r.request.method == "POST" and "/api/" in r.url) as reply:
            page.locator("#quick-station-url").press("Enter")
        assert not writes and reply.value.url == url + "/api/stations"
        expect(page.locator("#quick-station-message")).to_contain_text("First name")
        expect(page.locator("#quick-station-message")).to_contain_text("already")
        assert len(httpx.get(url + "/api/stations").json()) == 1
        assert not writes


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_quick_add_survives_delayed_commit_and_does_not_replace_new_selection(engine, offline_stream):
    with session("de", engine) as (page, url):
        for i in range(2):
            httpx.post(url + "/api/stations", json={"name": f"Sender {i}", "stream_url": STREAM + f"?n={i}"}).raise_for_status()
        writes = _open_builder(page, url)
        held: list[Route] = []
        page.route(url + "/api/stations", lambda r: held.append(r) if r.request.method == "POST" else r.continue_())
        save = page.locator("#quick-station-add")
        with page.expect_request(url + "/api/stations"):
            save.click()
        try:
            assert save.is_disabled()
            page.locator("#quick-station-name").fill("Next draft")
            select = page.locator("#preset-station-select")
            select.select_option(index=1)
            chosen = select.input_value()
        finally:
            for request in held:
                request.continue_()
        expect(save).to_be_enabled()
        expect(page.locator("#quick-station-name")).to_have_value("Next draft")
        expect(select).to_have_value(chosen)
        assert not writes and len(held) == 1


@pytest.mark.parametrize("outcome", ["lost_read", "wrong_id", "wrong_stream"])
def test_unconfirmed_save_keeps_draft_and_never_previews_audio(outcome):
    with session("en", "chromium") as (page, url):
        page.goto(url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("stations")
        page.evaluate("""() => {
            state.devices = [{device_id:'DEMO', name:'Office', ip_address:'192.0.2.41'}];
            renderDevices();
        }""")
        form = page.locator("#station-form")
        form.locator("[name=name]").fill("Test station")
        form.locator("[name=stream_url]").fill(STREAM)
        requests: list[str] = []
        row = {"id": 41, "name": "Test station", "stream_url": STREAM}

        def intercept(route: Route) -> None:
            requests.append(route.request.method)
            if route.request.method == "POST":
                route.fulfill(json={"id": 42 if outcome == "wrong_id" else 41, "stream_url": STREAM,
                                    "created": True, "station": row})
            elif outcome == "lost_read":
                route.fulfill(status=503, json={"detail": "timeout"})
            else:
                route.fulfill(json=[{**row, "stream_url": STREAM + "?other"}])

        page.route(url + "/api/stations", intercept)
        page.route(url + "/api/devices/*/stations/*/play", lambda r: requests.append("play") or r.abort())
        form.locator("button").click()
        expect(page.locator("#station-save-status")).to_contain_text("not confirmed")
        expect(form.locator("[name=name]")).to_have_value("Test station")
        assert requests == (["POST"] if outcome == "wrong_id" else ["POST", "GET"])


def test_online_add_confirms_and_selects_a_stream_with_surrounding_whitespace(offline_stream):
    with session("en", "chromium") as (page, url):
        path = url + "/api/stations"
        assert page.request.post(path, data={"name": "Alpha", "stream_url": STREAM}).ok
        writes = _open_builder(page, url)
        stream = STREAM + "?edition=DE%2026&live=1"
        page.route(path + "/search-online?*", lambda r: r.fulfill(
            json=[{"name": "Bravo", "stream_url": f" \t{stream} \n"}]))
        search = page.locator("#online-search-form")
        search.locator("input").fill("Bravo")
        search.locator("button").click()
        add = page.locator("[data-online-station]").first
        with page.expect_response(lambda r: r.url == path and r.request.method == "POST") as reply:
            add.click()
        assert reply.value.ok
        saved = reply.value.json()
        assert saved["created"] and saved["stream_url"] == stream
        expect(add).to_be_enabled()
        expect(page.locator("#online-station-message")).to_contain_text("selected")
        expect(page.locator("#preset-station-select")).to_have_value(str(saved["id"]))
        assert not writes


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_previous_online_add_does_not_replace_new_search(engine, offline_stream):
    with session("en", engine) as (page, url):
        writes = _open_builder(page, url)
        held: list[Route] = []
        page.route(url + "/api/stations", lambda r: held.append(r) if r.request.method == "POST" else r.continue_())
        page.route(url + "/api/stations/search-online?*", lambda r: r.fulfill(
            json=[{"name": r.request.url.split("=")[-1], "stream_url": STREAM}]))
        search = page.locator("#online-search-form")
        search.locator("input").fill("Yesterday")
        search.locator("button").click()
        with page.expect_request(url + "/api/stations"):
            page.locator("[data-online-station]").first.click()
        search.locator("input").fill("Today")
        search.locator("button").click()
        expect(page.locator("#online-station-results")).to_contain_text("Today")
        with page.expect_response(lambda r: r.url == url + "/api/stations" and r.request.method == "GET"):
            held.pop().continue_()
        expect(page.locator("#preset-station-select")).to_contain_text("Yesterday")
        expect(page.locator("#online-station-message")).to_contain_text("1 station found.")
        assert not writes
