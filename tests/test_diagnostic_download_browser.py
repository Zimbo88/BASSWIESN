"""A download must not put the still-visible dashboard in its leaving state."""
from zipfile import ZipFile

from fastapi.responses import JSONResponse
import httpx
from playwright.sync_api import sync_playwright
import pytest

from basswiesn.app.main import create_web_app
from browser_dashboard import open_dashboard
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_diagnostic_exports_preserve_dashboard_and_reject_error_downloads(engine):
    server = _LiveServer()
    app = create_web_app(background_tasks=False)
    requests = []
    failures = []

    @app.middleware("http")
    async def observe_exports(request, call_next):
        if request.url.path in {"/api/support-bundle", "/api/diagnostics/telemetry/export",
                                "/api/diagnostics/telemetry/report"}:
            requests.append((request.method, request.url.path, dict(request.query_params)))
            if failures:
                return JSONResponse({"detail": "export unavailable"}, status_code=failures.pop(0))
        return await call_next(request)

    server.server.config.app = app
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "lab", "web_language": "en",
            "first_run_warning_required": "false", "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 920}, accept_downloads=True)
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(server.url + "/") else route.abort())
        open_dashboard(page, server.url, mode="lab")
        page.locator(".advanced-nav > summary").click()
        page.locator('[data-view="telemetry"]').click()
        page.locator("#telemetry-range").select_option("7d")

        def download(button):
            with page.expect_download() as started:
                page.locator("#download-" + button).click()
            return started.value

        bundle = download("support-bundle")
        assert bundle.suggested_filename == "support_bundle.zip"
        with ZipFile(bundle.path()) as archive:
            assert "manifest.json" in archive.namelist()
        # A location change fires beforeunload without pageshow for an attachment.
        # The document looks intact but all subsequent API calls would be blocked.
        assert page.evaluate("async () => (await BasswiesnAuth.fetch('/api/health')).ok")
        for kind, suffix, marker in [
            ("json", "json", b'"cloud_requests"'), ("csv", "csv", b"section,key,value"),
            ("report", "html", b"Zeitraum: 7d"),
        ]:
            result = download("telemetry-" + kind)
            assert result.suggested_filename == "basswiesn-telemetry." + suffix
            assert marker in result.path().read_bytes()
        failures.extend([413, 503])
        assert download("support-bundle").failure()
        assert download("telemetry-json").failure()
        assert page.evaluate("async () => (await BasswiesnAuth.fetch('/api/health')).ok")
        support = ("GET", "/api/support-bundle", {})
        export = "/api/diagnostics/telemetry/export"
        telemetry = ("GET", export, {"format": "json", "range": "7d"})
        assert requests == [
            support, telemetry, ("GET", export, {"format": "csv", "range": "7d"}),
            ("GET", "/api/diagnostics/telemetry/report", {"range": "7d"}), support, telemetry,
        ]
        browser.close()
