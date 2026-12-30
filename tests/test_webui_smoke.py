from html.parser import HTMLParser
from uuid import uuid4

from fastapi.testclient import TestClient

from basswiesn.app.main import create_web_app
from basswiesn.app.services import setup_inspection


class ControlParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.buttons = []
        self.inputs = []
        self.selects = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "form":
            self.forms.append(data)
        elif tag == "button":
            self.buttons.append(data)
        elif tag == "input":
            self.inputs.append(data)
        elif tag == "select":
            self.selects.append(data)


def _controls():
    with TestClient(create_web_app()) as client:
        html = client.get("/").text
    parser = ControlParser()
    parser.feed(html)
    return html, parser


def _remote_controls():
    with TestClient(create_web_app()) as client:
        html = client.get("/remote/REMOTE-UI-SMOKE").text
    parser = ControlParser()
    parser.feed(html)
    return html, parser


def test_webui_controls_are_present_and_wired_to_javascript():
    html, parser = _controls()
    js = open("basswiesn/app/static/app.js", encoding="utf-8").read()
    # Only follow imports reachable from this entry point.
    entry = js
    for module in (
        "setup-controller", "schedule-panel", "station-start", "station-catalogue",
        "preset-panel", "preset-actions", "device-targets", "device-directory",
        "factory-reset", "multiroom-controller",
    ):
        assert f'import("./js/{module}.mjs")' in entry
        js += "\n" + open(f"basswiesn/app/static/js/{module}.mjs", encoding="utf-8").read()
    setup = open("basswiesn/app/static/js/setup-controller.mjs", encoding="utf-8").read()
    for module in ("setup-selection", "setup-job-view", "setup-job-monitor"):
        assert f'from "./{module}.mjs"' in setup
        js += "\n" + open(f"basswiesn/app/static/js/{module}.mjs", encoding="utf-8").read()
    # The settings controller is a real imported module, not a dead file that
    # happens to mention IDs. Delayed initialization and listeners additionally
    # run in Chromium/WebKit in test_settings_browser_safety.py.
    assert 'import("./js/device-settings.js")' in js
    settings_js = open("basswiesn/app/static/js/device-settings.js", encoding="utf-8").read()
    assert 'form.addEventListener("submit", submit)' in settings_js
    assert 'import("./js/manual-radio.js")' in js
    manual_js = open("basswiesn/app/static/js/manual-radio.js", encoding="utf-8").read()
    assert '<script type="module" src="/static/js/station-playlist.js?v=' in html
    playlist_js = open("basswiesn/app/static/js/station-playlist.js", encoding="utf-8").read()
    assert 'apply.addEventListener("click"' in playlist_js
    assert '<script type="module" src="/static/js/radio-problems.mjs?v=' in html
    problems_js = open("basswiesn/app/static/js/radio-problems.mjs", encoding="utf-8").read()
    assert 'refresh.addEventListener("click", load)' in problems_js
    assert 'import("./js/main-remote.mjs")' in js
    remote_js = open("basswiesn/app/static/js/main-remote.mjs", encoding="utf-8").read()
    assert 'import("./js/battery-patch-view.mjs")' in js
    battery_js = open("basswiesn/app/static/js/battery-patch-view.mjs", encoding="utf-8").read()
    assert 'import("./js/radio-health-panel.mjs")' in js
    health_js = open("basswiesn/app/static/js/radio-health-panel.mjs", encoding="utf-8").read()
    wired_js = "\n".join((js, settings_js, manual_js, playlist_js, problems_js, remote_js, battery_js, health_js))

    assert len(parser.forms) >= 40
    assert len(parser.buttons) >= 110
    # Preview-only switches were deliberately removed from the end-user UI.
    assert len(parser.inputs) >= 100
    assert len(parser.selects) >= 60

    missing_forms = [item["id"] for item in parser.forms if item.get("id") and item["id"] not in wired_js]
    assert missing_forms == []

    allowed_data_buttons = {"data-view", "data-open", "data-view-jump", "data-lab", "data-wizard-action", "data-route-action", "data-setting", "data-power-action", "data-recovery-action", "data-display-action"}
    missing_buttons = []
    for item in parser.buttons:
        button_id = item.get("id")
        data_keys = {key for key in item if key.startswith("data-")}
        if button_id and button_id not in wired_js and not data_keys.intersection(allowed_data_buttons):
            missing_buttons.append(button_id)
    assert missing_buttons == []

    for expected in ["download-radio-presets", "station-play-form", "device-info-form", "native-station-search-form", "zone-status-form", "device-live-comparison"]:
        assert expected in html

    assert '/static/js/api.js' in html
    assert '/static/js/ui-errors.js' in html
    assert "setFormBusy(formElement" in js
    assert "showApiError(error" in js
    assert 'import("./js/dashboard-health-view.mjs")' in js
    view = open("basswiesn/app/static/js/dashboard-health-view.mjs", encoding="utf-8").read()
    assert 'import { createDashboardHealth } from "./dashboard-health.mjs"' in view
    monitor = open("basswiesn/app/static/js/dashboard-health.mjs", encoding="utf-8").read()
    assert "http://127.0.0.1:${cloudPort}" not in js + view + monitor
    assert "http://127.0.0.1:${debugPort}" not in js + view + monitor
    assert "server.cloud_base_url || shell.dataset.cloudBaseUrl" in view
    assert "server.debug_base_url || shell.dataset.debugBaseUrl" in view
    assert "`${urls.cloud}/about`" in monitor
    assert "`${urls.debug}/`" in monitor
    assert '"rollback_failed"' in js
    # Startup must use the stored inventory. The optional live request is
    # exercised separately from passive reads in test_scoped_refresh_browser.
    assert 'import("./js/overview-reader.mjs")' in js
    overview = open("basswiesn/app/static/js/overview-reader.mjs", encoding="utf-8").read()
    assert 'async function loadAll({ live = false } = {})' in js
    startup = entry.split("async function loadAll(", 1)[1].split("\n}", 1)[0]
    core = startup.split("await Promise.all([", 1)[1].split("]);", 1)[0]
    assert "updateDeviceState(devices, live)" in core
    assert "updateStations(stations)" in core
    assert "updateTelemetry(" not in core
    assert 'live ? "/api/devices?live=true" : "/api/devices"' in overview
    assert 'state.devices = devices ?? []' in js
    assert 'getJson("/api/setup/jobs/latest")' not in js
    assert 'reportServiceStatus("cloud"' in monitor
    assert 'reportServiceStatus("debug"' in monitor
    assert 'const noStore = { cache: "no-store", signal };' in monitor
    assert "await refreshServiceStatus()" in js
    assert "30_000" in js
    # SSH remains available for explicitly marked expert/LAB tools, but it is
    # no longer a prerequisite of the normal Setup Rebuild assistant.
    assert html.count('class="requires-ssh"') >= 3
    setup_assistant = html.split('id="setup-rebuild-assistant"', 1)[1].split('id="setup-network-reset"', 1)[0]
    assert 'class="requires-ssh"' not in setup_assistant
    assert ".requires-ssh" in open("basswiesn/app/static/app.css", encoding="utf-8").read()
    assert 'id="setup-rebuild-preview"' in setup_assistant
    assert 'id="setup-apply-dry-run"' not in html
    assert '<button class="nav-button" data-view="schedules" data-easy>Wecker Timer</button>' in html
    assert '<section class="view" id="view-schedules">' in html
    assert 'name="stop_action"' in html
    assert 'id="schedule-days-select"' in html
    assert 'id="schedule-weekday-picker"' in html
    assert html.count('name="weekday"') == 7
    assert html.count('name="weekday" value=') == 7
    assert html.count('name="weekday" value="mon" disabled') == 1
    assert 'import("./js/schedule-panel.mjs")' in js
    schedule = open("basswiesn/app/static/js/schedule-panel.mjs", encoding="utf-8").read()
    assert "function updateScheduleWeekdayControls()" in schedule
    assert 'input.disabled = !custom' in schedule
    assert "Diese Funktion ist noch nicht releasefähig" not in html
    # The normal UI must not advertise USB/reset-era setup workarounds.
    assert "SSH-Zugriff ohne USB-Stick klappt" not in html
    assert 'id="debug-summary"' in html
    assert "Browser-Link nicht erreichbar" in view
    assert 'debugSummary.textContent = debugOnline ? "Online" : uiCopy("Eingeschränkt", "Degraded")' in view
    assert '"Diagnose-Port prüfen"' in view
    assert 'setStatus("debug-state", Boolean(health.debug?.online), health.debug?.online ? "online" : "offline")' not in js + view
    assert 'dry_run: dryRun' in js
    assert 'import("./js/radio-discovery.mjs")' in js
    discovery = open("basswiesn/app/static/js/radio-discovery.mjs", encoding="utf-8").read()
    assert 'item.identity_verified === true' in discovery
    assert 'matches[0].device_id === item.device_id && matches[0].ip_address === item.ip_address' in discovery
    assert "maybeAutoScanRadios" not in js + discovery
    assert 'postJson("/api/devices/scan"' in js
    assert 'const radiosScanButton = document.getElementById("scan-radios-now")' in js
    assert 'radiosButton: radiosScanButton' in js
    assert 'node?.addEventListener("click", () => run(node))' in discovery
    assert 'data-service-link="cloud"' in html
    assert 'data-service-link="debug"' in html
    assert 'data-view="multiroom" data-capability' not in html
    assert 'if (element.closest(".topnav"))' in js
    assert 'nav-button[data-view="devices"]\')?.click()' not in js
    assert 'data-schedule-trigger' in schedule
    assert 'data-schedule-toggle' in schedule
    assert 'id="station-play-safe-volume"' in html
    assert 'name="safe_volume" type="number" min="0" max="5" placeholder="0–5"' in html
    assert 'if (!dryRun && safeVolume !== null) body.safe_volume = safeVolume' in js
    assert 'if (deviceId && device.value === deviceId) await playStation(created.id, true)' in js
    assert 'uiCopy("Lautstärke beibehalten.", "Keep current volume.")' in js
    assert 'id="ui-mode-switch"' in html
    assert 'id="key-safe-volume-enabled"' in html
    assert 'if (safeVolume !== null) payload.safe_volume = safeVolume' in js


