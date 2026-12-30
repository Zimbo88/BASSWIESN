"""Use the real LAB views and a disposable database, with no files or radio I/O."""
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, MediaItem, PlayHistory
from basswiesn.app.services import lab_diary
from browser_dashboard import open_dashboard
from test_lab_tools_browser import DESK, OTHER, _tab, _tools
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.fixture
def library(monkeypatch):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    errors = []

    def deny_radio(*args, **kwargs):
        errors.append("Unexpected radio transport")
        raise AssertionError("This journey uses the index and diary only")

    def local_only(route):
        if route.request.url.startswith(server.url + "/"):
            return route.continue_()
        errors.append("Non-local request")
        return route.abort()

    monkeypatch.setattr(SoundTouchClient, "__init__", deny_radio)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "easy", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        with app_db.SessionLocal() as db:
            db.add_all([
                Device(device_id=DESK, name="Desk", ip_address="192.0.2.41", model="SoundTouch 30"),
                Device(device_id=OTHER, name="Office", ip_address="192.0.2.42", model="SoundTouch 10"),
            ])
            db.commit()
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                service_workers="block")
        page.set_default_timeout(6000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", local_only)
        open_dashboard(page, server.url, mode="easy")
        yield page
        assert not errors
        browser.close()


def test_diary_stale_consent_after_room_renamed_requires_fresh_read(library):
    host = _tools(library)
    body = _tab(host, "diary", "input[type=search]:enabled")
    enable = body.get_by_role("button", name="Enable archive")
    expect(body).to_contain_text("Title archive · Desk · off")
    # A second operator moved the radio, without changing its hardware ID.
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id=DESK).update({"name": "Bedroom"})
        db.commit()
    with library.expect_response("**/api/lab/diary/recording") as saved:
        enable.click()
    assert saved.value.status == 409
    with app_db.SessionLocal() as db:
        assert lab_diary._read(db, DESK)[0] is None
    expect(body.get_by_role("status")).to_contain_text("Change not confirmed")
    body.get_by_role("button", name="Show", exact=True).click()
    expect(body).to_contain_text("Title archive · Bedroom · off")
    enable.click()
    expect(body).to_contain_text("Title archive · Bedroom · manual only")
    body.get_by_role("checkbox").check()
    expect(body.get_by_role("button", name="Disable archive")).to_have_count(0)
    host.locator("#lab-tools-room").select_option(OTHER)
    expect(body).to_contain_text("Title archive · Office · off")
    with app_db.SessionLocal() as db:
        assert lab_diary._read(db, DESK)[1].since is not None
        assert lab_diary._read(db, OTHER)[0] is None


def test_diary_typing_new_filter_then_next_does_not_skip_first_page(library):
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        for i in range(1, 56):
            start = now - timedelta(minutes=i)
            db.add(PlayHistory(device_id=DESK, started_at=start, ended_at=start + timedelta(seconds=20),
                               station_name=("Wave" if i % 2 else "Classic") + f" {i}"))
        db.commit()
    host = _tools(library)
    body = _tab(host, "diary", "input[type=search]:enabled")
    body.locator("select").first.select_option("all")
    expect(body).to_contain_text("1 / 3")
    next_page = body.get_by_role("button", name="Next", exact=True)
    body.get_by_role("searchbox").fill("Wave")
    with library.expect_response("**/api/lab/diary") as response:
        next_page.click()
    result = response.value.json()
    assert result["count"] == 28 and result["page"] == 0
    expect(body.locator("article").first).to_contain_text("Wave 1")
    next_page.click()
    expect(body).to_contain_text("2 / 2")
    expect(body.locator("article")).to_have_count(3)
    host.locator("#lab-tools-room").select_option(OTHER)
    expect(body).to_contain_text("No entries")
    expect(body.get_by_role("searchbox")).to_have_value("")


def _queue(page):
    with app_db.SessionLocal() as db:
        for identity, title in [(17, "Evening"), (18, "Sunrise")]:
            db.add(MediaItem(id=identity, root_id=2, relative_path=f"private/{identity}.mp3", title=title))
        db.commit()
    page.locator("#ui-mode-switch").select_option("lab")
    page.wait_for_function('document.body.classList.contains("lab-mode")')
    page.locator(".advanced-nav > summary").click()
    page.locator('[data-view="media"]').click()
    panel = page.locator("#local-media-queue")
    panel.locator("summary").click()
    panel.locator("#media-queue-load").click()
    expect(panel.locator("option")).to_have_count(2)
    return panel


@pytest.mark.parametrize("removed", [False, True])
def test_local_queue_refresh_never_selects_an_unrelated_track(library, removed):
    panel = _queue(library)
    choice = panel.locator("#media-queue-choices")
    add = panel.locator("#media-queue-add")
    choice.select_option("2:18")
    with app_db.SessionLocal() as db:
        current = db.get(MediaItem, 18)
        if removed:
            db.delete(current)
        else:
            current.title = "Morning"
        db.add(MediaItem(id=19, root_id=2, relative_path="private/19.mp3", title="Afternoon"))
        db.commit()
    panel.locator("#media-queue-load").click()
    expect(choice.locator("option").first).to_contain_text("Afternoon")
    assert choice.input_value() == ("" if removed else "2:18")
    if removed:
        expect(add).to_be_disabled()
        choice.select_option("2:17")
    add.click()
    expect(panel.locator("li strong")).to_contain_text("Evening" if removed else "Morning")
    assert "private/" not in panel.inner_html()


def test_reopening_queue_discards_a_buffered_reply_even_when_toggle_events_coalesce(library):
    panel = _queue(library)
    load = panel.locator("#media-queue-load")
    library.evaluate("""() => {
      const api = window.BasswiesnApi, get = api.getJson;
      api.getJson = async (url, opts) => {
        if (!url.startsWith('/api/media/library/search')) return get(url, opts);
        api.getJson = get;
        const reply = await get(url, opts);
        window.oldSignal = opts.signal;
        return new Promise(resolve => { window.releaseOld = () => resolve(reply); });
      };
    }""")
    load.click()
    library.wait_for_function("typeof window.releaseOld === 'function'")
    panel.evaluate("el => { el.open = false; el.open = true; }")
    assert library.evaluate("oldSignal.aborted")
    with app_db.SessionLocal() as db:
        db.get(MediaItem, 18).title = "Morning"
        db.commit()
    load.click()
    expect(panel.locator("option").last).to_contain_text("Morning")
    library.evaluate("releaseOld()")
    expect(panel.locator("option").last).to_contain_text("Morning")


def test_quickly_reopening_podcast_preview_clears_the_previous_selection(library):
    library.locator("#ui-mode-switch").select_option("lab")
    library.wait_for_function('document.body.classList.contains("lab-mode")')
    library.locator('[data-view="stations"]').click()
    panel = library.locator("#podcast-preview")
    panel.locator("summary").click()
    panel.locator("#podcast-input").fill(
        '<rss version="2.0"><channel><item><title>Episode 1</title>'
        '<enclosure url="https://feed.example/one.mp3" type="audio/mpeg"/></item></channel></rss>'
    )
    panel.get_by_role("button", name="Show episodes").click()
    address = panel.locator("#podcast-address")
    expect(address).to_have_value("https://feed.example/one.mp3")
    panel.evaluate("el => { el.open = false; el.open = true; }")
    assert address.input_value() == ""
    expect(panel.locator("option")).to_have_count(0)
