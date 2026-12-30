"""Local, intercepted remote: session state and old reconnect evidence are not now-playing data."""
from playwright.sync_api import Route, expect
import pytest

from test_remote_volume_browser import Remotes, remotes  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


def test_reconnect_history_and_local_refresh_do_not_restart_radio(remotes: Remotes):
    history = {"result": "PLAYBACK_VERIFIED", "current_session": False, "manual_review_required": False,
               "finished_at": "2026-10-12T12:50:00+00:00"}
    saved = {"enabled": True, "state": "ARMED", "last_result": "PLAYBACK_VERIFIED", "last_attempt": history}
    language = "de" if remotes.context.browser.browser_type.name == "chromium" else "en"
    de = language == "de"
    page = remotes.context.new_page()
    calls = []
    path = "/api/devices/ROOM-A/live-reconnect"
    delayed = []
    unavailable = False

    def reconnect(route: Route):
        if route.request.method == "PUT":
            saved.update(route.request.post_data_json)
        elif delayed:
            delayed.append(route)
            return
        if unavailable:
            return route.fulfill(status=503, json={"detail": "unknown"})
        return route.fulfill(json=saved)

    page.route("**/api/system/settings", lambda route: route.fulfill(json={
        "web_language": language, "ui_mode": "standard", "safe_startup_volume": 30,
    }))
    page.route("**" + path, reconnect)
    page.on("request", lambda r: calls.append((r.method, r.url.removeprefix(remotes.origin))))
    page.goto(remotes.origin + "/remote/ROOM-A", wait_until="networkidle")
    toggle = page.locator("#remote-reconnect")
    refresh = page.locator("#remote-reconnect-refresh")
    state = page.locator("#remote-reconnect-state")
    attempt = page.locator("#remote-reconnect-attempt")
    expect(toggle).to_be_checked()
    expect(state).to_contain_text("Streamende" if de else "stream end")
    expect(attempt).to_contain_text("frühere Sitzung" if de else "previous session")
    expect(attempt).to_contain_text("2026")
    expect(attempt).to_contain_text("keinen aktuellen Ton" if de else "does not confirm current sound")
    assert "PLAYBACK_VERIFIED" not in state.inner_text()
    saved.update(state="CANCELLED", current_decision="COOLDOWN")
    calls.clear()
    refresh.click()
    expect(state).to_contain_text("Kein erneuter Start" if de else "skipped")
    expect(attempt).to_contain_text("2026")
    assert calls == [("GET", path)]

    saved.update(state="FINISHED", current_decision="USER_STATE_OR_SOURCE_CHANGED", last_attempt=None)
    refresh.click()
    expect(state).to_contain_text("keinen Verbindungsversuch" if de else "No reconnect attempt")
    expect(attempt).to_be_empty()
    saved.update(state="FINISHED", current_decision=None, last_result="OUTCOME_UNKNOWN_AFTER_CANCELLATION",
                 last_attempt=history)
    history.update(result=saved["last_result"], current_session=True, manual_review_required=True)
    refresh.click()
    expect(attempt).to_contain_text("abgebrochen" if de else "interrupted")
    expect(attempt).to_contain_text("Radiostatus prüfen" if de else "Check the radio")
    history.update(result="READBACK_DIVERGED")
    refresh.click()
    expect(attempt).to_contain_text("wichen ab" if de else "differed")
    assert not page.evaluate("document.documentElement.scrollWidth > window.innerWidth")

    # A slow status refresh must neither swallow a toggle nor overwrite its
    # newer PUT + GET. No radio endpoint is involved in this sequence.
    calls.clear()
    delayed.append(True)
    with page.expect_request("**" + path):
        refresh.click()
    expect(refresh).to_be_disabled()
    expect(toggle).to_be_enabled()
    pending = delayed.pop()
    delayed.clear()
    toggle.uncheck()
    expect(state).to_contain_text("ist aus" if de else "is off")
    pending.fulfill(json={"enabled": True, "state": "ARMED"})
    expect(toggle).not_to_be_checked()
    assert calls == [("GET", path), ("PUT", path), ("GET", path)]
    unavailable = True
    refresh.click()
    expect(toggle).to_be_disabled()
    expect(state).to_contain_text("unbekannt" if de else "unknown")
    expect(attempt).to_be_empty()
    unavailable = False
    refresh.click()
    expect(toggle).to_be_enabled()
    expect(toggle).not_to_be_checked()
    assert calls[-2:] == [("GET", path), ("GET", path)]
    assert not remotes.posts
