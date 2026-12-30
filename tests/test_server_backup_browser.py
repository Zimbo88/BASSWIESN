"""Intercept every backup/restore call. No archive is created or restored."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("language,engine,width", [("de", "chromium", 390), ("en", "webkit", 430)])
def test_server_backup_requires_matching_local_preview(language, engine, width):
    de = language == "de"
    filename = "basswiesn-system-backup-20261220_133246-" + "a" * 32 + ".zip"
    path = "/server/private/backups/system/" + filename
    files = [{"path": name, "sha256": char * 64}
             for name, char in [("database.sqlite", "b"), ("settings.json", "c")]]
    manifest = {"format": "basswiesn-backup-v1", "schema_baseline": 2, "quick_check": "ok",
                "restore_mode": "prepare_and_restart",
                "created_at": "2026-12-20T13:32:46+00:00", "version": "5.0.0", "files": files}
    archive = {"ok": True, "path": path, "filename": filename, "manifest": manifest, "sha256": "d" * 64}
    checks = [dict(f, ok=True) for f in files]
    verified = {"ok": True, "path": path, "manifest": manifest, "checks": checks}
    create, preview = "/api/backups/create", "/api/restore/preview"
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 900})
        calls, errors, prompts = [], [], []
        created, checked = {"ok": False}, verified
        create_error = None

        def intercept(route):
            request = route.request
            endpoint = request.url.removeprefix(server.url)
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            if endpoint.startswith(("/api/backups", "/api/restore")):
                calls.append((request.method, endpoint, request.post_data_json))
                if endpoint == create:
                    if create_error is not None:
                        return route.fulfill(status=503, headers=create_error, json={"detail": "BACKUP_STORAGE_UNCONFIRMED"})
                    return route.fulfill(json=created) if created else route.abort()
                if endpoint == preview:
                    return route.fulfill(json=checked) if checked else route.abort()
                return route.abort()
            return route.continue_()

        def accept(dialog):
            prompts.append(dialog.message)
            dialog.accept()

        page.route("**/*", intercept)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(server.url, wait_until="domcontentloaded")
        expect(page.locator("#ui-mode-switch")).to_have_value("lab")
        page.locator(".advanced-nav > summary").click()
        page.locator('[data-view="lab"]').click()
        button = page.locator("#local-backup-create")
        result = page.locator("#local-backup-result")
        expect(button).to_have_text("Serverdaten sichern" if de else "Back up server data")
        expect(result).to_contain_text("backups/system")
        expect(result).to_contain_text("keine Mediendateien" if de else "no media files")
        page.once("dialog", lambda dialog: dialog.dismiss())
        button.click()
        assert not calls
        page.on("dialog", accept)
        button.click()
        expect(result).to_contain_text("Erstellung nicht bestätigt" if de else "Creation not confirmed")
        assert calls == [("POST", create, {})]
        assert ("Serverdaten" if de else "server data") in prompts[0]
        for created in [
            None,  # Lost response does not trigger a retry.
            archive | {"filename": "../other.zip"}, archive | {"path": "/server/private/another.zip"},
            archive | {"sha256": None},
        ]:
            calls.clear()
            button.click()
            expect(button).to_be_enabled()
            expect(result).to_contain_text("Erstellung nicht bestätigt" if de else "Creation not confirmed")
            assert calls == [("POST", create, {})]
        for create_error in [
            {"X-BASSWIESN-Backup-Status": "ARCHIVE_CREATED_RECEIPT_UNCONFIRMED"}, {},
        ]:
            calls.clear()
            button.click()
            expect(button).to_be_enabled()
            if create_error:
                expect(result).to_contain_text("ZIP erstellt" if de else "ZIP created")
                expect(result).to_contain_text("Protokolleintrag" if de else "log entry")
            else:
                expect(result).to_contain_text("Erstellung nicht bestätigt" if de else "Creation not confirmed")
            expect(result).not_to_contain_text("SHA-256")
            assert calls == [("POST", create, {})]
        create_error = None
        created = archive
        for checked in [
            None, {"ok": False}, verified | {"path": "/server/private/another.zip"},
            verified | {"checks": checks[:1]},
            verified | {"manifest": manifest | {"quick_check": "failed"}},
            verified | {"manifest": manifest | {"created_at": "2026-12-20T14:00:00+00:00"}},
            verified | {"checks": [checks[0], checks[1] | {"sha256": "e" * 64}]},
            verified | {"checks": [checks[0], checks[1] | {"ok": False}]},
            verified,
        ]:
            calls.clear()
            button.evaluate("b => { b.click(); b.click(); }")
            expect(button).to_be_enabled()
            expect(result).to_contain_text(filename)
            expect(result).not_to_contain_text("/server/private")
            assert calls == [("POST", create, {}), ("POST", preview, {"path": filename})]
            if checked == verified:
                expect(result).to_contain_text("Sicherung geprüft" if de else "Backup verified")
                expect(result).to_contain_text("SHA-256")
                expect(result.locator("span")).to_have_text(archive["sha256"])
            else:
                expect(result).to_contain_text("Prüfung nicht bestätigt" if de else "Verification not confirmed")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
        browser.close()
