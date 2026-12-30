"""The setup guide must not need a configured library, a server, or a radio."""
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.services.system_settings import WEB_LANGUAGE_CODES

APP = Path(__file__).resolve().parents[1] / "basswiesn" / "app"
GUIDE = "dlna-guide.mjs"


def test_dlna_guide_is_available_before_enabling_the_library() -> None:
    template = (APP / "views/home/stations.html").read_text(encoding="utf-8")
    index = (APP / "views/index.html").read_text(encoding="utf-8")
    assert template.index('id="view-media"') < template.index('id="dlna-guide"') < template.index('id="dlna-library-panel"')
    assert index.count(f'/static/js/{GUIDE}?') == 1


@pytest.mark.browser
@pytest.mark.integration
@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_dlna_guide_offline_keyboard_and_language_switch(engine: str) -> None:
    html = (APP / "views/home/stations.html").read_text(encoding="utf-8")
    start = html.index('<details id="dlna-guide"')
    panel = html[start:html.index("</details>", start) + len("</details>")]
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 320, "height": 720}, offline=True)
        requests: list[str] = []
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.set_content(f'<html lang="en"><body>{panel}</body></html>')
        page.add_script_tag(path=APP / "static/js" / GUIDE, type="module")
        guide = page.locator("#dlna-guide")
        summary = guide.locator("summary")
        expect(summary).to_be_visible()
        summary.focus()
        summary.press("Enter")
        expect(guide.locator("h3")).to_be_visible()
        for code in [*sorted(WEB_LANGUAGE_CODES), "unknown"]:
            page.evaluate("code => { document.documentElement.lang = code; }", code)
            expect(guide).to_have_attribute("lang", "en" if code == "unknown" else code)
            expect(summary).to_be_focused()
            expect(guide.locator("h3")).to_be_visible()
            steps = guide.locator("li").all_text_contents()
            assert len(steps) == 4 and all(steps)
            assert "NAS" in steps[0] and "HTTP" in steps[1] and "MP3" in steps[2]
            network, audio = guide.locator("p").all_text_contents()
            assert "SSDP" in network and "UDP 1900" in network
            assert "FLAC" in audio and "WAV" in audio and "16" in audio
        expect(summary).to_have_text("Set up and test DLNA")
        summary.press("Enter")
        expect(guide.locator("h3")).not_to_be_visible()
        assert not errors and not requests
        browser.close()
