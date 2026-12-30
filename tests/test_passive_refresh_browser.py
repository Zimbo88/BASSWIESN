"""Paused browser clocks and delayed reads against two virtual radios."""

from datetime import UTC, datetime, timedelta

import httpx
from playwright.sync_api import expect, sync_playwright
import pytest

from basswiesn.app.main import create_web_app
from browser_dashboard import open_dashboard
from test_lab_workbench_browser import seed
from test_mobile_release import _LiveServer


pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.fixture(params=[("chromium", 1440), ("webkit", 390)], ids=["laptop", "phone"])
def dashboard(request):
    seed()
    engine, width = request.param
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "lab", "web_language": "en",
            "first_run_warning_required": "false", "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 900}, has_touch=width < 500,
                                is_mobile=width < 500)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(server.url + "/") else route.abort())
        # Return simulated listener observations. A held transport deliberately
        # ignores cancellation: neither its body nor its error may win later.
        page.add_init_script("""{
            const original = window.fetch;
            const health = "/api/system/service-health", preview = "/api/system/service-preview";
            window.listener = {online: false, reads: 0, reports: [], previews: 0, writes: []};
            window.fetch = async (input, options) => {
                const path = new URL(input, location.href).pathname;
                if (path === health || path === preview) {
                    if (path === health) listener.reads++;
                    else listener.previews++;
                    const online = listener.online;
                    if (listener.hold === path) {
                        listener.hold = null;
                        listener.signal = options.signal;
                        await new Promise(resolve => listener.resume = resolve);
                    }
                    return new Response(JSON.stringify(path === health
                        ? {cloud: {online}, debug: {online}, session_preview: true}
                        : {registry: {bmx_services: []}, requests: []}));
                }
                if (path === "/api/setup/wizard/service-status") {
                    listener.reports.push(JSON.parse(options.body).service);
                    return new Response("{}");
                }
                if (options?.method && options.method !== "GET") listener.writes.push(path);
                return original(input, options);
            };
        }""")
        start = datetime.now(UTC)
        page.clock.install(time=start)
        page.clock.pause_at(start + timedelta(minutes=1))
        try:
            open_dashboard(page, server.url, mode="lab")
            yield page
            assert not errors
        finally:
            browser.close()


def visibility(page, *, hidden):
    page.evaluate("""hidden => {
        Object.defineProperty(document, 'hidden', {configurable: true, value: hidden});
        document.dispatchEvent(new Event('visibilitychange'));
    }""", hidden)


def test_periodic_listener_updates_are_read_only(dashboard):
    page = dashboard
    assert sorted(page.evaluate("listener.reports")) == ["cloud", "debug"]
    page.evaluate("listener.online = true")
    page.clock.fast_forward(30_000)
    expect(page.locator("#cloud-summary")).to_have_text("Online")
    expect(page.locator("#request-count")).to_have_text("0")
    assert sorted(page.evaluate("listener.reports")) == ["cloud", "debug"]
    # A user request need not wait for a stalled passive observation.
    page.evaluate("Object.assign(listener, {online: false, hold: '/api/system/service-health'})")
    page.clock.fast_forward(30_000)
    page.evaluate("() => { listener.online = true; window.requested = refreshServiceStatus(); }")
    expect(page.locator("#cloud-state")).not_to_have_attribute("aria-busy", "true")
    page.evaluate("listener.resume()")
    assert page.evaluate("requested") is True
    expect(page.locator("#cloud-summary")).to_have_text("Online")
    assert sorted(page.evaluate("listener.reports")) == ["cloud", "cloud", "debug", "debug"]
    assert page.evaluate("listener.writes") == []


def test_background_discards_late_observation_and_releases_next_tick(dashboard):
    page = dashboard
    page.evaluate("Object.assign(listener, {online: true, hold: '/api/system/service-health'})")
    page.clock.fast_forward(30_000)
    expect(page.locator("#cloud-state")).to_have_attribute("aria-busy", "true")
    visibility(page, hidden=True)
    page.clock.fast_forward(90_000)
    assert page.evaluate("listener.reads") == 2
    visibility(page, hidden=False)
    page.evaluate("listener.online = false")
    page.clock.fast_forward(30_000)
    page.evaluate("listener.resume()")
    expect(page.locator("#cloud-state")).not_to_have_attribute("aria-busy", "true")
    assert page.evaluate("listener.signal.aborted")
    assert page.evaluate("listener.reads") == 3
    expect(page.locator("#cloud-summary")).to_have_text("Offline")
    assert page.evaluate("listener.previews") == 0
    assert sorted(page.evaluate("listener.reports")) == ["cloud", "debug"]


