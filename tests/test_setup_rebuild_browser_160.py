import re
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from basswiesn.app import config
from basswiesn.app.adapters.discovery import DiscoveryScanResult
from basswiesn.app.main import create_web_app


pytestmark = [
    pytest.mark.browser,
    pytest.mark.integration,
    pytest.mark.slow,
    pytest.mark.release,
]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LiveServer:
    def __init__(self) -> None:
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.server = uvicorn.Server(
            uvicorn.Config(
                create_web_app(background_tasks=False),
                host="127.0.0.1",
                port=self.port,
                log_level="warning",
                access_log=False,
            )
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{self.url}/api/health", timeout=0.25).status_code == 200:
                    return self
            except Exception:
                time.sleep(0.05)
        raise RuntimeError("test web server did not start")

    def __exit__(self, exc_type, exc, tb):
        self.server.should_exit = True
        self.thread.join(timeout=5)


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_setup_discovery_uses_selected_lan_not_initial_scan_hint(monkeypatch, engine):
    """Keep subnet selection in the API; no hidden wizard or stale CIDR can override the picker."""
    from basswiesn.app.api import routes_devices
    from basswiesn.app.routers import setup_rebuild

    initial, selected = "192.0.2.10", "198.51.100.10"
    subnets, pending = [], []

    async def fake_scan(cidr, **kwargs):
        subnets.append(cidr)
        return DiscoveryScanResult(scanned=1, devices=[], failures=[])

    monkeypatch.setenv("BASSWIESN_LAN_HOST", initial)
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    monkeypatch.setattr(setup_rebuild, "_ensure_test_mode_simulation_device", lambda _db: None)
    monkeypatch.setattr(routes_devices, "scan_subnet_detailed", fake_scan)
    config.get_settings.cache_clear()
    try:
        with LiveServer() as server, sync_playwright() as playwright:
            httpx.post(f"{server.url}/api/system/settings", json={
                "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
            }).raise_for_status()
            browser = getattr(playwright, engine).launch(headless=True)
            page = browser.new_page(viewport={"width": 430, "height": 932})
            page.route("**/api/setup/wizard/server-info", lambda r: r.fulfill(json={
                "recommended_host": initial, "suggested_scan_cidr": "192.0.2.0/24",
            }))
            page.route("**/api/setup/rebuild/server-targets", lambda r: r.fulfill(json={"candidates": [
                {"host": initial, "interface": "sim0", "configured": True},
                {"host": selected, "interface": "sim1"},
            ]}))
            # Hold the real HTTP request until the progress UI has been observed.
            scan_url = server.url + "/api/devices/scan"
            page.route(scan_url, lambda route: pending.append(route))
            page.goto(server.url, wait_until="networkidle")
            page.locator('button.nav-button[data-view="setup"]').click()
            host = page.locator("#setup-rebuild-host")
            discover = page.locator("#setup-rebuild-discover")
            status = page.locator("#setup-rebuild-discovery-status")
            expect(host).to_be_visible()
            expect(host).to_have_value(initial)
            host.select_option(selected)
            expect(host).to_have_value(selected)
            expect(discover).to_be_enabled()
            assert pending == [] and subnets == []
            with page.expect_request(scan_url):
                discover.click()
            expect(discover).to_be_disabled()
            expect(status).to_have_attribute("data-scan-state", "running")
            assert len(pending) == 1
            request = pending[0].request
            assert request.method == "POST"
            assert request.post_data_json == {"host": selected, "timeout": 0.7, "save": True}
            pending[0].continue_()
            expect(status).to_have_attribute("data-scan-state", "complete")
            expect(status).to_contain_text(re.compile(r"\b0\b\D+\b0\b"))
            expect(discover).to_be_enabled()
            expect(host).to_have_value(selected)
            assert subnets == ["198.51.100.0/24"] and len(pending) == 1
            expect(page.locator("#setup-oneclick")).to_have_count(0)
            browser.close()
    finally:
        config.get_settings.cache_clear()


def test_setup_scan_results_do_not_cross_lans_or_turn_read_failures_into_empty_scans(monkeypatch):
    """Distinguish a delayed scan, failed discovery and unavailable follow-up evidence."""
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    first, second = "192.0.2.10", "198.51.100.10"
    found = [{"device_id": f"ROOM-{i}", "ip_address": f"192.0.2.{i}", "name": f"Room {i}",
              "identity_verified": True} for i in (31, 32)]
    pending = []
    inventory_failed = False

    def inventory(route):
        if inventory_failed:
            return route.fulfill(status=503, json={"detail": "Inventory unavailable"})
        return route.fulfill(json=found)

    try:
        with LiveServer() as server, sync_playwright() as playwright:
            httpx.post(f"{server.url}/api/system/settings", json={
                "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
            }).raise_for_status()
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.route("**/api/setup/rebuild/server-targets", lambda r: r.fulfill(json={"candidates": [
                {"host": first, "interface": "sim0"}, {"host": second, "interface": "sim1"},
            ]}))
            page.route("**/api/setup/rebuild/devices", inventory)
            page.route("**/api/devices?live=true", lambda r: r.fulfill(json=[]))
            scan_url = server.url + "/api/devices/scan"
            page.route(scan_url, lambda route: pending.append(route))
            page.goto(server.url, wait_until="networkidle")
            page.locator('button.nav-button[data-view="setup"]').click()
            host = page.locator("#setup-rebuild-host")
            discover = page.locator("#setup-rebuild-discover")
            status = page.locator("#setup-rebuild-discovery-status")

            def start_scan():
                with page.expect_request(scan_url):
                    discover.click()
                expect(status).to_have_attribute("data-scan-state", "running")
                expect(discover).to_be_disabled()
                assert len(pending) == 1
                return pending.pop()

            expect(host).to_have_value(first)
            expect(status).to_have_attribute("data-scan-state", "idle")
            start_scan().fulfill(json={"found": found, "failure_summary": {"invalid_response": 7, "timeout": 12}})
            expect(status).to_have_attribute("data-scan-state", "complete")
            expect(status).to_contain_text(re.compile(r"\b7\b"))
            host.select_option(second)
            expect(status).to_have_attribute("data-scan-state", "idle")
            expect(status).not_to_contain_text(re.compile(r"\b7\b"))

            host.select_option(first)
            delayed = start_scan()
            host.select_option(second)
            expect(status).to_have_attribute("data-scan-state", "idle")
            with page.expect_response(scan_url):
                delayed.fulfill(json={"found": found, "failure_summary": {"invalid_response": 9}})
            expect(discover).to_be_enabled()
            expect(host).to_have_value(second)
            expect(status).to_have_attribute("data-scan-state", "idle")
            expect(status).not_to_contain_text(re.compile(r"\b9\b"))

            start_scan().fulfill(status=503, json={"detail": "Scan unavailable"})
            expect(status).to_have_attribute("data-scan-state", "failed")
            expect(status.locator(".setup-rebuild-error").first).to_be_visible()
            expect(status).not_to_contain_text(re.compile(r"\b0\b\D+\b0\b"))
            expect(discover).to_be_enabled()

            # Even positive identities in both the prior inventory and the scan
            # must not substitute for the failed post-scan inventory read.
            host.select_option(first)
            inventory_failed = True
            start_scan().fulfill(json={"found": found})
            expect(status).to_have_attribute("data-scan-state", "partial")
            expect(status).to_contain_text(re.compile(r"\b2\b"))
            expect(status).not_to_contain_text(re.compile(r"\b2\b\D+\b2\b"))
            expect(status.locator(".setup-rebuild-error").first).to_be_visible()
            expect(discover).to_be_enabled()
            browser.close()
    finally:
        config.get_settings.cache_clear()


@pytest.mark.parametrize("language,width", [("de", 390), ("en", 1440)])
def test_setup_separates_historical_rollback_from_new_selection(monkeypatch, language, width):
    """Local fixtures only. A stale selection must never silently become a new setup target."""
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    en = language == "en"
    devices = [
        {"device_id": "PRIOR", "name": "Old Room", "eligible": True, "presentation_supported": True},
        {"device_id": "NEXT", "name": "New Room", "eligible": True, "presentation_supported": True,
         "audio_safety_locked": True},
        {"device_id": "NO-DISPLAY", "name": "Speaker", "model": "SoundTouch 10", "eligible": True,
         "presentation_supported": False},
        {"device_id": "BLOCKED", "name": "No Profile", "eligible": False, "presentation_supported": False,
         "blocking_reason": "Identität muss über die Radio-Informationen bestätigt werden; Firmwareversion fehlt; exact firmware build is missing"},
    ]
    latest = {
        "job_id": "prior", "status": "failed", "selected_device_ids": ["PRIOR"],
        "summary": {"total": 1, "verified": 0, "failed": 1},
        "devices": [{"device_id": "PRIOR", "state": "FAILED", "backup_path": "fixture",
                     "last_error": "PRESENTATION_PINNED_ROOT_SSH_REQUIRED"}],
    }
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": language, "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844})
        writes, dialogs, previews = [], [], []

        def intercept(route):
            path = route.request.url.split("/api/setup/rebuild/")[-1]
            if path == "devices":
                return route.fulfill(json=devices)
            if path == "jobs/latest":
                return route.fulfill(json=latest)
            if path == "server-targets":
                return route.fulfill(json={"candidates": [{"host": "192.0.2.10", "interface": "sim"}]})
            if path == "preview":
                body = route.request.post_data_json
                previews.append(body)
                return route.fulfill(json={
                    "target_server": {"host": "192.0.2.10", "ports": {"cloud": 1516}},
                    "devices": [devices[1]], "options": body, "ready_for_start": True,
                })
            if path == "jobs/prior/rollback":
                writes.append(path)
                return route.fulfill(json={
                    **latest, "status": "rollback_limited",
                    "summary": {"total": 1, "verified": 0, "failed": 0},
                    "devices": [{"device_id": "PRIOR", "state": "ROLLED_BACK", "backup_path": "fixture",
                                 "recovery_status": "ROUTING_ROLLBACK_VERIFIED_PERSISTENCE_OPEN"}],
                })
            writes.append(path)
            return route.fulfill(status=400, json={})

        def dismiss(dialog):
            dialogs.append(dialog.message)
            dialog.dismiss()

        page.route("**/api/setup/rebuild/**", intercept)
        page.route("**/api/devices/scan", lambda route: route.fulfill(json={"found": [
            {"device_id": "BLOCKED", "ip_address": "192.0.2.31", "name": "No Profile"},
        ]}))
        page.on("dialog", dismiss)
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        previous = page.locator('[data-setup-rebuild-device="PRIOR"]')
        target = page.locator('[data-setup-rebuild-device="NEXT"]')
        expect(previous).not_to_be_checked()
        expect(page.locator('[data-setup-rebuild-device="BLOCKED"]')).to_be_disabled()
        cards = page.locator("#setup-rebuild-devices")
        expect(cards).to_contain_text("Verify the identity" if en else "Identität muss")
        expect(cards).to_contain_text("Firmware version missing" if en else "Firmwareversion fehlt")
        expect(cards).to_contain_text("Check profile" if en else "Profil prüfen")
        expect(cards).to_contain_text("Last verified" if en else "Zuletzt bestätigt")
        expect(page.locator("#setup-rebuild-status")).to_contain_text("Check the host key" if en else "Hostschlüssel")
        target.check()
        page.locator("#setup-rebuild-refresh").click()
        expect(page.locator("#setup-rebuild-refresh")).to_be_enabled()
        expect(target).to_be_checked()
        expect(previous).not_to_be_checked()
        playback = page.locator("#setup-rebuild-playback")
        playback.check()
        mode = page.locator("#setup-rebuild-presentation")
        mode.select_option("original")
        expect(playback).not_to_be_checked()
        expect(playback).to_be_disabled()
        page.locator("#setup-rebuild-start").click()
        expect(page.locator("#setup-rebuild-start")).to_be_enabled()
        assert previews == [{"device_ids": ["NEXT"], "playback_test": False,
                             "server_host": "192.0.2.10", "presentation_mode": "original"}]
        assert len(dialogs) == 1 and "New Room" in dialogs[0] and "Old Room" not in dialogs[0]
        page.locator('[data-setup-rebuild-device="NO-DISPLAY"]').check()
        # A restore does not change server routing. Silently switching to
        # normal setup here would approve a completely different operation.
        expect(mode).to_have_value("original")
        expect(mode).to_have_attribute("aria-invalid", "true")
        expect(page.locator("#setup-rebuild-start")).to_be_disabled()
        expect(page.locator("#setup-rebuild-preview")).to_be_disabled()
        expect(page.locator("#setup-mode-hint")).to_contain_text(page.evaluate("BasswiesnI18n.setupPresentation().restoreBlocked"))
        expect(page.locator("#setup-mode-hint")).to_contain_text("Speaker")
        expect(playback).to_be_disabled()
        mode.select_option("normal")
        expect(page.locator("#setup-rebuild-start")).to_be_enabled()
        expect(page.locator("#setup-rebuild-preview")).to_be_enabled()
        # A restore never becomes a patch install implicitly. Mixed installation
        # remains available for the one radio with a verified display profile.
        expect(mode.locator('option[value="patched"]')).to_have_js_property("disabled", False)
        expect(mode.locator('option[value="original"]')).to_have_js_property("disabled", True)
        expect(page.locator("#setup-mode-hint")).to_contain_text("without patches" if en else "Ohne Patches")
        expect(page.locator("#setup-mode-hint")).to_contain_text("Speaker")
        expect(page.locator("#setup-mode-hint")).to_contain_text("no display" if en else "kein Display")
        expect(playback).to_be_enabled()
        expect(playback).not_to_be_checked()
        page.locator("#setup-rebuild-rollback").click()
        assert len(dialogs) == 2 and "Old Room (PRIOR)" in dialogs[1] and "New Room" not in dialogs[1]
        page.locator("#setup-rebuild-discover").click()
        expect(page.locator("#setup-rebuild-discovery-status")).to_contain_text("0 of 1" if en else "0 von 1")
        assert writes == []
        page.remove_listener("dialog", dismiss)
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#setup-rebuild-rollback").click()
        expect(page.locator("#setup-rebuild-status")).to_contain_text(
            "0/1 radios fully restored" if en else "0/1 Radios vollständig wiederhergestellt")
        expect(page.locator("#setup-rebuild-status")).to_contain_text(
            "not fully verified" if en else "nicht vollständig bestätigt")
        expect(page.locator("#setup-rebuild-rollback")).to_be_disabled()
        assert writes == ["jobs/prior/rollback"]
        browser.close()