def test_standalone_remote_controls_are_present_and_wired_to_remote_javascript():
    html, parser = _remote_controls()
    js = open("basswiesn/app/static/remote.js", encoding="utf-8").read()

    assert 'id="remote-play-station"' in html
    assert 'id="remote-station"' in html
    assert 'id="remote-volume"' in html
    assert "remote-play-station" in js
    assert "stations/${encodeURIComponent(stationId)}/play" in js
    assert 'id="remote-safe-start-enabled"' in html
    assert 'return requested === null ? {} : { safe_volume: requested }' in js
    assert 'safeVolumePayload(true)' in js
    assert 'await setVolume(volume.value || 5)' not in js
    assert 'data-key="VOLUME_DOWN"' in html
    assert 'data-key="VOLUME_UP"' in html
    assert "data-volume-step" not in html

    allowed_data_buttons = {"data-key"}
    missing_buttons = []
    for item in parser.buttons:
        button_id = item.get("id")
        data_keys = {key for key in item if key.startswith("data-")}
        if button_id and button_id not in js and not data_keys.intersection(allowed_data_buttons):
            missing_buttons.append(button_id)
    assert missing_buttons == []


def test_easy_mode_is_persisted_and_only_changes_ui_complexity():
    with TestClient(create_web_app()) as client:
        saved = client.post("/api/system/settings", json={"ui_mode": "easy"})
        current = client.get("/api/system/settings")

    assert saved.status_code == 200
    assert saved.json()["ui_mode"] == "easy"
    assert saved.json()["lab_mode"] == "false"
    assert current.json()["ui_mode"] == "easy"
    html, _parser = _controls()
    css = open("basswiesn/app/static/app.css", encoding="utf-8").read()
    js = open("basswiesn/app/static/app.js", encoding="utf-8").read()
    assert 'data-view="setup" data-normal data-easy' in html
    assert '.easy-mode .topnav > :not([data-easy])' in css
    assert 'data-view="dashboard" data-easy' in html
    assert 'new Set(["dashboard", "setup", "devices", "controls", "presets", "multiroom", "schedules", "device-settings", "radio-problems", "about"])' in js


