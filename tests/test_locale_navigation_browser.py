"""Switch the running UI, not just the dictionary or the language at page load."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from basswiesn.app.routers.media import WEB_LANGUAGE_CODES
from test_mobile_release import _LiveServer


pytestmark = [pytest.mark.integration, pytest.mark.browser, pytest.mark.release]


@pytest.mark.parametrize("engine,width", [("chromium", 390), ("webkit", 430)])
def test_language_switch_keeps_page_names_and_mode_controls_in_sync(engine, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        errors, writes = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server.url + "/") else route.abort())
        page.goto(server.url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("system-settings")
        def record(req):
            # The dashboard periodically records its own service reachability;
            # it is not an implicit change of radio or UI preferences.
            if req.method not in {"GET", "HEAD"} and req.url != server.url + "/api/setup/wizard/service-status":
                writes.append(req.url)
        page.on("request", record)
        language = page.locator("#web-language-select")
        expected = page.evaluate("BasswiesnI18n.languages")
        assert len(expected) == 28 and set(expected) == WEB_LANGUAGE_CODES
        submit = page.locator('#system-settings-form button[type="submit"]')
        for code in [key for key in expected if key != "en"] + ["en"]:
            language.select_option(code)
            submit.click()
            expect(page.locator("html")).to_have_attribute("lang", code)
            expect(submit).to_be_enabled()
            mismatches = page.evaluate("""() => {
              const bad = [], i = BasswiesnI18n, nav = i.navigation(i.language());
              const setup = i.setupPresentation();
              const choices = document.getElementById('setup-rebuild-presentation');
              for (const key of ['normal', 'patched', 'original']) {
                const item = choices.querySelector('option[value="' + key + '"]');
                const modeKey = 'mode' + key[0].toUpperCase() + key.slice(1);
                if (item?.textContent !== setup[modeKey] || item.disabled !== (key !== 'normal')) bad.push([key, item?.textContent]);
              }
              if (choices.value !== 'normal' || document.getElementById('setup-mode-hint').textContent !== setup.pick)
                bad.push(['setup', choices.value]);
              const help = document.getElementById('setup-patch-help');
              if (help.querySelector('summary').textContent !== setup.details) bad.push(['setup-help', 'summary']);
              for (const key of ['normalHelp', 'patchHelp', 'availabilityHelp', 'restoreHelp']) {
                if (help.querySelector('[data-setup-help="' + key + '"]')?.textContent !== setup[key])
                  bad.push(['setup-help', key]);
              }
              for (const entry of document.querySelectorAll('#mobile-pages option[value]:not([value=""])')) {
                if (entry.value === 'dashboard') continue; // Introductory headline, not a menu label.
                const title = document.querySelector('#view-' + entry.value + ' .page-head h2');
                if (title?.textContent.trim() !== entry.text) bad.push([entry.value, entry.text, title?.textContent]);
              }
              for (const id of ['ui-mode-setting', 'ui-mode-switch']) {
                const control = document.getElementById(id);
                if (control.getAttribute('aria-label') !== nav.mode ||
                    control.closest('label').firstChild.textContent.trim() !== nav.mode) bad.push([id, nav.mode]);
              }
              if (document.documentElement.scrollWidth > innerWidth) bad.push(['overflow']);
              return bad;
            }""")
            assert not mismatches, (code, mismatches)
        assert writes == [server.url + "/api/system/settings"] * 28
        assert not errors
        browser.close()
