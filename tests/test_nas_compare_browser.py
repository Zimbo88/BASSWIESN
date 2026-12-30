"""NAS comparison must not conflate server configuration with radio availability."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "fr", 430)])
def test_nas_comparison_is_explicit_and_target_bound(engine, language, width):
    de = language == "de"
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(
            server.url + "/api/system/settings",
            json={
                "ui_mode": "lab",
                "web_language": language,
                "show_startup_warning": "false",
                "first_run_warning_required": "false",
            },
        ).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        calls, pending, errors = [], [], []
        flags = {"state": "normal", "local": True}
        stored = {
            "topic": "STORED_MUSIC",
            "state": "READ_BACK",
            "values": {"ready": 1, "listed": 2, "unknown": 1},
        }
        renderer = {
            "topic": "STORED_MUSIC_MEDIA_RENDERER",
            "state": "READ_BACK",
            "values": {"ready": 2, "listed": 2, "unknown": 0},
        }
        report = {"status": "OBSERVED", "readings": [stored, renderer]}

        def serve(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                return route.fulfill(json={"devices": [{"id": "A"}, {"id": "B"}]})
            if path == "/api/dlna/status" and request.method == "GET":
                return route.continue_()
            if path.startswith(("/api/dlna/", "/api/lab/firmware/")):
                calls.append(path)
                if path == "/api/dlna/servers":
                    if not flags["local"]:
                        return route.fulfill(status=503, json={})
                    return route.fulfill(
                        json={
                            "enabled": False,
                            "servers": [{"id": "1", "name": "PRIVATE", "description_url": "PRIVATE"}],
                        }
                    )
                if path != "/api/lab/firmware/A/media" or request.post_data_json != {"confirm": True}:
                    errors.append(path)
                    return route.abort()
                if flags["state"] == "delay":
                    pending.append(route)
                    return
                if flags["state"] == "fail":
                    return route.fulfill(status=409, json={"detail": "PRIVATE"})
                return route.fulfill(json=report)
            return route.continue_()

        def event(room, topic):
            page.evaluate(
                "d => window.dispatchEvent(new CustomEvent('basswiesn:radio-change',{detail:d}))",
                {"deviceId": room, "topics": [topic]},
            )

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", serve)
        page.goto(server.url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("lab")
        page.locator("#nas-compare summary").click()
        read, result = page.locator("#nas-read"), page.locator("#nas-result")
        expect(read).to_be_disabled()
        calls.clear()
        page.locator("#nas-saved").click()
        expect(result).to_contain_text("deaktiviert" if de else "disabled")
        assert calls == ["/api/dlna/servers"]
        assert "PRIVATE" not in result.inner_text()
        page.locator("#fw-open").click()
        page.locator("#fw-target").select_option("A")
        expect(read).to_be_enabled()
        assert calls == ["/api/dlna/servers"]
        read.click()
        expect(result).to_contain_text("STORED_MUSIC: 1/2")
        expect(result).to_contain_text("Kein eindeutig bereiter" if de else "No single ready")
        expect(result).to_contain_text("Startordner" if de else "root folder")
        expect(result).to_contain_text("keine Server" if de else "not servers")
        report["readings"].append({"topic": "selection", "state": "UNAVAILABLE", "values": {}})
        read.click()
        expect(result).to_contain_text("Wiedergabestatus nicht verfügbar" if de else "Playback status unavailable")
        expect(result).to_contain_text("STORED_MUSIC: 1/2")
        event("A", "connection")
        expect(result).to_contain_text("unvollständig" if de else "incomplete")
        assert "1/2" not in result.inner_text()
        read.click()
        expect(result).to_contain_text("STORED_MUSIC: 1/2")
        count = len(calls)
        event("B", "library")
        event("A", "volume")
        expect(result).to_contain_text("1/2")
        event("A", "sources")
        expect(result).to_contain_text("geändert" if de else "changed")
        assert not "1/2" in result.inner_text() and len(calls) == count
        flags["local"] = False
        report["readings"] = [renderer]
        read.click()
        expect(result).to_contain_text("Serverliste" if de else "Server list unavailable")
        expect(result).to_contain_text("Keine bereite" if de else "No ready")
        report["readings"] = [renderer, {"topic": "library", "state": "NOT_ADVERTISED", "values": {}}]
        read.click()
        expect(result).to_contain_text("Keine verlässliche" if de else "No reliable")
        assert "2/2" not in result.inner_text()
        flags.update(local=True, state="fail")
        read.click()
        expect(result).to_contain_text("deaktiviert" if de else "disabled")
        expect(result).to_contain_text("Keine verlässliche" if de else "No reliable")
        assert "PRIVATE" not in result.inner_text()
        flags["state"] = "delay"
        with page.expect_request("**/firmware/A/media"):
            read.click()
        page.locator("#fw-target").select_option("B")
        pending.pop().fulfill(json=report)
        page.wait_for_load_state("networkidle")
        expect(result).to_have_text("")
        assert not errors
        browser.close()
