"""Use real loopback response bodies: fetch() resolves before the body is read."""
import asyncio
from datetime import UTC, datetime, timedelta
from threading import Event

from fastapi.responses import JSONResponse, StreamingResponse
import httpx
from playwright.sync_api import expect, sync_playwright
import pytest

from basswiesn.app.main import create_web_app
from browser_dashboard import open_dashboard
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]
HEALTH = "/api/system/service-health"
PREVIEW = "/api/system/service-preview"


@pytest.fixture(params=["chromium", "webkit"])
def listener(request):
    server = _LiveServer()
    app = create_web_app(background_tasks=False)
    closed, cleanup = Event(), Event()
    held = []

    async def stalled():
        try:
            yield b'{"missing":'
            while not cleanup.is_set():
                await asyncio.sleep(.02)
            yield b'true}'
        finally:
            closed.set()

    @app.middleware("http")
    async def local_services(req, call_next):
        path = req.url.path
        if path in held:
            return StreamingResponse(stalled(), media_type="application/json", headers={"X-Test-Held": "1"})
        if path == HEALTH:
            return JSONResponse({"cloud": {"online": True}, "debug": {"online": True}, "session_preview": True})
        if path == PREVIEW:
            return JSONResponse({"registry": {"bmx_services": []}, "requests": []})
        if path == "/api/setup/wizard/service-status":
            return JSONResponse({})
        if path == "/fixture/download":
            return StreamingResponse(iter([b"abc", b"def"]), media_type="application/octet-stream")
        return await call_next(req)

    server.server.config.app = app
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "standard", "web_language": "en",
            "first_run_warning_required": "false", "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, request.param).launch(headless=True)
        page = browser.new_page()
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(server.url + "/") else route.abort())
        page.add_init_script("""{
            const text = Response.prototype.text;
            Response.prototype.text = function () {
                if (this.headers.has("X-Test-Held")) document.body.dataset.reading = "yes";
                return text.call(this);
            };
        }""")
        start = datetime.now(UTC)
        page.clock.install(time=start)
        page.clock.pause_at(start + timedelta(minutes=1))
        try:
            open_dashboard(page, server.url, mode="standard")
            yield page, held, closed
        finally:
            cleanup.set()
            browser.close()


@pytest.mark.parametrize("endpoint", [HEALTH, PREVIEW])
def test_passive_timeout_closes_partially_delivered_body_before_next_tick(listener, endpoint):
    page, held, closed = listener
    held.append(endpoint)
    page.clock.fast_forward(30_000)
    expect(page.locator("body")).to_have_attribute("data-reading", "yes")
    page.clock.fast_forward(16_000)
    expect(page.locator("#cloud-state")).not_to_have_attribute("aria-busy", "true")
    assert closed.wait(2), "UI released its busy indicator but the HTTP body is still open"
    held.clear()
    page.clock.fast_forward(14_000)
    expect(page.locator("#request-count")).to_have_text("0")


def test_download_stays_streaming_and_completed_reads_do_not_accumulate_abort_listeners(listener):
    page, _, _ = listener
    assert page.evaluate("""async () => {
        const owner = new AbortController();
        const signal = owner.signal;
        const listeners = new Set();
        for (const op of ["addEventListener", "removeEventListener"]) {
            const original = signal[op].bind(signal);
            signal[op] = (name, callback, options) => {
                if (name === "abort") listeners[op === "addEventListener" ? "add" : "delete"](callback);
                return original(name, callback, options);
            };
        }
        for (let i=0; i<20; ++i) {
            const response = await BasswiesnAuth.fetch("/fixture/download", {signal});
            if (response.bodyUsed || !response.body || response.status !== 200) return "consumed";
            if ((await (await response.blob()).text()) !== "abcdef") return "corrupt";
        }
        return listeners.size;
    }""") == 0
