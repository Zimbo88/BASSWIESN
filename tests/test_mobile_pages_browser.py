"""The system picker must expose exactly the active mode's navigation."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser, pytest.mark.release]


@pytest.mark.parametrize("engine,width", [("webkit", 430), ("chromium", 390)])
def test_empty_dashboard_leads_to_setup_and_the_brand_returns_home(engine, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "easy", "web_language": "fr", "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        calls = []
        page.on("request", lambda r: calls.append(r.url))
        pending = []
        page.route("**/api/stations", lambda route: pending.append(route))
        with page.expect_request(server.url + "/api/stations"):
            page.goto(server.url, wait_until="domcontentloaded")
        hero = page.locator("#dashboard-rooms .room-hero")
        expect(hero).to_contain_text("Aucune radio enregistrée")
        # A slow settings/stats render must not detach the setup target during a tap.
        setup = hero.locator("button").element_handle()
        pending.pop().fulfill(json=[])
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        assert setup.evaluate("button => button.isConnected")
        hero.locator("button").click()
        expect(page.locator("#view-setup")).to_be_visible()
        expect(page.locator("#setup-rebuild-discover")).to_be_visible()
        page.locator(".brand button").click()
        expect(hero).to_be_visible()
        expect(page.locator("#dashboard-rooms .page-help-button")).to_have_count(1)
        assert not any("/scan" in path or "/discover" in path or "live=true" in path for path in calls)
        browser.close()


def test_page_change_keeps_whole_tabs_and_separates_header_controls():
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "standard", "web_language": "de", "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(server.url, wait_until="networkidle")
        expect(page.locator("body.standard-mode .brand button")).to_be_visible()
        assert page.evaluate("""() => {
          const controls = [...document.querySelectorAll('.brand button, .top-clock, .topbar .ui-mode-switch')];
          return controls.length === 4 && controls.every((node, i) =>
            !i || node.getBoundingClientRect().left >= controls[i - 1].getBoundingClientRect().right);
        }""")
        page.set_viewport_size({"width": 390, "height": 844})
        for view in ("controls", "setup", "about", "dashboard"):
            page.locator("#mobile-pages").select_option(view)
            expect(page.locator("#view-" + view)).to_be_visible()
            page.wait_for_function("""view => {
              const strip = document.querySelector('.topnav').getBoundingClientRect();
              const current = document.querySelector('.topnav > [aria-current=page]');
              return current?.dataset.view === view && [...document.querySelectorAll('.topnav > *')].every(tab => {
                const box = tab.getBoundingClientRect();
                if (!box.width) return true;
                if (tab !== current && (box.right <= strip.left + 1 || box.left >= strip.right - 1)) return true;
                return box.left >= strip.left - 1 && box.right <= strip.right + 1;
              });
            }""", arg=view, timeout=2500)
        browser.close()


@pytest.mark.parametrize("engine,width,lang", [("webkit", 430, "de"), ("chromium", 320, "en")])
def test_picker_reaches_far_end_and_follows_mode_changes(engine, width, lang):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "easy", "web_language": lang, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(server.url, wait_until="networkidle")
        picker = page.locator("#mobile-pages")
        expect(picker).to_be_visible()
        assert picker.bounding_box()["height"] >= 44
        expect(picker.locator('[value="lab"]')).to_have_count(0)
        expect(picker.locator('[value="backup"]')).to_have_count(0)
        for mode, target in [("easy", "about"), ("standard", "backup"), ("lab", "lab"), ("standard", "system-settings")]:
            page.locator("#ui-mode-switch").select_option(mode)
            page.wait_for_function("mode => document.body.classList.contains(mode + '-mode')", arg=mode)
            expect(picker.locator('[value="lab"]')).to_have_count(int(mode == "lab"))
            assert page.locator(".topnav").bounding_box()["height"] < 75
            picker.select_option(target)
            expect(page.locator("#view-" + target)).to_be_visible()
            expect(picker).to_have_value("")
            expect(picker).to_be_in_viewport()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if mode != "easy":
                # WebKit can retain the previous mode's child styles once
                # the More popover has actually been opened and dismissed.
                page.locator(".advanced-nav > summary").click()
                expect(page.locator('.advanced-nav [data-view="backup"]')).to_be_visible()
                page.keyboard.press("Escape")
                expect(page.locator('.advanced-nav [data-view="backup"]')).to_be_hidden()
        assert not errors
        browser.close()


@pytest.mark.parametrize("engine,scenario", [
    ("chromium", "arrows"), ("chromium", "larger-text"),
    ("chromium", "long-tab"), ("webkit", "long-tab"),
    ("chromium", "more"), ("webkit", "more"),
])
def test_narrow_navigation_with_keyboard_and_reading_preferences(engine, scenario):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "standard", "web_language": "de", "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(server.url, wait_until="networkidle")
        picker = page.locator("#mobile-pages")
        # Under load the saved mode and localized labels can arrive after
        # networkidle. Exercise the interactive picker, not the initial HTML.
        expect(page.locator("body.standard-mode #mobile-pages")).to_be_visible()
        expect(picker.locator('[value="backup"]')).to_have_text("Sicherung")
        if scenario == "arrows":
            picker.focus()
            page.keyboard.press("ArrowDown")
            page.keyboard.press("ArrowDown")
            expect(page.locator("#view-devices")).to_be_visible(timeout=2000)
            expect(picker).to_be_focused()
            expect(page.locator('.topnav [aria-current="page"]')).to_have_attribute("data-view", "devices")
            page.keyboard.press("Tab")
            expect(picker).to_have_value("")
        elif scenario == "long-tab":
            page.set_viewport_size({"width": 320, "height": 568})
            page.locator(".reading-preferences summary").click()
            page.locator("#reading-size").select_option("largest")
            page.locator(".reading-preferences summary").click()
            for width in (320, 568, 320):
                page.set_viewport_size({"width": width, "height": 568})
                for view in ("controls", "device-settings", "schedules", "about"):
                    picker.select_option(view)
                    page.wait_for_function("""view => {
                        const strip = document.querySelector('.topnav').getBoundingClientRect();
                        const tab = document.querySelector('.topnav > [aria-current=page]');
                        const box = tab?.getBoundingClientRect();
                        return tab?.dataset.view === view && box.left >= strip.left - 1 &&
                            box.right <= strip.right + 1 && tab.scrollWidth <= tab.clientWidth + 1 &&
                            tab.scrollHeight <= tab.clientHeight + 1 && document.documentElement.scrollWidth <= innerWidth;
                    }""", arg=view, timeout=2500)
        elif scenario == "larger-text":
            page.locator(".reading-preferences summary").click()
            page.locator("#reading-size").select_option("largest")
            # A reading change does not dispatch a window resize. The next
            # tab must start outside the strip, not be partially visible.
            page.wait_for_function("""() => {
                if (document.documentElement.dataset.textSize !== 'largest') return false;
                const strip = document.querySelector('.topnav').getBoundingClientRect();
                return [...document.querySelectorAll('.topnav > button')].every(button => {
                    const box = button.getBoundingClientRect();
                    return box.right <= strip.right + 1 || box.left >= strip.right - 1;
                });
            }""", timeout=2000)
        else:
            page.locator(".advanced-nav summary").focus()
            page.keyboard.press("Enter")
            # Standard exposes the music library before Backup, but never
            # the LAB-only display editor that precedes both in the DOM.
            expect(page.locator('.advanced-nav [data-view="display"]')).to_be_hidden()
            expect(page.locator('.advanced-nav [data-view="media"]')).to_be_visible()
            expect(page.locator('.advanced-nav [data-view="backup"]')).to_be_visible()
            page.keyboard.press("Tab")
            expect(page.locator('.advanced-nav [data-view="media"]')).to_be_focused()
            page.keyboard.press("Tab")
            expect(page.locator('.advanced-nav [data-view="backup"]')).to_be_focused()
            page.keyboard.press("Enter")
            expect(page.locator("#view-backup .page-head h2")).to_be_focused(timeout=2000)
            expect(page.locator('.topnav [aria-current="page"]')).to_have_attribute("data-view", "backup")
        browser.close()
