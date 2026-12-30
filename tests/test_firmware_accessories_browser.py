"""Real UI and API on loopback; the only radio client is the fixture."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_accessory_history import PRESS, RELEASE, sample
from test_firmware_accessories import CAPS, COUNT, INFO, playing
from test_firmware_lab_api import PRIVATE, ROOM, radio as radio
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_accessories_end_to_end(radio, engine, language, width):
    de = language == "de"
    radio.responses.update({"/info": INFO, "/capabilities": CAPS,
                            "/bluetoothInfo": COUNT, "/now_playing": playing()})
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#mobile-pages").select_option("lab")
        panel = page.locator("#firmware-lab")
        history = panel.locator("#fw-history")
        history.locator("summary").click()
        run = history.locator("#fw-analyze")
        expect(run).to_be_disabled()
        area = history.locator("#fw-capture")
        output = history.locator("#fw-history-result")
        area.fill("\n".join([sample(27), sample(24), PRESS, RELEASE, '<updates><err value="2007"/></updates>']))
        run.click()
        expect(output).to_contain_text("-3 Prozentpunkte" if de else "-3 percentage points")
        expect(output).to_contain_text("Tastendrücke mit Loslassen: 1" if de else "Press/release pairs: 1")
        expect(output).to_contain_text("Kopplung der Fernbedienung" if de else "Remote pairing failed")
        expect(output).not_to_contain_text(PRIVATE)
        assert history.evaluate("element => element.scrollWidth <= element.clientWidth + 1")
        area.fill(sample(5) + "\n" + sample(3).replace(PRIVATE, "OTHER"))
        expect(output).to_be_empty()
        run.click()
        expect(output).to_contain_text("Geräte-IDs" if de else "device IDs")
        history.locator("#fw-clear").click()
        expect(output).to_be_empty()
        expect(area).to_have_value("")
        assert not radio.calls
        panel.locator("#fw-open").click()
        panel.locator("#fw-target").select_option(ROOM)
        expect(run).to_be_disabled()
        assert not radio.calls
        result = panel.locator("#fw-result")
        panel.locator("#fw-bluetooth").click()
        expect(result).to_contain_text("Bluetooth verbunden" if de else "Bluetooth connected")
        expect(result).to_contain_text("Anzahl: 2" if de else "Count: 2")
        expect(result).not_to_contain_text(PRIVATE)
        panel.locator("#fw-remote").click()
        expect(result).to_contain_text("Seriennummer hinterlegt: Ja" if de else "Serial recorded: Yes")
        expect(result).not_to_contain_text(PRIVATE)
        expect(run).to_be_disabled()
        assert radio.calls == ["client", "/info", "/now_playing", "/bluetoothInfo", "/now_playing", "/info",
                               "client", "/info", "/capabilities", "/info"]
        radio.responses["/bluetoothInfo"] = httpx.ReadTimeout(PRIVATE)
        panel.locator("#fw-bluetooth").click()
        expect(result).to_contain_text("Keine verlässliche Anzahl" if de else "No reliable count")
        expect(result).to_contain_text("Zeit abgelaufen" if de else "Timed out")
        expect(result).to_contain_text("Bluetooth verbunden" if de else "Bluetooth connected")
        expect(result).not_to_contain_text(PRIVATE)
        panel.locator("#fw-bluetooth").click()
        expect(result).to_contain_text("vorübergehend ausgesetzt" if de else "temporarily paused")
        assert radio.calls.count("/bluetoothInfo") == 2
        assert not errors
        browser.close()
