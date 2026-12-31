"""Use real dialog controls with large text and no physical devices."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from playwright.sync_api import expect

from browser_dashboard import open_dashboard
from test_ui_consistency_browser import session


pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.fixture(params=[
    ("chromium", "de", 320, 568, 22),
    ("webkit", "fi", 393, 852, 22),
    ("webkit", "fr", 430, 932, 32),
    ("chromium", "de", 568, 320, 32),
    ("webkit", "de", 568, 320, 32),
])
def mobile(request):
    engine, lang, width, height, size = request.param
    with session(lang, engine, width) as (page, url):
        page.set_viewport_size({"width": width, "height": height})
        page.add_init_script("""localStorage.setItem("basswiesn.reading",
            JSON.stringify({size:"largest",contrast:false}))""")
        httpx.post(url + "/api/system/settings", trust_env=False, json={
            "first_run_warning_required": "true", "show_startup_warning": "true",
        }).raise_for_status()
        page.route(url + "/api/system/warnings/ack", lambda r: r.fulfill(status=503, json={"detail": "test"}))
        open_dashboard(page, url, mode="standard")
        if size == 32:
            page.add_style_tag(content=":root[data-text-size] {font-size: 200% !important}")
        expect(page.locator("html")).to_have_css("font-size", f"{size}px")
        yield page


def uncovered(element):
    return element.evaluate("""el => {
        const box = el.getBoundingClientRect();
        const center = document.elementFromPoint(box.x + box.width/2, box.y + box.height/2);
        return el.contains(center);
    }""")


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_short_landscape_can_close_reading_settings_with_large_text(engine, tmp_path):
    with session("de", engine, 932) as (page, url):
        page.set_viewport_size({"width": 932, "height": 430})
        open_dashboard(page, url, mode="standard")
        summary = page.locator(".reading-preferences summary")
        summary.click()
        page.locator("#reading-size").select_option("largest")
        expect(page.locator("html")).to_have_attribute("data-text-size", "largest")
        summary.evaluate("el => el.scrollIntoView({block: 'center'})")
        page.screenshot(path=tmp_path / "reading-landscape.png")
        assert uncovered(summary)
        summary.click()
        expect(page.locator(".reading-preferences")).not_to_have_attribute("open", "")
        page.locator('.topnav > .nav-button[data-view="controls"]').click()
        expect(page.locator("#view-controls")).to_be_visible()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_mobile_submenu_label_remains_visible_after_native_picker(engine):
    # At these widths the next Korean tab is within the browser's snap
    # distance. The selected submenu used to be visible only as a chevron.
    with session("ko", engine, 430) as (page, url):
        open_dashboard(page, url, mode="standard")
        page.locator(".reading-preferences summary").click()
        page.locator("#reading-size").select_option("largest")
        page.locator(".reading-preferences summary").click()
        picker = page.locator("#mobile-pages")
        for width in (430, 480):
            page.set_viewport_size({"width": width, "height": 932})
            for origin in ("health", "system-settings"):
                picker.select_option(origin)
                expect(page.locator("#view-" + origin)).to_be_visible()
                picker.select_option("backup")
                expect(page.locator("#view-backup")).to_be_visible()
                menu = page.locator(".topnav > .advanced-nav > summary")
                expect(menu).to_be_in_viewport(ratio=0.98)
                assert uncovered(menu)


def test_warning_recovery(mobile, tmp_path):
    page = mobile
    box = page.locator("#first-run-warning")
    expect(page.locator("#first-run-warning-title")).to_be_focused()
    page.screenshot(path=tmp_path / "start.png")
    page.locator("#first-run-warning-read").check()
    never = page.locator("#first-run-warning-never")
    never.check()
    ack = page.locator("#first-run-warning-ack")
    ack.click()
    expect(never).to_be_focused()
    error = box.get_by_role("alert")
    page.screenshot(path=tmp_path / "failed.png")
    expect(error).to_be_in_viewport(ratio=0.99)
    expect(never).to_be_in_viewport(ratio=0.99)
    if page.viewport_size["height"] >= 568:
        expect(ack).to_be_in_viewport(ratio=0.99)
    never.uncheck()
    ack.click()
    expect(box).to_be_hidden()


def test_help_navigation(mobile, tmp_path):
    check_help_navigation(mobile, tmp_path)


@pytest.mark.parametrize("mobile", [("chromium", "de", 320, 568, 22)], indirect=True)
def test_help_navigation_with_wide_text(mobile, tmp_path):
    # Reproduce the extra heading line seen with wider system fonts without
    # depending on which typefaces are installed on the test machine.
    mobile.add_style_tag(content=".guide-dialog {letter-spacing: .12em; word-spacing: .16em}")
    check_help_navigation(mobile, tmp_path)


def check_help_navigation(page, tmp_path):
    page.locator("#first-run-warning-read").check()
    page.locator("#first-run-warning-ack").click()
    page.locator("#mobile-pages").select_option("controls")
    opener = page.locator('[data-guide-page="controls"]')
    opener.scroll_into_view_if_needed()
    page.screenshot(path=tmp_path / "controls.png")
    assert uncovered(opener)
    opener.tap()
    dialog = page.locator("#page-help")
    expect(dialog).to_be_visible()
    page.screenshot(path=tmp_path / "help.png")
    launch = dialog.locator(".guide-body > button")
    launch.scroll_into_view_if_needed()
    page.screenshot(path=tmp_path / "tutorial.png")
    assert uncovered(launch)
    launch.tap()
    step = dialog.locator(".guide-step")
    expect(step).to_be_focused()
    page.screenshot(path=tmp_path / "step.png")
    title = dialog.locator("#guide-step-title")
    assert uncovered(title)
    dialog.locator(".guide-controls button").last.tap()
    expect(title).to_contain_text("2 / 3")
    expect(step).to_be_focused()
    assert uncovered(title)
    dialog.locator(".guide-controls button").first.tap()
    expect(title).to_contain_text("1 / 3")
    dialog.locator("#page-help-close").tap()
    expect(opener).to_be_focused()
    opener.tap()
    page.keyboard.press("Escape")
    expect(opener).to_be_focused()


def test_cancel_on_simulated_setup(mobile, tmp_path):
    page = mobile
    page.locator("#first-run-warning-read").check()
    page.locator("#first-run-warning-ack").click()
    # Keep the synthetic job's next poll from racing its cancellation.
    start = datetime.now(UTC)
    page.clock.install(time=start)
    page.clock.pause_at(start + timedelta(minutes=1))
    job = {
        "job_id": "example", "status": "running", "plan": {"dry_run": False},
        "selected_device_ids": ["ROOM"], "devices": [{"device_id": "ROOM", "state": "RUNNING"}],
    }
    writes = []

    def fake_job(route):
        if route.request.method == "GET":
            return route.fulfill(json=job)
        writes.append(route.request.url.split("/jobs/")[-1])
        route.fulfill(status=503, json={"detail": "Unavailable"})

    page.route("**/api/setup/rebuild/jobs/**", fake_job)
    page.evaluate("loadAll()")
    page.locator("#mobile-pages").select_option("setup")
    cancel = page.locator("#setup-rebuild-cancel")
    expect(cancel).to_be_enabled()
    cancel.scroll_into_view_if_needed()
    page.screenshot(path=tmp_path / "cancel.png")
    assert uncovered(cancel)
    cancel.tap()
    error = page.locator("#app-toast.error")
    expect(error).to_be_visible()
    page.screenshot(path=tmp_path / "cancel-error.png")
    assert writes == ["example/cancel"]
    expect(error).to_be_in_viewport(ratio=0.99)
    if page.viewport_size["height"] == 320:
        page.clock.fast_forward(6000)
        expect(error).to_be_visible()
        message = error.locator("div")
        expect(message).to_contain_text("Abbruch nicht bestätigt")
        expect(message).to_contain_text("/api/setup/rebuild/jobs/example/cancel")
        expect(message).to_contain_text("Schreibbefehle nicht blind wiederholen")
        assert message.evaluate("el => el.scrollTop === 0 && el.scrollHeight > el.clientHeight")
        assert uncovered(message)
        message.focus()
        page.keyboard.press("End")
        page.wait_for_function("""() => {
            const el = document.querySelector('#app-toast > div');
            return el.scrollTop + el.clientHeight >= el.scrollHeight - 1;
        }""")
        page.screenshot(path=tmp_path / "cancel-details.png")
        close = error.get_by_role("button", name="Schließen")
        assert uncovered(close)
        close.tap()
        expect(error).to_be_hidden()
    else:
        expect(error).to_have_css("pointer-events", "none")
        page.clock.fast_forward(6000)
        expect(error).to_be_hidden()
