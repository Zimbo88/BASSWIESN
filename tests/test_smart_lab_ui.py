"""Check the real page mount, LAB boundary and read-only source memory."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_radio_tools_change_language_without_contacting_radios(engine):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: requests.append(req.url))
        page.route("**/*", lambda route: route.abort())
        page.set_content("""<html lang="en"><body class="lab-mode">
          <section class="view is-active"><section id="smart-lab"></section></section>
          <script>window.BasswiesnApi = new Proxy({}, {get(){throw Error("unexpected API call")}});</script>
        </body></html>""")
        for script in ("translations", "language-extension", "locale-301", "locale-302", "locale-radio",
                       "smart-announcement", "smart-stereo", "smart-diagnostics", "smart-timeline", "smart-lab"):
            page.add_script_tag(path=f"basswiesn/app/static/js/{script}.js")
        results = page.evaluate("""async () => {
          const i = BasswiesnI18n, panel = document.getElementById("smart-lab"), results = {};
          for (const lang of i.languages) {
            i.setLanguage(lang);
            document.documentElement.lang = lang;
            await Promise.resolve();
            panel.querySelectorAll("details").forEach(section => {
              section.open = true;
              section.dispatchEvent(new Event("toggle"));
            });
            const labels = i.radioLabels[lang];
            const expected = [...labels.slice(0, 8), labels[9], labels[10], labels[12], labels[13],
                              labels[14], labels[16], labels[18], labels[19], labels[17]];
            const actual = [...panel.querySelectorAll(":scope > h3, :scope > details > summary")]
              .map(node => node.textContent);
            for (const id of ["load", "check", "diagnostics-check", "analyze", "announce-ping",
                              "announce-bell", "stereo-play", "announce-check", "announce-preflight", "announce-send"]) {
              actual.push(document.getElementById("smart-" + id)?.textContent);
            }
            actual.push(document.querySelector("#smart-announce-actual > summary")?.textContent);
            results[lang] = {
              expected, actual, hint: document.querySelector("#smart-profile p")?.textContent
            };
          }
          return results;
        }""")
        assert len(results) == 28
        for lang, result in results.items():
            assert result["actual"] == result["expected"], lang
            assert result["hint"] and (lang == "en" or result["hint"] != results["en"]["hint"]), lang
        assert results["en"]["hint"] == "Check setup, clock, mono/stereo and the last selection. This check never starts playback."
        assert results["de"]["hint"].endswith("Hier wird keine Wiedergabe gestartet.")
        assert results["fr"]["hint"].endswith("Ce contrôle ne lance aucune lecture.")
        assert results["ja"]["hint"].endswith("この確認で再生は始まりません。")
        assert not errors and not requests
        browser.close()


@pytest.mark.parametrize("engine,language,width", [("webkit", "de", 430), ("chromium", "fr", 390)])
def test_smart_panels_and_recall(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        requests, errors = [], []

        def intercept(route):
            req = route.request
            if not req.url.startswith(server.url + "/"):
                return route.abort()
            path = req.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                return route.fulfill(json={"devices": [{"name": "Room A", "id": "A"}]})
            if path.startswith("/api/lab/smart/"):
                requests.append((path, req.post_data_json))
            if path == "/api/lab/smart/A/profile":
                return route.fulfill(json={"configuration": "SOUNDTOUCH_CONFIGURED", "mono": "NOT_AVAILABLE",
                    "brightness": 0, "clock_enabled": True, "advertised_returns": ["wifi"],
                    "recall": {"station_id": 7, "name": "Test Station", "revision": "a"*64}})
            if path == "/api/lab/smart/A/recall":
                return route.abort()
            return route.continue_()

        page.route("**/*", intercept)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(server.url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("lab")
        expect(page.locator("#smart-lab details")).to_have_count(5)
        for section in ("messages", "channels", "logs", "samples", "profile"):
            page.locator("#smart-" + section + " > summary").click()
            expect(page.locator("#smart-" + section + " button").first).to_be_visible()
        assert not requests
        page.locator("#smart-diagnostics-xml").fill('<clockDisplay><clockConfig userEnable="true" brightnessLevel="0"/></clockDisplay>')
        page.locator("#smart-diagnostics-check").click()
        expect(page.locator("#smart-diagnostics-result")).to_contain_text("0")
        page.locator("#smart-load").click()
        page.locator("#smart-room").select_option("A")
        page.locator("#smart-check").click()
        expect(page.locator("#smart-profile-result")).to_contain_text("unsichtbar" if language == "de" else "invisible")
        assert len(requests) == 2
        recall = page.locator("#smart-recall")
        expect(recall).to_be_disabled()
        expect(recall).to_have_attribute("aria-describedby", "smart-return-limit")
        expect(recall).to_contain_text("Letzte Auswahl" if language == "de" else "Dernière sélection")
        expect(recall).to_contain_text("Test Station")
        expect(page.locator("#smart-return-limit")).to_contain_text(
            "Zuletzt gehört" if language == "de" else "écoutes récentes")
        expect(page.locator("#smart-ceiling")).to_have_count(0)
        recall.dispatch_event("click")
        assert len(requests) == 2
        assert page.locator("#smart-lab").evaluate("n => n.scrollWidth <= n.clientWidth + 1")
        page.locator("#mobile-pages").select_option("stations")
        expect(page.locator("#smart-lab details")).to_have_count(0)
        assert not errors
        browser.close()
