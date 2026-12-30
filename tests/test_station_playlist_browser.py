"""Station list selection stays in the browser until a separate catalog submit."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_local_station_preview_never_uploads_or_overwrites(engine, language):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language,
            "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 932})
        writes, external, errors = [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def route(r):
            if not r.request.url.startswith(server.url + "/"):
                external.append(r.request.resource_type)
                return r.abort()
            if r.request.method != "GET":
                writes.append(r.request.url)
                return r.abort()
            if r.request.url == server.url+"/api/stations":
                return r.fulfill(json=[{"id": 13, "name": "First", "stream_url":"https://radio.example/a.mp3"}])
            return r.continue_()

        page.route("**/*", route)
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator('[data-view="stations"]').click()
        panel = page.locator("#station-playlist")
        panel.locator("summary").click()
        file = page.locator("#playlist-file")
        choices = page.locator("#playlist-list")
        apply = page.locator("#playlist-apply")
        status = page.locator("#playlist-status")
        form = page.locator("#station-form")
        title = form.locator('[name="name"]')
        stream = form.locator('[name="stream_url"]')
        logo = form.locator('[name="image_url"]')
        expect(apply).to_have_text("Ins leere Formular übernehmen" if language == "de" else "Fill empty form")
        expect(form.locator("button")).to_have_text("Sender speichern" if language == "de" else "Save station")
        # Startup issues a separate setup-wizard status POST, never a station request.
        assert all(url.endswith("/api/setup/wizard/service-status") for url in writes)
        writes.clear()
        file.set_input_files({
            "name": "compare.m3u", "mimeType": "audio/x-mpegurl",
            "buffer": b"#EXTINF:-1,First\nhttps://radio.example/a.mp3\n#EXTINF:-1,First\n"
                      b"https://radio.example/a.aac\nhttps://radio.example/a.mp3\nhttps://radio.example/a.WMA",
        })
        expect(choices.locator("option")).to_have_count(4)
        choices.select_option("0")
        expect(apply).to_be_disabled()
        expect(status).to_contain_text("schon gespeichert" if language=="de" else "already saved")
        choices.select_option("1")
        expect(apply).to_be_enabled()
        expect(choices.locator("option").nth(1)).to_contain_text("AAC")
        expect(choices.locator("option").nth(2)).to_contain_text("wie Nr. 1" if language=="de" else "as #1")
        choices.select_option("2")
        expect(apply).to_be_disabled()
        choices.select_option("3")
        expect(status).to_contain_text("gesperrt" if language=="de" else "disabled")
        expect(apply).to_be_disabled()
        choices.select_option("1")
        expect(apply).to_be_enabled()
        expect(stream).to_have_value("")
        file.set_input_files({
            "name": "local.m3u", "mimeType": "audio/x-mpegurl",
            "buffer": b'#EXTM3U\n#EXTINF:-1 tvg-logo="https://logos.example/x",One\n'
                      b'https://one.example/live\n#EXTINF:-1,Two\nhttp://two.example:8080/music\n',
        })
        expect(choices.locator("option")).to_have_text(["1. One · one.example", "2. Two · two.example:8080"])
        expect(apply).to_be_disabled()
        choices.select_option("1")
        expect(title).to_have_value("")
        expect(stream).to_have_value("")
        logo.fill("existing")
        apply.click()
        expect(logo).to_have_value("existing")
        expect(title).to_have_value("")
        logo.fill("")
        apply.click()
        expect(title).to_have_value("Two")
        expect(stream).to_have_value("http://two.example:8080/music")
        expect(logo).to_have_value("")
        expect(apply).to_be_disabled()
        expect(choices.locator("option")).to_have_count(0)
        expect(status).to_contain_text("nicht gespeichert" if language == "de" else "Not saved")

        file.set_input_files({
            "name": "another.pls", "mimeType": "audio/x-scpls",
            "buffer": b"[playlist]\nFile1=https://user:SECRET@blocked.example/music",
        })
        expect(status).to_contain_text("ungültig" if language == "de" else "invalid")
        expect(panel).not_to_contain_text("SECRET")
        expect(stream).to_have_value("http://two.example:8080/music")
        # A previous file can finish decoding after the user chose another one.
        page.evaluate("""() => {
            const read = File.prototype.arrayBuffer;
            File.prototype.arrayBuffer = function () {
                if (this.name !== 'slow.m3u') return read.call(this);
                return new Promise(resolve => {
                    window.finishOldFile = () => resolve(new TextEncoder().encode('https://old.example/live'));
                });
            };
        }""")
        file.set_input_files({"name": "slow.m3u", "mimeType": "text/plain", "buffer": b"slow"})
        file.set_input_files({
            "name": "valid.pls", "mimeType": "audio/x-scpls",
            "buffer": b"[playlist]\nFile1=https://new.example/music\nTitle1=New",
        })
        expect(choices.locator("option")).to_have_text(["1. New · new.example"])
        page.evaluate("window.finishOldFile()")
        expect(choices.locator("option")).to_have_text(["1. New · new.example"])
        assert panel.evaluate("el => el.getBoundingClientRect().right <= innerWidth")
        choices.select_option("0")
        apply.click()
        expect(title).to_have_value("Two")
        expect(stream).to_have_value("http://two.example:8080/music")
        page.evaluate("document.body.classList.replace('lab-mode', 'standard-mode')")
        expect(panel).to_be_hidden()
        expect(choices.locator("option")).to_have_count(0)
        assert not writes and not external and not errors
        browser.close()