@pytest.mark.parametrize("reply", ["lost", "other_job", "no_routing", "old_no_routing", "missing_backup", "late_cancel"])
def test_setup_follow_up_keeps_the_last_confirmed_job(monkeypatch, reply):
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    cancelling = reply == "late_cancel"
    job = {
        "job_id": "first", "status": "running" if cancelling else "failed",
        "plan": {"dry_run": False},
        "selected_device_ids": ["ROOM"], "devices": [
            {"device_id": "ROOM", "state": "FAILED", "backup_path": "" if reply == "missing_backup" else "fixture"}],
    }
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        writes, pending = [], []

        def intercept(route):
            path = route.request.url.split("/jobs/")[-1]
            if path in ("latest", "first"):
                return route.fulfill(json={**job, "status": "cancelled"} if pending else job)
            writes.append(path)
            if cancelling:
                pending.append(route)
                return
            if reply == "lost":
                return route.abort()
            if reply == "missing_backup":
                return route.fulfill(json={
                    **job, "status": "rollback_failed", "summary": {"total": 1, "failed": 1},
                    "devices": [{"device_id": "ROOM", "state": "FAILED", "backup_path": "",
                                 "recovery_status": "ROLLBACK_REVIEW_REQUIRED",
                                 "evidence": {"device_id": "ROOM", "rollback": {"preflight_verified": False}}}],
                })
            skipped = reply == "no_routing"
            return route.fulfill(json={
                **job, "job_id": "other" if reply == "other_job" else "first",
                "status": "rollback_limited",
                "devices": [{"device_id": "ROOM", "state": "ROLLBACK_NOT_REQUIRED" if skipped else "ROLLED_BACK",
                             "recovery_status": "NO_ROUTING_WRITE",
                             "evidence": {"device_id": "ROOM", "routing_write_started": False, "rollback": {
                                 "rollback_scope": "NO_ROUTING_WRITE", "rolled_back": not skipped,
                                 "route_changed": False, "routing_readback": False, "fully_restored": False,
                                 **({"preflight_verified": True} if skipped else {}),
                             }}}],
            })

        page.route("**/api/setup/rebuild/jobs/**", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        status = page.locator("#setup-rebuild-status")
        if cancelling:
            button = page.locator("#setup-rebuild-cancel")
            button.click()
            expect(button).to_be_disabled()
            expect(status).to_contain_text("cancelled")
            with page.expect_response("**/first/cancel"):
                pending[0].fulfill(json={**job, "cancel_requested": True})
            expect(page.locator("#setup-rebuild-start")).to_be_enabled()
            expect(status).to_contain_text("cancelled")
            assert writes == ["first/cancel"]
        else:
            button = page.locator("#setup-rebuild-rollback")
            page.once("dialog", lambda dialog: dialog.accept())
            button.click()
            if reply == "no_routing":
                expect(status).to_contain_text("No routing change")
                expect(status).not_to_contain_text("routing readback was confirmed")
            elif reply in ("old_no_routing", "missing_backup"):
                expect(status).to_contain_text("0/1 radios fully restored")
                expect(status).to_contain_text("Backup not verified" if reply == "missing_backup"
                                               else "Not verified: Saved server settings")
                expect(status).not_to_contain_text("No routing change")
            else:
                expect(status.locator('[role="alert"]')).to_be_visible(timeout=2500)
                expect(page.locator("#setup-rebuild-start")).to_be_disabled()
            if reply == "missing_backup":
                expect(button).to_be_enabled()  # a retry still needs explicit confirmation
            else:
                expect(button).to_be_disabled()
            assert writes == ["first/rollback"]
        browser.close()


def test_setup_legacy_success_cannot_turn_unverified_evidence_green(monkeypatch):
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    target = {"host": "192.0.2.10", "ports": {"cloud": 1516, "web": 8080, "debug": 1517}}
    evidence = {
        "device_id": "ROOM", "model": "SoundTouch 30", "verified": True, "reachable": True,
        "target": target, "route_verified": True, "account_paired": True, "routing_restored_after_pairing": True,
        "radio_defaults_verified": True, "presets_readable": True, "count": 0, "playback_ready": True,
        "station": "Example Station", "source_volume_changed_while_muted": False, "playback_test": "passed",
        "volume_verified": 1, "audible_at_volume_one": True, "standby": True, "stopped": True,
    }
    job = {
        "job_id": "prior", "status": "completed", "selected_device_ids": ["ROOM"], "target_server": target,
        "summary": {"total": 1, "verified": 1},
        "plan": {"dry_run": False, "options": {"playback_test": True, "presentation_mode": "normal"},
                 "radio_defaults": {"language": "en", "clockDisplay": True}},
        "devices": [{"device_id": "ROOM", "state": "VERIFIED", "evidence": evidence}],
    }
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("**/api/setup/rebuild/jobs/latest", lambda route: route.fulfill(json=job))
        page.route("**/api/setup/rebuild/devices", lambda route: route.fulfill(json=[
            {"device_id": "ROOM", "name": "Room", "eligible": True},
        ]))
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        status = page.locator("#setup-rebuild-status")
        pill = page.locator(".setup-rebuild-device-status")
        expect(status).to_contain_text("0/1 radios verified")
        expect(status).to_contain_text("Not verified: Presets readable · Playback state")
        expect(pill).to_contain_text("Not verified")
        expect(page.locator('[data-setup-rebuild-step="done"].is-done')).to_have_count(0)
        evidence.update(presets_validated=True, presets_sha256="b" * 64, muted_during_select=True, muted_before=False,
                        unmuted_at_volume_one=True, audible_at_volume_one=None)
        page.reload(wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        expect(status).to_contain_text("1/1 radios verified")
        expect(status).to_contain_text("Check the sound by listening")
        expect(pill).to_contain_text("Ready")
        expect(page.locator('[data-setup-rebuild-step="done"].is-done')).to_have_count(1)
        browser.close()


def test_missing_setup_and_schedule_modules_do_not_enable_unbound_actions(monkeypatch):
    """Broken assets must not enable an unbound form or affect navigation."""
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        errors, writes = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/setup-selection.mjs", lambda route: route.abort())
        page.route("**/schedule-panel.mjs", lambda route: route.abort())

        def prevent_write(route):
            if route.request.method != "GET":
                writes.append(route.request.url)
                return route.abort()
            return route.continue_()

        page.route("**/api/setup/rebuild/**", prevent_write)
        page.route("**/api/schedules*", prevent_write)
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        for action in ("start", "preview", "refresh", "cancel", "rollback", "discover"):
            expect(page.locator("#setup-rebuild-" + action)).to_be_disabled()
        page.locator('button.nav-button[data-view="schedules"]').click()
        expect(page.locator("#schedule-form")).to_have_js_property("inert", True)
        expect(page.locator("#clear-schedules")).to_be_disabled()
        expect(page.locator("#reload-schedules")).to_be_disabled()
        page.locator('button.nav-button[data-view="dashboard"]').click()
        expect(page.locator("#view-dashboard")).to_be_visible()
        assert not errors
        assert not writes
        browser.close()


def test_setup_confirmation_is_bound_to_the_reviewed_selection(monkeypatch):
    """A changed choice, even if changed back, invalidates the reviewed preview."""
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        starts = []

        def unexpected_start(route):
            starts.append(route.request.url)
            route.abort()

        page.route("**/api/setup/rebuild/start", unexpected_start)
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        page.locator('[data-setup-rebuild-device="BASSWIESN-SIM-160"]').check()
        page.evaluate("""() => {
            window.confirm = () => {
                const test = document.getElementById("setup-rebuild-playback");
                test.click();
                test.click();
                return true;
            };
        }""")
        start = page.locator("#setup-rebuild-start")
        start.click()
        expect(page.locator("#app-toast")).to_contain_text("Check the selection again")
        expect(start).to_be_enabled()
        assert not starts
        browser.close()


@pytest.mark.parametrize("start_reply", ["lost", "other_room"])
def test_unconfirmed_start_is_not_a_new_setup_or_a_success(monkeypatch, start_reply):
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        requests, confirmations = [], []

        def intercept(route):
            requests.append(route.request.post_data_json)
            if start_reply == "lost":
                return route.abort()
            return route.fulfill(json={
                "job_id": "unrelated", "status": "completed", "selected_device_ids": ["OTHER"],
                "summary": {"total": 1, "verified": 1},
            })

        def confirm(dialog):
            confirmations.append(dialog.message)
            dialog.accept()

        page.route("**/api/setup/rebuild/start", intercept)
        page.on("dialog", confirm)
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        page.locator('[data-setup-rebuild-device="BASSWIESN-SIM-160"]').check()
        start = page.locator("#setup-rebuild-start")
        start.click()
        status = page.locator("#setup-rebuild-status")
        expect(status.locator('[role="alert"]')).to_contain_text("do not start it again")
        expect(status).not_to_contain_text("completed")
        expect(start).to_be_disabled()
        page.locator("#setup-rebuild-refresh").click()
        expect(page.locator("#setup-rebuild-refresh")).to_be_enabled()
        expect(start).to_be_disabled()
        expect(status.locator('[role="alert"]')).to_be_visible()
        # A fresh page with no reliable job status must not encourage a retry.
        page.route("**/api/setup/rebuild/jobs/latest", lambda route: route.fulfill(status=503, json={}))
        page.reload(wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        expect(start).to_be_disabled()
        expect(status.locator('[role="alert"]')).to_be_visible()
        assert len(requests) == 1 and requests[0]["device_ids"] == ["BASSWIESN-SIM-160"]
        assert len(confirmations) == 1 and "BASSWIESN-SIM-160" in confirmations[0]
        browser.close()


def test_setup_does_not_replace_a_running_job_with_an_unrelated_poll_response(monkeypatch):
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 393, "height": 852})
        page.route("**/api/setup/rebuild/jobs/latest", lambda route: route.fulfill(json={
            "job_id": "active", "status": "running", "selected_device_ids": ["BASSWIESN-SIM-160"],
        }))
        page.route("**/api/setup/rebuild/jobs/active", lambda route: route.fulfill(json={
            "job_id": "wrong", "status": "completed", "summary": {"total": 1, "verified": 1},
        }))
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        status = page.locator("#setup-rebuild-status")
        expect(status.locator('[role="alert"]')).to_contain_text("do not start it again")
        expect(status).not_to_contain_text("completed")
        expect(page.locator("#setup-rebuild-start")).to_be_disabled()
        browser.close()


@pytest.mark.parametrize("matching_identity", [True, False])
def test_fresh_audio_check_supersedes_old_job_lock_without_restarting_setup(monkeypatch, matching_identity):
    """Browser with a synthetic setup history; no transport is constructed."""
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    radio = "BASSWIESN-SIM-160"
    verified = []
    with LiveServer() as server, sync_playwright() as playwright:
        httpx.post(f"{server.url}/api/system/settings", json={
            "web_language": "de", "show_startup_warning": "false", "first_run_warning_required": "false"
        }).raise_for_status()
        browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})

        def verify(route):
            verified.append(route.request.post_data_json)
            route.fulfill(json={"device_id": radio if matching_identity else "DIFFERENT", "identity_verified": True, "final_volume": 1,
                                "final_muted": False, "stopped": True, "standby": True})

        page.route("**/api/setup/rebuild/jobs/latest", lambda route: route.fulfill(json={
            "job_id": "old-job", "status": "failed", "devices": [{
                "device_id": radio, "state": "FAILED", "evidence": {"audio_test_locked": True},
                "updated_at": "2026-01-03T08:03:00",
            }]
        }))
        page.route("**/api/setup/rebuild/devices", lambda route: route.fulfill(json=[{
            "device_id": radio, "name": "Sim", "eligible": True, "simulated": True,
            "audio_safety_locked": not verified,
            "audio_safety_source": "human_safety_verification" if verified else "playback_safety_gate",
            "audio_safety_observed_at": "2026-01-03T08:04:00+00:00" if verified else "",
        }]))
        page.route(f"**/api/setup/rebuild/devices/{radio}/audio-safety/verify", verify)
        page.goto(server.url, wait_until="networkidle")
        page.locator('button.nav-button[data-view="setup"]').click()
        button = page.locator(f'[data-setup-audio-safety="{radio}"]')
        expect(button).to_have_text("Audio-Sperre sicher prüfen")
        page.once("dialog", lambda dialog: dialog.accept())
        button.click()
        if matching_identity:
            expect(button).to_have_text("Audiotest sicher vorbereiten")
        else:
            expect(page.locator("#app-toast")).to_contain_text("Rückmeldung unvollständig oder abweichend")
            expect(button).to_have_text("Audio-Sperre sicher prüfen")
        assert verified == [{"confirm_stop_and_volume_one": True}]
        browser.close()


