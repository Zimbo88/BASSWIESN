"""Firmware observations are opt-in and must stay bound to the selected radio."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from basswiesn.app.services.radio_signals import REASONS
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_firmware_lab_explicit_read_and_stale_response(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        office, kitchen = "AA11BB22CC33", "BB22CC33DD44"
        office_read = f"/api/lab/firmware/{office}/events"
        kitchen_read = f"/api/lab/firmware/{kitchen}/events"
        snapshot = f"/api/lab/firmware/{office}/intelligence"
        diagnostics = [
            {"topic": "wakeVolume", "state": "HINT_ONLY", "values": {
                "model": "SoundTouch 30", "variant": "mojo", "platform": "scm", "low": 10, "high": 70}},
            {"topic": "activeSource", "state": "READ_BACK", "values": {"source": "LOCAL_INTERNET_RADIO"}},
            {"topic": "volume", "state": "READ_BACK", "values": {"volume": 0, "mute": False}},
            {"topic": "silentLevel", "state": "HINT_ONLY", "values": {}},
            {"topic": "volumeChanging", "state": "HINT_ONLY", "values": {}},
            {"topic": "serviceState", "state": "READ_BACK", "values": {
                "service": "PANDORA", "available": False, "selected": False}},
            {"topic": "PANDORA_GEO_RESTRICTION_ERROR", "state": "HINT_ONLY",
             "values": {"service": "PANDORA", "code": 1009}},
            {"topic": "serviceState", "state": "READ_BACK", "values": {
                "service": "LOCAL_INTERNET_RADIO", "available": False, "selected": True}},
            {"topic": "NETWORK_ANALYSIS_INTERMITTENT_DNS", "state": "HINT_ONLY",
             "values": {"service": "LOCAL_INTERNET_RADIO", "code": 5040}},
        ]
        opens, reads, errors = [], [], []
        editing_labels = False
        label_requests = []

        def intercept(route):
            request = route.request
            if editing_labels:
                label_requests.append((request.method, request.url))
                return route.abort()
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                opens.append(request.method)
                return route.fulfill(json={"devices": [
                    {"id": office, "name": "Office"}, {"id": kitchen, "name": "Kitchen"},
                ]})
            if path.startswith("/api/lab/firmware"):
                payload = request.post_data_json if request.post_data else {}
                reads.append((request.method, path, payload.get("confirm") is True))
                if path in {snapshot, f"/api/lab/firmware/{office}/silence", f"/api/lab/firmware/{office}/wifi"}:
                    return route.fulfill(json={"status": "OBSERVED", "readings": diagnostics})
                return route.fulfill(json={"status": "OBSERVED", "readings": [{
                    "topic": "volume", "state": "READ_BACK",
                    "values": {"volume": 23 if path == office_read else 71},
                }]})
            return route.continue_()

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.route("**/*", intercept)
        # A response already received by the browser may outlive a change of target.
        # Hold its delivery, not the network request, so even abort cannot mask stale rendering.
        page.add_init_script("""{
            const send = window.fetch.bind(window);
            window.fetch = async (...args) => {
                const reply = await send(...args);
                if (!window.holdPath || new URL(reply.url).pathname !== window.holdPath) return reply;
                const data = await reply.arrayBuffer();
                await new Promise(resolve => { window.deliverLate = resolve; });
                return new Response(data, {status:reply.status, headers:reply.headers});
            };
        }""")
        # Label editing is expected to issue *no* requests. First let all
        # startup reads finish, including the deferred diagnostics overview;
        # a quiet network interval can occur between two slow catalog reads.
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#local-test-summary article").first.wait_for(state="attached")
        page.wait_for_function('document.body.classList.contains("lab-mode")')
        page.locator("#mobile-pages").select_option("lab")
        panel = page.locator("#firmware-lab.lab-only")
        expect(panel).to_be_visible()
        assert not opens and not reads
        panel.locator("#fw-open").click()
        target = panel.locator("#fw-target")
        result = panel.locator("#fw-result")
        events = panel.locator("#fw-events")
        expect(target).to_have_value("")
        expect(events).not_to_be_visible()
        target.select_option(office)
        assert opens == ["GET"] and not reads
        target.select_option(kitchen)
        panel.locator("#fw-open").click()
        expect(panel.locator("#fw-open")).to_be_enabled()
        expect(target).to_have_value(kitchen)
        target.select_option(office)

        # Input labels are local to the browser and the selected radio, even on reset.
        editing_labels = True
        expect(panel.locator("#fw-input")).to_have_value("AUX")
        label = panel.locator("#fw-label")
        store = panel.locator("#fw-store")
        label.fill("<Test>")
        store.click()
        target.select_option(kitchen)
        expect(label).to_have_value("")
        target.select_option(office)
        expect(label).to_have_value("<Test>")
        label.fill("")
        store.click()
        target.select_option(kitchen)
        target.select_option(office)
        expect(label).to_have_value("")
        editing_labels = False
        assert not label_requests

        events.evaluate("button => { button.click(); button.click(); }")
        expect(result).to_contain_text("23")
        assert reads == [("POST", office_read, True)]

        target.select_option(kitchen)
        expect(result).to_be_empty()
        page.evaluate("path => { window.holdPath = path; }", kitchen_read)
        events.click()
        page.wait_for_function("typeof window.deliverLate === 'function'")
        target.select_option(office)
        expect(result).to_be_empty()
        page.evaluate("""async () => {
            window.deliverLate();
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }""")
        expect(result).to_be_empty()
        assert reads == [("POST", office_read, True), ("POST", kitchen_read, True)]

        inspect = panel.locator("#fw-intelligence")
        de = language == "de"
        expect(inspect).to_have_text("Dienste und Startpegel prüfen" if de else "Inspect services and wake volume")
        inspect.click()
        expect(result).to_contain_text("SoundTouch 30")
        assert reads[-1] == ("POST", snapshot, True)
        assert "DNS" in result.inner_text() and "PANDORA" not in result.inner_text()
        expect(result).to_contain_text("keine dauerhaften" if de else "not permanent")
        expect(result).to_contain_text("nicht automatisch" if de else "does not necessarily")
        expect(result).to_contain_text("Untere Schwelle: 10" if de else "Lower threshold: 10")
        expect(result).to_contain_text("Obere Schwelle: 70" if de else "Upper threshold: 70")
        expect(result).to_contain_text("Stumm: Nein" if de else "Muted: No")
        expect(result).to_contain_text("auf null" if de else "is zero")
        expect(result).to_contain_text("Zielpegel" if de else "Target and current")
        expect(result).to_contain_text("Ausgewählt: Ja" if de else "Selected: Yes")
        result.locator("summary").click()
        assert "PANDORA" in result.inner_text()
        expect(result.locator("details")).to_contain_text("Region" if de else "region")
        assert result.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        # A reason for a different provider must not stand in for the selected one.
        missing = "Kein eindeutiger Fehlergrund" if de else "No specific cause was identified"
        expect(result).not_to_contain_text(missing)
        diagnostics.pop()
        inspect.click()
        expect(result).to_contain_text(missing)
        expect(result).not_to_contain_text("5040")
        target.select_option(kitchen)
        expect(result).to_be_empty()

        # Render the whole backend vocabulary in each language. An untranslated
        # topic would otherwise silently fall back to its technical enum name.
        diagnostics[:] = [
            {"topic": reason.name, "state": "HINT_ONLY", "values": {"code": reason.number}}
            for reason in REASONS
        ]
        target.select_option(office)
        inspect.click()
        expect(result.locator("strong")).to_have_count(len(REASONS))
        explanations = result.locator("strong").all_text_contents()
        for reason, description in zip(REASONS, explanations, strict=True):
            assert description.strip() and description != reason.name
        assert len(reads) == 5
        diagnostics[:] = [
            {"topic": "outputMuted", "state": "HINT_ONLY", "values": {}},
            {"topic": "playback", "state": "READ_BACK", "values": {"playStatus": "PLAY_STATE"}},
            {"topic": "volume", "state": "READ_BACK", "values": {"volume": 24, "mute": True}},
            {"topic": "internalMuteUnknown", "state": "UNCONFIRMED", "values": {}},
        ]
        silence = panel.locator("#fw-silence")
        expect(silence).to_have_text("Musik läuft, aber kein Ton?" if de else "Playing but no sound?")
        silence.click()
        expect(result).to_contain_text("Radio stumm" if de else "radio muted")
        expect(result).to_contain_text("Interne Stummschaltung" if de else "Internal mute")
        expect(result).to_contain_text("Stumm: Ja" if de else "Muted: Yes")
        expect(result).not_to_contain_text("PLAY_STATE")
        assert reads[5:] == [("POST", f"/api/lab/firmware/{office}/silence", True)]
        diagnostics[:] = [
            {"topic": "wifiWeak", "state": "HINT_ONLY", "values": {}},
            {"topic": "wifiInterface", "state": "READ_BACK", "values": {
                "linkMode": "STATION", "linkState": "NETWORK_WIFI_CONNECTED",
                "wifiSignal": "MARGINAL_SIGNAL", "wifiChannel": 1}},
        ]
        wifi = panel.locator("#fw-wifi")
        expect(wifi).to_have_text("WLAN prüfen" if de else "Inspect Wi-Fi")
        wifi.click()
        expect(result).to_contain_text("Schwaches Signal" if de else "Weak signal")
        expect(result).to_contain_text("Signal: Grenzwertig" if de else "Signal: Marginal")
        expect(result).to_contain_text("Kanalhinweis: 1" if de else "Channel hint: 1")
        expect(result).not_to_contain_text("NETWORK_WIFI")
        assert reads[6:] == [("POST", f"/api/lab/firmware/{office}/wifi", True)]
        diagnostics[:] = [
            {"topic": "wifiSharedInterface", "state": "HINT_ONLY", "values": {}},
            {"topic": "ethernetInterface", "state": "READ_BACK",
             "values": {"linkState": "NETWORK_ETHERNET_CONNECTED"}},
            {"topic": "wifiStats", "state": "READ_BACK", "values": {"wifiRunning": True}},
            {"topic": "wifiRecoveryPortable", "state": "HINT_ONLY", "values": {}},
        ]
        wifi.click()
        expect(result).to_contain_text("WLAN aktiv" if de else "Wi-Fi is active")
        expect(result).to_contain_text("kein Kabelnachweis" if de else "cable not verified")
        expect(result).not_to_contain_text("wifiSharedInterface")
        expect(result).to_contain_text("Akku- und Netzbetrieb" if de else "battery and mains")
        expect(result).not_to_contain_text("wifiRecoveryPortable")
        assert reads[7:] == [("POST", f"/api/lab/firmware/{office}/wifi", True)]
        assert result.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        page.evaluate("""() => {
            window.changes = [];
            window.addEventListener('basswiesn:radio-change', event => window.changes.push(event.detail));
        }""")
        page.route("**" + office_read, lambda route: route.fulfill(json={"status": "NO_CHANGE_OBSERVED", "readings": []}))
        events.click()
        expect(result).to_contain_text("keine Änderungsmeldung" if de else "No change notification")
        expect(result).to_contain_text("bleibt offen" if de else "remains unverified")
        assert page.evaluate("window.changes") == []
        assert not errors
        browser.close()
