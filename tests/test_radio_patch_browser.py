"""The real patch selector only saves plans; all browser traffic is mocked."""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
import pytest

pytestmark = [pytest.mark.browser, pytest.mark.integration]
SCRIPT = Path(__file__).parents[1] / "basswiesn/app/static/js/radio-patches.js"


@pytest.mark.parametrize("language,width", [("de", 390), ("en", 1440)])
def test_lab_plan_rechecks_portable_and_profile_on_reload_without_saving(language, width):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 852})
        page.set_content(f'<html lang="{language}"><body class="lab-mode"><section id="radio-patches"></section></body></html>')
        page.evaluate("""() => {
          window.reads = [];
          window.radio = {device_id:"A", name:"Room", model:"SoundTouch Portable",
            presentation_supported:true, battery_supported:true};
          window.fetch = async (url, opts) => {
            window.reads.push([url, opts.method || "GET"]);
            if (url.endsWith("/selection")) return Response.json({
              device_id:"A", display:"keep", bootlogo:"keep", battery:"keep", battery_kind:"unknown",
              revision:"review", installed:false, radio_contacted:false
            });
            return Response.json({devices:[window.radio]});
          };
        }""")
        page.add_script_tag(path=str(SCRIPT))
        open_plan = page.locator("#patch-open")
        battery = page.locator("#patch-battery")
        display = page.locator("#patch-display")
        open_plan.click()
        expect(battery).to_be_enabled()
        battery.select_option("enable")
        expect(page.locator("#patch-save")).to_be_disabled()
        page.locator("#patch-battery_kind").select_option("compatible_replacement")
        expect(page.locator("#patch-save")).to_be_enabled()
        # A stale yes flag is not an authoritative model or verified display profile.
        page.evaluate("window.radio.model = 'SoundTouch 30'")
        open_plan.click()
        expect(open_plan).to_be_enabled()
        expect(display).to_be_enabled()
        expect(battery).to_be_disabled(timeout=1500)
        expect(battery).to_have_value("keep")
        page.evaluate("window.radio.model = 'SoundTouch 10'")
        open_plan.click()
        expect(open_plan).to_be_enabled()
        expect(display).to_be_disabled()
        expect(battery).to_be_disabled()
        expect(page.locator("#patch-save")).to_be_disabled()
        page.evaluate("Object.assign(window.radio, {model:'SoundTouch Portable', presentation_supported:false})")
        open_plan.click()
        expect(open_plan).to_be_enabled()
        expect(battery).to_be_disabled()
        expect(page.locator("#patch-battery_kind")).to_be_disabled()
        assert page.evaluate("window.reads.map(([_, method]) => method)") == ["GET"] * 8
        browser.close()


