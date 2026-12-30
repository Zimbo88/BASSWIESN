"""The timed trial panel observes a local status report, never a radio."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect, sync_playwright

pytestmark = [pytest.mark.browser, pytest.mark.integration]

_STATUS = "/api/airplay-bridge/timed/status"
_STATIC = Path("basswiesn/app/static")
_NAMES = ["AP2 Living room Test a135bc", "AP2 Kitchen Test a135bc"]


@pytest.fixture
def trial_panel() -> Iterator[tuple[Page, dict[str, Any], list[str]]]:
    state: dict[str, Any] = dict(ok=True, state="OFFLINE", names=[], seconds_left=0, released=0, total=0, code="")
    origin = "http://example.invalid"
    calls: list[str] = []
    errors: list[str] = []

    def intercept(route: Route) -> None:
        if route.request.url == origin + "/":
            route.fulfill(content_type="text/html; charset=utf-8", body=(
                '<html lang="de"><body class="lab-mode"><section class="view is-active" id="view-health">'
                '<section class="airplay-readiness-panel"></section></section></body></html>'))
            return
        path = route.request.url.removeprefix(origin)
        calls.append(route.request.method + " " + path)
        if path == _STATUS and route.request.method == "GET":
            if state.get("http_error"):
                route.fulfill(status=503, json={"detail": "private reason"})
            else:
                route.fulfill(json=state)
        else:
            route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 393, "height": 852})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", intercept)
        page.clock.install()
        page.goto(origin)
        page.add_style_tag(path=_STATIC / "app.css")
        for script in ("api", "translations", "language-extension", "locale-301", "locale-302"):
            page.add_script_tag(path=_STATIC / "js" / f"{script}.js")
        page.evaluate('BasswiesnI18n.setLanguage("de")')
        for script in ("airplay-runtime", "airplay-timed"):
            page.add_script_tag(path=_STATIC / "js" / f"{script}.js")
        try:
            yield page, state, calls
            assert not errors
            assert all(call == "GET " + _STATUS for call in calls)
        finally:
            browser.close()


def test_timed_status_requires_a_click_and_only_polls_active_trial(
    trial_panel: tuple[Page, dict[str, Any], list[str]],
) -> None:
    page, state, calls = trial_panel
    panel = page.locator("#airplay-timed")
    expect(page.locator(".airplay-readiness-panel + #airplay-timed + #airplay-runtime h3")).to_contain_text("MP3")
    expect(panel.get_by_role("button")).to_have_count(1)
    expect(panel).to_contain_text("Startpegel kommt vom Radio")
    page.clock.fast_forward(6000)
    assert not calls
    status = panel.get_by_role("status")
    refresh = panel.get_by_role("button", name="AP2-Status lesen")
    refresh.click()
    expect(status).to_contain_text("Kein aktueller Test")
    page.clock.fast_forward(6000)
    assert len(calls) == 1
    state.update(state="PREPARING", total=2)
    refresh.click()
    expect(status).to_contain_text("bereitet den Test vor")
    state.update(state="WAITING", names=_NAMES, seconds_left=75)
    page.clock.fast_forward(2200)
    expect(panel.locator("li")).to_have_text(_NAMES)
    expect(panel).to_contain_text("75 s")
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
    state.update(state="STREAMING", released=1, seconds_left=87)
    page.clock.fast_forward(2200)
    expect(status).to_contain_text("Audiofreigabe: 1/2")
    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate('BasswiesnI18n.setLanguage("en")')
    expect(status).to_contain_text("Check for sound")
    expect(panel.locator("li")).to_have_text(_NAMES)
    state.update(state="REJECTED", names=[], seconds_left=0, released=0, code="PARTIAL")
    page.clock.fast_forward(2200)
    expect(status).to_contain_text("only some radios")
    expect(panel.locator("li")).to_have_count(0)
    page.clock.fast_forward(6000)
    assert len(calls) == 5


def test_timed_rejections_explain_how_to_continue_without_exposing_errors(
    trial_panel: tuple[Page, dict[str, Any], list[str]],
) -> None:
    page, state, calls = trial_panel
    panel = page.locator("#airplay-timed")
    refresh = panel.get_by_role("button")
    status = panel.get_by_role("status")
    state.update(state="REJECTED", total=1, code="AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY")
    refresh.click()
    expect(status).to_contain_text("natives AirPlay")
    expect(status).to_contain_text("Standby")
    page.evaluate('BasswiesnI18n.setLanguage("ja")')
    expect(status).to_contain_text("Switch output back to the iPhone")
    for suffix, message in (("STANDBY", "standby first"), ("STANDALONE", "SoundTouch group"), ("UNMUTED", "Unmute")):
        state.update(code=f"AIRPLAY_TIMED_PREFLIGHT_REQUIRES_{suffix}")
        refresh.click()
        expect(status).to_contain_text(message)
    state.update(state="REVIEW", code="TRIAL_FAILED")
    refresh.click()
    expect(status).to_contain_text("Outcome unresolved")
    for data in (
        {"state": "WAITING", "code": "", "total": 2, "names": [*_NAMES[:1], "not a receiver"], "seconds_left": 10},
        {"names": _NAMES, "seconds_left": 181},
        {"state": "REJECTED", "names": [], "code": "private reason", "seconds_left": 0},
        {"http_error": True},
    ):
        state.update(data)
        refresh.click()
        expect(status).to_contain_text("No automatic retry")
        expect(refresh).to_be_enabled()
        expect(panel).not_to_contain_text("private reason")
        expect(panel.locator("li")).to_have_count(0)
    page.clock.fast_forward(6000)
    assert len(calls) == 9


def test_timed_late_report_cannot_resurrect_a_receiver_after_navigation(
    trial_panel: tuple[Page, dict[str, Any], list[str]],
) -> None:
    page, state, calls = trial_panel
    panel = page.locator("#airplay-timed")
    refresh = panel.get_by_role("button")
    state.update(state="WAITING", names=_NAMES[:1], seconds_left=30, total=1)
    refresh.click()
    expect(panel.get_by_role("status")).to_contain_text("genau diesen Eintrag")
    page.evaluate("""() => {
        window.actualGet = BasswiesnApi.getJson;
        BasswiesnApi.getJson = (_, {signal}) => new Promise(resolve => {
            window.pendingSignal = signal;
            window.oldResponse = resolve;
        });
    }""")
    page.clock.fast_forward(2200)
    expect(refresh).to_be_disabled()
    page.evaluate('document.getElementById("view-health").classList.remove("is-active")')
    assert page.evaluate("window.pendingSignal.aborted")
    page.evaluate("""() => {
        BasswiesnApi.getJson = window.actualGet;
        document.getElementById("view-health").classList.add("is-active");
    }""")
    state.update(state="FINISHED", names=[], seconds_left=0)
    refresh.click()
    expect(panel).to_contain_text("Test beendet")
    page.evaluate("value => window.oldResponse(value)", dict(state, state="WAITING", names=_NAMES[:1], seconds_left=30))
    page.clock.fast_forward(6000)
    expect(panel).to_contain_text("Test beendet")
    expect(panel.locator("li")).to_have_count(0)
    assert len(calls) == 2


def test_timed_names_expire_and_leaving_the_view_or_lab_stops_polling(
    trial_panel: tuple[Page, dict[str, Any], list[str]],
) -> None:
    page, state, calls = trial_panel
    panel = page.locator("#airplay-timed")
    refresh = panel.get_by_role("button")
    state.update(state="WAITING", names=_NAMES, seconds_left=1, total=2)
    refresh.click()
    expect(panel.locator("li")).to_have_count(2)
    page.clock.fast_forward(1500)
    expect(panel.get_by_role("status")).to_contain_text("Zeitfenster abgelaufen")
    expect(panel.locator("li")).to_have_count(0)
    state.update(seconds_left=65)
    for index, (node, hidden, visible) in enumerate((
        ("#view-health", "view", "view is-active"),
        ("body", "standard-mode", "lab-mode"),
        ("body", "easy-mode", "lab-mode"),
    ), start=2):
        refresh.click()
        expect(panel.locator("li")).to_have_text(_NAMES)
        page.locator(node).evaluate("(el, mode) => el.className = mode", hidden)
        expect(panel).to_be_hidden()
        page.clock.fast_forward(6000)
        page.locator(node).evaluate("(el, mode) => el.className = mode", visible)
        expect(panel).to_be_visible()
        expect(panel.locator("li")).to_have_count(0)
        page.clock.fast_forward(6000)
        assert len(calls) == index
