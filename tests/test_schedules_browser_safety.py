"""Local browser, synthetic schedules. Even accidental live triggers are intercepted."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("language", ["en", "de"])
def test_preview_only_and_active_schedule_are_distinct(language):
    base = dict(start_time="07:10", end_time="", days="mon,fri", enabled=True,
                device_ids=["A"], multiroom_member_ids=[], multiroom_master_id="",
                preset_button=3, station_id=None, volume=0, stop_action="stop")
    plans = [dict(base, id=1, name="Simulation", dry_run=True),
             dict(base, id=2, name="Live", dry_run=False),
             dict(base, id=4, name="Legacy", dry_run=False, enabled=False, end_time="08:30",
                  multiroom_master_id="A", multiroom_member_ids=["B"])]
    calls, errors = [], []
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "standard", "web_language": language, "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(4000)
        page.on("pageerror", lambda error: errors.append(str(error)))

        def intercept(route):
            req = route.request
            if not req.url.startswith(server.url + "/"):
                return route.abort()
            path = req.url.removeprefix(server.url)
            if path == "/api/setup/wizard/server-info":
                return route.fulfill(json={"host_safe": False, "host_warning": "Bitte LAN-IP des BASSWIESN Hosts eintragen"})
            if path == "/api/devices":
                return route.fulfill(json=[{"name": name, "device_id": name, "ip_address": f"192.0.2.{i}"}
                                           for i, name in enumerate("ABC", 1)])
            if path == "/api/stations":
                return route.fulfill(json=[{"id": 13, "name": "Music"}])
            if path == "/api/play-history":
                return route.fulfill(json=[{"device_id": "A", "station_name": "Scheduled playback", "duration_seconds": 10}]
                                     if calls and calls[-1][0] == "/api/schedules/2/trigger" else [])
            if path == "/api/stats/playback":
                return route.fulfill(json={})
            if path.startswith("/api/devices/"):
                return route.fulfill(status=404, json={})
            if not path.startswith("/api/schedules"):
                return route.continue_()
            if req.method == "GET":
                return route.fulfill(json=plans)
            body = req.post_data_json if req.method == "POST" else {}
            calls.append((path, body))
            if path.endswith("/trigger"):
                return route.fulfill(json={"schedule": plans[int(path.split("/")[3]) - 1],
                                           "dry_run": body.get("dry_run"), "ok": body.get("dry_run"),
                                           "verified": False, "status": "PENDING_READBACK"})
            if path == "/api/schedules/1" and req.method == "DELETE":
                plans.pop(0)
                return route.fulfill(json={"id": 1, "deleted": True})
            if path == "/api/schedules" and req.method == "POST":
                plans.append(dict(body, id=3, enabled=True, preset_button=None, station_id=13, volume=0))
                return route.fulfill(json={"id": 3})
            return route.fulfill(status=503, json={"detail": "test failure"})

        page.route("**/*", intercept)
        # A busy status service does not prevent using a loaded alarm list.
        # Wait on the actual prerequisites, not a 500 ms gap in all HTTP.
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("() => document.body.classList.contains('standard-mode') && !!document.querySelector('[data-schedule-trigger]')")
        # A missing server address must stay discoverable without covering the alarm list.
        expect(page.locator("#app-toast")).to_have_css("pointer-events", "none")
        expect(page.locator("#view-dashboard [data-host-guidance]")).to_contain_text(
            "LAN-Adresse" if language == "de" else "LAN address")
        expect(page.locator("#app-toast")).to_be_hidden()
        page.locator('[data-view="schedules"]').click()
        group_warning = "Gruppenende" if language == "de" else "group stop"
        expect(page.locator("#schedule-list [role=alert]")).to_contain_text(group_warning)
        expect(page.locator('[data-schedule-trigger="4"]')).to_be_disabled()
        expect(page.locator('[data-schedule-toggle="4"]')).to_be_disabled()
        expect(page.locator('[data-schedule-delete="4"]')).to_be_enabled()
        expect(page.locator('#schedule-form [name="name"]')).to_have_attribute(
            "placeholder", "Morgens in der Küche" if language == "de" else "Morning in the kitchen")
        # A second tap before the first API response may not dispatch a second trigger.
        page.locator('[data-schedule-trigger="1"]').evaluate("button => { button.click(); button.click(); }")
        expect(page.locator('[data-schedule-trigger="1"]')).to_be_enabled()
        notice = page.locator("#schedule-feedback")
        expect(notice).to_contain_text("Vorschau" if language == "de" else "Preview")
        assert calls == [("/api/schedules/1/trigger", {"dry_run": True})]
        run = page.locator('[data-schedule-trigger="2"]')
        page.once("dialog", lambda dialog: dialog.dismiss())
        run.click()
        assert len(calls) == 1
        page.on("dialog", lambda dialog: dialog.accept())
        run.click()
        expect(notice).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
        assert calls[-1] == ("/api/schedules/2/trigger", {"dry_run": False})
        # A successful history refresh is independent of the pending playback receipt.
        expect(page.locator("#dashboard-play-history")).to_contain_text("Scheduled playback")
        expect(notice).not_to_contain_text("Statistik nicht aktualisiert" if language == "de" else "Statistics not refreshed")
        page.locator("#clear-schedules").click()
        expect(page.locator('[data-schedule-trigger="1"]')).to_have_count(0)
        expect(run).to_be_visible()
        assert calls[-1][0] == "/api/schedules/1"
        form = page.locator("#schedule-form")
        form.locator('[name="name"]').fill("Another")
        form.locator('[name="start_time"]').fill("08:10")
        form.locator('[name="days"]').select_option("custom")
        form.locator('[value="fri"]').check()
        form.locator('[name="multiroom_master_id"]').select_option("B")
        expect(form.locator('[name="volume"]')).to_have_value("")
        form.locator('[name="multiroom_master_id"]').select_option("")
        expect(form.locator('[name="volume"]')).to_have_value("25")
        form.locator('[name="volume"]').fill("0")
        preset = form.locator('[name="preset_button"]')
        preset.select_option("2")
        form.locator('[name="station_id"]').select_option("13")
        expect(preset).to_have_value("")
        form.locator('[name="multiroom_master_id"]').select_option("B")
        form.locator('#schedule-members [value="C"]').check()
        form.locator('[name="multiroom_master_id"]').select_option("A")
        expect(form.locator('#schedule-members [value="C"]')).not_to_be_checked()
        form.locator('[name="multiroom_master_id"]').select_option("B")
        form.locator('#schedule-members [value="C"]').check()
        dry = form.locator('[name="dry_run"]')
        assert dry.is_visible(), dry.evaluate("el => el.parentNode.outerHTML")
        form.locator('[name="end_time"]').fill("09:10")
        before = len(calls)
        form.locator('button[type="submit"]').click()
        expect(notice).to_contain_text(group_warning)
        assert len(calls) == before
        dry.check()
        form.locator('button[type="submit"]').click()
        expect(page.locator("#schedule-list")).to_contain_text("Another")
        saved = calls[-1][1]
        assert saved["dry_run"] is True and saved["device_ids"] == ["B"]
        assert saved["multiroom_member_ids"] == ["C"] and saved["days"] == "fri"
        assert str(saved["volume"]) == "0" and not saved["preset_button"]
        expect(form.locator("#schedule-members input:enabled")).to_have_count(0)
        expect(form.locator("#schedule-device-select")).to_be_enabled()
        page.locator('[data-schedule-toggle="2"]').click()
        expect(notice).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
        expect(page.locator('[data-schedule-toggle="2"]')).to_be_enabled()
        plans[0]["device_ids"] = ["C"]
        before = len(calls)
        run.click()
        expect(notice).to_contain_text("SCHEDULE_CHANGED")
        assert len(calls) == before
        assert not errors
        browser.close()
