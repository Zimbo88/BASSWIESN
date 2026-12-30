"""Main remote: real pointer interaction, all radio paths intercepted locally."""
import json

import httpx
from playwright.sync_api import sync_playwright, expect
import pytest

from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("language", ["de", "en"])
def test_main_controls_are_readback_driven_and_do_not_fake_history(engine, language):
    calls = []
    readback = {"device_id": "CONTROL-A", "verified": True, "volume": 23, "source": "LOCAL_INTERNET_RADIO", "play_status": "PLAY_STATE", "now_playing": {"stationName": "Example Station", "artist": "Example Artist", "track": "Example Track"}}
    readback.update(selected_preset=2, transport={"previous": True, "next": False, "elapsed": 65, "total": 181,
                                                  "shuffleSetting": "SHUFFLE_OFF"})
    broken = {"readback": False, "reply": False, "receipt": False}
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={"ui_mode": "standard", "web_language": language, "show_startup_warning": "false", "first_run_warning_required": "false"}).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 430, "height": 932}, is_mobile=True, has_touch=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        def routes(route):
            path = route.request.url.removeprefix(server.url)
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            if path == "/api/devices":
                return route.fulfill(json=[{"device_id": "CONTROL-A", "name": "Example A", "ip_address": "192.0.2.42", "reachable": True}, {"device_id": "CONTROL-B", "name": "Example B", "ip_address": "192.0.2.43", "reachable": True}, {"device_id": "PROTECTED", "protected": True}])
            if path == "/api/devices/health":
                return route.fulfill(json=[{"device_id": "CONTROL-A", "circuit_state": "closed", "suspected_state": "online", "current_backoff_seconds": 0}, {"device_id": "PROTECTED", "circuit_state": "closed"}])
            if path.startswith("/api/devices/CONTROL-A/"):
                calls.append((route.request.method, path, route.request.post_data_json if route.request.method == "POST" else None))
                if path.endswith("/remote-state"):
                    return route.fulfill(status=502, json={"detail": "fixture failure"}) if broken["readback"] else route.fulfill(json=readback)
                if path.endswith("/key"):
                    readback["volume"] += 1 if route.request.post_data_json["key"] == "VOLUME_UP" else 0
                    if broken["reply"]:
                        # The simulated receiver applied the command. Only its
                        # HTTP response is lost; retrying VOLUME_UP would repeat it.
                        return route.abort("failed")
                    return route.fulfill(json={"key": route.request.post_data_json["key"],
                        "device_id": "CONTROL-A", "dry_run": False, "ok": True, "status": "VERIFIED", "verified": True})
                if path.endswith("/settings/volume"):
                    readback["volume"] = route.request.post_data_json["value"]
                    return route.fulfill(json={"device_id": "CONTROL-A", "dry_run": False,
                        "ok": True, "status": "VERIFIED", "verified": readback["volume"] + (1 if broken["receipt"] else 0)})
                if path.endswith("/diagnostics/readiness"):
                    return route.fulfill(json={"device_id": "CONTROL-A", "ssh": "available", "persistent_ssh": True, "remote_services": True, "host_redirect": False, "observed_at": "2026-09-23T00:00:00Z"})
                raise AssertionError(path)
            if path in ("/api/play-history/start", "/api/play-history/event"):
                raise AssertionError("UI must not infer a session end from PLAY_PAUSE")
            return route.continue_()
        page.route("**/*", routes)
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function('document.querySelector("#local-test-summary")?.children.length > 0')
        page.locator('[data-view="controls"]').click()
        assert calls == []
        expect(page.locator("#key-safe-volume-enabled")).not_to_be_checked()
        expect(page.locator("#key-volume-slider")).to_be_disabled()
        expect(page.locator("#key-volume-slider")).to_be_hidden()
        expect(page.locator("#key-volume-hint")).to_contain_text("Lautstärkeregler" if language == "de" else "volume slider")
        expect(page.locator("#key-command-output")).not_to_be_visible()
        assert page.locator('#key-command-grid [data-key-command]').evaluate_all('nodes => nodes.map(n => n.dataset.keyCommand)') == ["PREV_TRACK", "PLAY_PAUSE", "NEXT_TRACK", "STOP", "MUTE", "POWER", *[f"PRESET_{n}" for n in range(1, 7)]]
        page.locator("#reload-controls").click()
        expect(page.locator("#key-volume-hint")).to_be_hidden()
        expect(page.locator("#key-volume-slider")).to_be_visible()
        expect(page.locator("#key-volume-label")).to_have_text("23%")
        expect(page.locator('#key-command-grid [aria-current="true"]')).to_have_attribute("data-key-command", "PRESET_2")
        expect(page.locator('#key-now-playing-progress')).to_contain_text("1:05 / 3:01 · 1:56")
        expect(page.locator('[data-key-command="NEXT_TRACK"]')).to_be_disabled()
        expect(page.locator('[data-key-command="PREV_TRACK"]')).to_be_enabled()
        expect(page.locator('[data-key-command="SHUFFLE_OFF"]')).to_be_disabled()
        expect(page.locator('[data-key-command="SHUFFLE_ON"]')).to_be_enabled()
        readback.update(selected_preset=None, transport={})
        plus = page.locator('[data-key-command="VOLUME_UP"]')
        plus.scroll_into_view_if_needed()
        bounds = plus.bounding_box()
        page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(800)
        assert not [call for call in calls if call[0] == "POST"]
        page.mouse.up()
        expect(page.locator("#key-volume-label")).to_have_text("24%")
        expect(page.locator('#key-command-grid [aria-current="true"]')).to_have_count(0)
        expect(page.locator('#key-now-playing-progress')).to_have_count(0)
        expect(page.locator('[data-key-command="PREV_TRACK"]')).to_be_disabled()
        page.wait_for_timeout(500)
        assert len([call for call in calls if call[0] == "POST"]) == 1
        assert "safe_volume" not in calls[-2][2]
        page.locator('[data-key-command="PLAY_PAUSE"]').click()
        expect(page.locator("#key-command-status")).to_have_text("Befehl gesendet; aktueller Zustand zurückgelesen." if language == "de" else "Command sent; current state read back.")
        assert calls[-1][1].endswith("/remote-state")
        # Exercise the real settings response shape, including a valid zero.
        # A boolean-only fixture previously hid the numeric receipt mismatch.
        for value in (0, 23):
            page.locator("#key-volume-slider").evaluate("(node, value) => { node.value = String(value); }", value)
            page.locator("#key-volume-slider").dispatch_event("change")
            expect(page.locator("#key-volume-label")).to_have_text(f"{value}%")
            expect(page.locator("#key-command-status")).to_have_text("Befehl gesendet; aktueller Zustand zurückgelesen." if language == "de" else "Command sent; current state read back.")
            expect(page.locator("#key-volume-slider")).to_be_enabled()
        # Keep subsequent lost-reply assertions anchored to the original value.
        broken["receipt"] = True
        page.locator("#key-volume-slider").evaluate("node => { node.value = '24'; }")
        page.locator("#key-volume-slider").dispatch_event("change")
        expect(page.locator("#key-command-status")).to_contain_text("Befehl nicht bestätigt" if language == "de" else "Command not confirmed")
        expect(page.locator("#key-volume-slider")).to_be_disabled()
        broken["receipt"] = False
        page.locator("#reload-controls").click()
        expect(page.locator("#key-volume-slider")).to_be_enabled()
        readback["volume"] = 24
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        before_power = len(calls)
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.locator('[data-key-command="POWER"]').click()
        assert len(calls) == before_power
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator('[data-key-command="POWER"]').click()
        expect(page.locator("#key-command-status")).to_have_text("Befehl gesendet; aktueller Zustand zurückgelesen." if language == "de" else "Command sent; current state read back.")
        assert calls[-2][2]["confirmation"] == "YES"
        assert calls[-1][1].endswith("/remote-state")
        broken["readback"] = True
        page.locator('[data-key-command="MUTE"]').click()
        expect(page.locator("#key-volume-label")).to_have_text("—")
        expect(page.locator("#key-volume-slider")).to_be_disabled()
        expect(page.locator("#key-command-status")).to_contain_text("Rücklesen fehlgeschlagen" if language == "de" else "readback failed")
        expect(plus).to_be_disabled()
        broken["readback"] = False
        page.locator("#reload-controls").click()
        expect(plus).to_be_enabled()
        broken["reply"] = True
        before_lost_reply = len(calls)
        plus.click()
        expect(page.locator("#key-volume-label")).to_have_text("25%")
        expect(page.locator("#key-command-status")).to_contain_text("Befehl nicht bestätigt" if language == "de" else "Command not confirmed")
        expect(plus).to_be_disabled()
        expect(page.locator("#key-volume-slider")).to_be_disabled()
        assert [call[0] for call in calls[before_lost_reply:]] == ["POST", "GET"]
        # A synthetic second click must also be blocked by the coordinator,
        # not only by disabled styling. Explicit GET releases the UI barrier.
        page.evaluate('sendKeyCommand("VOLUME_UP")')
        assert [call[0] for call in calls[before_lost_reply:]] == ["POST", "GET"]
        page.locator("#reload-controls").click()
        expect(plus).to_be_enabled()
        expect(page.locator("#key-volume-label")).to_have_text("25%")
        broken["reply"] = False
        page.locator("#controls-multiroom").click()
        assert page.locator("#multiroom-master").input_value() == "CONTROL-A"
        expect(page.locator('#multiroom-form input[name="preserve_volumes"]')).to_be_checked()
        page.locator('[data-view="devices"]').click()
        button = page.locator('#devices-cards [data-check-readiness="CONTROL-A"]')
        button.locator("xpath=..").locator("summary").click()
        button.click()
        expect(page.locator('#devices-cards [data-check-readiness="CONTROL-A"]').locator("xpath=..")).to_contain_text("SSH-Prüfung erfolgreich" if language == "de" else "SSH check succeeded")
        assert page.locator('[data-check-readiness="PROTECTED"]').count() == 0
        policy = page.locator("#devices-cards .policy-line")
        expect(policy).to_have_count(1)
        expect(policy).to_contain_text("Geräteanfragen freigegeben" if language == "de" else "Device requests allowed")
        expect(policy).to_contain_text("nicht beobachtet" if language == "de" else "not observed")
        expect(policy.locator("details")).not_to_be_visible()
        assert "online" not in policy.inner_text()  # no fabricated connectivity PASS
        assert "Backoff" not in policy.inner_text()
        page.locator("#ui-mode-switch").select_option("lab")
        expect(policy.locator("details")).to_be_visible()
        expect(policy.locator("details")).not_to_have_attribute("open", "")
        policy.locator("summary").click()
        expect(policy.locator("code").first).to_have_text("closed")
        page.evaluate('''() => {
          state.deviceHealth[0].circuit_state = 'open';
          state.deviceHealth[0].last_skip_reason = '<img src=x onerror=alert(1)>';
          renderDevices();
        }''')
        expect(policy).to_contain_text("Automatische Anfragen pausiert" if language == "de" else "Automatic requests paused")
        policy.locator("summary").click()
        expect(policy.locator("img")).to_have_count(0)
        expect(policy.locator("code").last).to_have_text("<img src=x onerror=alert(1)>")
        page.locator("#ui-mode-switch").select_option("easy")
        expect(policy).not_to_be_visible()
        assert errors == []
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_main_controls_discard_late_reads_across_selection_and_view_changes(engine):
    pending = []
    requests = []
    hold = {"enabled": True}
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={"ui_mode": "standard", "web_language": "en", "show_startup_warning": "false", "first_run_warning_required": "false"}).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 393, "height": 852})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def wait_for_held_read():
            # Wait for the actual intercepted request, not a timing assumption
            # about WebKit or a busy CI runner. The driver must keep pumping.
            for _ in range(100):
                if pending:
                    break
                page.wait_for_timeout(50)
            assert len(pending) == 1

        def routes(route):
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            path = route.request.url.removeprefix(server.url)
            if path == "/api/devices":
                return route.fulfill(json=[{"device_id": f"CONTROL-{id}", "name": f"Example {id}", "ip_address": ip, "reachable": True}
                                           for id, ip in (("A", "192.0.2.42"), ("B", "192.0.2.43"))])
            if path == "/api/devices/health":
                return route.fulfill(json=[])
            if path.startswith("/api/devices/CONTROL-"):
                requests.append((route.request.method, path))
                assert route.request.method == "GET" and path.endswith("/remote-state")
                if hold["enabled"]:
                    pending.append(route)
                    return None
                return route.fulfill(json={"verified": True, "device_id": path.split("/")[3], "volume": 23})
            return route.continue_()

        page.route("**/*", routes)
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function('document.querySelector("#local-test-summary")?.children.length > 0')
        page.locator('[data-view="controls"]').click()
        assert requests == []
        page.locator("#reload-controls").click()
        wait_for_held_read()
        # Inventory/selection can change even while the visible select is
        # disabled. Returning to A must not revive the original observation.
        page.evaluate('''() => {
          const select = document.getElementById("key-device-select");
          select.value = "CONTROL-B"; select.dispatchEvent(new Event("change"));
          select.value = "CONTROL-A"; select.dispatchEvent(new Event("change"));
        }''')
        pending.pop().fulfill(json={"verified": True, "device_id": "CONTROL-A", "volume": 87})
        expect(page.locator("#reload-controls")).to_be_enabled()
        expect(page.locator("#key-volume-label")).to_have_text("—")
        expect(page.locator("#key-command-status")).to_have_text("")
        assert len(requests) == 1
        hold["enabled"] = False
        page.locator("#reload-controls").click()
        expect(page.locator("#key-volume-label")).to_have_text("23%")
        hold["enabled"] = True
        page.locator("#reload-controls").click()
        wait_for_held_read()
        page.locator('[data-view="dashboard"]').click()
        pending.pop().fulfill(json={"verified": True, "device_id": "CONTROL-A", "volume": 99})
        page.locator('[data-view="controls"]').click()
        expect(page.locator("#reload-controls")).to_be_enabled()
        expect(page.locator("#key-volume-label")).to_have_text("—")
        expect(page.locator("#key-command-status")).to_have_text("")
        assert len(requests) == 3
        # A stable ID can move to another IP without changing the select.
        # Even a successful response for the old address must not be used.
        page.locator("#reload-controls").click()
        wait_for_held_read()
        page.evaluate('state.devices[0].ip_address = "192.0.2.88"; renderDevices();')
        pending.pop().fulfill(json={"verified": True, "device_id": "CONTROL-A", "volume": 88})
        expect(page.locator("#reload-controls")).to_be_enabled()
        expect(page.locator("#key-volume-label")).to_have_text("—")
        expect(page.locator("#key-command-status")).to_contain_text("Please refresh")
        expect(page.locator('[data-key-command="VOLUME_UP"]')).to_be_disabled()
        assert len(requests) == 4
        # Removing a cached selected radio clears stale controls without
        # automatically reading from its replacement.
        page.evaluate('state.devices = state.devices.filter(d => d.device_id !== "CONTROL-A"); renderDevices();')
        expect(page.locator("#key-device-select")).to_have_value("CONTROL-B")
        expect(page.locator("#key-volume-slider")).to_be_disabled()
        assert len(requests) == 4
        assert errors == []
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_remotes_share_invalidation_not_readback_or_automatic_retries(engine):
    """A second UI must not act on old volume, or accept a peer's state as evidence."""
    devices = [{"device_id": f"CONTROL-{letter}", "name": letter,
                "ip_address": f"192.0.2.{index}", "reachable": True}
               for index, letter in enumerate(("A", "B"), 42)]
    calls, errors = [], []
    model = {"volume": 23, "muted": False, "wrong_device": False}
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "standard", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        context = browser.new_context(viewport={"width": 430, "height": 932})
        context.on("weberror", lambda error: errors.append(str(error.error)))

        def routes(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url)
            if path == "/api/devices":
                return route.fulfill(json=devices)
            if path in {"/api/devices/health", "/api/presets/CONTROL-A", "/api/presets/CONTROL-B"}:
                return route.fulfill(json=[])
            if not path.startswith("/api/devices/CONTROL-"):
                return route.continue_()
            device_id = path.split("/")[3]
            if path.endswith("/live-reconnect"):
                return route.fulfill(json={"enabled": False})
            if path.endswith("/metadata/display"):
                return route.fulfill(json={"mode": "CUSTOM", "fields": ["station"],
                    "field_order": ["station", "clock", "title", "artist", "other"]})
            calls.append((request.method, device_id, path.split("/")[-1]))
            if path.endswith("/remote-state"):
                return route.fulfill(json={
                    "verified": True, "device_id": "CONTROL-B" if model["wrong_device"] else device_id,
                    "volume": model["volume"] if device_id == "CONTROL-A" else 7,
                    "muted": model["muted"] if device_id == "CONTROL-A" else False,
                    "source": "STANDBY", "raw": {"xml": "only-in-the-reading-tab"},
                })
            assert device_id == "CONTROL-A" and request.method == "POST"
            if path.endswith("/settings/volume"):
                # The command reached the mock receiver but its response was lost.
                model["volume"] = request.post_data_json["value"]
                return route.abort("failed")
            assert path.endswith("/key")
            # A zero level is not a mute receipt. Model the independent
            # toggle on the receiver, then let each tab request its own state.
            assert request.post_data_json["key"] == "MUTE"
            model["muted"] = not model["muted"]
            return route.fulfill(json={"key": request.post_data_json["key"],
                "readback": {"volume": model["volume"], "muted": model["muted"]},
                "device_id": device_id, "ok": True, "verified": True, "status": "VERIFIED", "dry_run": False})

        context.route("**/*", routes)
        main, remote, other = (context.new_page() for _ in range(3))
        main.goto(server.url, wait_until="networkidle")
        main.locator('[data-view="controls"]').click()
        assert calls == []
        main.locator("#reload-controls").click()
        expect(main.locator("#key-volume-label")).to_have_text("23%")
        remote.goto(server.url + "/remote/CONTROL-A", wait_until="networkidle")
        other.goto(server.url + "/remote/CONTROL-B", wait_until="networkidle")
        expect(remote.locator("#remote-volume-label")).to_have_text("23%")
        expect(other.locator("#remote-volume-label")).to_have_text("7%")
        assert len(calls) == 3
        # Simulate rapid input: once the first command is sent, later DOM
        # events must not enqueue another command based on the old reading.
        remote.locator("#remote-volume").evaluate("""slider => {
            for (const value of [0, 40, 100]) {
                slider.value = String(value);
                slider.dispatchEvent(new Event('change'));
            }
        }""")
        expect(remote.locator("#remote-message")).to_contain_text("Do not send it again")
        expect(remote.locator("#remote-volume-label")).to_have_text("0%")
        expect(remote.locator("#remote-volume")).to_be_disabled()
        expect(remote.locator('[data-key="MUTE"]')).to_be_disabled()
        expect(main.locator("#key-volume-label")).to_have_text("—")
        expect(main.locator("#key-command-status")).to_contain_text("Please refresh")
        expect(main.locator("#key-command-output")).not_to_contain_text("only-in-the-reading-tab")
        expect(main.locator('[data-key-command="MUTE"]')).to_be_disabled()
        expect(other.locator("#remote-volume")).to_be_enabled()
        expect(other.locator("#remote-volume-label")).to_have_text("7%")
        assert calls[3:] == [("POST", "CONTROL-A", "volume"), ("GET", "CONTROL-A", "remote-state")]

        model["wrong_device"] = True
        remote.locator("#remote-refresh").click()
        expect(remote.locator("#remote-volume-label")).to_have_text("—")
        expect(remote.locator("#remote-volume")).to_be_disabled()
        expect(remote.locator('[data-key="MUTE"]')).to_be_disabled()
        model["wrong_device"] = False
        remote.locator("#remote-refresh").click()
        expect(remote.locator("#remote-volume")).to_be_enabled()
        expect(remote.locator("#remote-volume-label")).to_have_text("0%")
        expect(main.locator("#key-volume-slider")).to_be_disabled()
        main.locator("#reload-controls").click()
        expect(main.locator("#key-volume-label")).to_have_text("0%")
        main.locator('[data-key-command="MUTE"]').click()
        expect(main.locator("#key-command-status")).to_contain_text("Command sent")
        assert model["muted"] is True and model["volume"] == 0
        expect(remote.locator("#remote-message")).to_contain_text("Please refresh")
        expect(remote.locator("#remote-volume")).to_be_disabled()
        expect(other.locator("#remote-volume")).to_be_enabled()
        assert calls[5:] == [("GET", "CONTROL-A", "remote-state")] * 3 + [
            ("POST", "CONTROL-A", "key"), ("GET", "CONTROL-A", "remote-state")]
        assert not errors
        browser.close()
