"""Only generated silence, loaded in two browser engines. No live media or devices."""
import io
import json
import wave

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


def chapter(name: str, duration: int = 36) -> dict:
    content = io.BytesIO()
    with wave.open(content, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(duration * 16000))
    return {"name": name, "mimeType": "audio/wav", "buffer": content.getvalue()}


def _wait_for_resume_position(page):
    # WebKit may expose the requested time before the seek is committed.
    # The player deliberately ignores checkpoints during that interval.
    page.wait_for_function("""() => {
        const audio = document.querySelector('#shelf-audio');
        return audio && !audio.seeking && audio.currentTime >= 15;
    }""")


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
@pytest.mark.parametrize("flow", ["bookmarks", "collections"])
def test_resume_and_bookmarks_do_not_transfer_files(engine, language, width, flow):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 932})
        page.set_default_timeout(6000)
        errors, calls = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def intercept(route):
            url = route.request.url
            if url.startswith("blob:" + server.url + "/"):
                return route.continue_()
            if not url.startswith(server.url + "/"):
                errors.append("Unexpected external request")
                return route.abort()
            calls.append(url)
            return route.continue_()

        page.route("**/*", intercept)
        panel = page.locator("#media-shelf")
        audio = panel.locator("audio")
        chapters = [chapter("Episode 10.wav"), chapter("Episode 2.wav")]
        saved = "() => localStorage.getItem('basswiesn.mediaShelf.v1')"

        def open_shelf():
            # Wait for the real startup and its final passive reads, not a
            # 500 ms gap in network traffic shared with the whole dashboard.
            page.goto(server.url, wait_until="domcontentloaded")
            page.wait_for_function("""document.body.dataset.initialViewReady === 'true'
                && document.body.classList.contains('lab-mode')
                && document.querySelector('#local-test-summary')?.children.length > 0""")
            page.locator(".advanced-nav > summary").click()
            page.locator('[data-view="media"]').click()
            panel.locator("summary").first.click()
            calls.clear()

        open_shelf()
        if flow == "collections":
            _exercise_collections(page, panel, chapters, language, calls, errors, open_shelf)
            assert page.evaluate(saved) is None
            assert not calls and not errors
            browser.close()
            return
        panel.locator("#shelf-album").fill("Private book")
        panel.locator("#shelf-files").set_input_files(chapters)
        expect(panel.locator("li strong")).to_have_text(["1. Episode 2.wav", "2. Episode 10.wav"])
        assert page.evaluate(saved) is None
        panel.locator("#shelf-remember").check()
        panel.locator("#shelf-rating-0").select_option("4")
        panel.locator("#shelf-favorite-0").click()
        panel.locator("#shelf-scope").select_option("favorites")
        expect(panel.locator("li:visible")).to_have_count(1)
        panel.locator("#shelf-scope").select_option("album:Private book")
        panel.locator("#shelf-play-0").click()
        page.wait_for_function("!document.querySelector('#shelf-audio') || document.querySelector('#shelf-audio').readyState >= 2")
        assert audio.count(), (panel.locator("#shelf-message").inner_text(), calls, errors)
        page.wait_for_function("document.querySelector('#shelf-audio')?.currentTime > 0")
        expect(panel.locator("#shelf-files")).to_be_disabled()
        panel.locator("#shelf-forward").click()
        _wait_for_resume_position(page)
        panel.locator("#shelf-next").click()
        expect(audio).to_have_attribute("aria-label", "Episode 10.wav")
        panel.locator("#shelf-previous").click()
        expect(audio).to_have_attribute("aria-label", "Episode 2.wav")
        _wait_for_resume_position(page)
        panel.locator("#shelf-stop").click()
        expect(audio).to_have_count(0)
        panel.locator("#shelf-bmx summary").click()
        expect(panel.locator("#shelf-bmx pre")).to_contain_text("bmx_track")
        model = json.loads(panel.locator("#shelf-bmx pre").inner_text())
        assert len(model["tracks"]) == 2 and "blob:" not in str(model)
        record = page.evaluate(saved)
        assert "Private" not in record and "Episode" not in record
        assert json.loads(record)[0][1] >= 15
        assert not calls and not errors

        open_shelf()
        expect(audio).to_have_count(0)
        expect(panel.locator("li")).to_have_count(0)
        panel.locator("#shelf-files").set_input_files(chapters)
        expect(panel.locator("#shelf-rating-0")).to_have_value("4")
        expect(panel.locator("#shelf-favorite-0")).to_have_attribute("aria-pressed", "true")
        expect(panel.locator("#shelf-play-0")).to_have_text("Fortsetzen" if language == "de" else "Resume")
        panel.locator("#shelf-continuous").check()
        panel.locator("#shelf-play-0").click()
        _wait_for_resume_position(page)
        audio.evaluate("a => a.currentTime = a.duration - 0.3")
        expect(audio).to_have_attribute("aria-label", "Episode 10.wav")
        page.wait_for_function("document.querySelector('#shelf-audio')?.currentTime > 0")
        expect(panel.locator("li small").first).to_have_text("00:00:00")
        assert panel.evaluate("p => p.scrollWidth <= p.clientWidth + 2")
        panel.locator("#shelf-remember").uncheck()
        panel.locator("summary").first.click()
        expect(audio).to_have_count(0)
        assert page.evaluate(saved) is None
        assert not calls and not errors
        browser.close()