@pytest.mark.parametrize("language,width", [("de", 393), ("en", 1440)])
def test_patch_selector_is_explicit_independent_and_never_installs(language, width):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 852})
        calls, errors = [], []
        selection = {"display": "enable", "bootlogo": "enable", "battery": "keep",
                     "battery_kind": "unknown", "revision": "initial"}
        page.on("pageerror", lambda error: errors.append(str(error)))

        def route(r):
            url = r.request.url
            if url == "http://127.0.0.1/":
                return r.fulfill(content_type="text/html", body=f'<html lang="{language}"><body class="lab-mode"><section id="radio-patches"></section></body></html>')
            calls.append((r.request.method, url))
            if url == "http://127.0.0.1/api/lab/radio-patches":
                assert r.request.method == "GET"
                return r.fulfill(json={"devices": [{"device_id": "AA11BB22CC33", "name": "<img src=x onerror=alert(1)>",
                                                    "model": "SoundTouch Portable",
                                                    "presentation_supported": True, "battery_supported": True}],
                                       "installation_available": False})
            assert url == "http://127.0.0.1/api/lab/radio-patches/AA11BB22CC33/selection"
            if r.request.method == "PUT":
                payload = r.request.post_data_json
                assert payload == {**selection, "display": "enable", "bootlogo": "disable"}
                selection.update(payload, revision="next")
                return r.fulfill(json={"status": "PLANNED", "installed": False, "revision": "next"})
            assert r.request.method == "GET"
            return r.fulfill(json={**selection, "installed": False})

        page.route("**/*", route)
        page.goto("http://127.0.0.1/")
        page.add_script_tag(path=str(SCRIPT))
        wifi = page.locator("#patch-wifi-help")
        expect(wifi.locator("summary")).to_contain_text(
            "nicht installierbar" if language == "de" else "installation unavailable")
        wifi.locator("summary").click()
        expect(wifi.locator("p")).to_be_visible()
        for phrase in ("SoundTouch 30", "SCM", "120", "einmal" if language == "de" else "once"):
            expect(wifi.locator("p")).to_contain_text(phrase)
        assert wifi.locator("button, select, input").count() == 0
        assert calls == []  # Normal page load does not even inspect a radio.
        page.locator("#patch-open").click()
        expect(page.locator("#patch-display")).to_have_value("enable")
        expect(page.locator("#patch-open")).to_be_focused()
        expect(page.locator("#patch-bootlogo")).to_have_value("enable")
        expect(page.locator("#patch-battery")).to_have_value("keep")
        assert page.locator("#patch-wifi").count() == 0
        assert page.locator("#radio-patches img").count() == 0
        page.locator("#patch-display").select_option("enable")
        page.locator("#patch-bootlogo").select_option("disable")
        page.locator("#patch-save").click()
        expect(page.locator('[role="status"]')).to_contain_text("Plan gespeichert" if language == "de" else "Plan saved")
        expect(page.locator("#patch-save")).to_be_focused()
        page.locator("#patch-display").select_option("keep")
        expect(page.locator('[role="status"]')).to_be_empty()
        expect(page.locator("#patch-battery")).to_have_value("keep")
        page.locator("#patch-battery").select_option("enable")
        expect(page.locator("#patch-save")).to_be_disabled()
        page.locator("#patch-battery_kind").select_option("original")
        expect(page.locator("#patch-save")).to_be_disabled()
        page.locator("#patch-battery_kind").select_option("compatible_replacement")
        expect(page.locator("#patch-save")).to_be_enabled()
        assert sum(method == "PUT" for method, _ in calls) == 1
        count = len(calls)
        page.evaluate("document.body.classList.remove('lab-mode')")
        expect(page.locator("#patch-save")).to_have_count(0)
        page.locator("#patch-open").click()
        assert len(calls) == count
        page.evaluate("document.documentElement.lang='ja'")
        expect(page.locator("#radio-patches h3")).to_have_text("Radio presentation and patches")
        expect(wifi.locator("summary")).to_contain_text("installation unavailable")
        assert errors == []
        browser.close()


@pytest.mark.parametrize("language", ["en", "de"])
def test_reload_never_carries_a_draft_to_another_radio_or_confirms_a_divergent_plan(language):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        radios = [{"name": "First", "device_id": "first", "presentation_supported": True}]
        plan = {"display": "keep", "bootlogo": "keep", "battery": "keep", "battery_kind": "unknown",
                "revision": "same-initial-revision"}
        writes = []
        unavailable = False

        def route(r):
            url = r.request.url
            if url == "http://127.0.0.1/":
                return r.fulfill(content_type="text/html", body=f'<html lang="{language}"><body class="lab-mode"><section id="radio-patches"></section></body></html>')
            if url == "http://127.0.0.1/api/lab/radio-patches":
                return r.fulfill(json={"devices": radios})
            assert url.endswith(f"/{radios[0]['device_id']}/selection")
            if r.request.method == "PUT":
                writes.append(r.request.post_data_json)
                plan["revision"] = "new"
                # The acknowledgement matches the revision, but the reread values do not.
                return r.fulfill(json={"status": "PLANNED", "installed": False, "revision": "new"})
            return r.fulfill(status=503, json={}) if unavailable else r.fulfill(json=plan)

        page.route("**/*", route)
        page.goto("http://127.0.0.1/")
        page.add_script_tag(path=str(SCRIPT))
        page.locator("#patch-open").click()
        page.locator("#patch-display").select_option("enable")
        radios[:] = [{"name": "Second", "device_id": "second", "presentation_supported": True}]
        unavailable = True
        page.locator("#patch-open").click()
        expect(page.locator('[role="status"]')).to_contain_text(
            "Auswahl nicht verfügbar" if language == "de" else "Selection unavailable")
        expect(page.locator("#patch-device")).to_have_value("second")
        expect(page.locator("#patch-save")).to_have_count(0)
        assert not writes
        unavailable = False
        page.locator("#patch-open").click()
        expect(page.locator("#patch-display")).to_have_value("keep")
        page.locator("#patch-bootlogo").select_option("enable")
        page.locator("#patch-save").click()
        expect(page.locator('[role="status"]')).to_contain_text(
            "Speicherung nicht bestätigt" if language == "de" else "Save not confirmed")
        expect(page.locator("#patch-save")).to_have_count(0)
        assert len(writes) == 1 and writes[0]["display"] == "keep"
        browser.close()


