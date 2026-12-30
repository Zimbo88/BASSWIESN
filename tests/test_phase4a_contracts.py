from collections import Counter
from copy import deepcopy
from pathlib import Path
from typing import Any
import ast
import json

import pytest

from tools.generate_phase4a_contracts import (
    TestReferences as References,
    build_api_inventory,
    build_config_inventory,
    build_device_inventory,
    check_preview_delegation,
    check_zone_delegation,
)


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[1]


def test_static_reference_is_not_a_substring_or_an_unrelated_http_method():
    refs = References()
    refs.add("unrelated.py", 'start = 1\nstatus = "start"\napi.get("/api/radio-reboots/start")')
    refs.add("reboots.py", 'api.post("/api/radio-reboots/start?confirmed=true")')
    refs.add("other.py", 'api.post("/api/radio-reboots/start-over")')
    refs.add("room.py", 'client.request("GET", f"/api/rooms/{room}/history")')
    refs.add("direct.py", "from basswiesn.app.routers.reboots import start as go\ngo()")
    reboot = {"handler":"start", "module":"basswiesn.app.routers.reboots", "path":"/api/radio-reboots/start"}
    assert refs.for_route(reboot, "POST") == {"direct.py", "reboots.py"}
    history = {"handler":"history", "module":"basswiesn.app.routers.rooms", "path":"/api/rooms/{id}/history"}
    assert refs.for_route(history, "GET") == {"room.py"}
    assert not refs.for_route(history, "POST")


# The source tree is fixed for these contract assertions. Share only the
# static scan; each test owns its nested route/entry data. The generated
# files check below deliberately rebuilds all inventories independently.
@pytest.fixture(scope="module")
def _api_snapshot() -> dict[str, Any]:
    return build_api_inventory(ROOT)


