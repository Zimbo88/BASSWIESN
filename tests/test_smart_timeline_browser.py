"""Exercise the standalone panel without starting a server or accessing a radio."""
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.services.smart_timeline import inspect

pytestmark = [pytest.mark.integration, pytest.mark.browser]
SCRIPT = Path(__file__).parents[1] / "basswiesn/app/static/js/smart-timeline.js"


@pytest.mark.parametrize("language", ["de", "en"])
def test_comparison_opt_in_limits_and_stale_answers(language):
    calls = []

    def analyze(path, body):
        assert path == "/api/lab/smart/timeline" and set(body) == {"text"}
        calls.append(body["text"])
        return inspect(body["text"])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("**/*", lambda route: route.abort())
        page.set_content('<body class="lab-mode"><section></section></body>')
        page.add_script_tag(path=str(SCRIPT))
        page.expose_function("analyze", analyze)
        page.evaluate("""language => {
            const api = {postJson: async (...args) => {
                const report = await analyze(...args);
                if (window.hold) await new Promise(resolve => { window.release = resolve; });
                return report;
            }};
            mountSmartTimeline(document.querySelector("section"), api, (de,en) => language === "de" ? de : en);
        }""", language)
        files = page.locator("#smart-files")
        button = page.locator("#smart-analyze")
        pasted = page.locator("#smart-log")
        result = page.locator("#smart-timeline-result")
        expect(button).to_be_disabled()
        expect(button).to_have_text("Zeitleiste auswerten" if language == "de" else "Analyze timeline")

        def capture(data):
            return {"name": "private-radio.log", "mimeType": "text/plain", "buffer": data}

        files.set_input_files([capture(b"x" * 262144), capture(b"x")])
        button.click()
        expect(result).to_contain_text("256 KiB")
        prefix = b"APServer[5]: [(1):ClockSync:INFO]ClockSyncStateUpdate "
        files.set_input_files([capture(prefix + b"SYNC_OK"), capture(prefix + b"COMM_FAILURE")])
        expect(result).to_be_empty()
        assert not calls
        button.evaluate("b => { b.click(); b.click(); }")
        for expected in ("Radio 1", "Radio 2", "SYNC_OK", "COMM_FAILURE"):
            expect(result).to_contain_text(expected)
        assert len(calls) == 2 and "private-radio" not in result.inner_text()

        pasted.fill('<connectionStateUpdated signal="GOOD_SIGNAL" state="1"/>')
        expect(files).to_have_value("")
        expect(result).to_be_empty()
        page.evaluate("window.hold = true")
        button.click()
        page.wait_for_function("typeof window.release === 'function'")
        pasted.fill('<connectionStateUpdated signal="POOR_SIGNAL" state="3"/>')
        page.evaluate("async () => { window.release(); await new Promise(requestAnimationFrame); }")
        expect(result).to_be_empty()
        page.evaluate("window.hold = false")
        button.click()
        expect(result).to_contain_text("Signal schlecht" if language == "de" else "Poor signal")
        pasted.fill("BoseApp[1]: [(7):HSM:INFO]SysCtlr: HandleMessage(EVT_KEY_PRIVATE_CANARY)")
        button.click()
        expect(result).to_contain_text("Weitere Systemmeldungen" if language == "de" else "Other system messages")
        expect(result).to_contain_text("KEY · 1 ×")
        assert "CANARY" not in result.text_content()
        pasted.fill(
            '<connectionStateUpdated state="3"/>\n<connectionStateUpdated state="3"/>\n'
            'BoseApp[7]: [(1):WebClientTO:INFO]SendConnectionState: Update 1=NETWORK_WIFI_CONNECTED DOWN 4=EXCELLENT_SIGNAL'
        )
        button.click()
        for expected in (
            ("Trennmeldungen: 2", "Getrennte Vorgänge: 1", "Erneut verbunden: 0", "Netzwerk noch nicht bereit")
            if language == "de" else
            ("Disconnect reports: 2", "Distinct episodes: 1", "Reconnected: 0", "network is not ready yet")
        ):
            expect(result).to_contain_text(expected)
        pasted.fill(
            "APServer[9]: [(1):APAsyncRBDecoded:INFO]SetBufferCapSize: 1572864, minFree: 0\n"
            "APServer[9]: [(1):APLatencyManager:INFO]First slave joined; ringBufferMinTime=0.25\n"
            "APServer[9]: [(1):APAsyncRBDecoded:INFO]SetBufferCapSize: 960000, minFree: 612864\n"
            "APServer[9]: [(1):AP-STATE-MACHINE:INFO]convert to STMEvtBufferUnderrun"
        )
        button.click()
        for expected in ("1572864 → 960000", "0 → 612864", "0.25",
                         "Unterläufe: 1" if language == "de" else "Underruns: 1",
                         "Größenänderungen: 1" if language == "de" else "Capacity changes: 1",
                         "Gruppenmeldung: Zeile 2" if language == "de" else "group report: Line 2"):
            expect(result).to_contain_text(expected)
        assert result.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        pasted.fill(
            '<volume deviceID="hidden"><muteenabled>true</muteenabled></volume>\n'
            'APServer[9]: [(3):Fixture:INFO]Sending internal mute to ABL @ 1 sec 2 usec\n'
            'APServer[9]: [(3):APZoneControl:INFO]SETZONE: I am master\n'
            'APServer[9]: [(3):APAsyncRBDecoded:INFO]SetBufferCapSize: 960000, minFree: 612864'
        )
        button.click()
        for expected in (
            ("Radio meldet: stumm", "Interne Stummschaltung", "Lokaler Master-Modus", "Füllstand offen",
             "Musik läuft, aber kein Ton?", "Hinweis aus Firmwareformat")
            if language == "de" else
            ("Radio reports mute on", "Internal mute requested", "Local master mode", "fill level unknown",
             "Playing but silent?", "Firmware format hint")
        ):
            expect(result).to_contain_text(expected)
        assert "hidden" not in result.inner_text()
        page.locator("section button").last.click()
        expect(result).to_be_empty()
        expect(pasted).to_have_value("")
        browser.close()
