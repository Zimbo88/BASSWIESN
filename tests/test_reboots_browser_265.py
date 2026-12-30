"""Actual browser interactions; every request intercepted, no radio access."""
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, expect
import pytest

from basswiesn.app.services.radio_reboots import schedule_default, MANUAL_CONFIRMATION, SCHEDULE_CONFIRMATION

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@pytest.mark.parametrize("engine,lang,width,height", [
    ("chromium", "de", 390, 844),
    ("webkit", "de", 393, 852),
    ("chromium", "en", 430, 932),
    ("chromium", "de", 1440, 900),
    ("chromium", "en", 1920, 1080),
])
def test_reboot_preview_schedule_and_reload_are_explicit(tmp_path, engine, lang, width, height):
    assets = Path("basswiesn/app/static")
    calls = []
    config = {"devices": [{"device_id":"REBOOT-A", "name":"Example Radio", "reachable":True},
                          {"device_id":"REBOOT-B", "name":"Other Radio", "reachable":True},
                          {"device_id":"OFFLINE", "name":"Offline", "reachable":False}],
              "schedule": schedule_default(), "manual_confirmation":MANUAL_CONFIRMATION,
              "schedule_confirmation": SCHEDULE_CONFIRMATION, "latest_job_id":None}
    job = {"id":"a" * 32, "status":"PREPARING", "results":[]}
    def handler(route):
        req = route.request; path = urlparse(req.url).path
        body = req.post_data_json if req.method in {"POST", "PUT"} else None
        calls.append((req.method, path, body))
        if path == "/reboots": return route.fulfill(body=(assets/"reboots.html").read_text(), content_type="text/html")
        if path == "/auth/session": return route.fulfill(json={"enabled": False})
        if path in {"/static/reboots.js", "/static/reboots.css", "/static/remote.css", "/static/js/admin-client.js",
                    "/static/js/translations.js", "/static/js/language-extension.js",
                    "/static/js/locale-301.js", "/static/js/help-content.js",
                    "/static/js/locale-302.js", "/static/js/accessibility.js",
                    "/static/theme.css", "/static/js/theme.js",
                    "/static/js/help.js", "/static/help.css"}:
            return route.fulfill(body=(assets/path.removeprefix("/static/")).read_text(), content_type="text/javascript" if path.endswith(".js") else "text/css")
        if path == "/api/system/settings": return route.fulfill(json={"web_language":lang})
        if path == "/api/radio-reboots": return route.fulfill(json=deepcopy(config))
        if path.endswith("/preview"):
            return route.fulfill(json={"devices":[d for d in config["devices"] if d["device_id"] in body["device_ids"]]})
        if path.endswith("/start"):
            assert body["confirmation"] == MANUAL_CONFIRMATION
            config["latest_job_id"] = job["id"]
            return route.fulfill(json=job)
        if path.endswith("/jobs/" + job["id"]): return route.fulfill(json=job)
        if path.endswith("/schedule"):
            assert body["confirmation"] == SCHEDULE_CONFIRMATION if body["enabled"] else True
            config["schedule"] = {k:v for k,v in body.items() if k != "confirmation"}
            return route.fulfill(json={"schedule": config["schedule"]})
        pytest.fail(f"Unexpected request intercepted: {req.method} {path}")
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width":width, "height":height})
        errors=[]; page.on("pageerror", lambda error:errors.append(str(error)))
        page.route("**/*", handler)
        page.goto("http://127.0.0.1:8765/reboots?device=REBOOT-A")
        expect(page.locator('#reboot-devices input[value="REBOOT-A"]')).to_be_checked()
        expect(page.locator("#reboot-preview")).to_be_enabled()
        assert not [c for c in calls if c[0] != "GET"]
        assert page.locator("html").get_attribute("lang") == lang
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        before_help = list(calls)
        page.locator('[data-guide-note="restart"]').click()
        expect(page.locator("#page-help")).to_contain_text("kein Werksreset" if lang == "de" else "not factory reset")
        page.keyboard.press("Escape")
        expect(page.locator("#page-help")).not_to_be_visible()
        assert calls == before_help
        page.locator("#reboot-preview").click()
        expect(page.locator("#reboot-confirmation")).to_be_visible()
        expect(page.locator("#reboot-start")).to_be_disabled()
        page.locator("#reboot-confirm-check").check()
        expect(page.locator("#reboot-start")).to_be_enabled()
        page.locator("#reboot-select-all").click()
        expect(page.locator("#reboot-confirmation")).not_to_be_visible()
        expect(page.locator('#reboot-devices input[value="OFFLINE"]')).not_to_be_checked()
        page.locator("#reboot-preview").click()
        expect(page.locator("#reboot-confirm-check")).to_be_enabled()
        page.locator("#reboot-confirm-check").check()
        page.locator("#reboot-start").click()
        expect(page.locator("#reboot-job-status")).to_contain_text("Identitäten" if lang == "de" else "identities")
        assert len([c for c in calls if c[1].endswith("/start")]) == 1
        job.update(status="VERIFIED", results=[{
            "name": "Example Radio", "status": "VERIFIED",
            "source_recheck": {"status": "RECOVERED", "attempts": 2},
            "preserved": {"/volume": True, "source_accounts": True},
        }])
        page.reload()
        expect(page.locator("#reboot-job-status")).to_contain_text("bestätigt" if lang == "de" else "verified")
        expect(page.locator(".reboot-note")).to_contain_text("Nachprüfung" if lang == "de" else "later check")
        expect(page.locator(".reboot-warning")).to_have_count(0)
        assert len([c for c in calls if c[1].endswith("/start")]) == 1
        page.locator("#reboot-schedule-enabled").check()
        expect(page.locator("#reboot-schedule-save")).to_be_disabled()
        page.locator("#reboot-schedule-confirm").check()
        page.locator("#reboot-schedule-time").fill("05:30")
        page.locator("#reboot-schedule-time").blur()
        expect(page.locator("#reboot-schedule-confirm")).not_to_be_checked()
        page.locator("#reboot-schedule-confirm").check()
        page.locator("#reboot-schedule-save").click()
        expect(page.locator("#reboot-message")).to_have_text("Zeitplan gespeichert und zurückgelesen." if lang == "de" else "Schedule saved and read back.")
        assert calls[-1][:2] == ("GET", "/api/radio-reboots")
        assert config["schedule"]["time"] == "05:30" and config["schedule"]["skip_active"] is True
        assert not errors
        page.screenshot(path=str(tmp_path/f"reboots-{lang}-{width}.png"), full_page=True)
        # A later match of the sources is not a successful volume readback.
        # Results remain visible after reload without another restart or volume command.
        prior = len(calls)
        job.update(status="PARTIAL_OR_UNCONFIRMED", results=[
            {
                "name": "Example Radio", "status": "STATE_DIFFERENCE",
                "volume_before": {"actual": "10", "target": "10", "muted": "false"},
                "volume_after": {"actual": "48", "target": "48", "muted": "false"},
                "preserved": {"/volume": False, "source_accounts": True},
                "source_recheck": {"status": "RECOVERED", "attempts": 1},
            },
            {
                "name": "Other Radio", "status": "STATE_DIFFERENCE",
                "preserved": {"/volume": True, "source_accounts": False},
                "source_recheck": {"status": "UNCONFIRMED", "attempts": 3, "missing": ["private-id"]},
            },
        ])
        page.reload()
        results = page.locator("#reboot-results li")
        expect(results).to_have_count(2)
        expect(page.locator("#reboot-job-status")).to_contain_text("Nicht alle" if lang == "de" else "Not all")
        warning = results.first.locator(".reboot-warning")
        expect(warning).to_be_visible()
        expect(warning).to_contain_text("10 → 48")
        expect(warning).to_contain_text("Vor der Wiedergabe" if lang == "de" else "before playback")
        expect(warning).to_contain_text("nicht angepasst" if lang == "de" else "not adjusted")
        expect(results.first.locator(".reboot-note")).to_have_count(1)
        expect(results.last.locator(".reboot-warning")).to_contain_text(
            "Quellen nicht bestätigt" if lang == "de" else "Sources could not be verified"
        )
        expect(results.last.locator(".reboot-note")).to_have_count(0)
        expect(page.locator("#reboot-details")).not_to_contain_text("private-id")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # A stale overall label cannot override an unresolved per-device readback.
        job.update(status="VERIFIED", results=[{
            "name": "Example Radio", "status": "VERIFIED",
            "preserved": {"/volume": False, "source_accounts": False},
            "source_recheck": {"status": "SKIPPED_OTHER_DIFFERENCE", "attempts": 0},
        }])
        page.reload()
        expect(page.locator("#reboot-job-status")).to_contain_text("Nicht alle" if lang == "de" else "Not all")
        expect(results.first).to_contain_text("abweichend" if lang == "de" else "difference")
        expect(results.first.locator(".reboot-warning")).to_have_count(2)
        expect(results.first.locator(".reboot-note")).to_have_count(0)
        # Jobs saved before source rechecks existed must still show differences.
        job["status"] = "PARTIAL_OR_UNCONFIRMED"
        job["results"] = [{
            "name": "Example Radio", "status": "STATE_DIFFERENCE", "source_registry_changed": True,
            "volume_before": {"actual": "10", "target": "10", "muted": "true"},
            "volume_after": {"actual": "10", "target": "24", "muted": "false"},
        }]
        page.reload()
        expect(results.first.locator(".reboot-warning")).to_have_count(2)
        expect(results.first).to_contain_text("10 → 24")
        expect(results.first).not_to_contain_text("10 → 10")
        expect(results.first).to_contain_text("Stumm: Ja → Nein" if lang == "de" else "Muted: Yes → No")
        assert all(method == "GET" for method, _, _ in calls[prior:])
        assert not errors
        browser.close()
