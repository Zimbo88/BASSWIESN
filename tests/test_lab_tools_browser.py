"""Use the whole application and its saved data, with loopback HTTP only."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from playwright.sync_api import Locator, Page, Route, expect, sync_playwright

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, MultiroomScenario, PlayHistory, Station
from basswiesn.app.services import lab_buttons

if TYPE_CHECKING:
    from tests.browser_dashboard import open_dashboard
    from tests.test_mobile_release import _LiveServer
else:
    from browser_dashboard import open_dashboard
    from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]
DESK = "020000000011"
OTHER = "020000000022"
VIEWS = {"player", "diary", "scenes", "audio", "network", "reception", "automation", "buttons"}


def _library() -> None:
    with app_db.SessionLocal() as db:
        desk = Device(device_id=DESK, name="Desk", ip_address="192.0.2.41", model="SoundTouch 30")
        now = datetime.now(UTC)
        db.add_all([desk, Device(device_id=OTHER, name="Office", ip_address="192.0.2.42", model="SoundTouch 10"),
                    Station(name="Classic", stream_url="https://example.invalid/radio.mp3", is_direct_audio=1),
                    Station(name="Alternative", stream_url="https://example.invalid/alt.mp3", is_direct_audio=1),
                    MultiroomScenario(name="Both rooms", master_device_id=DESK,
                                      member_device_ids=OTHER, preserve_volumes=True),
                    PlayHistory(device_id=DESK, station_name="Classic",
                                started_at=now - timedelta(seconds=180), ended_at=now - timedelta(seconds=60))])
        db.commit()
        shortcuts = lab_buttons.current(db, desk)
        scene = next(c for c in shortcuts.view.choices if c.action == "scene")
        shortcuts.edit("2+3", scene.ref, True)
        shortcuts.commit()


def _tools(page: Page) -> Locator:
    page.locator("#ui-mode-switch").select_option("lab")
    page.wait_for_function('document.body.classList.contains("lab-mode")')
    page.locator(".advanced-nav > summary").click()
    page.locator('.advanced-nav .nav-button[data-view="lab"]').click()
    host = page.locator("#lab-tools")
    expect(host).to_be_empty()
    page.locator("#lab-tools-panel > summary").click()
    expect(host.locator("#lab-tools-section")).to_be_enabled()
    assert set(host.locator("#lab-tools-section option").evaluate_all("opts=>opts.map(o=>o.value)")) == VIEWS
    expect(host.locator("#lab-tools-room")).to_have_value(DESK)
    return host


def _fit(host: Locator, key: str) -> None:
    assert host.page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), key
    assert host.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), key
    assert host.locator(".tools-body").evaluate("el => el.scrollWidth <= el.clientWidth + 1"), key


def _tab(host: Locator, key: str, target: str) -> Locator:
    host.locator("#lab-tools-section").select_option(key)
    body = host.locator(".tools-body")
    expect(body.locator(target).first).to_be_visible()
    _fit(host, key)
    return body


def _alarm_change(control: Locator, operation: str) -> list[dict[str, Any]]:
    page = control.page
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(f"**/api/lab/routines/{DESK}") as changed:
        control.click()
    response = changed.value
    data = response.request.post_data_json
    assert isinstance(data, dict) and data["action"] == operation and data["confirm"] is True
    assert response.status == 200, response.text()
    rules: list[dict[str, Any]] = response.json()["rules"]
    expect(page.locator("#lab-tools .tools-pane[aria-busy]")).to_have_count(0)
    return rules


def _alarm_editor(host: Locator, pane: Locator) -> None:
    # Only an alarm can be saved here. Sleep/failover would request a live
    # starting state, so those editors are inspected and cancelled instead.
    form = pane.locator("[data-plan=alarm]")
    form.locator("select[name=station]").select_option(label="Classic")
    form.locator("input[name=target]").fill("3")
    form.locator("input[name=minutes]").fill("5")
    save = form.locator("[type=submit]")
    pane.page.once("dialog", lambda dialog: dialog.dismiss())
    save.click()
    expect(form).to_be_visible()
    first, = _alarm_change(save, "save")
    assert first["plan"]["kind"] == "alarm" and first["plan"]["days"] == [5, 6]
    assert first["plan"]["target"] == 3 and first["plan"]["minutes"] == 5
    card = pane.locator("[data-rule]")
    expect(card).to_contain_text("Classic")
    _fit(host, "alarm saved")
    with pane.page.expect_response(f"**/api/lab/routines/{DESK}") as refreshed:
        pane.locator("[data-act=reload]").click()
    assert refreshed.value.request.method == "GET" and refreshed.value.json()["rules"] == [first]
    expect(pane.locator("[aria-busy]")).to_have_count(0)
    expect(card).to_have_attribute("data-rule", first["uid"])
    card.locator("[data-act=edit]").click()
    form.locator("input[name=at]").fill("08:15")
    form.locator("select[name=station]").select_option(label="Alternative")
    second, = _alarm_change(save, "save")
    assert second["uid"] == first["uid"] and second["plan"]["at"] == "08:15"
    expect(card).to_contain_text("Alternative")
    for action in ("disable", "enable"):
        changed, = _alarm_change(card.locator(f"[data-act={action}]"), action)
        assert changed["uid"] == first["uid"] and changed["enabled"] is (action == "enable")
    assert not _alarm_change(card.locator("[data-act=delete]"), "delete")
    expect(card).to_have_count(0)


def _exercise(host: Locator, de: bool) -> None:
    expect(host.page.locator("#lab-tools-panel > summary")).to_have_text("Radiozentrale" if de else "Radio hub")
    expect(host.locator("[data-sample]")).to_have_text("Radio jetzt lesen" if de else "Read radio now")
    expect(host.locator("[data-room-display]")).to_have_count(1)
    expect(host.locator("[data-clock]")).to_contain_text("Europe/Berlin")
    # The unauthenticated fixture must not be offered the private editor.
    expect(host.locator("[data-environment] form")).to_be_hidden()
    _fit(host, "player")
    room = host.locator("#lab-tools-room")
    room.select_option(OTHER)
    expect(host.locator("[data-room-display]")).to_have_count(0)
    expect(host.locator("[data-clock]")).to_contain_text("Europe/Berlin")
    room.select_option(DESK)
    expect(host.locator("[data-clock]")).to_contain_text("Europe/Berlin")
    scenes = _tab(host, "scenes", "[data-scene-controls]")
    expect(scenes.locator("[data-check]")).to_be_disabled()
    diary = _tab(host, "diary", "input[type=search]:enabled")
    with host.page.expect_response("**/api/lab/diary") as full:
        diary.locator("select").first.select_option("all")
    assert full.value.json()["period"] == "all"
    expect(diary.locator("article")).to_contain_text("Classic")
    expect(diary).to_contain_text("00:02:00")
    room.select_option(OTHER)
    expect(diary).to_contain_text("Keine Einträge" if de else "No entries")
    expect(diary.locator("article")).to_have_count(0)
    network = _tab(host, "network", "[data-diagnostics]")
    expect(network.locator("[data-history]")).to_contain_text("Office")
    network.locator("[data-overview]").click()
    expect(network.locator("[data-comparison]")).to_contain_text("Desk")
    _fit(host, "comparison")
    audio = _tab(host, "audio", "[data-event]")
    expect(audio.locator("[data-set-bass]")).to_be_disabled()
    _tab(host, "reception", "form input")
    room.select_option(DESK)
    expect(host.locator(".tools-body form input").first).to_be_visible()
    pad = _tab(host, "buttons", "fieldset:enabled")
    pad.get_by_role("button", name="Vorschau" if de else "Preview", exact=True).click()
    pad.get_by_role("button", name="Szene öffnen" if de else "Open scene").click()
    expect(host.locator("#lab-tools-section")).to_have_value("scenes")
    expect(scenes.locator("[data-name]")).to_have_value("Both rooms")
    expect(scenes.locator("[data-check]")).to_be_enabled()
    expect(scenes.locator("[data-start]")).to_be_hidden()
    schedules = _tab(host, "automation", "[data-act=alarm]")
    for kind in ("alarm", "sleep", "fallback"):
        schedules.locator(f"[data-act={kind}]").click()
        form = schedules.locator(f"[data-plan={kind}]")
        expect(form).to_be_visible()
        if kind == "alarm":
            expect(form.locator("input[name=days]:checked")).to_have_count(5)
            form.locator("[data-act=weekend]").click()
            expect(form.locator("input[name=days]:checked")).to_have_count(2)
            _fit(host, kind)
            _alarm_editor(host, schedules)
            continue
        if kind == "sleep":
            expect(form.locator("input[name=start]")).to_have_value("")
        if kind == "fallback":
            form.locator("select[name=station]").select_option(label="Classic")
            form.locator("select[name=r1]").select_option(label="Classic")
            form.locator("[type=submit]").click()
            expect(form.locator("[role=alert]")).to_contain_text("nur einmal" if de else "only once")
        _fit(host, kind)
        form.locator("[data-act=cancel]").click()
        expect(form).to_have_count(0)


@pytest.mark.parametrize("language,width", [("de", 1440), ("en", 390)])
def test_lab_tools_entire_app(language: str, width: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    calls: list[tuple[str, str]] = []
    errors: list[str] = []

    def deny_radio(*args: Any, **kwargs: Any) -> None:
        errors.append("Unexpected radio transport")
        raise AssertionError("Entering LAB must not construct a radio client")

    def local_only(route: Route) -> None:
        req = route.request
        if not req.url.startswith(server.url + "/"):
            errors.append("Non-local browser request")
            route.abort()
            return
        path = req.url.removeprefix(server.url).split("?", 1)[0]
        if path.startswith(tuple("/api/lab/" + name for name in
                                 ("diary", "buttons", "reception", "routines", "tools", "weather", "scenes"))):
            calls.append((req.method, path))
        route.continue_()

    monkeypatch.setattr(SoundTouchClient, "__init__", deny_radio)
    with server, sync_playwright() as pw:
        with httpx.Client(base_url=server.url, trust_env=False) as client:
            client.post("/api/system/settings", json={
                "ui_mode": "easy", "web_language": language, "show_startup_warning": "false",
                "first_run_warning_required": "false",
            }).raise_for_status()
        _library()
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": width, "height": 844 if width < 500 else 900},
                                      is_mobile=width < 500, has_touch=width < 500, service_workers="block")
        context.route("**/*", local_only)
        context.on("weberror", lambda error: errors.append(str(error.error)))
        page = context.new_page()
        page.set_default_timeout(5500)
        open_dashboard(page, server.url, mode="easy")
        for mode in ("easy", "standard"):
            if mode != "easy":
                page.locator("#ui-mode-switch").select_option(mode)
            page.wait_for_function("mode => document.body.classList.contains(mode + '-mode')", arg=mode)
            expect(page.locator("#lab-tools")).to_be_hidden()
            expect(page.locator("#lab-tools")).to_be_empty()
            assert calls == []
        host = _tools(page)
        _exercise(host, language == "de")
        page.locator('.topnav > .nav-button[data-view="dashboard"]').click()
        expect(host).to_be_hidden()
        expect(host).to_be_empty()
        page.locator(".advanced-nav > summary").click()
        page.locator('.advanced-nav .nav-button[data-view="lab"]').click()
        expect(host).to_be_empty()
        page.locator("#lab-tools-panel > summary").click()
        expect(host.locator("[data-act=alarm]")).to_be_visible()
        expect(host.locator("[data-rule]")).to_have_count(0)
        _fit(host, "reopen")
        before = list(calls)
        page.locator("#ui-mode-switch").select_option("standard")
        expect(host).to_be_hidden()
        expect(host).to_be_empty()
        page.wait_for_load_state("networkidle")
        assert before == calls and not errors
        assert calls.count(("POST", f"/api/lab/routines/{DESK}")) == 5
        assert set(calls) == {
            ("GET", "/api/lab/weather"), ("POST", "/api/lab/diary"),
            ("GET", f"/api/lab/tools/{OTHER}/network"), ("GET", f"/api/lab/tools/{DESK}/network"),
            ("GET", "/api/lab/reception"), ("POST", "/api/lab/buttons"),
            ("GET", f"/api/lab/routines/{DESK}"), ("POST", f"/api/lab/routines/{DESK}"),
        }
        browser.close()


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_hub_never_switches_a_target_on_refresh(engine: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    contacts: list[str] = []
    devices = [{"id": DESK, "name": "Office", "model": "20"}, {"id": OTHER, "name": "Office", "model": "20"}]

    def catalogue(route: Route) -> None:
        url = route.request.url
        if not url.startswith(server.url + "/"):
            contacts.append("external")
            route.abort()
        elif url.endswith("/api/lab/workbench/devices"):
            route.fulfill(json={"devices": devices})
        elif url.endswith("/observe"):
            contacts.append("observe")
            route.abort()
        else:
            route.continue_()

    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "easy", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.route("**/*", catalogue)
        page.set_default_timeout(5000)
        open_dashboard(page, server.url, mode="easy")
        host = _tools(page)
        room = host.locator("#lab-tools-room")
        assert len(set(room.locator("option").all_text_contents())) == 2
        room.select_option(OTHER)
        toggle = page.locator("#lab-tools-panel > summary")
        toggle.click()
        expect(host).to_be_empty()
        toggle.click()
        expect(room).to_have_value(OTHER)
        old_selector = room.element_handle()
        page.locator("#lab-tools-panel").evaluate("el => { el.open = false; el.open = true; }")
        page.wait_for_function("previous => !previous.isConnected", arg=old_selector)
        expect(room).to_have_value(OTHER)
        page.locator('.topnav > .nav-button[data-view="dashboard"]').click()
        expect(host).to_be_empty()
        page.locator(".advanced-nav > summary").click()
        page.locator('.advanced-nav .nav-button[data-view="lab"]').click()
        expect(host).to_be_empty()
        toggle.click()
        expect(room).to_have_value(OTHER)
        devices.pop()
        host.locator("[data-refresh]").click()
        expect(room).to_have_value("")
        expect(host.locator("[role=alert]")).to_be_visible()
        expect(host.locator("[data-sample]")).to_have_count(0)
        room.select_option(DESK)
        expect(host.locator("[data-sample]")).to_be_visible()
        _fit(host, "room changed")
        assert not contacts
        browser.close()


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_hub_mobile_buttons_after_language_change(engine: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    contacts: list[str] = []

    def catalogue_only(route: Route) -> None:
        if not route.request.url.startswith(server.url + "/") or route.request.url.endswith(("/observe", "/apply")):
            contacts.append("unexpected request")
            route.abort()
        else:
            route.continue_()

    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "easy", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        _library()
        with app_db.SessionLocal() as db:
            db.query(Station).filter_by(name="Classic").update({"name": "Long regional station name " * 4})
            db.commit()
        browser = getattr(pw, engine).launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.route("**/*", catalogue_only)
        open_dashboard(page, server.url, mode="easy")
        host = _tools(page)
        host.locator("#lab-tools-room").select_option(OTHER)

        def change_language(language: str) -> None:
            # The translated shell is visible before the room list returns.
            # Check this transition's inventory, not the previous enabled select.
            with page.expect_response("**/api/lab/workbench/devices") as inventory:
                page.evaluate("lang => document.documentElement.lang = lang", language)
            response = inventory.value
            assert response.status == 200
            assert OTHER in {room["id"] for room in response.json()["devices"]}
            expect(host.locator("#lab-tools-section")).to_be_enabled()
            expect(host.locator("#lab-tools-room")).to_have_value(OTHER)

        change_language("de")
        expect(page.locator("#lab-tools-panel > summary")).to_have_text("Radiozentrale")
        pane = _tab(host, "buttons", "fieldset:enabled")
        expect(pane).to_contain_text("Long regional station name")
        for width in (320, 390, 430):
            page.set_viewport_size({"width":width, "height":844})
            _fit(host, "buttons")
            assert pane.locator("label select").evaluate_all(
                "els=>els.length>0 && els.every(el=>el.offsetWidth<=el.closest('label').clientWidth+1)")
        for language, label in (("fr", "Deuxième touche"), ("ja", "2番目のキー")):
            change_language(language)
            expect(host.locator("fieldset")).to_contain_text(label)
            expect(host.locator("fieldset:enabled")).to_contain_text(label)
            expect(host.locator("#lab-tools-section")).to_have_value("buttons")
            _fit(host, language)
        assert not contacts
        browser.close()
