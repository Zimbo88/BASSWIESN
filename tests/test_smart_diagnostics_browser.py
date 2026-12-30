"""Exercise the LAB panel in isolation without serving a page or contacting a radio."""
from playwright.sync_api import expect, sync_playwright
import pytest

from basswiesn.app.services.smart_diagnostics import inspect

pytestmark = pytest.mark.browser


@pytest.mark.parametrize("language,engine", [("de", "chromium"), ("en", "webkit")])
def test_saved_diagnostics_are_explicit_localized_and_clear_stale_results(language, engine):
    calls = []

    def submit(path, body):
        calls.append((path, body))
        return inspect(body["xml"])

    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 360, "height": 720})
        page.set_content('<body class="lab-mode"><section class="panel" id="sample"></section></body>')
        page.add_style_tag(path="basswiesn/app/static/app.css")
        page.add_script_tag(path="basswiesn/app/static/js/smart-diagnostics.js")
        page.expose_function("submitSample", submit)
        page.evaluate("""language => window.mountSmartDiagnostics(document.querySelector("#sample"), {
            postJson(path, body) {
                if (body.xml === "invalid") throw {status: 422, message: "private-token"};
                return window.submitSample(path, body);
            }
        }, (de, en) => language === "de" ? de : en)""", language)
        run = page.get_by_role("button", name="XML auswerten" if language == "de" else "Inspect XML")
        result = page.get_by_role("status")
        field = page.get_by_role("textbox")
        expect(run).to_be_disabled()
        xml = '<criticalErrorUpdate deviceID="private-token"><criticalError type="ERROR_AMP_FAULT"/></criticalErrorUpdate>'
        field.fill(xml)
        assert not calls
        run.click()
        expect(result).to_contain_text("Verstärkerfehler" if language == "de" else "Amplifier fault")
        expect(result).not_to_contain_text("private-token")
        assert calls == [("/api/lab/smart/diagnostics", {"xml": xml})]
        expect(field).to_have_value("")
        field.fill("<powerManagementResponse><battery><faults><fault>AudioDisabled</fault>"
                   "<fault>private-token</fault></faults></battery></powerManagementResponse>")
        run.click()
        expect(result).to_contain_text("AudioDisabled")
        expect(result).not_to_contain_text("private-token")
        field.fill('<clockConfig brightnessLevel="0" userEnable="true"/>')
        expect(result).to_be_empty()
        run.click()
        expect(result.locator(".warn")).to_contain_text("Helligkeit 0" if language == "de" else "brightness is 0")
        field.fill("invalid")
        run.click()
        expect(result).to_contain_text("ungültig" if language == "de" else "Invalid")
        expect(result).not_to_contain_text("private-token")
        field.fill("ü" * 8300)
        run.click()
        expect(result).to_contain_text("16 KiB")
        assert len(calls) == 3
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
