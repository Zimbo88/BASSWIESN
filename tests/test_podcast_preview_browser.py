"""Paste RSS in LAB; XML, episode addresses and images never leave the browser."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]

_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:i="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:other="urn:other">
 <channel>
  <title>Radio &amp; Kultur</title>
  <i:image href="https://blocked.example/art.jpg"/>
  <image><url>https://blocked.example/other.jpg</url></image>
  <description><![CDATA[<img src="https://blocked.example/about.jpg">]]></description>
  <item>
   <title><![CDATA[Frühstück: München]]></title>
   <pubDate>Sat, 07 Sep 2024 08:15:00 +0200</pubDate>
   <i:season>3</i:season><i:episode>15</i:episode><i:duration>3670</i:duration>
   <enclosure url="https://feed.example/Morgen.mp3" type="audio/mpeg"/>
  </item>
  <item>
   <title>Nachmittag &amp; Tee</title>
   <other:duration>2:00:00</other:duration><i:duration>5:45</i:duration>
   <enclosure url="http://feed.example/audio.aac" type="audio/aac"/>
  </item>
  <item><title>Duplicate</title><enclosure url="https://FEED.example:443/Morgen.mp3" type="audio/mp3"/></item>
  <item><title>Unsafe</title><enclosure url="https://feed.example/c.mp3?token=SECRET" type="audio/mp3"/></item>
  <item><title>Local</title><enclosure url="http://127.0.0.1/c.mp3" type="audio/mp3"/></item>
  <item><title>Mismatch</title><enclosure url="https://feed.example/x.mp3" type="audio/aac"/></item>
  <item><title>Foreign</title><other:enclosure url="https://feed.example/y.mp3" type="audio/mp3"/></item>
  <item><title>Ambiguous</title><enclosure url="https://feed.example/z.mp3" type="audio/mp3"/><enclosure/></item>
  <item><title>&lt;img src="https://blocked.example/a.png"/&gt;</title>
   <enclosure url="https://feed.example/w.mp3" type="audio/mpeg"/></item>
 </channel>
</rss>"""


@pytest.mark.parametrize(("engine", "language", "width"), [
    ("chromium", "de", 390), ("webkit", "en", 430),
])
def test_podcast_preview_is_local_and_never_acts_as_a_saved_station(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language,
            "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 900})
        errors, forbidden = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))

        def route(r):
            if (not r.request.url.startswith(server.url + "/")
                    or (r.request.method != "GET" and not r.request.url.endswith("/api/setup/wizard/service-status"))
                    or "feed.example" in r.request.url):
                forbidden.append(r.request.resource_type)
                return r.abort()
            return r.continue_()

        page.route("**/*", route)
        page.goto(server.url, wait_until="networkidle")
        page.locator('[data-view="stations"]').click()
        panel = page.locator("#podcast-preview")
        summary = panel.locator("summary")
        expect(summary).to_have_text("Podcast-Folgen aus RSS anzeigen" if language == "de"
                                     else "Preview podcast episodes from RSS")
        summary.click()
        text = panel.locator("#podcast-input")
        read, clear = panel.get_by_role("button").all()
        choices = panel.locator("#podcast-episodes")
        status = panel.locator("#podcast-status")
        address = panel.locator("#podcast-address")
        expect(read).to_be_disabled()
        text.fill(_FEED)
        expect(choices).to_be_hidden()
        read.click()
        expect(text).to_have_value("")
        expect(status).to_contain_text("Radio & Kultur")
        expect(status).to_contain_text("Folgen: 2" if language == "de" else "Episodes: 2")
        expect(status).to_contain_text("7")
        expect(panel).not_to_contain_text("SECRET")
        expect(choices.locator("option")).to_have_text([
            ("Staffel 3 · Folge 15" if language == "de" else "Season 3 · Episode 15")
            + " · Frühstück: München · 2024-09-07 · 01:01:10 · MP3 · feed.example",
            "Nachmittag & Tee · 00:05:45 · AAC · feed.example",
        ])
        expect(address).to_be_hidden()
        choices.select_option("0")
        expect(address).to_have_value("https://feed.example/Morgen.mp3")
        expect(address).not_to_be_editable()
        choices.select_option("1")
        expect(address).to_have_value("http://feed.example/audio.aac")
        assert panel.locator("img, a, audio, video, iframe, script").count() == 0
        assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
        page.evaluate("document.documentElement.lang='fr'")
        expect(summary).to_have_text("Preview podcast episodes from RSS")
        expect(panel).to_have_attribute("lang", "en")
        expect(address).to_have_value("http://feed.example/audio.aac")

        # With one episode the OS picker may never emit a change event:
        # its only row can already appear selected on a touch device.
        text.fill('<rss version="2.0"><channel><item><title>One episode</title>'
                  '<enclosure url="https://feed.example/one.mp3" type="audio/mpeg"/>'
                  '</item></channel></rss>')
        read.click()
        expect(choices).to_have_value("0")
        expect(address).to_be_visible()
        expect(address).to_have_value("https://feed.example/one.mp3")

        for invalid in (
            '<!DOCTYPE rss SYSTEM "https://blocked.example/feed.dtd">' + _FEED,
            '<?xml-stylesheet href="https://blocked.example/logo.xsl" type="text/xsl"?><rss/>',
            '<rss xmlns:h="http://www.w3.org/1999/xhtml"><h:img src="https://blocked.example/x"/></rss>',
            '<rss version="2.0"><channel>' + "<item/>" * 101 + "</channel></rss>",
            _FEED[:-2], _FEED.replace("</rss>", "<channel/></rss>"),
            "https://blocked.example/feed.rss",
        ):
            text.fill(invalid)
            expect(address).to_have_value("")
            read.click()
            expect(status).to_contain_text("Not a supported RSS 2.0 feed")
            expect(choices.locator("option")).to_have_count(0)
            expect(text).to_have_value("")
            expect(panel).not_to_contain_text("blocked.example")

        text.fill('<rss version="2.0"><channel><item><title>No audio</title></item></channel></rss>')
        read.click()
        expect(status).to_contain_text("Episodes: 0")
        expect(choices).to_be_hidden()
        clear.click()
        expect(status).to_be_empty()
        text.fill(_FEED)
        summary.click()
        expect(text).to_have_value("")
        summary.click()
        text.fill(_FEED)
        read.click()
        choices.select_option("0")
        page.evaluate("document.body.classList.replace('lab-mode', 'standard-mode')")
        expect(panel).to_be_hidden()
        expect(choices.locator("option")).to_have_count(0)
        expect(address).to_have_value("")
        expect(page.locator('#station-form [name="stream_url"]')).to_have_value("")
        assert not page.evaluate(
            "[localStorage,sessionStorage].some(s => /feed[.]example|SECRET/.test(JSON.stringify(s)))"
        )
        assert not forbidden and not errors
        browser.close()