@pytest.mark.parametrize(
    ("width", "height", "artifact_kind"),
    [
        (1920, 1080, "desktop"),
        (1440, 900, "desktop"),
        (390, 844, "mobile"),
        (393, 852, "mobile"),
        (430, 932, "mobile"),
    ],
)
@pytest.mark.parametrize("selection", ["normal", "patched", "original", "display", "bootlogo"])
def test_human_setup_preview_start_progress_readback_and_rollback(
    monkeypatch,
    width,
    height,
    artifact_kind,
    selection,
):
    """No route mocks: browser -> HTTP API -> coordinator -> isolated DB."""

    from basswiesn.app.services.setup_rebuild import coordinator as coordinator_module

    single = selection in ("display", "bootlogo")
    setup_mode = "patched" if single else selection
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    coordinator_module._COORDINATOR = None
    if setup_mode == "original":
        original_verify = coordinator_module.DryRunAdapter.restore_verify
        async def simulated_cleanup(adapter, row):
            result = await original_verify(adapter, row)
            return {**result, "presentation_cleanup": {"cleanup_verified": width > 760,
                                                       "dry_run": True}}
        monkeypatch.setattr(coordinator_module.DryRunAdapter, "restore_verify", simulated_cleanup)
    try:
        with LiveServer() as server, sync_playwright() as playwright:
            httpx.post(
                f"{server.url}/api/system/settings",
                json={"web_language": "de", "show_startup_warning": "false", "first_run_warning_required": "false"},
                timeout=3,
            ).raise_for_status()
            browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto(server.url, wait_until="networkidle")

            warning = page.locator("#first-run-warning")
            if warning.is_visible():
                page.locator("#first-run-warning-read").check()
                page.locator("#first-run-warning-ack").click()

            page.locator('button.nav-button[data-view="setup"]').click()
            expect(page.locator("#setup-rebuild-assistant")).to_be_visible()
            page.locator("#setup-rebuild-host").select_option("192.0.2.10")
            expect(page.locator("#setup-rebuild-host")).to_have_value("192.0.2.10")
            radio = page.locator('[data-setup-rebuild-device="BASSWIESN-SIM-160"]')
            expect(radio).to_be_visible()
            expect(radio).not_to_be_checked()
            if width <= 760:
                card = radio.locator("xpath=ancestor::article")
                # System fonts differ between Linux hosts. Keep the compact
                # layout contract without clipping text or shrinking fonts.
                for font in ("system-ui", "Arial, sans-serif", "DejaVu Sans, sans-serif"):
                    page.evaluate("font => document.body.style.fontFamily = font", font)
                    card_box = card.bounding_box()
                    assert card_box is not None and card_box["height"] < 420, (font, card_box)
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth + 1"
                    )
                    columns = card.locator(":scope > div").evaluate_all(
                        "nodes => nodes.map(node => getComputedStyle(node).gridColumn)"
                    )
                    assert columns[0] == "2"
                    assert all(column == "1 / -1" for column in columns[1:])
                    expect(card.locator("[data-setup-audio-safety]")).to_be_visible()
                page.evaluate("document.body.style.removeProperty('font-family')")
            radio.check()
            mode = page.locator("#setup-rebuild-presentation")
            expect(mode).to_have_value("patched")
            expect(page.locator('#setup-patch-list input:checked')).to_have_count(2)
            mode.select_option(setup_mode)
            if single:
                other = "bootlogo" if selection == "display" else "display"
                page.locator(f'#setup-patch-list [data-patch="{other}"]').uncheck()
                expect(page.locator("#setup-patch-list input:checked")).to_have_count(1)
            expect(mode).to_have_value(setup_mode, timeout=1000)
            expect(page.locator("#setup-presentation-choice")).to_contain_text("SoundTouch 10")
            expect(page.locator('[data-setup-audio-safety="BASSWIESN-SIM-160"]')).to_be_visible()

            # Playback is an audible side effect and therefore deliberately
            # opt-in.  The human browser flow must select it visibly before a
            # successful playback readback can be expected.
            playback_test = page.locator("#setup-rebuild-playback")
            expect(playback_test).not_to_be_checked()
            if setup_mode == "original":
                expect(playback_test).to_be_disabled()
            else:
                playback_test.check()
                expect(playback_test).to_be_checked()

            expect(mode).to_have_value(setup_mode, timeout=1000)
            page.locator("#setup-rebuild-preview").click()
            expect(page.locator("#setup-rebuild-output")).to_contain_text('"engine": "setup-rebuild-v2"')
            expect(page.locator("#setup-rebuild-output")).to_contain_text('"ready_for_start": true')
            expect(page.locator("#setup-rebuild-output")).to_contain_text(f'"presentation_mode": "{setup_mode}"')
            expect(page.locator("#setup-rebuild-output")).to_contain_text('"firmware_files_changed": ' + ("false" if setup_mode == "normal" else "true"))
            expect(page.locator("#setup-rebuild-details")).to_have_attribute("open", "")
            notice = page.locator("#setup-server-check")
            if setup_mode == "original":
                expect(notice).to_be_hidden()
            else:
                expect(notice).to_contain_text("Kein verlässlicher Vergleich möglich")
                expect(notice).to_contain_text("192.0.2.10:")
                expect(notice).to_contain_text("keine Live-Prüfung")
            page.wait_for_timeout(1500)
            expect(page.locator("#setup-rebuild-output")).to_contain_text('"ready_for_start": true')

            confirmations = []
            def confirm_start(dialog):
                confirmations.append(dialog.message)
                dialog.accept()
            page.once("dialog", confirm_start)
            page.locator("#setup-rebuild-start").click()
            expect(page.locator("#setup-rebuild-status")).to_contain_text("running")
            assert len(confirmations) == 1
            assert ("Kein verlässlicher Vergleich möglich" in confirmations[0]) == (setup_mode != "original")
            labels = page.evaluate("BasswiesnI18n.setupPresentation()")
            assert (labels["confirmAudio"] in confirmations[0]) == (setup_mode != "original")
            assert (labels["confirmPatch"] in confirmations[0]) == (setup_mode == "patched")
            assert (labels["confirmRestore"] in confirmations[0]) == (setup_mode == "original")
            expect(notice).to_be_hidden()
            expect(page.locator("#setup-rebuild-status")).to_contain_text("completed", timeout=10_000)
            if setup_mode == "patched":
                expected = [selection] if single else ["display", "bootlogo"]
                job = page.evaluate("state.setupRebuildJob")
                assert job["plan"]["options"]["presentation_by_device"] == {"BASSWIESN-SIM-160": expected}
                evidence = job["devices"][0]["evidence"]
                assert evidence["presentation_required"] == expected
                assert evidence["presentation_evidence"] == "SIMULATED_NOT_HARDWARE"
            # A completed operation is evidence, not consent for the next one.
            expect(radio).not_to_be_checked(timeout=1000)
            expect(mode).to_have_value("normal")
            expect(playback_test).not_to_be_checked()
            if setup_mode == "original":
                expect(page.locator("#setup-rebuild-output")).to_contain_text('"playback_test": "not_requested"')
                expect(page.locator("#setup-rebuild-output")).to_contain_text('"original_verified": true')
                expect(page.locator("#setup-rebuild-rollback")).to_be_disabled()
                expect(page.locator(".setup-rebuild-cleanup")).to_contain_text(
                    "Altes Patchpaket gesichert" if width > 760 else "Speicherbereinigung benötigt eine gesonderte Prüfung")
            else:
                expect(page.locator("#setup-rebuild-output")).to_contain_text('"playback_test": "passed"')
                expect(page.locator("#setup-rebuild-rollback")).to_be_enabled()
                page.once("dialog", lambda dialog: dialog.accept())
                page.locator("#setup-rebuild-rollback").click()
                expect(page.locator("#setup-rebuild-output")).to_contain_text('"state": "ROLLED_BACK"')
                expect(page.locator("#setup-rebuild-rollback")).to_be_disabled()

            artifact = Path(
                f"test-artifacts/1.6.0/{artifact_kind}/setup-test-{selection}-{width}x{height}.png"
            )
            artifact.parent.mkdir(parents=True, exist_ok=True)
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(100)
            page.screenshot(path=str(artifact), full_page=True)
            browser.close()
    finally:
        coordinator_module._COORDINATOR = None
        config.get_settings.cache_clear()