def test_missing_profile_and_displayless_radios_offer_no_patch_or_silent_rewrite():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        radios = [
            {"device_id": "speaker", "name": "Room", "model": "SoundTouch 10",
             "presentation_supported": False, "battery_supported": False},
            {"device_id": "unknown", "name": "Room", "model": "Unknown"},
            {"device_id": "known", "name": "Hall", "model": "SoundTouch 30",
             "presentation_supported": True, "battery_supported": False},
        ]
        changes = []
        prior = {"display": "enable", "bootlogo": "keep", "battery": "keep",
                 "battery_kind": "unknown", "revision": "old"}

        def intercept(r):
            path = r.request.url.split("/api/lab/radio-patches")[-1]
            if path == "http://127.0.0.1/":
                return r.fulfill(content_type="text/html", body='<html lang="fr"><body class="lab-mode"><section id="radio-patches"></section></body></html>')
            if path == "":
                return r.fulfill(json={"devices": radios})
            if r.request.method == "PUT":
                changes.append((path, r.request.post_data_json))
                prior.update(changes[-1][1], revision="saved")
                return r.fulfill(json={"status": "PLANNED", "installed": False, "revision": "saved"})
            if path == "/unknown/selection":
                return r.fulfill(json=prior)
            return r.fulfill(json={**prior, "display": "keep"})

        page.route("**/*", intercept)
        page.goto("http://127.0.0.1/")
        page.add_script_tag(path=str(SCRIPT))
        page.locator("#patch-open").click()
        selector = page.locator("#patch-device")
        expect(selector).to_be_enabled()
        expect(selector.locator('option[value="speaker"]')).to_contain_text("speaker")
        expect(page.locator("#patch-compatibility")).to_contain_text("no display")
        expect(page.locator("#patch-display")).to_be_disabled()
        expect(page.locator("#patch-bootlogo")).to_be_disabled()
        expect(page.locator("#patch-battery")).to_be_disabled()
        expect(page.locator("#patch-save")).to_be_disabled()
        selector.select_option("unknown")
        expect(page.locator("#patch-display")).to_have_value("enable")
        expect(page.locator("#patch-save")).to_be_disabled()
        expect(page.locator("#patch-compatibility")).to_contain_text("Keep unchanged")
        assert not changes
        page.locator("#patch-display").select_option("keep")
        page.locator("#patch-save").click()
        expect(page.locator('[role="status"]')).to_contain_text("Plan saved")
        assert changes == [("/unknown/selection", {**prior, "revision": "old"})]
        selector.select_option("known")
        expect(page.locator("#patch-display")).to_be_enabled()
        expect(page.locator("#patch-battery")).to_be_disabled()
        expect(page.locator("#patch-battery_kind")).to_be_disabled()
        # A browser-restored select value without a change event is not a new plan.
        page.locator("#patch-bootlogo").select_option("enable")
        selector.evaluate("el => el.value = 'unknown'")
        page.locator("#patch-save").click()
        expect(page.locator("#patch-save")).to_be_disabled()
        assert len(changes) == 1
        browser.close()


def test_slow_plan_reply_from_a_previous_lab_visit_is_discarded():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_content('<html lang="en"><body class="lab-mode"><section id="radio-patches"></section></body></html>')
        page.evaluate("""() => {
          window.reads = 0;
          window.fetch = async (url, opts) => {
            if (opts.method) throw Error("No writes allowed");
            if (!url.endsWith("/selection")) return Response.json({devices:[
              {device_id: "room", name: "One", presentation_supported: true},
            ]});
            const base = {display:"keep", bootlogo:"keep", battery:"keep", battery_kind:"unknown"};
            if (++window.reads === 1) return new Promise(resolve => {
              window.reply = () => resolve(Response.json({...base, display:"enable", revision:"stale"}));
            });
            return Response.json({...base, revision:"new"});
          };
        }""")
        page.add_script_tag(path=str(SCRIPT))
        page.locator("#patch-open").click()
        page.wait_for_function("() => !!window.reply")
        page.evaluate("document.body.classList.remove('lab-mode')")
        page.evaluate("document.body.classList.add('lab-mode')")
        page.evaluate("window.reply()")
        expect(page.locator("#patch-open")).to_be_enabled()
        expect(page.locator("#patch-save")).to_have_count(0)
        page.locator("#patch-open").click()
        expect(page.locator("#patch-display")).to_have_value("keep")
        assert page.evaluate("window.reads") == 2
        browser.close()