@pytest.fixture
def api_inventory(_api_snapshot: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(_api_snapshot)


@pytest.fixture(scope="module")
def _device_snapshot() -> dict[str, Any]:
    return build_device_inventory(ROOT)


@pytest.fixture
def device_inventory(_device_snapshot: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(_device_snapshot)


def test_local_policy_and_interaction_contracts_survive_repository_delegation(api_inventory):
    rows = [r for r in api_inventory["routes"] if r["handler"] in {
        "system_settings", "save_system_settings", "list_device_interactions",
    }]
    assert len(rows) == 6
    for row in rows:
        assert row["device_policy_required"]
        assert not row["hardware_contact_possible"] and not row["provider_contact_possible"]
        assert row["database_change_possible"] == (row["method"] == "POST")
        if row["method"] == "POST":
            assert 400 in row["expected_status_codes"]


def test_api_matrix_covers_mounted_applications_and_known_duplicate(api_inventory):
    applications = set(api_inventory["applications"])
    assert applications == {"webgui", "cloud", "diagnostics", "https-webgui"}
    routes = api_inventory["routes"]
    assert len(routes) > 500
    assert any(route["path"] == "/{path:path}" and route["application"] == "cloud" for route in routes)
    assert any(route["path"] == "/api/health" and route["application"] == "webgui" for route in routes)
    assert any(route["path"] == "/api/health" and route["application"] == "https-webgui" for route in routes)
    ap2 = [route for route in routes if route["path"] == "/api/airplay-bridge/status"]
    assert {route["application"] for route in ap2} == {"webgui", "https-webgui"}
    assert all(route["method"] == "GET" and not route["hardware_contact_possible"]
               and not route["database_change_possible"] for route in ap2)
    assert {r["application"] for r in routes if r["path"] == "/api/dlna/servers"} == {"webgui", "https-webgui"}
    assert {r["application"] for r in routes if r["path"] == "/dlna/audio/{server_id}/{token}"} == {"cloud"}
    assert not any(r["path"].startswith("/api/dlna/dlna/") for r in routes)
    areas = ("tools/", "routines/", "scenes/", "diary", "buttons", "weather", "reception")
    tools = [r for r in routes if r["path"].startswith(tuple("/api/lab/" + area for area in areas))]
    assert len(tools) == 34
    for r in tools:
        assert r["application"] in {"webgui", "https-webgui"}
        live = r["handler"] in {"change_routine", "observe_room", "apply"}
        assert r["hardware_contact_possible"] == live
        assert r["provider_contact_possible"] == (r["handler"] == "change_routine")
        if live:
            assert r["method"] == "POST" and r["device_policy_required"]
        assert r["required_mode_access"] == "ADMIN_SESSION" and not r["automation_token_scope"]
        assert r["database_change_possible"] == (r["method"] == "POST" and r["handler"] not in {"diary", "read"})
        assert {409, 422} <= set(r["expected_status_codes"])
    workbench = [r for r in routes if r["path"].startswith("/api/lab/workbench/")]
    assert len(workbench) == 24  # twelve endpoints, mounted for HTTP and HTTPS
    assert {r["application"] for r in workbench} == {"webgui", "https-webgui"}
    assert all(r["hardware_contact_possible"] == (r["handler"] == "replay") for r in workbench)
    assert all(409 in r["expected_status_codes"] for r in workbench)
    media = [r for r in routes if r["path"].startswith("/api/lab/native-media/")]
    assert len(media) == 10 and {r["handler"] for r in media} == {
        "catalog", "library", "favorite", "browse_library", "album_command",
    }
    for r in media:
        live = r["handler"] in {"browse_library", "album_command"}
        assert r["hardware_contact_possible"] == live and not r["provider_contact_possible"]
        assert r["device_policy_required"] == live
        assert r["required_mode_access"] == "ADMIN_SESSION" and not r["automation_token_scope"]
        assert r["database_change_possible"] == (live or r["handler"] == "favorite")
        assert {409, 422} <= set(r["expected_status_codes"])

    pilots = [r for r in routes if r["path"].startswith(("/api/lab/stereo/", "/api/lab/announcements/"))]
    assert len(pilots) == 8
    for r in pilots:
        assert r["application"] in {"webgui", "https-webgui"} and r["method"] == "POST"
        assert r["required_mode_access"] == "ADMIN_SESSION" and not r["automation_token_scope"]
        assert r["hardware_contact_possible"] and r["database_change_possible"] and r["device_policy_required"]
    streams = [r for r in routes if r["handler"] in {"deliver_channel", "deliver_notice"}]
    assert len(streams) == 2
    for r in streams:
        assert r["application"] == "cloud" and r["method"] == "GET"
        assert not r["hardware_contact_possible"] and not r["database_change_possible"]
        assert r["device_policy_required"] and r["required_mode_access"] == "DEVICE_BOUND_STREAM"

    history = [r for r in routes if r["path"].startswith("/api/play-history")]
    assert history
    for row in history:
        assert not row["hardware_contact_possible"]
        assert row["database_change_possible"] == (row["path"] == "/api/play-history/event")
        assert row["required_mode_access"] == "ADMIN_SESSION"
    latency = [row for row in routes if row["path"] == "/api/multiroom/latency"]
    assert len(latency) == 2
    assert all(row["hardware_contact_possible"] and row["database_change_possible"]
               and row["device_policy_required"] for row in latency)

    for application in applications:
        rows = [route for route in routes if route["application"] == application]
        duplicates = Counter((route["path"], route["method"]) for route in rows)
        for key, count in duplicates.items():
            if count > 1:
                assert all(route["documented_duplicate_reason"] for route in rows if (route["path"], route["method"]) == key)

    checks = {"/api/lab/learning/media-check", "/api/lab/learning/window-check"}
    records = [row for row in routes if row["path"] in checks]
    assert {(row["path"], row["application"]) for row in records} == {
        (path, app) for path in checks for app in ("webgui", "https-webgui")
    }
    for row in records:
        assert row["method"] == "POST" and row["required_mode_access"] == "ADMIN_SESSION"
        assert not row["hardware_contact_possible"] and not row["provider_contact_possible"]
        assert not row["database_change_possible"] and not row["automation_token_scope"]
        assert {409, 422, 503} <= set(row["expected_status_codes"])

    previews = [row for row in routes if row["path"] == "/api/lab/workbench/room-transfer-preview"]
    assert {row["application"] for row in previews} == {"webgui", "https-webgui"}
    for row in previews:
        assert row["method"] == "POST" and row["required_mode_access"] == "ADMIN_SESSION"
        assert row["device_policy_required"] and not row["automation_token_scope"]
        assert not row["hardware_contact_possible"] and not row["provider_contact_possible"]
        assert not row["database_change_possible"]
        assert {403, 404, 409, 422} <= set(row["expected_status_codes"])


def test_network_reset_only_on_management_listeners(api_inventory):
    routes = [r for r in api_inventory["routes"] if r["path"].startswith("/api/setup/rebuild/network-reset/")]
    assert len(routes) == 4
    assert {r["handler"] for r in routes} == {"network_reset_preview", "network_reset_apply"}
    for row in routes:
        assert row["application"] in {"webgui", "https-webgui"}
        assert row["required_mode_access"] == "ADMIN_SESSION" and not row["automation_token_scope"]
        assert row["device_policy_required"] and row["hardware_contact_possible"]
        assert row["database_change_possible"] and row["method"] == "POST"
        assert {409, 422} <= set(row["expected_status_codes"])


def test_device_inventory_classifies_direct_clients_without_network_access(device_inventory):
    entries = device_inventory["entries"]
    assert entries
    assert device_inventory["summary"]["direct_soundtouch_entries"] > 0
    assert any(item["transport"] == "HTTP/XML" and item["direction"] == "WRITE" for item in entries)
    assert any(item["transport"] == "SSDP/UDP" for item in entries)
    echo, = [item for item in entries if item["transport"] == "ICMP echo"]
    assert echo["direction"] == "READ" and echo["device_policy_present_in_function"]
    assert not echo["hardware_effect_possible"]
    assert all(item["analysis_basis"].startswith("static") for item in entries)


def test_airplay_local_service_is_not_misclassified_as_transport_free_write(api_inventory):
    rows = [row for row in api_inventory['routes']
            if row['path'].startswith('/api/airplay-bridge/runtime/')]
    assert len(rows) == 6
    for row in rows:
        writing = row['method'] == 'POST'
        assert row['hardware_contact_possible'] == writing
        assert row['database_change_possible'] == writing
        assert row['device_policy_required'] == writing
        assert row['required_mode_access'] == 'ADMIN_SESSION'
        assert row['automation_token_scope'] is None
        if writing:
            assert {202, 400, 401, 403, 409} <= set(row['expected_status_codes'])


def test_preset_service_delegation_retains_trust_boundaries(api_inventory):
    rows = [row for row in api_inventory["routes"] if row["handler"] in {
        "delete_preset", "download_device_presets", "apply_preset_profile"}]
    assert len(rows) == 6
    for row in rows:
        assert row["hardware_contact_possible"] and row["database_change_possible"]
        assert row["device_policy_required"] and row["write_operation"]
        assert row["required_mode_access"] == "ADMIN_SESSION"


@pytest.mark.parametrize("application", ["webgui", "https-webgui"])
def test_setup_compatibility_distinguishes_probes_local_plans_and_retired_writes(api_inventory, application):
    routes = {r["handler"]: r for r in api_inventory["routes"]
              if r["application"] == application and r["module"] == "basswiesn.app.routers.setup"}
    network = {
        "start_setup_job", "setup_wizard_server_info", "setup_wizard_preflight", "setup_wizard_apply",
        "setup_cloud_route", "apply_setup_cloud_route", "verify_setup_cloud_route",
    }
    persisted = {"start_setup_job", "cancel_setup_job", "setup_wizard_preflight", "save_setup_plan"}
    assert {name for name, row in routes.items() if row["hardware_contact_possible"]} == network
    assert {name for name, row in routes.items() if row["device_policy_required"]} == network
    assert {name for name, row in routes.items() if row["database_change_possible"]} == persisted
    assert not any(row["provider_contact_possible"] for row in routes.values())
    for name in network - {"start_setup_job", "setup_wizard_server_info"}:
        assert {400, 403, 404, 409, 422} <= set(routes[name]["expected_status_codes"])
    for name in {"setup_local_account", "retry_setup_activation_playback", "setup_live_test",
                 "setup_wizard_apply", "apply_setup_cloud_route", "start_setup_job"}:
        assert {200, 410} <= set(routes[name]["expected_status_codes"])
    for name in {"rollback_setup_cloud_route", "factory_fix"}:
        codes = routes[name]["expected_status_codes"]
        assert 410 in codes and not any(200 <= code < 300 for code in codes)


@pytest.mark.parametrize("handler", ["start", "ssh_activation_start"])
def test_setup_execution_is_not_a_pure_read(api_inventory, handler):
    rows = [r for r in api_inventory["routes"] if r["handler"] == handler
            and r["module"] == "basswiesn.app.routers.setup_rebuild"]
    assert {row["application"] for row in rows} == {"webgui", "https-webgui"}
    for row in rows:
        assert row["method"] == "POST" and row["required_mode_access"] == "ADMIN_SESSION"
        assert row["database_change_possible"] and row["hardware_contact_possible"]
        assert row["device_policy_required"] and {400, 409, 422, 503} <= set(row["expected_status_codes"])
        if handler == "ssh_activation_start":
            assert 404 in row["expected_status_codes"]


@pytest.mark.parametrize("handler", ["preset_status", "display_metadata_preview"])
def test_optional_probe_contracts_do_not_hide_provider_or_database_effects(api_inventory, handler):
    rows = [r for r in api_inventory["routes"] if r["handler"] == handler]
    assert {row["application"] for row in rows} == {"webgui", "https-webgui"}
    for row in rows:
        preset = handler == "preset_status"
        assert row["method"] == ("GET" if preset else "POST")
        assert row["hardware_contact_possible"] and row["device_policy_required"]
        assert row["database_change_possible"] == preset
        assert row["provider_contact_possible"] == preset
        assert row["required_mode_access"] == "ADMIN_SESSION"
        assert {403, 404, 422} <= set(row["expected_status_codes"])
        if not preset:
            assert {400, 409} <= set(row["expected_status_codes"])


@pytest.mark.parametrize(("module", "call"), [
    ("routers/setup", "jobs.start"), ("routers/setup", "preview.verify"),
    ("services/legacy_setup_preview", "inspect._safe_http_setup_backups"),
    ("services/legacy_setup_jobs", "setup_inspection._tcp_port_open"),
    ("routers/stations_presets", "inspect_presets"), ("services/preset_status", "external_request_decision"),
    ("services/preset_status", "validate_outbound_http_url"), ("services/preset_status", "stream_probe"),
    ("routers/api", "read_display_sources"),
])
def test_preview_effects_require_review_when_delegation_changes(module, call):
    sources = {}
    for part in ("routers/setup", "services/legacy_setup_preview", "services/legacy_setup_jobs",
                 "routers/stations_presets", "services/preset_status", "routers/api"):
        key = f"basswiesn/app/{part}.py"
        text = (ROOT / key).read_text(encoding="utf-8")
        if part == module:
            text = text.replace(f"{call}(", "replacement(") + f"\n# {call}()"
        sources[key] = (ast.parse(text), text)
    with pytest.raises(ValueError, match="Preview delegation changed in " + module):
        check_preview_delegation(sources)


def test_remote_read_has_local_reconciliation_but_never_a_device_write(api_inventory):
    rows = [r for r in api_inventory["routes"] if r["handler"] == "remote_state"]
    assert {row["application"] for row in rows} == {"webgui", "https-webgui"}
    for row in rows:
        assert row["method"] == "GET" and not row["write_operation"]
        assert row["hardware_contact_possible"] and row["device_policy_required"]
        assert row["database_change_possible"] and not row["provider_contact_possible"]


@pytest.mark.parametrize(("handler", "io", "db", "statuses"), [
    ("list_devices", True, True, {409}),
    ("scan_devices", True, True, {400}),
    ("add_device", True, True, {400}),
    ("remove_device", False, True, {400, 404}),
    ("update_device_policy", False, True, {400, 404}),
    ("multiroom_preview", True, False, {404, 409}),
    ("trigger_schedule_now", True, True, {404, 422}),
    ("enable_schedule", False, True, {404, 422}),
    ("update_schedule", False, True, {404, 422}),
    ("create_schedule", False, True, {422}),
])
def test_optional_or_delegated_io_is_visible_even_when_default_is_passive(api_inventory, handler, io, db, statuses):
    rows = [r for r in api_inventory["routes"] if r["handler"] == handler]
    assert {r["application"] for r in rows} == {"webgui", "https-webgui"}
    for row in rows:
        assert row["hardware_contact_possible"] is io
        assert row["database_change_possible"] is db
        assert not io or row["device_policy_required"]
        assert statuses <= set(row["expected_status_codes"])


@pytest.mark.parametrize(("module", "action"), [
    ("radio_reboots", "start"), ("setup_rebuild", "rollback"), ("setup_rebuild", "discover_connected_radios"),
    ("api", "run_safe_maintenance_reboot"), ("api", "bass_capabilities_probe"),
    ("fulltest", "device_standby_clock_restore"), ("fulltest", "discovery_test"),
    ("fulltest", "discovery_ssdp"), ("fulltest", "run_health_center"), ("fulltest", "lab_port_probe"),
    ("media", "battery_patch_dry_run"), ("media", "battery_patch_status"), ("media", "battery_diagnose"),
])
def test_conditional_and_deferred_device_operations_are_not_described_as_local(api_inventory, module, action):
    rows = [r for r in api_inventory["routes"]
            if r["module"] == f"basswiesn.app.routers.{module}" and r["handler"] == action]
    assert {r["application"] for r in rows} == {"webgui", "https-webgui"}
    for row in rows:
        assert row["hardware_contact_possible"] and row["device_policy_required"]
        if module not in {"media"} and action != "lab_port_probe":
            assert row["database_change_possible"]


def test_zone_creation_through_either_entry_point_keeps_the_same_trust_boundary(api_inventory):
    rows = [r for r in api_inventory["routes"] if r["handler"] in {
        "multiroom_set", "activate_multiroom_scenario", "preview_multiroom_scenario"}]
    assert len(rows) == 6
    for row in rows:
        assert row["device_policy_required"] and row["hardware_contact_possible"]
        assert row["database_change_possible"] == (row["handler"] != "preview_multiroom_scenario")
        assert 409 in row["expected_status_codes"]
        if row["handler"] == "activate_multiroom_scenario":
            assert row["required_mode_access"] == "ADMIN_SESSION"
            assert 502 in row["expected_status_codes"]


def test_comment_cannot_satisfy_zone_delegation_check():
    source = (ROOT / "basswiesn/app/routers/multiroom.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    service = ast.parse((ROOT / "basswiesn/app/services/zone_start.py").read_text(encoding="utf-8"))
    check_zone_delegation(tree, service)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_set_checked":
            node.func.id = "other_operation"
    edited = ast.parse(ast.unparse(tree) + "\n# _set_checked(payload, db)")
    with pytest.raises(ValueError, match="Zone creation delegation changed"):
        check_zone_delegation(edited, service)


@pytest.mark.parametrize("required", [
    "prepare_zone", "require_unprotected_devices", "device_transaction", "creation_scope", "_apply", "_readback",
])
def test_zone_service_must_own_guard_write_and_readback(required):
    router = ast.parse((ROOT / "basswiesn/app/routers/multiroom.py").read_text(encoding="utf-8"))
    service = ast.parse((ROOT / "basswiesn/app/services/zone_start.py").read_text(encoding="utf-8"))
    for node in ast.walk(service):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == required:
            node.func.id = "other_operation"
    with pytest.raises(ValueError, match="Zone creation delegation changed in start_zone"):
        check_zone_delegation(router, service)


def test_power_and_wireless_delegation_keeps_truthful_trust_inventory(api_inventory, device_inventory):
    routes = api_inventory["routes"]
    affected = [row for row in routes if row["handler"] in {
        "device_power_action", "wireless_profiles", "wireless_survey",
        "native_station_add", "add_wireless_profile",
    }]
    assert len(affected) == 10
    for row in affected:
        assert row["hardware_contact_possible"] and row["device_policy_required"]
        assert row["required_mode_access"] == "ADMIN_SESSION"
        assert row["automation_token_scope"] is None
        assert row["database_change_possible"] == (row["handler"] != "wireless_profiles")
        assert row["write_operation"] == (row["handler"] != "wireless_profiles")
        if row["handler"] in {"native_station_add", "add_wireless_profile"}:
            assert {202, 400, 403, 409, 502} <= set(row["expected_status_codes"])
    accesses = device_inventory["entries"]
    commands = [entry for entry in accesses if entry["file"].endswith("/device_power.py")
                and entry["target_expression"] == "path"]
    assert len(commands) == 1 and commands[0]["direction"] == "WRITE"


def test_nested_system_routes_retain_prefix_and_token_contract(api_inventory):
    rows = api_inventory["routes"]
    versions = [row for row in rows if row["handler"] == "api_version"]
    assert len(versions) == 2
    assert all(row["path"] == "/api/version" for row in versions)
    assert all(row["automation_token_scope"] == "read" for row in versions)
    assert all(row["module"] == "basswiesn.app.routers.system_api" for row in versions)


def test_delegated_settings_routes_retain_write_trust_boundary(api_inventory):
    routes = api_inventory["routes"]
    writes = [row for row in routes if row["handler"] in {
        "rename_device", "set_device_setting", "apply_changed_device_settings",
    }]
    assert len(writes) == 6  # HTTP and optional HTTPS, same safety service
    for row in writes:
        assert row["hardware_contact_possible"] and row["database_change_possible"]
        assert row["device_policy_required"] and row["write_operation"]
        assert {400, 403, 409, 503} <= set(row["expected_status_codes"])
        assert "tests/test_settings_write_safety.py" in row["test_evidence"]


def test_configuration_inventory_contains_aliases_and_secret_boundaries():
    records = {item["name"]: item for item in build_config_inventory(ROOT)}
    assert "PROTECTED_DEVICE_IPS" in records
    assert "BASSWIESN_PROTECTED_DEVICE_IPS" in records
    assert records["BASSWIESN_TELNET_PASSWORD_FILE"]["security_relevance"] == "hoch"
    assert records["BASSWIESN_TELNET_PASSWORD_FILE"]["notes"]
    assert records["BASSWIESN_OFFLINE_MODE"]["allowed_values"] == "off | auto | strict"
    assert "PROTECTED_DEVICE_IDS" in records
    assert records["MUSIC_ASSISTANT_TOKEN"]["security_relevance"] == "hoch"
    assert records["MUSIC_ASSISTANT_TOKEN"]["default"] == ""
    assert "basswiesn/app/services/providers/runtime.py" in records["MUSIC_ASSISTANT_TOKEN"]["sources"]


def test_provider_catalog_inventory_distinguishes_outbound_reads_from_radio_writes(api_inventory):
    rows = [row for row in api_inventory["routes"] if row["module"].endswith(".providers")]
    assert len(rows) == 14  # Seven web routes, on HTTP and optional HTTPS.
    for row in rows:
        assert not row["hardware_contact_possible"]
        assert not row["database_change_possible"]
        assert row["provider_contact_possible"] == (row["method"] == "POST")
        assert row["device_policy_required"] == (row["method"] == "POST")
        assert row["required_mode_access"] == "ADMIN_SESSION"
        assert row["automation_token_scope"] is None


def test_lab_provider_and_room_boundaries(api_inventory):
    for module in ("ma_player", "room_favorites", "provider_observation"):
        routes = [r for r in api_inventory["routes"] if r["module"].endswith("." + module)]
        assert routes
        for row in routes:
            room_status = row["path"].endswith("/room-favorites/groups/status")
            assert row["hardware_contact_possible"] == (room_status or (module == "ma_player" and row["handler"] != "tracks"))
            assert row["provider_contact_possible"] == (module == "ma_player")
            assert row["database_change_possible"] == (row["method"] != "GET" and not room_status and module != "provider_observation" and row["handler"] != "tracks")
            assert row["required_mode_access"] == "ADMIN_SESSION"
            assert row["automation_token_scope"] is None


def test_dlna_library_discovery_preserves_renderer_route_and_provider_boundary(api_inventory):
    from basswiesn.app.main import create_web_app
    from basswiesn.app.routers import dlna, fulltest
    from fastapi.routing import iter_route_contexts
    from starlette.routing import Match

    app = create_web_app(background_tasks=False)
    for path, handler in (("/api/dlna/discover", fulltest.dlna_discover),
                          ("/api/dlna/library/discover", dlna.discover)):
        scope = {"type": "http", "method": "POST", "path": path, "root_path": ""}
        matches = [route.matches(scope)[1] for route in iter_route_contexts(app.routes)
                   if route.matches(scope)[0] is Match.FULL]
        assert len(matches) == 1
        assert matches[0]["endpoint"] is handler
    rows = [row for row in api_inventory["routes"]
            if row["module"] == "basswiesn.app.routers.dlna"]
    for row in rows:
        assert not row["hardware_contact_possible"]
        assert row["provider_contact_possible"] == (row["handler"] in {
            "discover", "connect", "browse", "import_item", "audio",
        })
        assert row["database_change_possible"] == (row["handler"] in {
            "settings", "connect", "forget", "import_item",
        })
        if row["handler"] == "discover":
            assert row["required_mode_access"] == "ADMIN_SESSION"
            assert row["automation_token_scope"] is None
            assert row["device_policy_required"]
            assert {400, 409, 422, 503} <= set(row["expected_status_codes"])


def test_hardware_script_is_explicitly_gated_and_never_uses_ad_hoc_clients():
    script = (ROOT / "tools/test_hardware.sh").read_text(encoding="utf-8")
    assert "Hardware tests were safely blocked" in script
    assert "BASSWIESN_HARDWARE_CONFIRM" in script
    assert "PROTECTED_DEVICE_IPS" in script
    assert "PROTECTED_DEVICE_IDS" in script
    assert "Do not source .env" in script
    assert "-m hardware" in script
    assert "curl" not in script


def test_native_search_remains_a_guarded_radio_query_after_extraction(api_inventory):
    rows = [row for row in api_inventory["routes"] if row["handler"] == "native_station_search"]
    assert len(rows) == 2
    for row in rows:
        assert row["hardware_contact_possible"] and row["device_policy_required"]
        assert not row["database_change_possible"]
        assert row["required_mode_access"] == "ADMIN_SESSION"
        assert row["automation_token_scope"] is None
        assert {400, 403, 409, 502} <= set(row["expected_status_codes"])


def test_firmware_inspection_inventory_includes_guarded_notifications(api_inventory):
    rows = [r for r in api_inventory["routes"] if r["handler"] == "inspect_radio"]
    assert {row["application"] for row in rows} == {"webgui", "https-webgui"}
    for row in rows:
        assert row["method"] == "POST" and row["required_mode_access"] == "ADMIN_SESSION"
        assert row["hardware_contact_possible"] and row["device_policy_required"]
        assert not row["database_change_possible"] and not row["provider_contact_possible"]
        assert row["automation_token_scope"] is None
        assert {403, 404, 409, 422} <= set(row["expected_status_codes"])


def test_zone_observation_is_a_manual_device_read(api_inventory):
    rows = [r for r in api_inventory["routes"] if r["path"] == "/api/lab/firmware/zone/observe"]
    assert {row["application"] for row in rows} == {"webgui", "https-webgui"}
    for row in rows:
        assert row["method"] == "POST" and row["required_mode_access"] == "ADMIN_SESSION"
        assert row["hardware_contact_possible"] and row["device_policy_required"]
        assert not row["database_change_possible"] and not row["provider_contact_possible"]
        assert row["automation_token_scope"] is None
        assert {403, 404, 409, 422, 502, 504} <= set(row["expected_status_codes"])


def test_problem_history_is_internal_and_passive(api_inventory):
    rows = [r for r in api_inventory["routes"] if r["path"] == "/api/radio-problems"]
    assert {row["application"] for row in rows} == {"webgui", "https-webgui"}
    for row in rows:
        assert row["method"] == "GET" and row["required_mode_access"] == "ADMIN_SESSION"
        assert row["automation_token_scope"] is None
        assert not row["hardware_contact_possible"] and not row["provider_contact_possible"]
        assert not row["database_change_possible"] and not row["write_operation"]


def test_generated_json_is_valid_and_has_no_secret_values():
    generated = {
        "api-contract-matrix.json": build_api_inventory(ROOT),
        "device-access-inventory.json": build_device_inventory(ROOT),
        "configuration-inventory.json": build_config_inventory(ROOT),
    }
    for name, expected in generated.items():
        path = ROOT / "docs/generated" / name
        text = path.read_text(encoding="utf-8")
        payload = json.loads(text)
        assert payload == expected
        assert "secret-token" not in text
        assert "topsecret" not in text
        assert str(ROOT) not in text


def test_contract_preflight_rejects_missing_or_stale_output(monkeypatch, tmp_path):
    import sys
    import tools.generate_phase4a_contracts as generator

    monkeypatch.setattr(generator, "generate", lambda root: ({}, {}, []))
    for name in ("render_api", "render_device", "render_config"):
        monkeypatch.setattr(generator, name, lambda value: "synthetic contract\n")
    def invoke(mode):
        monkeypatch.setattr(sys, "argv", ["contract-generator", "--root", str(tmp_path), mode])
        return generator.main()
    assert invoke("--check") == 1
    assert invoke("--write") == 0
    assert invoke("--check") == 0
    target = tmp_path / "docs/generated/api-contract-matrix.json"
    target.write_text("stale contract\n")
    assert invoke("--check") == 1
    assert target.read_text() == "stale contract\n"  # A check must not repair silently.


def test_static_inventory_covers_all_mounted_management_routes(api_inventory):
    from basswiesn.app.main import create_web_app

    app = create_web_app(background_tasks=False)
    documented = {
        (row["path"], row["method"])
        for row in api_inventory["routes"] if row["application"] == "webgui"
    }
    actual = {
        (path, method.upper())
        for path, methods in app.openapi()["paths"].items() if path.startswith("/api/")
        for method in methods if method in {"get", "post", "put", "patch", "delete"}
    }
    assert actual <= documented, f"Mounted management endpoints missing from trust inventory: {sorted(actual - documented)}"


@pytest.mark.parametrize("role", ["web", "cloud", "debug"])
def test_each_documented_http_operation_has_its_own_id(role):
    from basswiesn.app import main

    app = getattr(main, f"create_{role}_app")()
    paths = app.openapi()["paths"]
    ids = [op["operationId"] for methods in paths.values() for method, op in methods.items()
           if method in {"get", "put", "post", "patch", "delete", "head", "options"}]
    assert ids
    assert [key for key, count in Counter(ids).items() if count > 1] == []
    if role != "debug":
        assert {"get", "post"} <= paths["/bmx/resolve"].keys()
        assert {"put", "post"} <= paths["/streaming/account/{account_id}/device/{device_id}/presets/{button}"].keys()
    if role == "cloud":
        assert {"get", "post", "put", "delete", "head", "options"} <= paths["/{path}"].keys()


def test_auth_inventory_never_exempts_a_whole_listener(api_inventory):
    rows = api_inventory["routes"]
    by_route = {(row["application"], row["method"], row["path"]): row for row in rows}
    assert by_route["cloud", "GET", "/api/cloud/stations"]["required_mode_access"] == "ADMIN_SESSION"
    assert by_route["diagnostics", "GET", "/requests"]["required_mode_access"] == "ADMIN_SESSION"
    assert by_route["webgui", "POST", "/auth/login"]["required_mode_access"] == "LOGIN_ORIGIN"
    assert by_route["webgui", "POST", "/auth/logout"]["required_mode_access"] == "ADMIN_SESSION"
    for listener in ("webgui", "https-webgui", "cloud", "diagnostics"):
        assert by_route[listener, "GET", "/ready"]["required_mode_access"] == "PUBLIC_MINIMAL_HEALTH"
        assert by_route[listener, "GET", "/ready"]["internal_readonly_attestation"] is True
        assert by_route[listener, "GET", "/live"]["internal_readonly_attestation"] is False
        assert by_route[listener, "GET", "/ready"]["expected_status_codes"] == [200, 403, 503]
    for listener in ("webgui", "cloud"):
        assert by_route[listener, "POST", "/streaming/support/power_on"]["required_mode_access"] == "DEVICE_CONTRACT"