def test_fresh_database_discovery_requires_visible_user_action_before_setup_population(
    monkeypatch,
):
    """Fresh Setup stays passive until the human explicitly starts discovery."""

    from basswiesn.app.api import routes_devices
    from basswiesn.app.routers import setup_rebuild as setup_rebuild_router
    from basswiesn.app.services.setup_rebuild import coordinator as coordinator_module

    device_id = "FRESH-SCAN-160"
    info_xml = (
        f'<info deviceID="{device_id}"><name>Frisch erkanntes Radio</name>'
        "<type>SoundTouch 20</type><components><component>"
        "<softwareVersion>27.0.6.46330.5043500 epdbuild.test</softwareVersion>"
        "</component></components><moduleType>sm2</moduleType><variant>spotty</variant></info>"
    )

    discovery_calls = []

    async def fake_discovery(cidr, *, limit, timeout, concurrency):
        discovery_calls.append({"cidr": cidr, "limit": limit, "timeout": timeout, "concurrency": concurrency})
        return DiscoveryScanResult(
            scanned=1,
            devices=[{
                "device_id": device_id,
                "ip_address": "192.0.2.31",
                "name": "Frisch erkanntes Radio",
                "model": "SoundTouch 20",
                "raw": info_xml,
            }],
            failures=[],
        )

    class FakeInfoClient:
        def __init__(self, _host, _device_id="", **_kwargs):
            pass

        async def get_xml(self, path):
            assert path == "/info"
            return info_xml

    # A configured host is realistic on installations where the browser is
    # reached via loopback; the scan transport is still mocked below.
    monkeypatch.setenv("BASSWIESN_LAN_HOST", "192.0.2.10")
    monkeypatch.setenv("BASSWIESN_TEST_MODE", "true")
    config.get_settings.cache_clear()
    monkeypatch.setattr(
        setup_rebuild_router,
        "_ensure_test_mode_simulation_device",
        lambda _db: None,
    )
    monkeypatch.setattr(routes_devices, "scan_subnet_detailed", fake_discovery)
    monkeypatch.setattr(routes_devices, "SoundTouchClient", FakeInfoClient)
    coordinator_module._COORDINATOR = None
    try:
        with LiveServer() as server, sync_playwright() as playwright:
            httpx.post(
                f"{server.url}/api/system/settings",
                json={"web_language": "de", "show_startup_warning": "false", "first_run_warning_required": "false"},
                timeout=3,
            ).raise_for_status()
            browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(server.url, wait_until="networkidle")

            warning = page.locator("#first-run-warning")
            if warning.is_visible():
                page.locator("#first-run-warning-read").check()
                page.locator("#first-run-warning-ack").click()

            page.locator('button.nav-button[data-view="setup"]').click()
            radio = page.locator(f'[data-setup-rebuild-device="{device_id}"]')
            expect(radio).to_have_count(0)
            expect(page.locator("#setup-rebuild-devices")).to_contain_text(
                "Noch kein geeignetes Radio"
            )
            expect(page.locator("#setup-rebuild-discover")).to_be_visible()
            assert discovery_calls == []

            # Loopback-only test runners have no real LAN fallback. Choose
            # the visible test-mode server target like a user on a multi-LAN host.
            page.locator("#setup-rebuild-host").select_option("192.0.2.10")
            assert discovery_calls == []
            page.locator("#setup-rebuild-discover").click()
            expect(page.locator("#setup-rebuild-discovery-status")).to_contain_text(
                "1 von 1",
                timeout=10_000,
            )
            assert len(discovery_calls) == 1
            assert discovery_calls[0]["cidr"] == "192.0.2.0/24"
            assert discovery_calls[0]["timeout"] == 0.7
            assert discovery_calls[0]["concurrency"] == 64

            expect(radio).to_be_visible(timeout=10_000)
            expect(radio.locator("xpath=ancestor::article")).to_contain_text(
                "Frisch erkanntes Radio"
            )
            expect(radio).not_to_be_checked()
            artifact = Path(
                "test-artifacts/2.0.0/fresh-install/"
                "fresh-db-explicit-discovery-1440x900.png"
            )
            artifact.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(artifact), full_page=True)
            browser.close()
    finally:
        coordinator_module._COORDINATOR = None
        config.get_settings.cache_clear()
