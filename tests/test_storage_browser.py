"""Verify server-only storage observations and single-use cleanup consent."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]
MIB = 1024 * 1024


@pytest.mark.parametrize("engine,language,width", [
    ("chromium", "de", 320), ("webkit", "en", 430), ("chromium", "fr", 390),
])
def test_storage_readback_and_single_use_preview(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        actions, dialogs, failures = [], [], []
        pressure = {"status": "critical", "free_bytes": MIB, "total_bytes": 100 * MIB,
                    "areas": {"logs": MIB, "support": 3 * MIB, "tmp": 5 * MIB, "diagnostics": 7 * MIB},
                    "partial": False, "db_bytes": 10 * MIB, "wal_bytes": 4 * MIB,
                    "migration_bytes": 2048 * MIB}
        preview = {"dry_run": True, "request_logs": 250, "telemetry_events": 3, "config_backups": 1, "has_more": True,
                   "filesystem": {"dry_run": True, "planned": [
                       {"size_bytes": 2 * MIB, "path": "/private/support/hidden.zip", "action": "quota"}],
                       "errors": [], "deleted": 0}}
        outcome = "partial"

        def intercept(route):
            operation = route.request.url.rsplit("/", 1)[1]
            if operation == "storage":
                return route.fulfill(json={"pressure": pressure, "request_log_count": 400, "db_reusable_bytes": 6 * MIB,
                                           "retention": {"request_log_days": 14, "request_log_batch": 250,
                                                         "request_log_auto_prune": False},
                                           "telemetry_count": 8, "config_backup_count": 2})
            actions.append(operation)
            if operation == "dry-run":
                return route.fulfill(json=preview)
            if operation == "run":
                if outcome == "lost":
                    return route.abort()
                return route.fulfill(json={**preview, "dry_run": False, "filesystem": {
                    **preview["filesystem"], "dry_run": False, "errors": [{"error": "CandidateChanged"}],
                }})
            route.abort()

        page.on("pageerror", lambda exc: failures.append(str(exc)))
        page.route("**/api/maintenance/**", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("telemetry")
        panel = page.locator("#storage-cleanup-panel")
        check = panel.locator("#storage-check")
        dry = panel.locator("#cleanup-dry-run")
        run = panel.locator("#cleanup-run")
        de = language == "de"
        expect(panel).to_contain_text("Kritisch" if de else "Critical")
        expect(panel).to_contain_text("14 Tage" if de else "14 days")
        migration = panel.locator(".event-row").filter(
            has_text="Migrationssicherungen" if de else "Migration backups",
        )
        expect(migration).to_contain_text("2 GiB")
        expect(migration).to_contain_text("bleiben erhalten" if de else "keeps these files")
        assert panel.evaluate("p => p.scrollWidth <= p.clientWidth + 1")
        for size in (1, 100, 3, 5, 7, 10, 4, 6):
            expect(panel).to_contain_text(f"{size} MiB")
        assert not actions
        expect(run).to_be_disabled()
        pressure.update(db_bytes=12 * MIB, migration_bytes=None, partial=True)
        check.click()
        expect(panel).to_contain_text("+2 MiB")
        expect(migration).to_contain_text("—")
        expect(migration).not_to_contain_text("2 GiB")
        expect(panel).to_contain_text("unvollständig" if de else "incomplete")
        preview["filesystem"]["errors"] = [{"error": "unreadable"}]
        dry.click()
        expect(panel).to_contain_text("Vorschau unvollständig" if de else "Incomplete preview")
        expect(run).to_be_disabled()
        preview["filesystem"]["errors"] = []
        dry.evaluate("b => { b.click(); b.click(); }")
        expect(run).to_be_enabled()
        assert actions == ["dry-run", "dry-run"]
        expect(panel).to_contain_text("2 MiB")
        expect(panel).to_contain_text("Weitere alte" if de else "More expired")
        expect(panel).not_to_contain_text("hidden.zip")
        assert panel.evaluate("p => p.scrollWidth <= p.clientWidth + 1")
        page.once("dialog", lambda dialog: dialog.dismiss())
        run.click()
        assert "run" not in actions

        def accept(dialog):
            dialogs.append(dialog.message)
            dialog.accept()

        page.on("dialog", accept)
        run.evaluate("b => { b.click(); b.click(); }")
        expect(panel).to_contain_text("Teilweise" if de else "Partial")
        expect(run).to_be_disabled()
        assert actions.count("run") == len(dialogs) == 1
        assert "support" in dialogs[0].lower()
        outcome = "lost"
        dry.click()
        run.click()
        expect(panel).to_contain_text("nicht bestätigt" if de else "not confirmed")
        expect(run).to_be_disabled()
        assert actions.count("run") == 2 and not failures
        pressure.update(status="ok", free_bytes=None, db_bytes=None)
        del pressure["migration_bytes"]  # Compatible with the previous server.
        check.click()
        expect(panel).to_contain_text("Freier Speicher unbekannt" if de else "Free space unknown")
        expect(panel).not_to_contain_text("+2 MiB")
        expect(migration).to_have_count(0)
        dry.click()
        expect(run).to_be_enabled()
        # A modal can outlast the preview while the JS timer is suspended.
        run.evaluate("""button => {
            const previousConfirm = window.confirm, previousTime = Date.now;
            window.confirm = () => { Date.now = () => previousTime() + 61000; return true; };
            try { button.click(); } finally { window.confirm = previousConfirm; Date.now = previousTime; }
        }""")
        expect(panel).to_contain_text("Vorschau abgelaufen" if de else "Preview expired")
        expect(run).to_be_disabled()
        assert actions.count("run") == 2 and not failures
        browser.close()
