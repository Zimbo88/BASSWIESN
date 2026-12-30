"""Exercise mobile navigation and real local audio, with simulated device snapshots."""
import base64
import io
import math
import struct
import wave

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


def measurement() -> bytes:
    # Independent 44.1 kHz recording on one timeline; right arrives 20 ms late.
    output = io.BytesIO()
    rate = 44100
    data = bytearray(rate * 2 * 4)
    for i in range(rate // 4):
        x = i / rate
        value = round(9000 * math.sin(1200 * math.pi * x) * math.sin(4 * math.pi * x)**2)
        struct.pack_into("<h", data, 4 * (i + 2000), value)
        struct.pack_into("<h", data, 4 * (i + 2000 + rate + 882) + 2, value)
    with wave.open(output, "wb") as stream:
        stream.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(data)
    return output.getvalue()


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_audio_lab_mobile(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        page.set_default_timeout(7000)
        reads, errors, trials = [], [], []

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                return route.fulfill(json={"devices": [{"id": "ONE", "name": "Office"}, {"id": "TWO", "name": "Kitchen"}]})
            if path == "/api/lab/stereo/check":
                assert request.post_data_json == {"device_ids": ["ONE", "TWO"], "confirm": True}
                return route.fulfill(json={"revision": "f"*48, "levels": [1, 2]})
            if path == "/api/lab/stereo/run":
                data = request.post_data_json
                trials.append((data["device_ids"], data["revision"], data["rate"], len(base64.b64decode(data["pcm"]))))
                return route.fulfill(json={"status": "COMPLETED", "both_requested": True,
                                           "programme_sent": True, "returned": [True, True]})
            if path == "/api/lab/audio/observe":
                payload = request.post_data_json
                assert payload["confirm"] is True
                ids = payload["device_ids"]
                reads.append(ids)
                return route.fulfill(json={
                    "status": "NOT_ADVERTISED" if len(ids) == 2 else "NOTICE_CANDIDATE",
                    "rooms": [{"model": "SoundTouch 20", "player": "PLAYING", "notification_route": True,
                               "volume": 11 + len(reads), "muted": False, "selection": "opaque",
                               "standalone": True, "stereo_capable": False} for key in ids],
                    "device_write_available": False,
                })
            return route.continue_()

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", intercept)
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#mobile-pages").select_option("lab")
        lab = page.locator("#audio-lab")
        expect(lab).to_be_visible()
        lab.locator("summary").first.click()
        page.locator("#audio-load").click()
        page.locator("#audio-left").select_option("ONE")
        assert not reads
        page.locator("#audio-check").click()
        page.locator("#audio-compare").click()
        expect(lab).to_contain_text("12 → 13")
        page.locator("#audio-right").select_option("ONE")
        expect(page.locator("#audio-check")).to_be_disabled()
        page.locator("#audio-right").select_option("TWO")
        page.locator("#audio-check").click()
        expect(lab).to_contain_text("keine Stereo" if language == "de" else "no stereo")
        expect(lab).not_to_contain_text("opaque")
        lab.locator(":scope > details > summary").last.click()
        page.locator("#audio-prepare").click()
        expect(lab.locator("a[download]")).to_have_count(2)
        page.locator("#audio-preview").click()
        page.locator("#audio-drop").click()
        expect(lab).to_contain_text("Ausfall:" if language == "de" else "Dropout:")
        lab.locator("details details > summary").click()
        page.locator("#audio-rooms").click()
        page.locator("#audio-trial-left").select_option("ONE")
        page.locator("#audio-trial-right").select_option("TWO")
        page.locator("#audio-plan").click()
        expect(page.locator("#audio-radio-accept")).to_be_visible()
        expect(page.locator("#audio-send")).to_be_disabled()
        assert not trials
        page.locator("#audio-radio-accept").check()
        page.locator("#audio-send").click()
        expect(lab).to_contain_text("Sender bestätigt" if language == "de" else "Station confirmed")
        assert trials == [(["ONE", "TWO"], "f"*48, 48000, 384000)]
        expect(page.locator("#audio-send")).to_be_disabled()
        page.locator("#audio-delay").fill("5")
        expect(lab.locator("a[download]")).to_have_count(0)
        expect(page.locator("#audio-preview")).to_be_disabled()
        page.locator("#audio-capture").set_input_files({
            "name": "timing.wav", "mimeType": "audio/wav", "buffer": measurement(),
        })
        page.locator("#audio-measure").click()
        expect(lab).to_contain_text("20 ms · 0.0 dB")
        expect(lab).to_contain_text("-20 ms.")
        expect(page.locator("#audio-delay")).to_have_value("5")
        assert reads == [["ONE"], ["ONE"], ["ONE", "TWO"]]
        assert not errors
        assert lab.evaluate("n => n.scrollWidth <= n.clientWidth + 2")
        browser.close()