def test_stalled_listener_releases_before_next_poll(dashboard):
    page = dashboard
    page.evaluate("Object.assign(listener, {online: true, hold: '/api/system/service-health'})")
    page.clock.fast_forward(30_000)
    page.clock.fast_forward(29_000)
    expect(page.locator("#cloud-summary")).to_have_text("Unknown")
    assert page.evaluate("listener.reads") == 2  # no immediate retry
    page.evaluate("listener.online = false")
    page.clock.fast_forward(1000)
    page.evaluate("listener.resume()")
    expect(page.locator("#cloud-summary")).to_have_text("Offline")
    assert page.evaluate("listener.reads") == 3
    assert page.evaluate("listener.previews") == 0
    # A stalled preview, on the other hand, is not a failed listener.
    page.evaluate("Object.assign(listener, {online: true, hold: '/api/system/service-preview'})")
    page.clock.fast_forward(30_000)
    expect(page.locator("#cloud-summary")).to_have_text("Online")
    page.clock.fast_forward(29_000)
    expect(page.locator("#cloud-state")).not_to_have_attribute("aria-busy", "true")
    page.evaluate("listener.resume()")
    expect(page.locator("#cloud-summary")).to_have_text("Online")
    expect(page.locator("#request-count")).to_have_text("–")


@pytest.fixture
def auto_read(dashboard):
    page = dashboard
    page.locator(".advanced-nav summary").click()
    page.locator('[data-view="lab"]').click()
    panel = page.locator("#lab-workbench")
    panel.locator('[data-workbench="load"]').click()
    expect(panel.locator("#workbench-recents")).to_contain_text("Example Station")
    panel.locator("#workbench-auto").check()
    # Let the server read both documents, then deliver the first overview
    # only when the user has changed selection or started typing.
    page.evaluate("""() => {
        const api = window.BasswiesnApi, read = api.getJson;
        window.cache = {paths: []};
        const gate = new Promise((resolve, reject) => {
            cache.resume = resolve;
            cache.fail = () => reject(new Error("offline"));
        });
        const pair = [];
        api.getJson = async (path, options) => {
            const result = read(path, options);
            if (!path.startsWith("/api/lab/workbench/devices/")) return result;
            cache.paths.push(path);
            pair.push(result);
            if (pair.length === 2) cache.observed = Promise.all(pair);
            if (pair.length === 1) {
                await gate;
                const overview = await result;
                if (cache.incomplete) return {timeline: overview.timeline};
                overview.recent.items[0].name = "Delayed observation";
            }
            if (pair.length === 3 && path.includes("/LAB-BROWSER/overview")) {
                (await result).recent.items[0].name = "Current observation";
            }
            return result;
        };
    }""")
    page.clock.fast_forward(10_000)
    assert page.evaluate("cache.paths") == [
        "/api/lab/workbench/devices/LAB-BROWSER/overview?hours=24",
        "/api/lab/workbench/devices/LAB-BROWSER/snapshots",
    ]
    page.evaluate("cache.observed.then(() => true)")
    return page


def test_auto_read_yields_to_new_room(auto_read):
    page = auto_read
    radio = page.locator("#workbench-device")
    radio.select_option("OTHER")
    expect(radio).to_be_enabled()
    expect(page.locator("#workbench-recents")).to_be_visible()
    page.evaluate("cache.resume()")
    expect(radio).to_have_value("OTHER")
    expect(page.locator("#workbench-recents")).not_to_contain_text("Example Station")
    expect(page.locator("#workbench-recents")).not_to_contain_text("Delayed observation")
    assert page.evaluate("cache.paths.slice(2)") == [
        "/api/lab/workbench/devices/OTHER/overview?hours=24",
        "/api/lab/workbench/devices/OTHER/snapshots",
    ]


