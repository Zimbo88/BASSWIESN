"""Authored text, explicit publication lookup and mobile layout; no LAN calls."""
import json
import os
from pathlib import Path

import httpx
import pytest
from basswiesn import __version__, __version_date__
from basswiesn.app import db as database
from basswiesn.app.models import RuntimeState
from playwright.sync_api import sync_playwright
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("mode", ["easy", "standard", "lab"])
def test_about_original_statement_publication_date_and_manual_refresh(engine, language, mode):
    # Synthetic cached GitHub observation: never assume the running release has
    # an already-bundled publication date, and never invent one in product code.
    with database.SessionLocal() as db:
        db.add(RuntimeState(key="release_publication:" + __version__, value=json.dumps({
            "version": __version__, "published_at": "2026-01-15T08:09:10Z"})))
        db.commit()
    data = Path("basswiesn/app/static/js/about.js").read_text()
    story = json.loads(data.split("window.BasswiesnAbout = ", 1)[1].rstrip(";\n"))["stories"][language]
    with _LiveServer() as server, sync_playwright() as pw:
        assert httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": mode, "web_language": language,
            "show_startup_warning": "false", "first_run_warning_required": "false"}).status_code == 200
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 430, "height": 932}, is_mobile=True, has_touch=True)
        requests, errors = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server.url + "/") else route.abort())
        response = {
            "version": __version__, "publication_status": "PUBLISHED", "published_at": "2026-01-15T08:09:10Z",
            "refresh_status": "OK",
        }

        def publication(route):
            requests.append(route.request.method)
            route.fulfill(json=response)
        page.route("**/api/version/publication-refresh", publication)
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function('document.querySelector("#local-test-summary")?.children.length > 0')
        page.locator('[data-view="about"]').click()
        assert requests == []  # Not on load or opening About.
        assert page.locator(".about-story > *").all_text_contents() == [block["text"] for block in story]
        assert "2026" in page.locator("#about-release-date").inner_text()
        assert "2026" in page.locator("#server-identity").inner_text()
        assert page.locator(".about-technical-note").count() == 1
        channel = page.locator("#about-build").text_content()
        assert channel != "—"
        for theme in ("light", "dark"):
            page.locator("[data-theme-select]").select_option(theme)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if folder := os.environ.get("BASSWIESN_UI_ARTIFACT_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(Path(folder) / f"about-{engine}-{language}-{mode}-{theme}.png"))
                if engine == "webkit" and mode == "easy":
                    page.locator(".about-story h3").first.scroll_into_view_if_needed()
                    page.screenshot(path=str(Path(folder) / f"story-{language}-{theme}.png"))
                    page.locator(".about-technical-note").scroll_into_view_if_needed()
                    page.screenshot(path=str(Path(folder) / f"status-{language}-{theme}.png"))
        page.locator("#about-publication-refresh").click()
        page.wait_for_function('document.querySelector("#about-publication-message").textContent.includes("Update") || document.querySelector("#about-publication-message").textContent.includes("update")')
        assert requests == ["POST"]
        assert ("kein Update installiert" if language == "de" else "No update was installed") in page.locator("#about-publication-message").inner_text()
        page.evaluate("renderAboutContent()")
        assert page.locator("#about-build").text_content() == channel
        if mode == "easy":
            labels = json.loads(data.split("window.BasswiesnAbout = ", 1)[1].rstrip(";\n"))["labels"][language]
            verified = page.locator("#about-release-date").inner_text()
            for other_version, stamp in (("9.8.7", "2026-02-01T10:00:00Z"), (__version__, "2026-02-30T10:00:00Z")):
                response.update(version=other_version, published_at=stamp)
                with page.expect_response("**/api/version/publication-refresh"):
                    page.locator("#about-publication-refresh").click()
                page.wait_for_function('!document.querySelector("#about-publication-refresh").disabled')
                assert page.locator("#about-release-date").inner_text() == verified
                assert page.locator("#about-publication-message").inner_text() == labels["dateFailure"]
        # No date from another version or the local clock may leak into a
        # not-yet-published development version.
        page.evaluate('state.applicationVersion = "3.0.0-unpublished"; renderAboutContent(); updateServerIdentity();')
        assert page.locator("#about-release-date").inner_text() == ("Datum noch nicht bekannt" if language == "de" else "Date not yet known")
        assert page.locator("#about-snapshot-date").count() == 0
        assert "2026" not in page.locator("#server-identity").inner_text()
        page.evaluate('state.systemSettings.lan_host = ""; state.setupWizardServer = {}; updateServerIdentity();')
        assert page.locator("#server-identity").get_attribute("title") == (
            "Keine sichere LAN Host-IP erkannt oder gesetzt." if language == "de"
            else "No safe LAN host IP detected or configured.")
        assert page.locator(".about-story > *").all_text_contents() == [block["text"] for block in story]
        assert errors == []
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_about_acknowledgement_all_languages_without_fake_publication(engine):
    data = Path("basswiesn/app/static/js/about.js").read_text()
    about = json.loads(data.split("window.BasswiesnAbout = ", 1)[1].rstrip(";\n"))
    thanks = about["acknowledgements"]
    with _LiveServer() as server, sync_playwright() as pw:
        assert httpx.post(server.url + "/api/system/settings", json={
            "show_startup_warning": "false", "first_run_warning_required": "false"}).status_code == 200
        browser = getattr(pw, engine).launch(headless=True)
        # A western timezone must not shift the explicitly dated snapshot back a day.
        page = browser.new_page(viewport={"width": 430, "height": 932}, timezone_id="America/Los_Angeles")
        errors, external_requests = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        def route_request(route):
            if route.request.url.startswith(server.url + "/"):
                route.continue_()
            else:
                external_requests.append(route.request.url)
                route.abort()
        page.route("**/*", route_request)
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function('document.querySelector("#local-test-summary")?.children.length > 0')
        page.locator('[data-view="about"]').click()
        for language, copy in thanks["locales"].items():
            page.evaluate('''language => {
                state.systemSettings.web_language = language;
                applyUiPreferences();
                renderAboutContent();
            }''', language)
            labels = about["labels"][language]
            page.wait_for_function(
                "code => document.querySelector('.about-story:not([aria-busy])')?.lang === code",
                arg=language,
            )
            paragraphs = (
                [block["text"] for block in about["stories"][language]] if language in about["stories"]
                else json.loads(Path(f"basswiesn/app/static/js/about-stories/{language}.json").read_text(encoding="utf-8"))
            )
            assert page.locator(".about-story > *").all_text_contents() == paragraphs
            assert page.locator("#about-story-language").input_value() == language
            assert page.locator("#about-story-language option").count() == len(about["labels"])
            assert page.locator(".about-intro").text_content() == labels["intro"]
            channel = "candidate" if page.evaluate("state.publication.build_type") == "Release Candidate" else "stable"
            assert page.locator("#about-build").text_content() == labels[channel]
            assert page.locator("#about-release-date").text_content() == labels["dateUnknown"]
            assert labels["lab"] in page.locator(".about-technical-note").text_content()
            assert page.locator(".about-disclaimer").text_content() == labels["disclaimer"]
            assert page.locator(".about-thanks").get_attribute("lang") == language
            assert page.locator("#about-thanks-title").inner_text() == copy["heading"]
            assert page.locator(".about-thanks p").inner_text() == copy["text"]
            link = page.locator(".about-thanks a")
            assert link.get_attribute("href") == thanks["projectUrl"]
            assert "noopener" in link.get_attribute("rel")
            assert link.bounding_box()["height"] >= 44
            date = page.locator("#about-snapshot-date")
            assert date.get_attribute("datetime") == __version_date__
            assert date.inner_text() == page.evaluate('''([language, versionDate]) =>
                new Intl.DateTimeFormat(language, {dateStyle: "long", timeZone: "UTC"})
                    .format(new Date(versionDate + "T00:00:00Z"))''', [language, __version_date__])
            assert not page.evaluate('state.publication?.published_at')
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # Switch only the signed essay. The language of the web UI and the
        # device settings are not affected, even after a version re-render.
        original_language = page.locator("html").get_attribute("lang")
        picker = page.locator("#about-story-language")
        picker.select_option("de")
        page.evaluate("renderAboutContent()")
        assert picker.input_value() == "de"
        assert page.locator(".about-story").get_attribute("lang") == "de"
        assert page.locator(".about-story > *").all_text_contents() == [
            block["text"] for block in about["stories"]["de"]
        ]
        picker.select_option("en")
        assert page.locator(".about-story").get_attribute("lang") == "en"
        assert page.locator("html").get_attribute("lang") == original_language
        if folder := os.environ.get("BASSWIESN_UI_ARTIFACT_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            for language in ("de", "en", "ja", "th"):
                page.evaluate('lang => {state.systemSettings.web_language=lang; applyUiPreferences(); renderAboutContent();}', language)
                page.locator(".about-thanks").scroll_into_view_if_needed()
                page.screenshot(path=str(Path(folder) / f"thanks-{engine}-{language}.png"))
        assert errors == []
        assert external_requests == []
        browser.close()


def test_missing_or_stale_story_cannot_replace_the_latest_language_choice():
    with _LiveServer() as server, sync_playwright() as pw:
        assert httpx.post(server.url + "/api/system/settings", json={
            "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
        }).status_code == 200
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server.url + "/") else route.abort())
        page.goto(server.url, wait_until="networkidle")
        page.locator('[data-view="about"]').first.click()
        picker = page.locator("#about-story-language")
        page.route("**/about-stories/fr.json", lambda route: route.fulfill(json=["incomplete"]))
        picker.select_option("fr")
        page.locator(".about-language-note").wait_for()
        assert picker.input_value() == "en"
        assert page.locator(".about-story").get_attribute("lang") == "en"
        page.unroute("**/about-stories/fr.json")
        pending = []
        page.route("**/about-stories/fr.json", lambda route: pending.append(route))
        with page.expect_request("**/about-stories/fr.json"):
            picker.select_option("fr")
        picker.select_option("de")
        with page.expect_response("**/about-stories/fr.json"):
            pending[0].continue_()
        page.wait_for_load_state("networkidle")
        assert page.locator(".about-language-note").count() == 0
        assert page.locator(".about-story").get_attribute("lang") == "de"
        picker.select_option("fr")
        page.wait_for_function("document.querySelector('.about-story').lang === 'fr'")
        assert page.locator("html").get_attribute("lang") == "en"
        browser.close()