def _exercise_collections(page, panel, chapters, language, calls, errors, open_shelf):
    stored = "() => localStorage.getItem('basswiesn.mediaShelf.collections.v1')"
    audio = panel.locator("audio")
    page.on("dialog", lambda dialog: dialog.accept())
    choice = panel.locator("#shelf-series-choice")
    name = panel.locator("#shelf-series-name")
    progress = panel.locator("#shelf-series-progress")
    resume = panel.locator("#shelf-series-resume")
    summary = panel.locator("#shelf-series summary")
    summary.click()
    assert page.evaluate(stored) is None
    name.fill("My book")
    panel.locator("#shelf-series-kind").select_option("book")
    panel.locator("#shelf-series-create").click()
    panel.locator("#shelf-append").set_input_files(chapters)
    expect(progress).to_contain_text("2/2")
    expect(resume).to_contain_text("Kapitel 1" if language == "de" else "Chapter 1")
    expect(panel.locator("#shelf-title-0")).to_contain_text("Episode 2.wav")
    panel.locator("#shelf-favorite-0").click()
    panel.locator("#shelf-rating-0").select_option("4")
    resume.click()
    expect(choice).to_be_disabled()
    page.wait_for_function("document.querySelector('#shelf-audio')?.currentTime > 0")
    panel.locator("#shelf-forward").click()
    _wait_for_resume_position(page)
    panel.locator("#shelf-stop").click()
    assert "Episode" not in page.evaluate(stored)
    assert not calls and not errors

    open_shelf()
    summary.click()
    choice.select_option("0")
    expect(resume).to_be_disabled()
    expect(panel.locator("#shelf-rating-0")).to_have_value("4")
    expect(panel.locator("#shelf-favorite-0")).to_have_attribute("aria-pressed", "true")
    panel.locator("#shelf-files").set_input_files([chapters[0], chapter("Unrelated.wav")])
    expect(progress).to_contain_text("1/2")
    expect(resume).to_be_disabled()
    expect(panel.locator("#shelf-play-1")).to_be_enabled()
    panel.locator("#shelf-files").set_input_files(chapters[1])
    expect(resume).to_be_enabled()
    expect(audio).to_have_count(0)
    resume.click()
    _wait_for_resume_position(page)
    audio.evaluate("a => a.currentTime = a.duration - 0.3")
    expect(audio).to_have_count(0)
    expect(progress).to_contain_text("1/2")
    expect(resume).to_contain_text("Kapitel 2" if language == "de" else "Chapter 2")
    panel.locator("#shelf-clear").click()
    expect(progress).to_contain_text("0/2")
    assert panel.evaluate("p => p.scrollWidth <= p.clientWidth + 2")
    choice.select_option("")
    name.fill("My show")
    panel.locator("#shelf-series-create").click()
    panel.locator("#shelf-append").set_input_files(chapters[1])
    expect(resume).to_contain_text("Folge 1" if language == "de" else "Episode 1")
    expect(panel.locator("#shelf-rating-0")).to_have_value("0")
    name.fill("My podcast")
    panel.locator("#shelf-series-rename").click()
    choice.select_option("0")
    expect(progress).to_contain_text("My book · 1/2")
    panel.locator("#shelf-series-delete").click()
    assert [row[0] for row in json.loads(page.evaluate(stored))] == ["My podcast"]
    panel.locator("#shelf-series-erase").click()
    assert page.evaluate(stored) is None

    # Simulate another tab forgetting this collection between checkpoints.
    # A stale review/edit must not silently recreate the library.
    name.fill("Shared")
    panel.locator("#shelf-series-create").click()
    panel.locator("#shelf-append").set_input_files(chapters[0])
    expect(panel.locator("#shelf-rating-0")).to_be_enabled()
    page.evaluate("localStorage.removeItem('basswiesn.mediaShelf.collections.v1')")
    panel.locator("#shelf-rating-0").select_option("5")
    expect(panel.locator("#shelf-series-status")).to_contain_text(
        "Nicht weiter gespeichert" if language == "de" else "Further progress not saved"
    )
    expect(choice).to_be_disabled()
    assert page.evaluate(stored) is None