def test_auto_read_preserves_typing_and_selection(auto_read):
    page = auto_read
    page.locator("#workbench-snapshots summary").click()
    draft = page.locator("#workbench-label")
    draft.fill("A: Küche & Büro")
    draft.evaluate("el => el.setSelectionRange(3, 8)")
    page.evaluate("cache.resume()")
    expect(draft).to_be_focused()
    page.keyboard.insert_text("Wiese")
    expect(draft).to_have_value("A: Wiese & Büro")
    expect(page.locator("#workbench-recents")).to_contain_text("Example Station")
    switch = page.locator("#ui-mode-switch")
    switch.select_option("standard")
    expect(page.locator("body")).to_contain_class("standard-mode")
    switch.select_option("lab")
    expect(page.locator("body")).to_contain_class("lab-mode")
    page.locator(".advanced-nav summary").click()
    page.locator('[data-view="lab"]').click()
    expect(draft).to_be_visible()
    expect(draft).to_have_value("A: Wiese & Büro")
    expect(page.locator("#workbench-auto")).not_to_be_checked()
    assert page.evaluate("listener.writes") == ["/api/system/settings"] * 2


@pytest.mark.parametrize("scope", ["tab", "view"])
def test_background_error_cannot_disable_current_auto_refresh(auto_read, scope):
    page = auto_read
    if scope == "tab":
        visibility(page, hidden=True)
    else:
        page.locator('.topnav [data-view="dashboard"]').click()
    page.clock.fast_forward(60_000)
    assert page.evaluate("cache.paths.length") == 2
    if scope == "tab":
        visibility(page, hidden=False)
    else:
        page.locator(".advanced-nav summary").click()
        page.locator('[data-view="lab"]').click()
    page.evaluate("cache.fail()")
    expect(page.locator("#workbench-auto")).to_be_checked()
    page.clock.fast_forward(10_000)
    assert page.evaluate("cache.paths.length") == 4
    expect(page.locator("#workbench-recents")).to_contain_text("Current observation")
    assert page.evaluate("listener.writes") == []


@pytest.mark.parametrize("failure", ["incomplete", "stalled"])
def test_unavailable_cache_stops_polling_and_keeps_last_render(auto_read, failure):
    page = auto_read
    if failure == "incomplete":
        page.evaluate("cache.incomplete = true; cache.resume()")
    else:
        page.clock.fast_forward(30_000)
        page.evaluate("cache.resume()")
    expect(page.locator("#workbench-auto")).not_to_be_checked()
    expect(page.locator("#workbench-recents")).to_contain_text("Example Station")
    page.clock.fast_forward(60_000)
    assert page.evaluate("cache.paths.length") == 2
    assert page.evaluate("listener.writes") == []


def test_settings_draft_survives_late_refresh_and_mode_change(dashboard):
    page = dashboard
    page.locator('.topnav [data-view="system-settings"]').click()
    form = page.locator("#system-settings-form")
    volume = form.locator("#safe-startup-volume")
    hints = form.locator("#guided-hints")
    language = form.locator("#web-language-select")
    ids = form.locator("#protected-device-ids")
    zone = form.locator("#system-timezone-select")
    path = page.url.rstrip("/") + "/api/system/settings"
    # A second tab changed one unrelated setting; still display its fresh value.
    elsewhere = page.request.post(path, data={"default_timezone": "Europe/London"})
    assert elsewhere.ok
    held = []
    page.route(path, lambda route: held.append(route), times=1)
    with page.expect_request(path):
        page.evaluate("() => {window.updating = loadAll()}")
    volume.fill("0")
    hints.uncheck()
    language.select_option("fr")
    ids.fill("AABBCC112233")
    ids.evaluate("el => el.setSelectionRange(6, 12)")
    held.pop().fulfill(json=elsewhere.json())
    page.evaluate("updating")
    expect(zone).to_have_value("Europe/London")
    expect(ids).to_be_focused()
    page.keyboard.insert_text("334455")
    expect(ids).to_have_value("AABBCC334455")
    assert page.evaluate("listener.writes") == []
    switch = page.locator("#ui-mode-switch")
    switch.select_option("standard")
    expect(page.locator("body")).to_contain_class("standard-mode")
    expect(volume).to_have_value("0")
    expect(hints).not_to_be_checked()
    expect(ids).to_have_value("AABBCC334455")
    expect(language).to_have_value("fr")
    expect(form.locator("#ui-mode-setting")).to_have_value("standard")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url == path) as saved:
        form.locator('button[type="submit"]').click()
    assert saved.value.ok
    assert saved.value.request.post_data_json == {
        "guided_hints": "false", "safe_startup_volume": "0",
        "protected_device_ids": "AABBCC334455", "web_language": "fr",
    }
    expect(page.locator("html")).to_have_attribute("lang", "fr")