def test_diagnostics_service_health_reports_internal_online(monkeypatch):
    async def fake_status(name, url):
        return {"service": name, "online": True, "status_code": 200, "url": url}

    from basswiesn.app.routers import system_api
    monkeypatch.setattr(system_api, "_http_service_status", fake_status)
    with TestClient(create_web_app()) as client:
        response = client.get("/api/system/service-health")

    assert response.status_code == 200
    body = response.json()
    assert body["debug"]["online"] is True
    assert body["debug"]["internal_url"].endswith("/live")
    assert body["cloud"]["internal_url"].endswith("/live")
    assert body["debug"]["browser_url"].endswith("/")
    assert body["status"] == "green"


def test_diagnostics_ui_uses_degraded_instead_of_offline_for_debug():
    html, _parser = _controls()
    js = open("basswiesn/app/static/js/dashboard-health-view.mjs", encoding="utf-8").read()
    assert 'id="debug-summary"' in html
    assert "Nicht erreichbar" not in js
    assert "Diagnose-Port prüfen" in js
    assert "Browser-Link eingeschränkt" in js


def test_lan_webgui_origin_is_allowed_for_cross_port_service_checks():
    with TestClient(create_web_app()) as client:
        response = client.options(
            "/api/health",
            headers={
                "Origin": "http://192.168.50.20:1328",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://192.168.50.20:1328"


def test_webui_task_smoke_simulates_all_major_forms_without_hardware(monkeypatch):
    monkeypatch.setattr(setup_inspection, "_tcp_port_open", lambda *_args, **_kwargs: (False, "mock offline"))
    async def fake_apply_prepared(device, prepared, db, **_kwargs):
        # This smoke test exercises form/API composition only. The actual
        # identity, write, readback and commit service has separate fault tests.
        from basswiesn.app.models import Preset
        from basswiesn.app.services.preset_contract import PresetSyncResult, preset_summaries_from_xml

        rows = []
        for button, intent in prepared.items():
            row = preset_summaries_from_xml(
                f'<presets><preset id="{button}">{intent["content_item_xml"]}</preset></presets>'
            )[0]
            db.add(Preset(device_id=device.device_id, button=button, station_id=intent["station_id"],
                source=row["source"], source_account=row["source_account"], location=row["location"],
                content_item_xml=row["content_item_xml"]))
            rows.append(row)
        db.commit()
        return PresetSyncResult(rows, {"overall_status": "verified", "test_double": True})

    monkeypatch.setattr(
        "basswiesn.app.routers.stations_presets._apply_prepared",
        fake_apply_prepared,
    )
    suffix = uuid4().hex[:8]
    device_a = f"UITESTA{suffix}"
    device_b = f"UITESTB{suffix}"
    station_name = f"UI Test Station {suffix}"

    with TestClient(create_web_app()) as client:
        def post(path, payload, expected=200):
            response = client.post(path, json=payload)
            assert response.status_code == expected, f"{path}: {response.status_code} {response.text}"
            return response.json()

        def get(path, expected=200):
            response = client.get(path)
            assert response.status_code == expected, f"{path}: {response.status_code} {response.text}"
            return response.json()

        # Dashboard/catalog/navigation data loads.
        for path in [
            "/api/health", "/api/devices", "/api/stations", "/api/languages", "/api/keys",
            "/api/display/metadata-modes", "/api/telnet/commands", "/api/media-library/capabilities",
            "/api/services/catalog", "/api/stereo-pairing/research", "/api/media-types",
            "/api/system/settings", "/api/media-playlists", "/api/reference-setups",
            "/api/play-history", "/api/stats/playback", "/api/schedules", "/api/telemetry",
            "/api/telemetry/summary", "/api/settings/catalog", "/api/devices/live-comparison",
        ]:
            get(path)

        # Devices and setup plans.
        post("/api/devices", {"device_id": device_a, "name": "UI Wohnzimmer", "ip_address": "127.0.0.1", "model": "SoundTouch Test"})
        post("/api/devices", {"device_id": device_b, "name": "UI Kueche", "ip_address": "127.0.0.2", "model": "SoundTouch Test"})
        post("/api/system/settings", {"lan_host": "192.168.50.77"})
        post(f"/api/devices/{device_a}/rename", {"name": "UI Wohnzimmer Neu", "dry_run": True})
        get(f"/api/setup/plans/{device_a}")
        post(f"/api/setup/plans/{device_a}", {"name": "UI Setup", "steps": [{"key": "verify"}]})
        post("/api/devices/scan", {"cidr": "127.0.0.1/32", "timeout": 0.05, "limit": 1, "save": False})
        get("/api/setup/wizard/server-info")

        # Device settings, diagnostics and controls.
        get(f"/api/devices/{device_a}/settings")
        for setting, value in [
            ("volume", 30), ("bass", -3), ("clockDisplay", "true"), ("language", "en"),
            ("systemtimeout", 20), ("powersaving", "true"), ("rebroadcastlatencymode", "SYNC_TO_ZONE"),
        ]:
            post(f"/api/devices/{device_a}/settings/{setting}", {"value": value, "dry_run": True})
        post(f"/api/devices/{device_a}/settings/clockConfig", {"value": {"timezoneInfo": "Europe/Berlin", "timeFormat": "TIME_FORMAT_24HOUR_ID", "userOffsetMinute": 0, "brightnessLevel": 7}, "dry_run": True})
        post(f"/api/devices/{device_a}/bass-capabilities", {"dry_run": True})
        post(f"/api/devices/{device_a}/sources/name-plan", {"source": "AUX", "name": "Plattenspieler"})
        post(f"/api/devices/{device_a}/probe-info", {"dry_run": True})
        get(f"/api/devices/{device_a}/host-config")
        key_plan = post(f"/api/devices/{device_a}/key", {"key": "PLAY", "dry_run": True})
        assert key_plan["sequence"] == [
            '<key state="press" sender="Gabbo">PLAY</key>',
            '<key state="release" sender="Gabbo">PLAY</key>',
        ]
        post(f"/api/devices/{device_a}/telnet/plan", {"command_key": "get_current_config"})

        # Stations, native station API and playback dry-run.
        station = post("/api/stations", {"name": station_name, "stream_url": f"http://example.test/{suffix}.mp3", "image_url": ""})
        station_id = station["id"]
        duplicate = post("/api/stations", {"name": station_name, "stream_url": f"http://example.test/{suffix}.mp3", "image_url": ""})
        assert duplicate["id"] == station_id
        assert duplicate["created"] is False
        post(f"/api/devices/{device_a}/stations/{station_id}/play", {"dry_run": True})
        post(f"/api/devices/{device_a}/station/search-native", {"source": "TUNEIN", "query": "Jazz", "dry_run": True})
        post(f"/api/devices/{device_a}/station/add-native", {"source": "TUNEIN", "token": "station123", "name": "Jazz FM", "dry_run": True})

        # Display.
        post(f"/api/devices/{device_a}/display/settings", {"mode": "station_clock_wifi"})
        post(f"/api/devices/{device_a}/display/metadata-preview", {"mode": "station_clock_wifi", "station_id": station_id, "probe": False})
        post(f"/api/devices/{device_a}/display/direct-select", {"mode": "station_clock_wifi", "station_id": station_id, "probe": False, "dry_run": True})
        post(f"/api/devices/{device_a}/display-recovery/plan", {"mode": "pixel_wash", "minutes": 1})

        # Presets and profiles.
        get(f"/api/presets/{device_a}")
        get(f"/api/presets/{device_a}/status")
        post(f"/api/presets/{device_a}/1", {"station_id": station_id, "dry_run": True})
        post(f"/api/presets/{device_a}/1", {"station_id": station_id, "dry_run": False, "memory_checked": True})
        post(f"/api/devices/{device_a}/presets/download", {"dry_run": True})
        post("/api/presets/clone", {"source_device_id": device_a, "target_device_id": device_b})
        profile = post("/api/preset-profiles", {"name": f"UI Profile {suffix}", "description": "smoke", "slots": [{"button": 1, "station_id": station_id}]})
        get("/api/preset-profiles")
        post(f"/api/preset-profiles/{profile['id']}/apply/{device_a}", {"dry_run": True})

        # Multiroom and schedules.
        post("/api/multiroom/preview", {"master_device_id": device_a, "member_device_ids": [device_b]})
        post("/api/multiroom/set", {"master_device_id": device_a, "member_device_ids": [device_b], "dry_run": True})
        post("/api/multiroom/clear", {"master_device_id": device_a, "dry_run": True})
        post(f"/api/devices/{device_a}/zone/status", {"dry_run": True})
        scenario = post("/api/multiroom/scenarios", {"name": f"UI Scenario {suffix}", "master_device_id": device_a, "member_device_ids": [device_b], "station_id": station_id, "volume": 25})
        get("/api/multiroom/scenarios")
        post(f"/api/multiroom/scenarios/{scenario['id']}/preview", {})
        post("/api/schedules", {"name": f"UI Schedule {suffix}", "start_time": "07:00", "end_time": "08:00", "days": "daily", "device_ids": [device_a], "station_id": station_id, "volume": 20, "dry_run": True})

        # Media, backup/reference and telemetry/lab plans.
        post("/api/media-playlists", {"name": f"UI Media {suffix}", "source_type": "HTTP_PLAYLIST", "uri": "http://example.test/list.m3u", "notes": "smoke"})
        post(f"/api/devices/{device_a}/media/list-servers", {"dry_run": True})
        get(f"/api/devices/{device_a}/battery/patch-plan")
        post(f"/api/devices/{device_a}/backup/plan", {"include_usb": False})
        reference = post(f"/api/reference-setups/from-device/{device_a}", {"name": f"UI Reference {suffix}", "notes": "smoke"})
        post(f"/api/reference-setups/{reference['id']}/apply/{device_b}", {"dry_run": True})
        post("/api/system/settings", {"web_language": "en", "default_timezone": "Europe/Berlin", "device_language_default": "en", "display_metadata_mode": "station_clock_wifi"})
        post("/api/telemetry", {"device_id": device_a, "event_type": "ui-smoke", "endpoint": "software", "payload": "ok"})
        post(f"/api/devices/{device_a}/telemetry/probe", {"endpoint": "/info", "dry_run": True})
        get(f"/api/devices/{device_a}/radio-log/sources")
        post(f"/api/devices/{device_a}/radio-log/capture", {"dry_run": True, "include_cli": True, "reason": "ui-smoke"})
        post(f"/api/devices/{device_a}/ssh-log/capture", {"dry_run": True, "reason": "ui-smoke", "username": "root"})
        post(f"/api/devices/{device_a}/setup/live-test", {"dry_run": True, "host": "192.0.2.1", "station_id": station_id})
        post(f"/api/devices/{device_a}/power/standby", {"dry_run": True})
        post(f"/api/devices/{device_a}/power/low_power_standby", {"dry_run": True})
        post(f"/api/devices/{device_a}/recovery/factory_default", {"dry_run": True, "confirmation": "YES"}, expected=410)
        post(f"/api/devices/{device_a}/recovery/factory_reset_fix_plan", {"dry_run": True}, expected=410)
        post(f"/api/devices/{device_a}/recovery/persistent_ssh", {"dry_run": True})
        post(f"/api/devices/{device_a}/recovery/nuclear_reset_plan", {"dry_run": True, "confirmation": "YES"}, expected=410)
import pytest as _pytest_marker
pytestmark = _pytest_marker.mark.integration
