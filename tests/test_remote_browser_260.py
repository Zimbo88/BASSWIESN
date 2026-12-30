"""Human-click remote flows with every HTTP request intercepted offline."""
import json
from pathlib import Path
from urllib.parse import urlparse

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect
import pytest

from basswiesn.app.main import create_web_app

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@pytest.mark.parametrize("language,width,height", [("de", 390, 844), ("en", 1440, 900), ("de", 1920, 1080), ("en", 430, 932)])
def test_remote_human_flow_without_radio_contacts(tmp_path, language, width, height):
    with TestClient(create_web_app(background_tasks=False)) as client:
        html = client.get("/remote/REMOTE-A").text
    assets = Path("basswiesn/app/static")
    calls = []
    clock_preference = {"enabled": True, "mode": "APPEND", "timezone": "Europe/Berlin"}
    receipt = {"device_id": "REMOTE-A", "verified": True, "dry_run": False, "ok": True, "status": "VERIFIED"}
    now = {"device_id": "REMOTE-A", "verified": True, "volume": 23, "source": "LOCAL_INTERNET_RADIO", "play_status": "PLAY_STATE",
           "selected_preset": 1, "transport": {"next": True, "previous": False, "elapsed": 155, "total": 160},
           "now_playing": {"stationName": "Example Station", "track": "Example Track", "artist": "Example Artist"},
           "raw": {"/now_playing": "<nowPlaying><track>Example Track</track></nowPlaying>"}}
    radios = [{"device_id": "REMOTE-A", "name": "Main Radio", "reachable": True},
              {"device_id": "REMOTE-B", "name": "Other Radio", "reachable": True},
              {"device_id": "PROTECTED", "name": "Never contact", "reachable": True, "protected": True},
              {"device_id": "OFFLINE", "name": "Offline", "reachable": False}]

    reconnect_preference = {"enabled": False, "state": "IDLE"}
    field_order = ["station", "artist", "title", "clock", "other"]
    display_preference = {"mode": "STATION", "show_other_info": False, "fields": ["station", "clock"], "field_order": field_order}
    preview = {"blocked": False, "dry_run": True, "master": "REMOTE-A", "members": ["REMOTE-B"],
               "preserve_volumes": True, "set_start_volumes": False}
    zone = {"dry_run": False, "preserve_volumes": True, "automatic_volume_action": "NONE",
            "verification": [{"device_id": "REMOTE-A", "ok": True, "zone_ok": True, "volume": 23},
                             {"device_id": "REMOTE-B", "ok": True, "zone_ok": True, "volume": 8}],
            "volume_warnings": [],
            "volume_observations": [{"device_id": "REMOTE-A", "before": 23, "after": 23},
                                    {"device_id": "REMOTE-B", "before": 8, "after": 8}]}
    delayed_preview = []
    stations = [{"id": 1, "name": "Example Station"}, {"id": 2, "name": '<img src=x onerror="window.BAD=true">'}]
    presets = [
        {"button": 2, "station_id": 2}, {"button": 1, "station_id": 1, "diverged": False},
        {"button": 3, "station_id": 999}, {"button": 4, "station_id": 1, "diverged": True},
        {"button": 5, "station_name": "Legacy Station"},
    ]

    def handler(route):
        request = route.request
        path = urlparse(request.url).path
        body = request.post_data_json if request.method in {"POST", "PUT"} else None
        calls.append((request.method, path, body))
        if path == "/api/multiroom/preview" and delayed_preview:
            delayed_preview.append(route)
            return
        if path == "/api/devices/REMOTE-A/metadata/display":
            if request.method == "PUT":
                display_preference.update(body)
            return route.fulfill(json=display_preference)
        if path == "/api/devices/REMOTE-A/live-reconnect":
            if request.method == "PUT":
                reconnect_preference.update(body)
            return route.fulfill(json=reconnect_preference)
        if path == "/api/devices/REMOTE-A/metadata/clock":
            if request.method == "PUT":
                clock_preference.update(body)
            return route.fulfill(json=clock_preference)
        if path == "/remote/REMOTE-A":
            return route.fulfill(body=html, content_type="text/html")
        if path == "/auth/session": return route.fulfill(json={"enabled": False})
        if path in {"/static/remote.js", "/static/remote.css", "/static/theme.css", "/static/js/theme.js", "/static/js/admin-client.js",
                    "/static/js/translations.js", "/static/js/language-extension.js", "/static/js/locale-301.js",
                    "/static/js/locale-302.js", "/static/js/accessibility.js", "/static/js/control-state.mjs",
                    "/static/js/ceiling-rejection.mjs", "/static/js/dlna-start.mjs",
                    "/static/js/evening-limit.mjs", "/static/js/remote-playback.mjs", "/static/js/remote-volume.mjs",
                    "/static/js/help-content.js", "/static/js/help.js", "/static/help.css"}:
            return route.fulfill(body=(assets / path.removeprefix("/static/")).read_text(), content_type="text/javascript" if path.endswith((".js", ".mjs")) else "text/css")
        level = (body or {}).get("safe_volume")
        key_receipt = {**receipt, "key": (body or {}).get("key")}
        if path.endswith("/key") and isinstance(level, int):
            if key_receipt["key"] == "POWER":
                key_receipt.update(readback_active=False, confirmed_volume=None)
            else:
                now["volume"] = level
                key_receipt.update(confirmed_volume=level, readback={"volume": level})
        response = {
            "/api/system/settings": {"web_language": language, "safe_startup_volume": 1,
                                     "ui_mode": "lab" if language == "en" else "standard"},
            "/api/lab/learning/display-profiles": {"items": [{"name": "Office profile",
                "fields": ["title", "clock"], "field_order": ["title", "clock", "station", "artist", "other"]}]},
            "/api/devices": radios,
            "/api/stations": stations,
            "/api/presets/REMOTE-A": presets,
            "/api/devices/REMOTE-A/remote-state": now,
            "/api/multiroom/preview": preview,
            "/api/multiroom/remote-start": zone,
            "/api/devices/REMOTE-A/stations/1/play": {**receipt, "station_id": 1},
            "/api/devices/REMOTE-A/key": key_receipt,
        }
        assert path in response, f"Unexpected request (never sent): {request.method} {path}"
        route.fulfill(json=response[path])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": width, "height": height})
        page.route("**/*", handler)
        page.goto("http://127.0.0.1:8765/remote/REMOTE-A")
        expect(page.locator("#remote-volume-label")).to_have_text("23%")
        expect(page.locator("#remote-now")).to_have_text("Example Station")
        expect(page.locator("#remote-track")).to_have_text("Example Artist — Example Track")
        expect(page.locator("#remote-presets button")).to_have_text([
            "Example Station", '<img src=x onerror="window.BAD=true">', "Preset 3", "Preset 4", "Legacy Station", "Preset 6",
        ])
        expect(page.locator("#remote-presets img")).to_have_count(0)
        assert calls.count(("GET", "/api/stations", None)) == 1
        assert [path for _, path, _ in calls if path.startswith("/api/presets/")] == ["/api/presets/REMOTE-A"]
        expect(page.locator('[data-preset="1"]')).to_have_attribute("aria-current", "true")
        expect(page.locator('[data-key="PREV_TRACK"]')).to_be_disabled()
        expect(page.locator('[data-key="NEXT_TRACK"]')).to_be_enabled()
        expect(page.locator(".remote-progress")).to_contain_text("2:35 / 2:40 · 0:05")
        # Older responses omit the interval. A refresh should use the server's value.
        display_help = page.locator("#remote-display-help")
        expect(display_help).to_contain_text("mindestens 10 Sekunden" if language == "de" else "at least 10 seconds")
        display_preference["probe_interval_seconds"] = 15
        # Another tab changes the mapping and catalogue. Keep the listener's
        # station picker choice, not its index, and the reported active slot.
        page.locator("#remote-station").select_option("2")
        stations.insert(0, {"id": 42, "name": "New Jazz"})
        presets[1]["station_id"] = 42
        page.locator("#remote-refresh").click()
        expect(page.locator('[data-preset="1"]')).to_have_text("New Jazz")
        expect(display_help).to_contain_text("mindestens 15 Sekunden" if language == "de" else "at least 15 seconds")
        expect(page.locator('[data-preset="1"]')).to_have_attribute("aria-current", "true")
        expect(page.locator("#remote-station")).to_have_value("2")
        stations[:] = [stations[1]]
        now.update(selected_preset=None, transport={})
        page.locator("#remote-refresh").click()
        expect(page.locator('[data-preset="1"]')).to_have_text("Preset 1")
        expect(page.locator("#remote-station")).to_have_value("")
        presets[1]["station_id"] = 1
        expect(page.locator('[data-preset][aria-current]')).to_have_count(0)
        expect(page.locator("progress")).to_have_count(0)
        expect(page.locator('[data-key="NEXT_TRACK"]')).to_be_disabled()
        assert page.locator("html").get_attribute("lang") == language
        assert page.locator("#remote-details").get_attribute("open") is None
        expect(page.locator("#remote-output")).not_to_be_visible()
        expect(page.locator("#remote-safe-start-field")).not_to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.evaluate("window.BAD") is None
        expect(page.locator("#remote-display-clock")).to_be_enabled()
        expect(page.locator("#remote-display-clock")).to_be_checked()
        assert not [call for call in calls if call[0] in {"POST", "PUT"}]
        expect(page.locator("#remote-display-artist")).not_to_be_checked()
        expect(page.locator("#remote-display-title")).not_to_be_checked()
        expect(page.locator("#remote-display-other")).not_to_be_checked()
        page.locator("#remote-display-artist").check()
        page.locator("#remote-display-title").check()
        page.locator("#remote-display-other").check()
        for _ in range(3):
            page.locator('[data-field="clock"][data-move="up"]').click()
        assert not [call for call in calls if call[0] in {"POST", "PUT"}], "editing is only a draft"
        expect(page.locator("#remote-display-preview")).to_have_text(
            "20:15 — Beispielsender — Beispielinterpret — Beispieltitel — Senderhinweis" if language == "de" else
            "20:15 — Example Station — Example Artist — Example Song — Station information")
        expected_order = ["clock", "station", "artist", "title", "other"]
        page.locator("#remote-display-save").click()
        expect(page.locator("#remote-display-station")).to_be_enabled()
        expect(page.locator("#remote-display-save")).to_be_disabled()
        assert display_preference["mode"] == "CUSTOM"
        assert display_preference["fields"] == display_preference["field_order"] == expected_order
        assert calls[-1][:2] == ("GET", "/api/devices/REMOTE-A/metadata/display")
        # Persist/reload the actual browser view: no implicit writes.
        writes_before = len([call for call in calls if call[0] in {"POST", "PUT"}])
        page.reload()
        expect(page.locator("#remote-display-clock")).to_be_enabled()
        assert page.locator(".remote-display-row").first.get_attribute("data-field") == "clock"
        assert len([call for call in calls if call[0] in {"POST", "PUT"}]) == writes_before
        # Exercise all32 field combinations with real controls on one mobile
        # viewport; every save is a single preference PUT followed by GET.
        if language == "de" and width == 390:
            for mask in range(32):
                for index, field in enumerate(field_order):
                    page.locator(f"#remote-display-{field}").set_checked(bool(mask & (1 << index)))
                if page.locator("#remote-display-save").is_enabled():
                    page.locator("#remote-display-save").click()
                    expect(page.locator("#remote-display-station")).to_be_enabled()
                    expect(page.locator("#remote-display-save")).to_be_disabled()
                expected_fields = [field for field in expected_order if mask & (1 << field_order.index(field))]
                assert display_preference["fields"] == expected_fields
                assert display_preference["field_order"] == expected_order
            # Disabled fields retain their position in the next layout.
            page.locator("#remote-display-clock").uncheck()
            page.locator('[data-field="clock"][data-move="down"]').click()
            page.locator("#remote-display-save").click()
            expect(page.locator("#remote-display-station")).to_be_enabled()
            expect(page.locator("#remote-display-save")).to_be_disabled()
            assert "clock" not in display_preference["fields"]
            assert display_preference["field_order"][1] == "clock"
        expect(page.locator("#remote-reconnect")).not_to_be_checked()
        page.locator("#remote-reconnect").check()
        expect(page.locator("#remote-reconnect")).to_be_enabled()
        expect(page.locator("#remote-reconnect")).to_be_checked()
        assert [call for call in calls if call[0] == "PUT"][-1][2] == {"enabled": True}
        assert calls[-1][:2] == ("GET", "/api/devices/REMOTE-A/live-reconnect")
        page.locator("#remote-play-station").click()
        expect(page.locator("#remote-play-station")).to_be_enabled()
        playback = [call for call in calls if call[1].endswith("/play")]
        assert playback[-1][2] == {"dry_run": False}
        page.locator("#remote-safe-start-enabled").check()
        expect(page.locator("#remote-safe-start-field")).to_be_visible()
        page.locator("button[data-preset='1']").click()
        expect(page.locator("button[data-preset='1']")).to_be_enabled()
        assert [call for call in calls if call[1].endswith("/key")][-1][2] == {"key": "PRESET_1", "safe_volume": 1}
        expect(page.locator("#remote-volume-label")).to_have_text("1%")
        page.locator('[data-key="POWER"]').click()
        expect(page.locator('[data-key="POWER"]')).to_be_enabled()
        assert [call for call in calls if call[1].endswith("/key")][-1][2] == {"key": "POWER", "safe_volume": 1, "confirmation": "YES"}
        page.locator("#remote-multiroom-open").click()
        expect(page.locator("#remote-multiroom")).to_be_visible()
        expect(page.locator("#remote-master")).to_contain_text("Main Radio")
        assert page.locator("#remote-members input").count() == 1
        page.locator("#remote-members input").check()
        page.on("dialog", lambda dialog: dialog.accept())
        page.locator("#remote-multiroom-start").click()
        expect(page.locator("#remote-message")).to_contain_text("Gruppe nicht gestartet" if language == "de" else "Group not started")
        assert not [call for call in calls if call[1] in {"/api/multiroom/preview", "/api/multiroom/remote-start"}]
        # A user may choose ordinary no-volume-writes grouping, but its firmware
        # warning must not be confused with the explicit safe-start contract.
        page.locator("#remote-safe-start-enabled").uncheck()
        if width == 430:
            # A ceiling set while the preview is waiting must take effect
            # before any group write (a group cannot promise this ceiling).
            delayed_preview.append(True)
            with page.expect_request("**/multiroom/preview"):
                page.locator("#remote-multiroom-start").click()
            ceiling = page.locator("#remote-safe-start-field-ceiling")
            ceiling.select_option("1")
            delayed_preview.pop().fulfill(json=preview)
            delayed_preview.clear()
            expect(page.locator("#remote-multiroom-start")).to_be_enabled()
            assert not [call for call in calls if call[1] == "/api/multiroom/remote-start"]
            expect(page.locator("#remote-message")).to_contain_text("Group not started")
            ceiling.select_option("")
        if width == 1920:
            preview["members"] = ["UNEXPECTED"]
            page.locator("#remote-multiroom-start").click()
            expect(page.locator("#remote-message")).to_contain_text("fehlgeschlagen")
            assert not [call for call in calls if call[1] == "/api/multiroom/remote-start"]
            preview["members"] = ["REMOTE-B"]
            # A partial readback cannot leave the old slider enabled.
            zone["verification"][1]["ok"] = False
            page.locator("#remote-multiroom-start").click()
            expect(page.locator("#remote-message")).to_contain_text("nicht von allen")
            expect(page.locator("#remote-volume")).to_be_disabled()
            expect(page.locator("#remote-multiroom-start")).to_be_disabled()
            zone["verification"][1]["ok"] = True
            page.locator("#remote-refresh").click()
            expect(page.locator("#remote-volume")).to_be_enabled()
            # The master was adjusted by firmware, never by a volume write.
            zone["verification"][0]["volume"] = 17
            zone["volume_observations"][0]["after"] = 17
            zone["volume_warnings"].append({"device_id": "REMOTE-A"})
        page.locator("#remote-multiroom-start").click()
        if width == 1920:
            expect(page.locator("#remote-message")).to_contain_text("Firmware")
            expect(page.locator("#remote-volume-label")).to_have_text("17%")
        else:
            expect(page.locator("#remote-message")).to_contain_text("bestätigt" if language == "de" else "confirmed")
        expect(page.locator("#remote-volume-readback")).to_be_visible()
        expect(page.locator("#remote-volume-readback")).to_contain_text("Other Radio: 8% → 8%")
        group = [call for call in calls if call[1] == "/api/multiroom/remote-start"][-1][2]
        assert group == {"master_device_id": "REMOTE-A", "member_device_ids": ["REMOTE-B"], "preserve_volumes": True, "set_start_volumes": False}
        assert not any(call[1].endswith("/volume") or "discovery" in call[1] or "scan" in call[1] for call in calls)
        assert not any("PROTECTED" in call[1] or "OFFLINE" in call[1] for call in calls)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(tmp_path / f"remote-{language}-{width}.png"), full_page=True)
        page.locator("#remote-details summary").click()
        expect(page.locator("#remote-output")).to_be_visible()
        if language == "en":
            profile_panel = page.locator("#remote-display-profiles")
            profile_panel.locator("summary").click()
            assert not [call for call in calls if call[1] == "/api/lab/learning/display-profiles"]
            page.locator("#remote-profile-load").click()
            expect(page.locator("#remote-profile-select")).to_contain_text("Office profile")
            writes_before = len([call for call in calls if call[0] in {"POST", "PUT"}])
            page.locator("#remote-profile-copy").click()
            expect(page.locator("#remote-display-save")).to_be_focused()
            expect(page.locator("#remote-display-station")).not_to_be_checked()
            expect(page.locator("#remote-message")).to_contain_text("editor only")
            assert len([call for call in calls if call[0] in {"POST", "PUT"}]) == writes_before
            page.locator("#remote-display-save").click()
            expect(page.locator("#remote-display-station")).to_be_enabled()
            expect(page.locator("#remote-display-save")).to_be_disabled()
            assert display_preference["fields"] == ["title", "clock"]
            assert calls[-1][:2] == ("GET", "/api/devices/REMOTE-A/metadata/display")
        else:
            expect(page.locator("#remote-display-profiles")).to_have_count(0)
        browser.close()
