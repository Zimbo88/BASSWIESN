"""Configuration hints are not failed commands or blanket hardware guarantees."""

import pytest
from playwright.sync_api import expect

from browser_dashboard import open_dashboard
from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("language,engine", [("en", "webkit"), ("de", "chromium"), ("fr", "chromium")])
def test_host_guidance_stays_in_context_until_a_successful_refresh(language, engine):
    with session(language, engine) as (page, url):
        server = {"host_safe": False, "recommended_host": "", "host_warning": "backend fallback"}
        page.route(url + "/api/setup/wizard/server-info", lambda r: r.fulfill(json=server))
        open_dashboard(page, url, mode="standard")
        note = page.locator("#view-dashboard [data-host-guidance]")
        hint = page.evaluate("BasswiesnI18n.formHints().lanAddress")
        expect(page.locator("#app-toast")).to_be_hidden()
        expect(note).to_be_visible()
        expect(note).to_have_text(hint)
        assert note.evaluate("el => getComputedStyle(el).position") in ("relative", "static")
        page.locator("#mobile-pages").select_option("setup")
        setup = page.locator("#view-setup [data-host-guidance]")
        expect(setup).to_be_visible()
        expect(setup).to_have_text(hint)
        page.locator("#mobile-pages").select_option("controls")
        expect(setup).to_be_hidden()
        expect(note).to_be_hidden()
        expect(page.locator("#app-toast")).to_be_hidden()
        server.update(host_safe=True, recommended_host="192.168.50.198", host_warning=None)
        page.evaluate("detectSetupWizardServer()")
        page.locator("#mobile-pages").select_option("setup")
        expect(page.locator("#view-setup")).to_be_visible()
        expect(setup).to_be_hidden()
        expect(page.locator("#server-identity")).to_contain_text(server["recommended_host"])


def test_unavailable_hint_is_not_an_instruction_to_reconfigure():
    with session("de", "chromium") as (page, url):
        page.route(url + "/api/setup/wizard/server-info", lambda r: r.fulfill(status=503, json={}))
        open_dashboard(page, url, mode="standard")
        expect(page.locator("#server-identity")).to_contain_text("nicht bestätigt")
        note = page.locator("#view-dashboard [data-host-guidance]")
        expect(note).to_be_visible()
        expect(note).not_to_contain_text(page.evaluate("BasswiesnI18n.formHints().lanAddress"))


def test_late_server_hint_cannot_replace_the_newer_host():
    with session("de", "chromium") as (page, url):
        open_dashboard(page, url, mode="standard")
        pending = []
        endpoint = url + "/api/setup/wizard/server-info"

        def delayed(route):
            if not pending:
                pending.append(route)
                return
            route.fulfill(json={"host_safe": True, "recommended_host": "192.168.50.199"})

        page.route(endpoint, delayed)
        with page.expect_request(endpoint):
            page.evaluate("() => {window.olderHint = detectSetupWizardServer()}")
        page.evaluate("detectSetupWizardServer()")
        pending[0].fulfill(json={"host_safe": False, "recommended_host": ""})
        page.evaluate("window.olderHint")
        expect(page.locator("#server-identity")).to_contain_text("192.168.50.199")
        expect(page.locator("#view-dashboard [data-host-guidance]")).to_be_hidden()


def test_invalidated_address_drops_old_service_links_and_recovers():
    with session("de", "chromium") as (page, url):

        def healthy(host):
            return {
                "host_safe": True,
                "recommended_host": host,
                "cloud_base_url": f"http://{host}:1516",
                "debug_base_url": f"http://{host}:1517",
            }

        server = healthy("192.168.50.198")
        page.route(url + "/api/setup/wizard/server-info", lambda r: r.fulfill(json=server))
        open_dashboard(page, url, mode="standard")
        cloud = page.locator('[data-service-link="cloud"]')
        debug = page.locator('[data-service-link="debug"]')
        expect(cloud).to_have_attribute("href", server["cloud_base_url"] + "/about")
        server = {
            "host_safe": False,
            "recommended_host": "192.168.50.198",
            "cloud_base_url": "",
            "debug_base_url": "",
        }
        page.evaluate("detectSetupWizardServer()")
        expect(page.locator("#server-identity")).not_to_contain_text("192.168.50.198")
        assert cloud.get_attribute("href") is None and debug.get_attribute("href") is None
        server = healthy("192.168.50.199")
        page.evaluate("detectSetupWizardServer()")
        expect(cloud).to_have_attribute("href", server["cloud_base_url"] + "/about")
        expect(debug).to_have_attribute("href", server["debug_base_url"] + "/")


def test_saving_lan_host_rechecks_hint_without_reloading_other_forms():
    with session("de", "chromium") as (page, url):
        state = {"host_safe": False, "recommended_host": ""}
        page.route(url + "/api/setup/wizard/server-info", lambda r: r.fulfill(json=state))
        open_dashboard(page, url, mode="standard")
        expect(page.locator("#view-dashboard [data-host-guidance]")).to_be_visible()
        page.locator("#mobile-pages").select_option("system-settings")
        state.update(
            host_safe=True, recommended_host="192.168.50.199", cloud_base_url="http://192.168.50.199:1516"
        )
        page.locator("#system-lan-host").fill(state["recommended_host"])
        save = page.locator("#system-settings-form button[type=submit]")
        save.click()
        expect(save).to_be_enabled()
        expect(page.locator("#system-settings-output")).to_contain_text("gespeichert")
        expect(page.locator("#server-identity")).to_contain_text(state["recommended_host"])
        page.locator("#mobile-pages").select_option("dashboard")
        expect(page.locator("#view-dashboard")).to_be_visible()
        expect(page.locator("#view-dashboard [data-host-guidance]")).to_be_hidden()
