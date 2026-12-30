# Phase 4A API-Vertragsmatrix

Automatisch aus montierten FastAPI-Routen und manuellen Cloud-Montagen
erzeugt. Zweck, Hardwarewirkung und Authbedarf sind statische
Auditklassifikationen; bestehende API-Vertraege wurden nicht veraendert.
Testverweise stammen aus direkten Aufrufen oder expliziten Zuordnungen.
Dynamisch gebildete Pfade koennen fehlen. Verweise belegen weder ein
Testergebnis noch eine Hardwarefreigabe.

Routenmethoden: 944

| Anwendung | Methode | Pfad | Handler | Antwort | Status | Write | Hardware | DB | Policy | Tests |
|---|---|---|---|---|---|---:|---:|---:|---:|---|
| cloud | GET | / | cloud_root | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_airplay_timed_lab_app_500.py, tests/test_browser_security_headers.py, tests/test_bugfix_251.py, tests/test_display_emulator.py, tests/test_multiroom_router.py, tests/test_phase2_activation.py, tests/test_release_hardening.py, tests/test_release_polish.py, tests/test_runtime_probe.py, tests/test_setup_batch_jobs.py, tests/test_ssh_remote_services.py, tests/test_version_metadata.py, tests/test_webui_smoke.py |
| cloud | GET | /about | cloud_about | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /api/cloud/stations | cloud_stations | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /bmx/orion/now-playing | now_playing | JSONResponse | 200 | nein | moeglich | nein | ja | kein statischer Treffer |
| cloud | GET | /bmx/orion/now-playing/station/{station_id} | now_playing | JSONResponse | 200 | nein | moeglich | nein | ja | tests/test_airplay_display_session_315.py, tests/test_airplay_timed_lab_station_500.py, tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_research_state_api_160.py, tests/test_station_metadata.py |
| cloud | POST | /bmx/orion/reporting | reporting | JSONResponse | 200 | ja | nein | nein | nein | tests/test_research_state_api_160.py |
| cloud | POST | /bmx/orion/reporting/station/{station_id} | reporting | JSONResponse | 200 | ja | nein | nein | nein | tests/test_airplay_display_session_315.py, tests/test_airplay_timed_lab_station_500.py, tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_release_polish.py, tests/test_reporting_resilience_260.py, tests/test_research_state_api_160.py, tests/test_station_metadata.py |
| cloud | GET | /bmx/radiobrowser/v1/now-playing/station/{uuid} | bmx_radiobrowser_station | JSONResponse | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /bmx/radiobrowser/v1/playback/station/{uuid} | bmx_radiobrowser_station | JSONResponse | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | POST | /bmx/radiobrowser/v1/reporting/station/{uuid} | bmx_radiobrowser_station | JSONResponse | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /bmx/registry/servicesAvailability | bmx_services_availability | JSONResponse | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /bmx/registry/v1/introspect | provider_discovery | JSONResponse | 200 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| cloud | GET | /bmx/registry/v1/services | bmx_registry | JSONResponse | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_preset_cloud.py |
| cloud | GET | /bmx/registry/v1/servicesAvailability | bmx_services_availability | JSONResponse | 200 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| cloud | GET | /bmx/resolve | bmx_resolve | JSONResponse | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | POST | /bmx/resolve | bmx_resolve | JSONResponse | 200 | ja | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /bmx/tunein/v1/favorite/{station_id} | bmx_tunein_station | JSONResponse | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | POST | /bmx/tunein/v1/favorite/{station_id} | bmx_tunein_station | JSONResponse | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /bmx/tunein/v1/navigate | bmx_tunein_navigate | JSONResponse | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /bmx/tunein/v1/navigate/{path:path} | bmx_tunein_navigate | JSONResponse | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /bmx/tunein/v1/now-playing/station/{station_id} | bmx_tunein_station | JSONResponse | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /bmx/tunein/v1/playback/station/{station_id} | bmx_tunein_station | JSONResponse | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | POST | /bmx/tunein/v1/reporting/station/{station_id} | bmx_tunein_station | JSONResponse | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /bmx/tunein/v1/token | bmx_tunein_token | JSONResponse | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | POST | /bmx/tunein/v1/token | bmx_tunein_token | JSONResponse | 200 | ja | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /core02/svc-bmx-adapter-orion/prod/orion | orion_service | JSONResponse | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py |
| cloud | GET | /core02/svc-bmx-adapter-orion/prod/orion/station | orion_station | JSONResponse | 200,400,403,503 | nein | nein | moeglich | nein | tests/test_live_radio_reconnect_260.py, tests/test_research_state_api_160.py |
| cloud | POST | /core02/svc-bmx-adapter-orion/prod/orion/token | orion_token | JSONResponse | 200 | ja | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /dlna/audio/{server_id}/{token} | audio | StreamingResponse | 200,206,400,401,403,404,409,416,422,429,503 | nein | nein | nein | ja | kein statischer Treffer |
| cloud | HEAD | /dlna/audio/{server_id}/{token} | audio | StreamingResponse | 200,206,400,401,403,404,409,416,422,429,503 | nein | nein | nein | ja | kein statischer Treffer |
| cloud | GET | /getServiceSettings | service_settings | JSONResponse | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | POST | /getServiceSettings | service_settings | JSONResponse | 200 | ja | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /group | group_state | JSONResponse | 200 | nein | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| cloud | POST | /group/create | group_create | JSONResponse | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| cloud | POST | /group/delete | group_delete | JSONResponse | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| cloud | POST | /group/update | group_update | JSONResponse | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| cloud | GET | /lab-notice/{ticket}.mp3 | deliver_notice | StreamingResponse | 200,403,404,409,410,416,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| cloud | GET | /lab-stereo/{ticket}.mp3 | deliver_channel | StreamingResponse | 200,403,404,409,410,416,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| cloud | GET | /live | live | dict[str, bool] | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_route_authorization.py, tests/test_update_health_routing.py |
| cloud | GET | /ready | ready | JSONResponse | 200,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_request_observability.py, tests/test_route_authorization.py, tests/test_runtime_probe.py, tests/test_update_health_routing.py |
| cloud | GET | /serviceSettings | service_settings | JSONResponse | 200 | nein | nein | nein | nein | tests/test_release_polish.py |
| cloud | POST | /serviceSettings | service_settings | JSONResponse | 200 | ja | nein | nein | nein | kein statischer Treffer |
| cloud | POST | /setMusicServiceAccount | set_music_service_account | JSONResponse | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| cloud | POST | /setMusicServiceOAuthAccount | set_music_service_oauth_account | JSONResponse | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| cloud | GET | /stationInfo | station_info | JSONResponse | 200 | nein | moeglich | nein | ja | tests/test_release_polish.py, tests/test_station_info_binding.py |
| cloud | POST | /streaming/account/{account_id}/device/ | streaming_add_device | Response | 201,400 | ja | nein | moeglich | nein | tests/test_preset_cloud.py, tests/test_protocol_identity.py |
| cloud | DELETE | /streaming/account/{account_id}/device/{device_id} | streaming_delete_device | JSONResponse | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| cloud | GET | /streaming/account/{account_id}/device/{device_id} | streaming_get_device | Response | 200 | nein | nein | nein | nein | tests/test_release_polish.py |
| cloud | PUT | /streaming/account/{account_id}/device/{device_id} | streaming_put_device | JSONResponse | 200 | ja | nein | nein | nein | tests/test_release_polish.py, tests/test_request_log_privacy.py |
| cloud | POST | /streaming/account/{account_id}/device/{device_id}/heartbeat | streaming_device_keepalive | JSONResponse | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| cloud | POST | /streaming/account/{account_id}/device/{device_id}/keepalive | streaming_device_keepalive | JSONResponse | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| cloud | DELETE | /streaming/account/{account_id}/device/{device_id}/preset/{button} | remove_preset | Response | 200,400 | ja | nein | moeglich | nein | tests/test_preset_transactions_200.py |
| cloud | PUT | /streaming/account/{account_id}/device/{device_id}/preset/{button} | put_preset | Response | 200,400 | ja | nein | moeglich | nein | tests/test_preset_transactions_200.py |
| cloud | GET | /streaming/account/{account_id}/device/{device_id}/presets | streaming_device_presets | Response | 200 | nein | nein | nein | nein | tests/test_cloud_preset_projection.py, tests/test_preset_cloud.py |
| cloud | DELETE | /streaming/account/{account_id}/device/{device_id}/presets/{button} | remove_preset | Response | 200,400 | ja | nein | moeglich | nein | kein statischer Treffer |
| cloud | POST | /streaming/account/{account_id}/device/{device_id}/presets/{button} | put_preset | Response | 200,400 | ja | nein | moeglich | nein | kein statischer Treffer |
| cloud | PUT | /streaming/account/{account_id}/device/{device_id}/presets/{button} | put_preset | Response | 200,400 | ja | nein | moeglich | nein | kein statischer Treffer |
| cloud | POST | /streaming/account/{account_id}/device/{device_id}/recent | streaming_device_recent | Response | 201,400,413 | ja | moeglich | nein | ja | tests/test_preset_cloud.py |
| cloud | GET | /streaming/account/{account_id}/device/{device_id}/recents | streaming_device_recents | Response | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /streaming/account/{account_id}/full | streaming_account_full | Response | 200 | nein | nein | nein | nein | tests/test_cloud_device_documents.py, tests/test_cloud_preset_projection.py, tests/test_preset_cloud.py, tests/test_release_polish.py |
| cloud | GET | /streaming/account/{account_id}/presets/all | streaming_account_presets | Response | 200 | nein | nein | nein | nein | tests/test_protocol_identity.py |
| cloud | GET | /streaming/account/{account_id}/provider_settings | streaming_provider_settings | Response | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py, tests/test_provider_observation.py, tests/test_release_polish.py |
| cloud | GET | /streaming/account/{account_id}/sources | streaming_account_sources | Response | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /streaming/device/{device_id}/streaming_token | streaming_token | Response | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /streaming/provider-discovery | provider_discovery | JSONResponse | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /streaming/sourceproviders | streaming_sourceproviders | Response | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_browser_security_headers.py, tests/test_device_ingress.py, tests/test_preset_cloud.py, tests/test_release_polish.py, tests/test_route_authorization.py |
| cloud | POST | /streaming/support/power_on | streaming_power_on | Response | 200 | ja | nein | nein | nein | tests/test_admin_boundary.py |
| cloud | GET | /v1/blacklist/{device_id} | device_blacklist | JSONResponse | 200 | nein | nein | nein | nein | tests/test_device_ingress.py, tests/test_preset_cloud.py |
| cloud | POST | /v1/blacklist/{device_id} | device_blacklist | JSONResponse | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| cloud | GET | /v1/systems/devices/{device_id} | marge_full | Response | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | GET | /v1/systems/devices/{device_id}/presets | marge_presets | Response | 200 | nein | nein | nein | nein | tests/test_cloud_preset_projection.py, tests/test_phase2_activation.py, tests/test_preset_cloud.py |
| cloud | GET | /v1/systems/devices/{device_id}/sources | marge_sources | Response | 200 | nein | nein | nein | nein | kein statischer Treffer |
| cloud | DELETE | /{path:path} | cloud_catch_all | Response | 200,204,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| cloud | GET | /{path:path} | cloud_catch_all | Response | 200,204,401,403,503 | nein | nein | moeglich | nein | kein statischer Treffer |
| cloud | HEAD | /{path:path} | cloud_catch_all | Response | 200,204,401,403,503 | nein | nein | moeglich | nein | kein statischer Treffer |
| cloud | OPTIONS | /{path:path} | cloud_catch_all | Response | 200,204,401,403,503 | nein | nein | moeglich | nein | kein statischer Treffer |
| cloud | POST | /{path:path} | cloud_catch_all | Response | 200,204,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| cloud | PUT | /{path:path} | cloud_catch_all | Response | 200,204,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| diagnostics | GET | / | debug_home | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_airplay_timed_lab_app_500.py, tests/test_browser_security_headers.py, tests/test_bugfix_251.py, tests/test_display_emulator.py, tests/test_multiroom_router.py, tests/test_phase2_activation.py, tests/test_release_hardening.py, tests/test_release_polish.py, tests/test_runtime_probe.py, tests/test_setup_batch_jobs.py, tests/test_ssh_remote_services.py, tests/test_version_metadata.py, tests/test_webui_smoke.py |
| diagnostics | GET | /diagnostics.json | diagnostics | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| diagnostics | GET | /health | health | dict[str, str] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| diagnostics | GET | /live | live | dict[str, bool] | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_route_authorization.py, tests/test_update_health_routing.py |
| diagnostics | GET | /ready | ready | JSONResponse | 200,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_request_observability.py, tests/test_route_authorization.py, tests/test_runtime_probe.py, tests/test_update_health_routing.py |
| diagnostics | GET | /requests | requests | list[dict[str, object]] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/airplay-bridge/runtime/start | runtime_start | JSONResponse | 200,202,400,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_airplay_runtime_api_315.py |
| https-webgui | GET | /api/airplay-bridge/runtime/status | runtime_status | JSONResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_airplay_runtime_api_315.py |
| https-webgui | POST | /api/airplay-bridge/runtime/stop | runtime_stop | JSONResponse | 200,202,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/airplay-bridge/status | status | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_airplay_bridge_300.py |
| https-webgui | GET | /api/airplay-bridge/timed/status | timed_runtime_status | JSONResponse | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/announcements/jobs | announcement_job_create | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/announcements/preview | announcement_preview | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/announcements/status | get_announcements_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_announcements.py, tests/test_local_test_expansion.py |
| https-webgui | GET | /api/artwork-cache/{cache_key} | cached_artwork | FileResponse | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| https-webgui | POST | /api/backup/create | system_backup_create | dict | 200,401,403,503,507 | ja | nein | nein | nein | tests/test_authenticated_workflows.py |
| https-webgui | POST | /api/backup/preview | system_backup_preview | dict | 200,400,401,403,503 | ja | nein | nein | nein | tests/test_large_system_backup.py |
| https-webgui | POST | /api/backup/restore | system_backup_restore | dict | 200,400,401,403,409,503 | ja | nein | moeglich | nein | tests/test_authenticated_workflows.py |
| https-webgui | GET | /api/backups | list_backups | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_large_system_backup.py |
| https-webgui | POST | /api/backups/create | create_backup | dict | 200,401,403,503,507 | ja | nein | nein | nein | tests/test_large_system_backup.py |
| https-webgui | GET | /api/battery/latest | latest_battery_states | list[dict] | 200,401,403,410,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| https-webgui | POST | /api/battery/patch/{device_id}/apply | battery_patch_apply | dict | 200,401,403,409,502,503 | ja | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| https-webgui | POST | /api/battery/patch/{device_id}/dry-run | battery_patch_dry_run | dict | 200,401,403,404,503 | ja | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| https-webgui | POST | /api/battery/patch/{device_id}/rollback | battery_patch_rollback | dict | 200,401,403,409,502,503 | ja | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| https-webgui | GET | /api/battery/status/{device_id} | battery_patch_status | dict | 200,401,403,404,503 | nein | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| https-webgui | GET | /api/device-capabilities/{device_id} | get_device_capabilities | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py |
| https-webgui | DELETE | /api/device-capabilities/{device_id}/overrides/{capability_key} | delete_device_capability_override | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/device-capabilities/{device_id}/overrides/{capability_key} | set_device_capability_override | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/device-interactions | list_device_interactions | dict | 200,401,403,503 | nein | nein | nein | ja | tests/test_offline_inventory_journey.py |
| https-webgui | GET | /api/device-models | get_device_models | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| https-webgui | GET | /api/devices | list_devices | list[dict] | 200,401,403,409,503 | nein | moeglich | moeglich | ja | tests/test_admin_boundary.py, tests/test_device_crud_api.py, tests/test_device_list_degraded_cache.py, tests/test_device_scan_api.py, tests/test_multiroom_router.py, tests/test_phase3b_protected_access.py, tests/test_runtime_probe.py, tests/test_verified_reachability.py |
| https-webgui | POST | /api/devices | add_device | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_device_crud_api.py, tests/test_final_hardware_gate.py, tests/test_maintenance_reboot.py, tests/test_multiroom_router.py, tests/test_network_action_preflight.py, tests/test_phase3_soundbig_validation.py, tests/test_play_history_robustness.py, tests/test_recovery_profiles_setup.py, tests/test_safety_fixes_160.py |
| https-webgui | GET | /api/devices/health | devices_health | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_device_list_degraded_cache.py, tests/test_offline_inventory_journey.py |
| https-webgui | GET | /api/devices/live-comparison | device_live_comparison | dict | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_cached_device_comparison.py |
| https-webgui | POST | /api/devices/radio-log/capture-batch | capture_radio_logs_batch | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/scan | scan_devices | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_device_scan_api.py |
| https-webgui | GET | /api/devices/status-badges | device_status_badges | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_device_readiness_300.py, tests/test_safety_fixes_160.py |
| https-webgui | GET | /api/devices/ui-capabilities | device_ui_capabilities | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| https-webgui | DELETE | /api/devices/{device_id} | remove_device | dict | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_device_crud_api.py |
| https-webgui | GET | /api/devices/{device_id}/action-journal | device_action_journal | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py, tests/test_offline_inventory_journey.py |
| https-webgui | GET | /api/devices/{device_id}/airplay-readiness | airplay_readiness | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| https-webgui | POST | /api/devices/{device_id}/airplay-readiness/probe | probe_airplay_readiness | dict[str, Any] | 200,401,403,409,502,503 | ja | moeglich | moeglich | ja | tests/test_research_state_api_160.py |
| https-webgui | GET | /api/devices/{device_id}/artwork | device_artwork | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| https-webgui | GET | /api/devices/{device_id}/artwork/image | device_artwork_image | RedirectResponse | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/backup/plan | backup_plan | dict | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/bass-capabilities | bass_capabilities_probe | dict | 200,400,401,403,404,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/battery/diagnose | battery_diagnose | dict | 200,401,403,404,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/devices/{device_id}/battery/patch-plan | battery_patch_plan | dict | 200,401,403,503 | nein | nein | nein | ja | tests/test_final_hardware_gate.py |
| https-webgui | POST | /api/devices/{device_id}/battery/probe | battery_probe | dict | 200,401,403,410,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/diagnostics/readiness | device_readiness_probe | dict | 200,400,401,403,503 | ja | moeglich | nein | ja | tests/test_device_readiness_300.py |
| https-webgui | GET | /api/devices/{device_id}/diagnostics/timeline | diagnostics_timeline | dict[str, Any] | 200,400,401,403,503 | nein | nein | nein | nein | tests/test_contract_quality_audit_160.py, tests/test_research_state_api_160.py |
| https-webgui | POST | /api/devices/{device_id}/display-recovery/plan | display_recovery_plan | dict | 200,400,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/display/direct-select | display_direct_select | dict | 200,400,401,403,409,503 | ja | moeglich | nein | ja | tests/test_direct_select_transaction.py |
| https-webgui | POST | /api/devices/{device_id}/display/metadata-preview | display_metadata_preview | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | tests/test_direct_select_transaction.py |
| https-webgui | POST | /api/devices/{device_id}/display/settings | save_device_display_settings | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/factory-fix | factory_fix | dict[str, Any] | 401,403,410,422,503 | ja | nein | nein | nein | tests/test_setup_batch_jobs.py |
| https-webgui | GET | /api/devices/{device_id}/host-config | device_host_config | dict | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/key | send_key_command | dict | 200,401,403,503 | ja | moeglich | nein | ja | tests/test_display_emulator.py, tests/test_high_impact_architecture.py, tests/test_phase3_soundbig_validation.py, tests/test_play_history_robustness.py |
| https-webgui | GET | /api/devices/{device_id}/live-reconnect | live_reconnect_preference | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_reconnect_attempt_history.py |
| https-webgui | PUT | /api/devices/{device_id}/live-reconnect | set_live_reconnect_preference | dict | 200,401,403,404,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/devices/{device_id}/live-summary | device_live_summary | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_cached_device_comparison.py |
| https-webgui | PUT | /api/devices/{device_id}/maintenance-reboot | configure_maintenance_reboot | dict | 200,401,403,409,422,503 | ja | nein | moeglich | nein | tests/test_maintenance_reboot.py |
| https-webgui | POST | /api/devices/{device_id}/maintenance-reboot/run | run_safe_maintenance_reboot | dict | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | tests/test_maintenance_reboot.py |
| https-webgui | POST | /api/devices/{device_id}/media/list-servers | list_media_servers | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/devices/{device_id}/metadata | metadata | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| https-webgui | GET | /api/devices/{device_id}/metadata/clock | clock_metadata_preference | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_display_layout.py, tests/test_research_state_api_160.py |
| https-webgui | PUT | /api/devices/{device_id}/metadata/clock | update_clock_metadata_preference | dict[str, Any] | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_patch_display_browser.py, tests/test_playback_clock_260.py, tests/test_remote_260.py, tests/test_research_state_api_160.py |
| https-webgui | GET | /api/devices/{device_id}/metadata/display | display_metadata_preference | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_display_layout.py, tests/test_station_metadata.py |
| https-webgui | PUT | /api/devices/{device_id}/metadata/display | update_display_metadata_preference | dict[str, Any] | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_patch_display_browser.py, tests/test_station_metadata.py |
| https-webgui | POST | /api/devices/{device_id}/metadata/display/inspect | inspect_patch_display | dict[str, Any] | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | tests/test_patch_display_api.py, tests/test_patch_display_browser.py |
| https-webgui | PUT | /api/devices/{device_id}/metadata/display/profile | update_patch_display | dict[str, Any] | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_patch_display_api.py, tests/test_patch_display_browser.py |
| https-webgui | PUT | /api/devices/{device_id}/metadata/live | update_live_metadata | dict[str, Any] | 200,401,403,409,422,503 | ja | moeglich | nein | ja | tests/test_research_state_api_160.py |
| https-webgui | POST | /api/devices/{device_id}/migrate-id | migrate_device_id | dict | 200,400,401,403,409,503 | ja | nein | moeglich | nein | tests/test_lab_room_state.py |
| https-webgui | GET | /api/devices/{device_id}/playback-health | playback_health | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| https-webgui | GET | /api/devices/{device_id}/policy | get_device_policy | dict | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_device_list_degraded_cache.py, tests/test_portable_safe_mode.py |
| https-webgui | PUT | /api/devices/{device_id}/policy | update_device_policy | dict | 200,400,401,403,404,503 | ja | nein | moeglich | ja | tests/test_portable_safe_mode.py |
| https-webgui | POST | /api/devices/{device_id}/power/{action} | device_power_action | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/presets/download | download_device_presets | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_preset_transactions_200.py |
| https-webgui | POST | /api/devices/{device_id}/probe-info | probe_device_info | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_verified_reachability.py |
| https-webgui | GET | /api/devices/{device_id}/provider-health | provider_health | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| https-webgui | GET | /api/devices/{device_id}/provider-status | device_provider_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| https-webgui | POST | /api/devices/{device_id}/radio-log/capture | capture_radio_logs | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/devices/{device_id}/radio-log/sources | radio_log_sources | dict | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/recovery/{action} | device_recovery_action | dict | 200,400,401,403,409,410,422,503 | ja | moeglich | nein | ja | tests/test_persistent_ssh_transaction.py, tests/test_recovery_profiles_setup.py |
| https-webgui | GET | /api/devices/{device_id}/remote-state | remote_state | dict | 200,401,403,409,502,503 | nein | moeglich | moeglich | ja | tests/test_remote_260.py, tests/test_remote_volume_contract.py |
| https-webgui | POST | /api/devices/{device_id}/rename | rename_device | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_settings_contract.py, tests/test_settings_write_safety.py, tests/test_token_boundary.py |
| https-webgui | GET | /api/devices/{device_id}/reporting | reporting | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| https-webgui | GET | /api/devices/{device_id}/restrictions | restrictions | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| https-webgui | GET | /api/devices/{device_id}/settings | device_settings | dict | 200,401,403,409,503 | nein | moeglich | moeglich | ja | tests/test_settings_write_safety.py |
| https-webgui | POST | /api/devices/{device_id}/settings-apply | apply_changed_device_settings | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_bugfix_251.py, tests/test_device_settings_200.py, tests/test_settings_contract.py, tests/test_settings_write_safety.py |
| https-webgui | POST | /api/devices/{device_id}/settings/{setting} | set_device_setting | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_authenticated_workflows.py, tests/test_lab_routine_handoffs.py, tests/test_settings_contract.py, tests/test_settings_write_safety.py, tests/test_token_boundary.py |
| https-webgui | POST | /api/devices/{device_id}/setup/live-test | setup_live_test | dict[str, Any] | 200,400,401,403,404,409,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/sources/name-plan | source_name_plan | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/ssh-log/capture | capture_ssh_logs | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/devices/{device_id}/standby-clock/jobs/{job_id} | device_standby_clock_job | dict | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py |
| https-webgui | POST | /api/devices/{device_id}/standby-clock/restore | device_standby_clock_restore | dict | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/devices/{device_id}/standby-clock/status | device_standby_clock_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py |
| https-webgui | GET | /api/devices/{device_id}/state | device_state | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_diagnostic_settings_snapshot.py, tests/test_high_impact_architecture.py |
| https-webgui | POST | /api/devices/{device_id}/station/add-native | native_station_add | dict | 200,202,400,401,403,404,409,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/station/search-native | native_station_search | dict | 200,400,401,403,404,409,502,503 | ja | moeglich | nein | ja | tests/test_native_search_safety.py |
| https-webgui | POST | /api/devices/{device_id}/stations/{station_id}/play | play_station_on_device | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_high_impact_architecture.py, tests/test_lab_routine_handoffs.py, tests/test_phase3_soundbig_validation.py, tests/test_preset_cloud.py, tests/test_station_audio_lock_300.py |
| https-webgui | GET | /api/devices/{device_id}/support-bundle | support_bundle | StreamingResponse | 200,401,403,413,503 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| https-webgui | POST | /api/devices/{device_id}/telemetry/probe | probe_device_telemetry | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/devices/{device_id}/telnet/capabilities | device_telnet_capabilities | dict | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_maintenance_operator_journey.py |
| https-webgui | GET | /api/devices/{device_id}/telnet/jobs/{job_id} | device_telnet_job | dict | 200,401,403,404,503 | nein | moeglich | moeglich | ja | tests/test_maintenance_operator_journey.py |
| https-webgui | POST | /api/devices/{device_id}/telnet/plan | device_telnet_plan | dict | 200,400,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/telnet/reboot | device_telnet_reboot_job | dict | 200,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_network_action_preflight.py |
| https-webgui | GET | /api/devices/{device_id}/wireless-profiles | wireless_profiles | dict | 200,401,403,409,503 | nein | moeglich | nein | ja | tests/test_wireless_diagnostics_safety.py |
| https-webgui | POST | /api/devices/{device_id}/wireless-profiles | add_wireless_profile | dict | 200,202,400,401,403,404,409,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/wireless-survey | wireless_survey | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/devices/{device_id}/zone/status | zone_status_probe | dict | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/diagnostics/emulation-gaps | diagnostics_emulation_gaps | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | GET | /api/diagnostics/support-bundle | diagnostics_support_bundle | StreamingResponse | 200,401,403,404,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/diagnostics/system/export | diagnostics_system_export | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/diagnostics/system/preview | diagnostics_system_preview | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/diagnostics/telemetry/export | diagnostics_telemetry_export | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | GET | /api/diagnostics/telemetry/report | diagnostics_telemetry_report | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | GET | /api/diagnostics/telemetry/summary | diagnostics_telemetry_summary | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | POST | /api/discovery/ssdp | discovery_ssdp | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/discovery/test | discovery_test | dict | 200,401,403,503 | nein | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/display/metadata-modes | display_metadata_modes | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/dlna/discover | dlna_discover | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/dlna/library/discover | discover | dict[str, object] | 200,400,401,403,404,409,422,503 | ja | nein | nein | ja | tests/test_dlna_discovery_safety.py, tests/test_dlna_loopback.py |
| https-webgui | GET | /api/dlna/servers | servers | dict[str, object] | 200,400,401,403,404,409,422,503 | nein | nein | nein | nein | tests/test_dlna_discovery_safety.py, tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_release_scope_300.py |
| https-webgui | POST | /api/dlna/servers | connect | dict[str, str] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_dlna_media_formats.py |
| https-webgui | DELETE | /api/dlna/servers/{server_id} | forget | dict[str, bool] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/dlna/servers/{server_id}/browse | browse | dict[str, object] | 200,400,401,403,404,409,422,503 | ja | nein | nein | ja | tests/test_dlna_library_300.py |
| https-webgui | POST | /api/dlna/servers/{server_id}/items | import_item | dict[str, object] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_dlna_relay_lifecycle.py, tests/test_dlna_virtual_playback.py |
| https-webgui | POST | /api/dlna/settings | settings | dict[str, bool] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | nein | tests/test_dlna_discovery_safety.py, tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_dlna_media_formats.py, tests/test_dlna_virtual_playback.py, tests/test_release_scope_300.py |
| https-webgui | GET | /api/dlna/status | get_dlna_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| https-webgui | GET | /api/events | get_events | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| https-webgui | POST | /api/events/test | create_test_event | dict | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_maintenance_operator_journey.py |
| https-webgui | GET | /api/features/docs/{document_id} | feature_documentation | Response | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_phase2_activation.py |
| https-webgui | GET | /api/features/status | feature_status | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_phase2_activation.py |
| https-webgui | GET | /api/health | health | dict[str, str | bool] | 200,401,403,503 | nein | nein | nein | nein | tests/test_diagnostic_io_isolation.py, tests/test_maintenance_reboot.py, tests/test_masterlog_setup_mode.py, tests/test_release_candidate.py, tests/test_runtime_probe.py, tests/test_version_metadata.py |
| https-webgui | POST | /api/health/center | run_health_center | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_maintenance_operator_journey.py |
| https-webgui | GET | /api/health/center/latest | health_center_latest | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py, tests/test_radio_health_summary.py |
| https-webgui | GET | /api/keys | key_commands | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/announcements/check | notice_check | lab.Preview | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/announcements/play | notice_play | lab.Receipt | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/audio/observe | inspect_audio_targets | AudioReport | 200,401,403,404,409,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/buttons | read | bindings.View | 200,401,403,409,422,503 | ja | nein | nein | ja | tests/test_lab_buttons.py, tests/test_lab_buttons_browser.py |
| https-webgui | POST | /api/lab/buttons/apply | apply | dict[str, Any] | 200,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_lab_buttons.py, tests/test_lab_buttons_browser.py |
| https-webgui | POST | /api/lab/buttons/save | edit | bindings.View | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_buttons.py, tests/test_lab_buttons_browser.py |
| https-webgui | POST | /api/lab/devices/{device_id}/factory-reset | lab_factory_reset | dict | 200,400,401,403,409,422,502,503 | ja | moeglich | nein | ja | tests/test_bugfix_251.py, tests/test_factory_reset_outcomes.py, tests/test_network_reset_contract.py |
| https-webgui | POST | /api/lab/diary | diary | dict[str, Any] | 200,401,403,409,422,503 | ja | nein | nein | ja | tests/test_lab_diary.py, tests/test_lab_diary_browser.py, tests/test_lab_listening_consistency.py |
| https-webgui | POST | /api/lab/diary/recording | recording | dict[str, bool] | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_diary.py, tests/test_lab_diary_browser.py, tests/test_lab_listening_consistency.py |
| https-webgui | POST | /api/lab/firmware/accessory-history | inspect_accessory_history | accessory_history.History | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/firmware/zone/observe | inspect_zone | ZoneObservation | 200,401,403,404,409,422,502,503,504 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/firmware/{device_id}/{operation} | inspect_radio | lab.Report | 200,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/learning/display-preview | preview | handler-defined JSON | 200,401,403,409,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/lab/learning/display-profiles | profiles | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/learning/display-profiles | save_profile | handler-defined JSON | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | DELETE | /api/lab/learning/display-profiles/{profile_id} | remove_profile | handler-defined JSON | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/learning/media-check | media_check | dict[str, int | bool] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/lab/learning/simulator | scenarios | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/learning/simulator | run_simulator | handler-defined JSON | 200,401,403,409,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/learning/window-check | window_check | dict[str, int | bool | str] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/music-assistant/audition | audition_track | Response | 200,400,401,403,404,409,422,429,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/music-assistant/tracks | tracks | Response | 200,400,401,403,404,409,422,429,502,503,504 | ja | nein | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/native-media/catalog | catalog | CatalogPage | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/native-media/library | library | Tracks | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/native-media/library/{item_id}/favorite | favorite | Track | 200,401,403,409,422,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/native-media/{device_id}/album | album_command | AlbumResult | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/native-media/{device_id}/browse | browse_library | LivePage | 200,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/port-probe | lab_port_probe | dict | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/provider-observation | cached_spotify_signals | SpotifyObservation | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/provider-observation/sample | measure_sample | SampleQuality | 200,400,401,403,404,408,409,413,415,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/lab/radio-patches | index | dict[str, object] | 200,401,403,503 | nein | nein | nein | nein | tests/test_radio_patch_policy.py |
| https-webgui | GET | /api/lab/radio-patches/{device_id}/selection | selection | dict[str, object] | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_radio_patch_policy.py |
| https-webgui | PUT | /api/lab/radio-patches/{device_id}/selection | save_selection | dict[str, object] | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/radio-watch/catalog | error_catalog | list[CatalogEntry] | 200,401,403,409,422,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/radio-watch/{device_id}/sample | watch_sample | Sample | 200,401,403,404,409,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/reception | catalogue | JSONResponse | 200,401,403,409,422,503 | nein | nein | nein | nein | tests/test_lab_tools_reception.py, tests/test_lab_tools_reception_browser.py |
| https-webgui | POST | /api/lab/reception/{kind} | adjust | JSONResponse | 200,401,403,409,415,422,503 | ja | nein | moeglich | nein | tests/test_lab_tools_reception.py, tests/test_lab_tools_reception_browser.py |
| https-webgui | GET | /api/lab/room-favorites/groups | list_groups | list[favorites.SavedGroup] | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/room-favorites/groups | save_group | favorites.SavedGroup | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/room-favorites/groups/status | group_status | favorites.GroupStatus | 200,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/room-favorites/slots/{device_id} | list_slots | favorites.Bank | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/room-favorites/slots/{device_id} | edit_slot | favorites.Bank | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/routines/{device_id} | list_routines | dict[str, Any] | 200,401,403,409,422,503 | nein | nein | nein | ja | tests/test_lab_automation_browser.py, tests/test_lab_routines.py, tests/test_lab_tools_browser.py |
| https-webgui | POST | /api/lab/routines/{device_id} | change_routine | dict[str, Any] | 200,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_lab_automation_browser.py, tests/test_lab_routines.py, tests/test_lab_tools_browser.py |
| https-webgui | POST | /api/lab/scenes/edit | edit_scene | SavedGroup | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_scenes.py, tests/test_scenario_confirmation.py |
| https-webgui | POST | /api/lab/scenes/remove | remove_scene | GroupRef | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_scenes.py, tests/test_scenario_confirmation.py |
| https-webgui | POST | /api/lab/smart/diagnostics | diagnostics | dict[str, object] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/smart/timeline | timeline | dict[str, Any] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/smart/{device_id}/profile | profile | smart_profile.Profile | 200,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/smart/{device_id}/recall | recall | dict[str, Any] | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/status | get_lab_status | dict[str, object] | 200,401,403,503 | nein | nein | nein | nein | tests/test_lab_radio_hub_boundary.py, tests/test_local_test_expansion.py |
| https-webgui | POST | /api/lab/stereo/check | stereo_check | Preview | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/stereo/run | stereo_run | StereoResult | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/tools/{device_id}/network | link_history | dict[str, Any] | 200,401,403,409,422,503 | nein | nein | nein | ja | tests/test_lab_network_browser.py, tests/test_lab_observations.py |
| https-webgui | POST | /api/lab/tools/{device_id}/network/clear | clear_trace | dict[str, bool] | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_network_browser.py, tests/test_lab_observations.py |
| https-webgui | POST | /api/lab/tools/{device_id}/observe | observe_room | dict[str, Any] | 200,401,403,404,409,422,502,503,504 | ja | moeglich | moeglich | ja | tests/test_lab_network_browser.py, tests/test_lab_observations.py |
| https-webgui | GET | /api/lab/weather | clock | JSONResponse | 200,401,403,409,422,503 | nein | nein | nein | nein | tests/test_lab_tools_weather.py |
| https-webgui | POST | /api/lab/weather | record | JSONResponse | 200,401,403,409,422,503 | ja | nein | moeglich | nein | tests/test_lab_tools_weather.py |
| https-webgui | POST | /api/lab/weather/clear | clear_observation | JSONResponse | 200,401,403,409,422,503 | ja | nein | moeglich | nein | tests/test_lab_tools_weather.py |
| https-webgui | GET | /api/lab/workbench/devices | devices | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/lab/workbench/devices/{device_id}/listening.csv | listening | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/workbench/devices/{device_id}/overview | overview | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/workbench/devices/{device_id}/qr | remote_qr | handler-defined JSON | 200,401,403,404,409,422,503 | ja | nein | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/workbench/devices/{device_id}/recent/{history_id}/play | replay | handler-defined JSON | 200,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/workbench/devices/{device_id}/snapshots | snapshots | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/lab/workbench/devices/{device_id}/snapshots | capture | handler-defined JSON | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| https-webgui | DELETE | /api/lab/workbench/devices/{device_id}/snapshots/{snapshot_id} | remove | handler-defined JSON | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/workbench/devices/{device_id}/snapshots/{snapshot_id}/compare | compare | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/workbench/devices/{device_id}/snapshots/{snapshot_id}/download | download | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/lab/workbench/formats | formats | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/lab/workbench/room-transfer-preview | preview_rooms | RoomTransferPreview | 200,401,403,404,409,422,503 | ja | nein | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/languages | languages | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/maintenance/cleanup-preview | cleanup_preview | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| https-webgui | POST | /api/maintenance/cleanup/dry-run | maintenance_cleanup_dry_run | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | POST | /api/maintenance/cleanup/run | maintenance_cleanup_run | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | POST | /api/maintenance/clear-logs | clear_logs | dict | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/maintenance/clear-test-devices | clear_test_devices | dict | 200,401,403,409,503 | ja | nein | moeglich | nein | tests/test_lab_room_state.py |
| https-webgui | POST | /api/maintenance/reconcile-devices | reconcile_devices | dict | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/maintenance/storage | maintenance_storage | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | GET | /api/media-library/capabilities | media_library_capabilities | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | DELETE | /api/media-playlists | clear_media_playlists | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/media-playlists | media_playlists | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/media-playlists | save_media_playlist | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/media-types | media_types | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/media/library/roots | media_root_create | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/media/library/roots/{root_id}/scan | media_root_scan | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/media/library/search | media_search | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/media/library/status | media_library_status | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/media/library/validate-root | media_root_validate | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/multiroom/clear | multiroom_clear | dict | 200,401,403,404,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_router.py, tests/test_zone_changes.py, tests/test_zone_fault_sequences.py |
| https-webgui | POST | /api/multiroom/clear-all | multiroom_clear_all | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_zone_changes.py |
| https-webgui | POST | /api/multiroom/latency | multiroom_latency | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_latency_write_safety.py |
| https-webgui | GET | /api/multiroom/methods | multiroom_methods | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_play_history_robustness.py |
| https-webgui | POST | /api/multiroom/preview | multiroom_preview | dict | 200,400,401,403,404,409,503 | ja | moeglich | nein | ja | tests/test_multiroom_router.py, tests/test_phase2_activation.py, tests/test_room_favorites.py, tests/test_safety_fixes_160.py, tests/test_zone_creation_safety.py |
| https-webgui | GET | /api/multiroom/recent-stations | multiroom_recent_stations | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_play_history_robustness.py |
| https-webgui | POST | /api/multiroom/remote-start | remote_multiroom_start | dict | 200,400,401,403,404,409,502,503 | ja | moeglich | moeglich | ja | tests/test_remote_260.py |
| https-webgui | POST | /api/multiroom/remove-device | multiroom_remove_device | dict | 200,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_router.py, tests/test_zone_changes.py |
| https-webgui | GET | /api/multiroom/scenarios | multiroom_scenarios | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_multiroom_router.py |
| https-webgui | POST | /api/multiroom/scenarios | save_multiroom_scenario | dict | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_final_hardware_gate.py, tests/test_multiroom_router.py, tests/test_multiroom_volume_defaults.py |
| https-webgui | GET | /api/multiroom/scenarios-safe | multiroom_scenarios_safe | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/multiroom/scenarios-safe | multiroom_scenario_safe_create | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | DELETE | /api/multiroom/scenarios/{scenario_id} | delete_multiroom_scenario | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | tests/test_multiroom_router.py |
| https-webgui | POST | /api/multiroom/scenarios/{scenario_id}/activate | activate_multiroom_scenario | dict | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_browser_safety.py, tests/test_scenario_confirmation.py |
| https-webgui | POST | /api/multiroom/scenarios/{scenario_id}/preview | preview_multiroom_scenario | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | tests/test_multiroom_browser_safety.py, tests/test_multiroom_router.py, tests/test_scenario_confirmation.py |
| https-webgui | POST | /api/multiroom/set | multiroom_set | dict | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_authenticated_workflows.py, tests/test_final_hardware_gate.py, tests/test_multiroom_router.py, tests/test_room_favorites.py, tests/test_safety_fixes_160.py, tests/test_zone_changes.py, tests/test_zone_creation_safety.py, tests/test_zone_fault_sequences.py, tests/test_zone_interleavings.py |
| https-webgui | GET | /api/multiroom/status/{device_id} | multiroom_status | dict | 200,401,403,404,502,503 | nein | moeglich | nein | ja | tests/test_remote_260.py, tests/test_safety_fixes_160.py, tests/test_zone_changes.py |
| https-webgui | POST | /api/offline/preflight | offline_preflight | dict | 200,401,403,404,503 | ja | nein | nein | nein | tests/test_phase2_activation.py |
| https-webgui | GET | /api/offline/status | get_offline_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| https-webgui | GET | /api/play-history | play_history | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_history_timestamps.py, tests/test_play_history_robustness.py, tests/test_release_polish.py |
| https-webgui | POST | /api/play-history/event | record_play_history_event | dict | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_history_evidence_boundary.py |
| https-webgui | POST | /api/play-history/start | start_play_history | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_history_evidence_boundary.py, tests/test_history_timestamps.py, tests/test_play_history_robustness.py |
| https-webgui | POST | /api/play-history/{history_id}/stop | stop_play_history | dict | 200,401,403,404,409,503 | ja | nein | nein | nein | tests/test_history_evidence_boundary.py, tests/test_history_timestamps.py |
| https-webgui | GET | /api/preset-profiles | preset_profiles | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/preset-profiles | create_preset_profile | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/preset-profiles/{profile_id}/apply/{device_id} | apply_preset_profile | dict | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/presets/clone | clone_presets | dict | 200,400,401,403,404,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/presets/{device_id} | get_presets | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/presets/{device_id}/plan | preset_plan | dict | 200,400,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/presets/{device_id}/status | preset_status | dict | 200,401,403,404,422,503 | nein | moeglich | moeglich | ja | tests/test_high_impact_architecture.py, tests/test_preset_cloud.py |
| https-webgui | POST | /api/presets/{device_id}/sync | sync_local_presets | dict | 200,400,401,403,502,503 | ja | moeglich | moeglich | ja | tests/test_bugfix_251.py, tests/test_high_impact_architecture.py |
| https-webgui | DELETE | /api/presets/{device_id}/{button} | delete_preset | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_preset_transactions_200.py |
| https-webgui | POST | /api/presets/{device_id}/{button} | set_preset | dict | 200,400,401,403,404,503 | ja | moeglich | moeglich | ja | tests/test_authenticated_workflows.py, tests/test_bugfix_251.py, tests/test_final_hardware_gate.py, tests/test_high_impact_architecture.py, tests/test_preset_cloud.py |
| https-webgui | GET | /api/providers | providers | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_provider_framework_api.py |
| https-webgui | POST | /api/providers/{provider_id}/browse | browse | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| https-webgui | GET | /api/providers/{provider_id}/health | cached_health | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_provider_framework_api.py |
| https-webgui | POST | /api/providers/{provider_id}/health | health | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| https-webgui | POST | /api/providers/{provider_id}/metadata | metadata | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| https-webgui | POST | /api/providers/{provider_id}/resolve | resolve | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| https-webgui | POST | /api/providers/{provider_id}/search | search | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| https-webgui | GET | /api/quick-fixes | quick_fixes | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| https-webgui | POST | /api/quick-fixes/{quick_fix_id}/execute | quick_fix_execute | dict | 200,400,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/quick-fixes/{quick_fix_id}/preview | quick_fix_preview | dict | 200,400,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/radio-problems | recent_radio_problems | ProblemHistory | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/radio-reboots | configuration | handler-defined JSON | 200,401,403,503 | nein | nein | nein | nein | tests/test_radio_reboots_265.py |
| https-webgui | GET | /api/radio-reboots/jobs/{job_id} | status | handler-defined JSON | 200,401,403,404,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/radio-reboots/preview | preview | handler-defined JSON | 200,401,403,503 | ja | nein | nein | nein | tests/test_radio_reboots_265.py |
| https-webgui | PUT | /api/radio-reboots/schedule | schedule | handler-defined JSON | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_radio_reboots_265.py |
| https-webgui | POST | /api/radio-reboots/start | start | handler-defined JSON | 202,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_radio_reboots_265.py |
| https-webgui | GET | /api/readiness | readiness | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_phase4b_hardening.py, tests/test_release_candidate.py, tests/test_release_polish.py, tests/test_update_candidate_runtime_300.py |
| https-webgui | GET | /api/reference-setups | reference_setups | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/reference-setups/from-device/{device_id} | create_reference_setup | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/reference-setups/{setup_id}/apply/{device_id} | apply_reference_setup | dict | 200,401,403,404,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/restore/prepare | restore_prepare | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/restore/preview | restore_preview | dict | 200,400,401,403,503 | ja | nein | nein | nein | tests/test_large_system_backup.py |
| https-webgui | DELETE | /api/schedules | clear_schedules | dict | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_alarm_occurrences.py |
| https-webgui | GET | /api/schedules | schedules | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_alarm_occurrences.py, tests/test_multiroom_router.py, tests/test_play_history_robustness.py |
| https-webgui | POST | /api/schedules | create_schedule | dict | 200,401,403,422,503 | ja | nein | moeglich | ja | tests/test_alarm_occurrences.py, tests/test_final_hardware_gate.py, tests/test_multiroom_router.py |
| https-webgui | DELETE | /api/schedules/{schedule_id} | delete_schedule | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | tests/test_multiroom_router.py |
| https-webgui | POST | /api/schedules/{schedule_id} | update_schedule | dict | 200,401,403,404,422,503 | ja | nein | moeglich | ja | tests/test_alarm_occurrences.py, tests/test_multiroom_router.py |
| https-webgui | POST | /api/schedules/{schedule_id}/enable | enable_schedule | dict | 200,401,403,404,422,503 | ja | nein | moeglich | nein | tests/test_alarm_occurrences.py, tests/test_multiroom_router.py |
| https-webgui | POST | /api/schedules/{schedule_id}/trigger | trigger_schedule_now | dict | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_router.py, tests/test_station_playback_safety.py |
| https-webgui | GET | /api/services/catalog | services_catalog | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/settings/catalog | settings_catalog | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/setup-jobs | setup_jobs | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup-jobs | setup_job_create | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup-jobs/{job_id}/status | setup_job_status | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup/account/{device_id} | setup_local_account | dict[str, Any] | 200,400,401,403,404,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup/activation-playback/{device_id} | retry_setup_activation_playback | dict[str, Any] | 200,401,403,404,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup/cloud-route/{device_id} | setup_cloud_route | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/cloud-route/{device_id}/apply | apply_setup_cloud_route | dict[str, Any] | 200,400,401,403,404,409,410,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/cloud-route/{device_id}/rollback | rollback_setup_cloud_route | dict[str, Any] | 401,403,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup/cloud-route/{device_id}/verify | verify_setup_cloud_route | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | GET | /api/setup/devices | setup_devices | list[dict[str, Any]] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_batch_jobs.py |
| https-webgui | GET | /api/setup/jobs/latest | latest_setup_job | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_preview_shutdown.py |
| https-webgui | POST | /api/setup/jobs/start | start_setup_job | dict[str, Any] | 200,400,401,403,404,410,422,503 | ja | moeglich | moeglich | ja | tests/test_preview_shutdown.py, tests/test_setup_batch_jobs.py |
| https-webgui | GET | /api/setup/jobs/{job_id} | get_setup_job | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_preview_shutdown.py, tests/test_setup_batch_jobs.py |
| https-webgui | POST | /api/setup/jobs/{job_id}/cancel | cancel_setup_job | dict[str, Any] | 200,401,403,404,503 | ja | nein | moeglich | nein | tests/test_setup_batch_jobs.py |
| https-webgui | GET | /api/setup/plans/{device_id} | setup_plan | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup/plans/{device_id} | save_setup_plan | dict[str, Any] | 200,401,403,404,422,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/setup/rebuild/devices | available_devices | list[dict[str, Any]] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py, tests/test_setup_saved_marge_target.py |
| https-webgui | POST | /api/setup/rebuild/devices/{device_id}/audio-safety/verify | verify_audio_safety | dict[str, Any] | 200,400,401,403,502,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/rebuild/devices/{device_id}/ssh/activation/preview | ssh_activation_preview | dict[str, Any] | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/rebuild/devices/{device_id}/ssh/activation/start | ssh_activation_start | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/setup/rebuild/devices/{device_id}/ssh/status | ssh_status_live | dict[str, Any] | 200,401,403,502,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/rebuild/devices/{device_id}/ssh/status | ssh_status_preview | dict[str, Any] | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/rebuild/discover | discover_connected_radios | dict[str, Any] | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_setup_rebuild_160.py |
| https-webgui | GET | /api/setup/rebuild/jobs/latest | latest_job | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py |
| https-webgui | GET | /api/setup/rebuild/jobs/{job_id} | job_status | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py |
| https-webgui | POST | /api/setup/rebuild/jobs/{job_id}/cancel | cancel | dict[str, Any] | 200,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup/rebuild/jobs/{job_id}/rollback | rollback | dict[str, Any] | 200,401,403,404,503 | ja | moeglich | moeglich | ja | tests/test_setup_rebuild_160.py |
| https-webgui | POST | /api/setup/rebuild/network-reset/apply | network_reset_apply | dict[str, Any] | 200,401,403,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/rebuild/network-reset/preview | network_reset_preview | dict[str, Any] | 200,401,403,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/rebuild/preview | preview | dict[str, Any] | 200,400,401,403,503 | ja | moeglich | nein | ja | tests/test_setup_rebuild_160.py, tests/test_setup_saved_marge_target.py |
| https-webgui | GET | /api/setup/rebuild/profiles | profiles | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/setup/rebuild/server-targets | available_server_targets | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py |
| https-webgui | POST | /api/setup/rebuild/start | start | dict[str, Any] | 200,400,401,403,409,422,503 | ja | moeglich | moeglich | ja | tests/test_presentation_restore.py, tests/test_setup_presentation.py, tests/test_setup_rebuild_160.py |
| https-webgui | GET | /api/setup/rebuild/state-machine | machine | list[dict[str, object]] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/setup/wizard/apply/{device_id} | setup_wizard_apply | dict[str, Any] | 200,400,401,403,404,409,410,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/setup/wizard/preflight/{device_id} | setup_wizard_preflight | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_legacy_setup_preview.py |
| https-webgui | GET | /api/setup/wizard/server-info | setup_wizard_server_info | dict[str, Any] | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_recovery_profiles_setup.py |
| https-webgui | POST | /api/setup/wizard/service-status | record_browser_service_status | dict[str, Any] | 200,400,401,403,422,503 | ja | nein | nein | nein | tests/test_recovery_profiles_setup.py |
| https-webgui | GET | /api/ssh/remote-services-file | download_remote_services_file | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_ssh_remote_services.py |
| https-webgui | GET | /api/stations | stations | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_internal_activation_streams.py, tests/test_station_entry.py |
| https-webgui | POST | /api/stations | add_station | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | tests/test_multiroom_router.py, tests/test_preset_cloud.py, tests/test_station_entry.py |
| https-webgui | GET | /api/stations/online-artwork | online_station_artwork | RedirectResponse | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_bugfix_251.py |
| https-webgui | GET | /api/stations/search-online | search_online_stations | list[dict] | 200,401,403,409,503 | nein | moeglich | nein | ja | tests/test_offline_mode.py |
| https-webgui | POST | /api/stations/upload | upload_station_file | dict | 200,400,401,403,413,503 | ja | nein | moeglich | nein | tests/test_phase4b_hardening.py |
| https-webgui | GET | /api/stations/{station_id}/artwork | station_artwork | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| https-webgui | GET | /api/stations/{station_id}/artwork/image | station_artwork_image | RedirectResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| https-webgui | GET | /api/stations/{station_id}/logo-status | station_logo_status | dict | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| https-webgui | GET | /api/stats/playback | playback_stats | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_history_timestamps.py, tests/test_lab_learning_302.py, tests/test_listening_stats_300.py, tests/test_multiroom_router.py, tests/test_play_history_robustness.py, tests/test_room_observations.py, tests/test_stats_internal_playback_exclusion.py |
| https-webgui | GET | /api/stereo-pairing/research | stereo_pairing_research | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/support-bundle | global_support_bundle | StreamingResponse | 200,401,403,413,503 | nein | nein | nein | nein | tests/test_release_hardening.py |
| https-webgui | GET | /api/system/healthcheck | system_healthcheck | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_passive_system_health.py, tests/test_release_hardening.py, tests/test_release_polish.py |
| https-webgui | GET | /api/system/service-health | system_service_health | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_webui_smoke.py |
| https-webgui | GET | /api/system/service-preview | service_preview | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py |
| https-webgui | GET | /api/system/settings | system_settings | dict | 200,401,403,503 | nein | nein | nein | ja | tests/test_high_impact_architecture.py, tests/test_ui_languages_300.py, tests/test_version_metadata.py, tests/test_webui_smoke.py |
| https-webgui | POST | /api/system/settings | save_system_settings | dict | 200,400,401,403,503 | ja | nein | moeglich | ja | tests/test_bugfix_251.py, tests/test_final_hardware_gate.py, tests/test_lab_hub_playback_browser.py, tests/test_lab_tools_browser.py, tests/test_offline_inventory_journey.py, tests/test_smart_player_browser.py, tests/test_ui_languages_300.py, tests/test_webui_smoke.py |
| https-webgui | POST | /api/system/warnings/ack | acknowledge_first_run_warning | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/telemetry | telemetry | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/telemetry | ingest_telemetry | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| https-webgui | GET | /api/telemetry/summary | telemetry_summary | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/telnet/commands | telnet_commands | list[dict] | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | POST | /api/update/admin/install | install | handler-defined JSON | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_scope_300.py, tests/test_update_admin_300.py |
| https-webgui | GET | /api/update/admin/status | status | handler-defined JSON | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/update/check | run_update_check | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_offline_mode.py, tests/test_update_check.py |
| https-webgui | GET | /api/update/official | official_update_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_official_updates_300.py |
| https-webgui | POST | /api/update/official/check | official_update_check | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_official_updates_300.py |
| https-webgui | GET | /api/update/status | update_status | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /api/updates/local/prepare | update_local_prepare | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/updates/local/preview | update_local_preview | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /api/version | api_version | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_phase4b_hardening.py, tests/test_release_candidate.py, tests/test_release_polish.py, tests/test_release_publication_300.py, tests/test_token_boundary.py |
| https-webgui | POST | /api/version/publication-refresh | version_publication_refresh | dict[str, Any] | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_publication_300.py |
| https-webgui | GET | /api/webhooks | list_webhooks | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| https-webgui | POST | /api/webhooks | create_webhook | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /api/webhooks/validate | webhook_validate | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | DELETE | /api/webhooks/{endpoint_id} | delete_webhook | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | PUT | /api/webhooks/{endpoint_id} | update_webhook | dict | 200,400,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /api/webhooks/{endpoint_id}/test | test_webhook | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | GET | /auth/automation | management_page | Response | 200,400,401,403,404,503 | nein | nein | nein | nein | tests/test_browser_security_headers.py |
| https-webgui | GET | /auth/login | login_page | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py |
| https-webgui | POST | /auth/login | login | Response | 200,400,401,403,404,429,503 | ja | nein | moeglich | nein | tests/test_admin_boundary.py, tests/test_admin_request_limits.py, tests/test_lab_tools_weather.py, tests/test_runtime_probe.py |
| https-webgui | POST | /auth/logout | logout | Response | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_admin_boundary.py, tests/test_authenticated_workflows.py |
| https-webgui | GET | /auth/session | session | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py |
| https-webgui | GET | /auth/tokens | list_tokens | Response | 200,400,401,403,404,503 | nein | nein | nein | nein | tests/test_admin_request_limits.py, tests/test_token_boundary.py |
| https-webgui | POST | /auth/tokens | issue_token | Response | 200,201,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_admin_request_limits.py, tests/test_token_boundary.py |
| https-webgui | DELETE | /auth/tokens/{identifier} | revoke_token | Response | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_token_boundary.py |
| https-webgui | POST | /auth/tokens/{identifier}/rotate | rotate_token | Response | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_token_boundary.py |
| https-webgui | GET | /bmx/orion/now-playing | now_playing | handler-defined JSON | 200 | nein | moeglich | nein | ja | kein statischer Treffer |
| https-webgui | GET | /bmx/orion/now-playing/station/{station_id} | now_playing | handler-defined JSON | 200 | nein | moeglich | nein | ja | tests/test_airplay_display_session_315.py, tests/test_airplay_timed_lab_station_500.py, tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_research_state_api_160.py, tests/test_station_metadata.py |
| https-webgui | POST | /bmx/orion/reporting | reporting | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_research_state_api_160.py |
| https-webgui | POST | /bmx/orion/reporting/station/{station_id} | reporting | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_airplay_display_session_315.py, tests/test_airplay_timed_lab_station_500.py, tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_release_polish.py, tests/test_reporting_resilience_260.py, tests/test_research_state_api_160.py, tests/test_station_metadata.py |
| https-webgui | GET | /bmx/radiobrowser/v1/now-playing/station/{uuid} | bmx_radiobrowser_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /bmx/radiobrowser/v1/playback/station/{uuid} | bmx_radiobrowser_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | POST | /bmx/radiobrowser/v1/reporting/station/{uuid} | bmx_radiobrowser_station | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /bmx/registry/servicesAvailability | bmx_services_availability | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /bmx/registry/v1/introspect | provider_discovery | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| https-webgui | GET | /bmx/registry/v1/services | bmx_registry | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_preset_cloud.py |
| https-webgui | GET | /bmx/registry/v1/servicesAvailability | bmx_services_availability | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| https-webgui | GET | /bmx/resolve | bmx_resolve | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | POST | /bmx/resolve | bmx_resolve | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /bmx/tunein/v1/favorite/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | POST | /bmx/tunein/v1/favorite/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /bmx/tunein/v1/now-playing/station/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /bmx/tunein/v1/playback/station/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | POST | /bmx/tunein/v1/reporting/station/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /core02/svc-bmx-adapter-orion/prod/orion/station | orion_station | handler-defined JSON | 200 | nein | nein | moeglich | nein | tests/test_live_radio_reconnect_260.py, tests/test_research_state_api_160.py |
| https-webgui | POST | /core02/svc-bmx-adapter-orion/prod/orion/token | orion_token | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /getServiceSettings | service_settings | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /getServiceSettings | service_settings | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /group | group_state | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| https-webgui | POST | /group/create | group_create | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| https-webgui | POST | /group/delete | group_delete | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| https-webgui | POST | /group/update | group_update | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| https-webgui | GET | /live | live | dict[str, bool] | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_route_authorization.py, tests/test_update_health_routing.py |
| https-webgui | GET | /ready | ready | JSONResponse | 200,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_request_observability.py, tests/test_route_authorization.py, tests/test_runtime_probe.py, tests/test_update_health_routing.py |
| https-webgui | GET | /reboots | reboot_page | handler-defined JSON | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /remote/{device_id} | remote | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_browser_security_headers.py, tests/test_remote_browser_260.py, tests/test_version_metadata.py, tests/test_webui_smoke.py |
| https-webgui | GET | /serviceSettings | service_settings | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | POST | /serviceSettings | service_settings | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| https-webgui | POST | /setMusicServiceAccount | set_music_service_account | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | POST | /setMusicServiceOAuthAccount | set_music_service_oauth_account | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | GET | /stationInfo | station_info | handler-defined JSON | 200 | nein | moeglich | nein | ja | tests/test_release_polish.py |
| https-webgui | POST | /streaming/account/{account_id}/device/ | streaming_add_device | handler-defined JSON | 201 | ja | nein | moeglich | nein | tests/test_preset_cloud.py, tests/test_protocol_identity.py |
| https-webgui | DELETE | /streaming/account/{account_id}/device/{device_id} | streaming_delete_device | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | GET | /streaming/account/{account_id}/device/{device_id} | streaming_get_device | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | PUT | /streaming/account/{account_id}/device/{device_id} | streaming_put_device | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py, tests/test_request_log_privacy.py |
| https-webgui | POST | /streaming/account/{account_id}/device/{device_id}/heartbeat | streaming_device_keepalive | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | POST | /streaming/account/{account_id}/device/{device_id}/keepalive | streaming_device_keepalive | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| https-webgui | PUT | /streaming/account/{account_id}/device/{device_id}/preset/{button} | put_preset | handler-defined JSON | 200 | ja | nein | moeglich | nein | tests/test_preset_transactions_200.py |
| https-webgui | GET | /streaming/account/{account_id}/device/{device_id}/presets | streaming_device_presets | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_preset_projection.py, tests/test_preset_cloud.py |
| https-webgui | POST | /streaming/account/{account_id}/device/{device_id}/presets/{button} | put_preset | handler-defined JSON | 200 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | PUT | /streaming/account/{account_id}/device/{device_id}/presets/{button} | put_preset | handler-defined JSON | 200 | ja | nein | moeglich | nein | kein statischer Treffer |
| https-webgui | POST | /streaming/account/{account_id}/device/{device_id}/recent | streaming_device_recent | handler-defined JSON | 201 | ja | moeglich | nein | ja | tests/test_preset_cloud.py |
| https-webgui | GET | /streaming/account/{account_id}/device/{device_id}/recents | streaming_device_recents | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /streaming/account/{account_id}/full | streaming_account_full | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_device_documents.py, tests/test_cloud_preset_projection.py, tests/test_preset_cloud.py, tests/test_release_polish.py |
| https-webgui | GET | /streaming/account/{account_id}/presets/all | streaming_account_presets | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_protocol_identity.py |
| https-webgui | GET | /streaming/account/{account_id}/provider_settings | streaming_provider_settings | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py, tests/test_provider_observation.py, tests/test_release_polish.py |
| https-webgui | GET | /streaming/account/{account_id}/sources | streaming_account_sources | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /streaming/device/{device_id}/streaming_token | streaming_token | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /streaming/provider-discovery | provider_discovery | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /streaming/sourceproviders | streaming_sourceproviders | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_browser_security_headers.py, tests/test_device_ingress.py, tests/test_preset_cloud.py, tests/test_release_polish.py, tests/test_route_authorization.py |
| https-webgui | POST | /streaming/support/power_on | streaming_power_on | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_admin_boundary.py |
| https-webgui | GET | /v1/blacklist/{device_id} | device_blacklist | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_device_ingress.py, tests/test_preset_cloud.py |
| https-webgui | POST | /v1/blacklist/{device_id} | device_blacklist | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| https-webgui | GET | /v1/systems/devices/{device_id} | marge_full | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| https-webgui | GET | /v1/systems/devices/{device_id}/presets | marge_presets | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_preset_projection.py, tests/test_phase2_activation.py, tests/test_preset_cloud.py |
| https-webgui | GET | /v1/systems/devices/{device_id}/sources | marge_sources | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/airplay-bridge/runtime/start | runtime_start | JSONResponse | 200,202,400,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_airplay_runtime_api_315.py |
| webgui | GET | /api/airplay-bridge/runtime/status | runtime_status | JSONResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_airplay_runtime_api_315.py |
| webgui | POST | /api/airplay-bridge/runtime/stop | runtime_stop | JSONResponse | 200,202,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/airplay-bridge/status | status | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_airplay_bridge_300.py |
| webgui | GET | /api/airplay-bridge/timed/status | timed_runtime_status | JSONResponse | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/announcements/jobs | announcement_job_create | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/announcements/preview | announcement_preview | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/announcements/status | get_announcements_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_announcements.py, tests/test_local_test_expansion.py |
| webgui | GET | /api/artwork-cache/{cache_key} | cached_artwork | FileResponse | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| webgui | POST | /api/backup/create | system_backup_create | dict | 200,401,403,503,507 | ja | nein | nein | nein | tests/test_authenticated_workflows.py |
| webgui | POST | /api/backup/preview | system_backup_preview | dict | 200,400,401,403,503 | ja | nein | nein | nein | tests/test_large_system_backup.py |
| webgui | POST | /api/backup/restore | system_backup_restore | dict | 200,400,401,403,409,503 | ja | nein | moeglich | nein | tests/test_authenticated_workflows.py |
| webgui | GET | /api/backups | list_backups | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_large_system_backup.py |
| webgui | POST | /api/backups/create | create_backup | dict | 200,401,403,503,507 | ja | nein | nein | nein | tests/test_large_system_backup.py |
| webgui | GET | /api/battery/latest | latest_battery_states | list[dict] | 200,401,403,410,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| webgui | POST | /api/battery/patch/{device_id}/apply | battery_patch_apply | dict | 200,401,403,409,502,503 | ja | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| webgui | POST | /api/battery/patch/{device_id}/dry-run | battery_patch_dry_run | dict | 200,401,403,404,503 | ja | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| webgui | POST | /api/battery/patch/{device_id}/rollback | battery_patch_rollback | dict | 200,401,403,409,502,503 | ja | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| webgui | GET | /api/battery/status/{device_id} | battery_patch_status | dict | 200,401,403,404,503 | nein | moeglich | nein | ja | tests/test_battery_diagnosis.py |
| webgui | GET | /api/device-capabilities/{device_id} | get_device_capabilities | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py |
| webgui | DELETE | /api/device-capabilities/{device_id}/overrides/{capability_key} | delete_device_capability_override | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/device-capabilities/{device_id}/overrides/{capability_key} | set_device_capability_override | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/device-interactions | list_device_interactions | dict | 200,401,403,503 | nein | nein | nein | ja | tests/test_offline_inventory_journey.py |
| webgui | GET | /api/device-models | get_device_models | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| webgui | GET | /api/devices | list_devices | list[dict] | 200,401,403,409,503 | nein | moeglich | moeglich | ja | tests/test_admin_boundary.py, tests/test_device_crud_api.py, tests/test_device_list_degraded_cache.py, tests/test_device_scan_api.py, tests/test_multiroom_router.py, tests/test_phase3b_protected_access.py, tests/test_runtime_probe.py, tests/test_verified_reachability.py |
| webgui | POST | /api/devices | add_device | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_device_crud_api.py, tests/test_final_hardware_gate.py, tests/test_maintenance_reboot.py, tests/test_multiroom_router.py, tests/test_network_action_preflight.py, tests/test_phase3_soundbig_validation.py, tests/test_play_history_robustness.py, tests/test_recovery_profiles_setup.py, tests/test_safety_fixes_160.py |
| webgui | GET | /api/devices/health | devices_health | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_device_list_degraded_cache.py, tests/test_offline_inventory_journey.py |
| webgui | GET | /api/devices/live-comparison | device_live_comparison | dict | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_cached_device_comparison.py |
| webgui | POST | /api/devices/radio-log/capture-batch | capture_radio_logs_batch | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/devices/scan | scan_devices | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_device_scan_api.py |
| webgui | GET | /api/devices/status-badges | device_status_badges | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_device_readiness_300.py, tests/test_safety_fixes_160.py |
| webgui | GET | /api/devices/ui-capabilities | device_ui_capabilities | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| webgui | DELETE | /api/devices/{device_id} | remove_device | dict | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_device_crud_api.py |
| webgui | GET | /api/devices/{device_id}/action-journal | device_action_journal | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py, tests/test_offline_inventory_journey.py |
| webgui | GET | /api/devices/{device_id}/airplay-readiness | airplay_readiness | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| webgui | POST | /api/devices/{device_id}/airplay-readiness/probe | probe_airplay_readiness | dict[str, Any] | 200,401,403,409,502,503 | ja | moeglich | moeglich | ja | tests/test_research_state_api_160.py |
| webgui | GET | /api/devices/{device_id}/artwork | device_artwork | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| webgui | GET | /api/devices/{device_id}/artwork/image | device_artwork_image | RedirectResponse | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/backup/plan | backup_plan | dict | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/bass-capabilities | bass_capabilities_probe | dict | 200,400,401,403,404,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/battery/diagnose | battery_diagnose | dict | 200,401,403,404,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | GET | /api/devices/{device_id}/battery/patch-plan | battery_patch_plan | dict | 200,401,403,503 | nein | nein | nein | ja | tests/test_final_hardware_gate.py |
| webgui | POST | /api/devices/{device_id}/battery/probe | battery_probe | dict | 200,401,403,410,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/diagnostics/readiness | device_readiness_probe | dict | 200,400,401,403,503 | ja | moeglich | nein | ja | tests/test_device_readiness_300.py |
| webgui | GET | /api/devices/{device_id}/diagnostics/timeline | diagnostics_timeline | dict[str, Any] | 200,400,401,403,503 | nein | nein | nein | nein | tests/test_contract_quality_audit_160.py, tests/test_research_state_api_160.py |
| webgui | POST | /api/devices/{device_id}/display-recovery/plan | display_recovery_plan | dict | 200,400,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/display/direct-select | display_direct_select | dict | 200,400,401,403,409,503 | ja | moeglich | nein | ja | tests/test_direct_select_transaction.py |
| webgui | POST | /api/devices/{device_id}/display/metadata-preview | display_metadata_preview | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | tests/test_direct_select_transaction.py |
| webgui | POST | /api/devices/{device_id}/display/settings | save_device_display_settings | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/factory-fix | factory_fix | dict[str, Any] | 401,403,410,422,503 | ja | nein | nein | nein | tests/test_setup_batch_jobs.py |
| webgui | GET | /api/devices/{device_id}/host-config | device_host_config | dict | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/key | send_key_command | dict | 200,401,403,503 | ja | moeglich | nein | ja | tests/test_display_emulator.py, tests/test_high_impact_architecture.py, tests/test_phase3_soundbig_validation.py, tests/test_play_history_robustness.py |
| webgui | GET | /api/devices/{device_id}/live-reconnect | live_reconnect_preference | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_reconnect_attempt_history.py |
| webgui | PUT | /api/devices/{device_id}/live-reconnect | set_live_reconnect_preference | dict | 200,401,403,404,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/devices/{device_id}/live-summary | device_live_summary | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_cached_device_comparison.py |
| webgui | PUT | /api/devices/{device_id}/maintenance-reboot | configure_maintenance_reboot | dict | 200,401,403,409,422,503 | ja | nein | moeglich | nein | tests/test_maintenance_reboot.py |
| webgui | POST | /api/devices/{device_id}/maintenance-reboot/run | run_safe_maintenance_reboot | dict | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | tests/test_maintenance_reboot.py |
| webgui | POST | /api/devices/{device_id}/media/list-servers | list_media_servers | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/devices/{device_id}/metadata | metadata | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| webgui | GET | /api/devices/{device_id}/metadata/clock | clock_metadata_preference | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_display_layout.py, tests/test_research_state_api_160.py |
| webgui | PUT | /api/devices/{device_id}/metadata/clock | update_clock_metadata_preference | dict[str, Any] | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_patch_display_browser.py, tests/test_playback_clock_260.py, tests/test_remote_260.py, tests/test_research_state_api_160.py |
| webgui | GET | /api/devices/{device_id}/metadata/display | display_metadata_preference | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_display_layout.py, tests/test_station_metadata.py |
| webgui | PUT | /api/devices/{device_id}/metadata/display | update_display_metadata_preference | dict[str, Any] | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_patch_display_browser.py, tests/test_station_metadata.py |
| webgui | POST | /api/devices/{device_id}/metadata/display/inspect | inspect_patch_display | dict[str, Any] | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | tests/test_patch_display_api.py, tests/test_patch_display_browser.py |
| webgui | PUT | /api/devices/{device_id}/metadata/display/profile | update_patch_display | dict[str, Any] | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_patch_display_api.py, tests/test_patch_display_browser.py |
| webgui | PUT | /api/devices/{device_id}/metadata/live | update_live_metadata | dict[str, Any] | 200,401,403,409,422,503 | ja | moeglich | nein | ja | tests/test_research_state_api_160.py |
| webgui | POST | /api/devices/{device_id}/migrate-id | migrate_device_id | dict | 200,400,401,403,409,503 | ja | nein | moeglich | nein | tests/test_lab_room_state.py |
| webgui | GET | /api/devices/{device_id}/playback-health | playback_health | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| webgui | GET | /api/devices/{device_id}/policy | get_device_policy | dict | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_device_list_degraded_cache.py, tests/test_portable_safe_mode.py |
| webgui | PUT | /api/devices/{device_id}/policy | update_device_policy | dict | 200,400,401,403,404,503 | ja | nein | moeglich | ja | tests/test_portable_safe_mode.py |
| webgui | POST | /api/devices/{device_id}/power/{action} | device_power_action | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/presets/download | download_device_presets | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_preset_transactions_200.py |
| webgui | POST | /api/devices/{device_id}/probe-info | probe_device_info | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_verified_reachability.py |
| webgui | GET | /api/devices/{device_id}/provider-health | provider_health | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| webgui | GET | /api/devices/{device_id}/provider-status | device_provider_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| webgui | POST | /api/devices/{device_id}/radio-log/capture | capture_radio_logs | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/devices/{device_id}/radio-log/sources | radio_log_sources | dict | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/recovery/{action} | device_recovery_action | dict | 200,400,401,403,409,410,422,503 | ja | moeglich | nein | ja | tests/test_persistent_ssh_transaction.py, tests/test_recovery_profiles_setup.py |
| webgui | GET | /api/devices/{device_id}/remote-state | remote_state | dict | 200,401,403,409,502,503 | nein | moeglich | moeglich | ja | tests/test_remote_260.py, tests/test_remote_volume_contract.py |
| webgui | POST | /api/devices/{device_id}/rename | rename_device | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_settings_contract.py, tests/test_settings_write_safety.py, tests/test_token_boundary.py |
| webgui | GET | /api/devices/{device_id}/reporting | reporting | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| webgui | GET | /api/devices/{device_id}/restrictions | restrictions | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_research_state_api_160.py |
| webgui | GET | /api/devices/{device_id}/settings | device_settings | dict | 200,401,403,409,503 | nein | moeglich | moeglich | ja | tests/test_settings_write_safety.py |
| webgui | POST | /api/devices/{device_id}/settings-apply | apply_changed_device_settings | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_bugfix_251.py, tests/test_device_settings_200.py, tests/test_settings_contract.py, tests/test_settings_write_safety.py |
| webgui | POST | /api/devices/{device_id}/settings/{setting} | set_device_setting | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_authenticated_workflows.py, tests/test_lab_routine_handoffs.py, tests/test_settings_contract.py, tests/test_settings_write_safety.py, tests/test_token_boundary.py |
| webgui | POST | /api/devices/{device_id}/setup/live-test | setup_live_test | dict[str, Any] | 200,400,401,403,404,409,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/sources/name-plan | source_name_plan | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/ssh-log/capture | capture_ssh_logs | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/devices/{device_id}/standby-clock/jobs/{job_id} | device_standby_clock_job | dict | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py |
| webgui | POST | /api/devices/{device_id}/standby-clock/restore | device_standby_clock_restore | dict | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/devices/{device_id}/standby-clock/status | device_standby_clock_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py |
| webgui | GET | /api/devices/{device_id}/state | device_state | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_diagnostic_settings_snapshot.py, tests/test_high_impact_architecture.py |
| webgui | POST | /api/devices/{device_id}/station/add-native | native_station_add | dict | 200,202,400,401,403,404,409,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/station/search-native | native_station_search | dict | 200,400,401,403,404,409,502,503 | ja | moeglich | nein | ja | tests/test_native_search_safety.py |
| webgui | POST | /api/devices/{device_id}/stations/{station_id}/play | play_station_on_device | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_high_impact_architecture.py, tests/test_lab_routine_handoffs.py, tests/test_phase3_soundbig_validation.py, tests/test_preset_cloud.py, tests/test_station_audio_lock_300.py |
| webgui | GET | /api/devices/{device_id}/support-bundle | support_bundle | StreamingResponse | 200,401,403,413,503 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| webgui | POST | /api/devices/{device_id}/telemetry/probe | probe_device_telemetry | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/devices/{device_id}/telnet/capabilities | device_telnet_capabilities | dict | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_maintenance_operator_journey.py |
| webgui | GET | /api/devices/{device_id}/telnet/jobs/{job_id} | device_telnet_job | dict | 200,401,403,404,503 | nein | moeglich | moeglich | ja | tests/test_maintenance_operator_journey.py |
| webgui | POST | /api/devices/{device_id}/telnet/plan | device_telnet_plan | dict | 200,400,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/telnet/reboot | device_telnet_reboot_job | dict | 200,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_network_action_preflight.py |
| webgui | GET | /api/devices/{device_id}/wireless-profiles | wireless_profiles | dict | 200,401,403,409,503 | nein | moeglich | nein | ja | tests/test_wireless_diagnostics_safety.py |
| webgui | POST | /api/devices/{device_id}/wireless-profiles | add_wireless_profile | dict | 200,202,400,401,403,404,409,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/wireless-survey | wireless_survey | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/devices/{device_id}/zone/status | zone_status_probe | dict | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | GET | /api/diagnostics/emulation-gaps | diagnostics_emulation_gaps | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| webgui | GET | /api/diagnostics/support-bundle | diagnostics_support_bundle | StreamingResponse | 200,401,403,404,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/diagnostics/system/export | diagnostics_system_export | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/diagnostics/system/preview | diagnostics_system_preview | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/diagnostics/telemetry/export | diagnostics_telemetry_export | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| webgui | GET | /api/diagnostics/telemetry/report | diagnostics_telemetry_report | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| webgui | GET | /api/diagnostics/telemetry/summary | diagnostics_telemetry_summary | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| webgui | POST | /api/discovery/ssdp | discovery_ssdp | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/discovery/test | discovery_test | dict | 200,401,403,503 | nein | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/display/metadata-modes | display_metadata_modes | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/dlna/discover | dlna_discover | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/dlna/library/discover | discover | dict[str, object] | 200,400,401,403,404,409,422,503 | ja | nein | nein | ja | tests/test_dlna_discovery_safety.py, tests/test_dlna_loopback.py |
| webgui | GET | /api/dlna/servers | servers | dict[str, object] | 200,400,401,403,404,409,422,503 | nein | nein | nein | nein | tests/test_dlna_discovery_safety.py, tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_release_scope_300.py |
| webgui | POST | /api/dlna/servers | connect | dict[str, str] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_dlna_media_formats.py |
| webgui | DELETE | /api/dlna/servers/{server_id} | forget | dict[str, bool] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/dlna/servers/{server_id}/browse | browse | dict[str, object] | 200,400,401,403,404,409,422,503 | ja | nein | nein | ja | tests/test_dlna_library_300.py |
| webgui | POST | /api/dlna/servers/{server_id}/items | import_item | dict[str, object] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | ja | tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_dlna_relay_lifecycle.py, tests/test_dlna_virtual_playback.py |
| webgui | POST | /api/dlna/settings | settings | dict[str, bool] | 200,400,401,403,404,409,422,503 | ja | nein | moeglich | nein | tests/test_dlna_discovery_safety.py, tests/test_dlna_library_300.py, tests/test_dlna_loopback.py, tests/test_dlna_media_formats.py, tests/test_dlna_virtual_playback.py, tests/test_release_scope_300.py |
| webgui | GET | /api/dlna/status | get_dlna_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| webgui | GET | /api/events | get_events | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| webgui | POST | /api/events/test | create_test_event | dict | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_maintenance_operator_journey.py |
| webgui | GET | /api/features/docs/{document_id} | feature_documentation | Response | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_phase2_activation.py |
| webgui | GET | /api/features/status | feature_status | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_phase2_activation.py |
| webgui | GET | /api/health | health | dict[str, str | bool] | 200,401,403,503 | nein | nein | nein | nein | tests/test_diagnostic_io_isolation.py, tests/test_maintenance_reboot.py, tests/test_masterlog_setup_mode.py, tests/test_release_candidate.py, tests/test_runtime_probe.py, tests/test_version_metadata.py |
| webgui | POST | /api/health/center | run_health_center | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_maintenance_operator_journey.py |
| webgui | GET | /api/health/center/latest | health_center_latest | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_maintenance_operator_journey.py, tests/test_radio_health_summary.py |
| webgui | GET | /api/keys | key_commands | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/announcements/check | notice_check | lab.Preview | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/announcements/play | notice_play | lab.Receipt | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/audio/observe | inspect_audio_targets | AudioReport | 200,401,403,404,409,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/buttons | read | bindings.View | 200,401,403,409,422,503 | ja | nein | nein | ja | tests/test_lab_buttons.py, tests/test_lab_buttons_browser.py |
| webgui | POST | /api/lab/buttons/apply | apply | dict[str, Any] | 200,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_lab_buttons.py, tests/test_lab_buttons_browser.py |
| webgui | POST | /api/lab/buttons/save | edit | bindings.View | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_buttons.py, tests/test_lab_buttons_browser.py |
| webgui | POST | /api/lab/devices/{device_id}/factory-reset | lab_factory_reset | dict | 200,400,401,403,409,422,502,503 | ja | moeglich | nein | ja | tests/test_bugfix_251.py, tests/test_factory_reset_outcomes.py, tests/test_network_reset_contract.py |
| webgui | POST | /api/lab/diary | diary | dict[str, Any] | 200,401,403,409,422,503 | ja | nein | nein | ja | tests/test_lab_diary.py, tests/test_lab_diary_browser.py, tests/test_lab_listening_consistency.py |
| webgui | POST | /api/lab/diary/recording | recording | dict[str, bool] | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_diary.py, tests/test_lab_diary_browser.py, tests/test_lab_listening_consistency.py |
| webgui | POST | /api/lab/firmware/accessory-history | inspect_accessory_history | accessory_history.History | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/firmware/zone/observe | inspect_zone | ZoneObservation | 200,401,403,404,409,422,502,503,504 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/firmware/{device_id}/{operation} | inspect_radio | lab.Report | 200,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/learning/display-preview | preview | handler-defined JSON | 200,401,403,409,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/lab/learning/display-profiles | profiles | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/learning/display-profiles | save_profile | handler-defined JSON | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | DELETE | /api/lab/learning/display-profiles/{profile_id} | remove_profile | handler-defined JSON | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/lab/learning/media-check | media_check | dict[str, int | bool] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/lab/learning/simulator | scenarios | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/learning/simulator | run_simulator | handler-defined JSON | 200,401,403,409,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/learning/window-check | window_check | dict[str, int | bool | str] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/music-assistant/audition | audition_track | Response | 200,400,401,403,404,409,422,429,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/music-assistant/tracks | tracks | Response | 200,400,401,403,404,409,422,429,502,503,504 | ja | nein | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/native-media/catalog | catalog | CatalogPage | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/native-media/library | library | Tracks | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/native-media/library/{item_id}/favorite | favorite | Track | 200,401,403,409,422,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/lab/native-media/{device_id}/album | album_command | AlbumResult | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/native-media/{device_id}/browse | browse_library | LivePage | 200,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/port-probe | lab_port_probe | dict | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| webgui | GET | /api/lab/provider-observation | cached_spotify_signals | SpotifyObservation | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/provider-observation/sample | measure_sample | SampleQuality | 200,400,401,403,404,408,409,413,415,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/lab/radio-patches | index | dict[str, object] | 200,401,403,503 | nein | nein | nein | nein | tests/test_radio_patch_policy.py |
| webgui | GET | /api/lab/radio-patches/{device_id}/selection | selection | dict[str, object] | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_radio_patch_policy.py |
| webgui | PUT | /api/lab/radio-patches/{device_id}/selection | save_selection | dict[str, object] | 200,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/radio-watch/catalog | error_catalog | list[CatalogEntry] | 200,401,403,409,422,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/radio-watch/{device_id}/sample | watch_sample | Sample | 200,401,403,404,409,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/reception | catalogue | JSONResponse | 200,401,403,409,422,503 | nein | nein | nein | nein | tests/test_lab_tools_reception.py, tests/test_lab_tools_reception_browser.py |
| webgui | POST | /api/lab/reception/{kind} | adjust | JSONResponse | 200,401,403,409,415,422,503 | ja | nein | moeglich | nein | tests/test_lab_tools_reception.py, tests/test_lab_tools_reception_browser.py |
| webgui | GET | /api/lab/room-favorites/groups | list_groups | list[favorites.SavedGroup] | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/room-favorites/groups | save_group | favorites.SavedGroup | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/room-favorites/groups/status | group_status | favorites.GroupStatus | 200,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | GET | /api/lab/room-favorites/slots/{device_id} | list_slots | favorites.Bank | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/room-favorites/slots/{device_id} | edit_slot | favorites.Bank | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/routines/{device_id} | list_routines | dict[str, Any] | 200,401,403,409,422,503 | nein | nein | nein | ja | tests/test_lab_automation_browser.py, tests/test_lab_routines.py, tests/test_lab_tools_browser.py |
| webgui | POST | /api/lab/routines/{device_id} | change_routine | dict[str, Any] | 200,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_lab_automation_browser.py, tests/test_lab_routines.py, tests/test_lab_tools_browser.py |
| webgui | POST | /api/lab/scenes/edit | edit_scene | SavedGroup | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_scenes.py, tests/test_scenario_confirmation.py |
| webgui | POST | /api/lab/scenes/remove | remove_scene | GroupRef | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_scenes.py, tests/test_scenario_confirmation.py |
| webgui | POST | /api/lab/smart/diagnostics | diagnostics | dict[str, object] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/smart/timeline | timeline | dict[str, Any] | 200,401,403,409,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/smart/{device_id}/profile | profile | smart_profile.Profile | 200,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/smart/{device_id}/recall | recall | dict[str, Any] | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/status | get_lab_status | dict[str, object] | 200,401,403,503 | nein | nein | nein | nein | tests/test_lab_radio_hub_boundary.py, tests/test_local_test_expansion.py |
| webgui | POST | /api/lab/stereo/check | stereo_check | Preview | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/lab/stereo/run | stereo_run | StereoResult | 200,401,403,404,409,413,422,502,503,504 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/tools/{device_id}/network | link_history | dict[str, Any] | 200,401,403,409,422,503 | nein | nein | nein | ja | tests/test_lab_network_browser.py, tests/test_lab_observations.py |
| webgui | POST | /api/lab/tools/{device_id}/network/clear | clear_trace | dict[str, bool] | 200,401,403,409,422,503 | ja | nein | moeglich | ja | tests/test_lab_network_browser.py, tests/test_lab_observations.py |
| webgui | POST | /api/lab/tools/{device_id}/observe | observe_room | dict[str, Any] | 200,401,403,404,409,422,502,503,504 | ja | moeglich | moeglich | ja | tests/test_lab_network_browser.py, tests/test_lab_observations.py |
| webgui | GET | /api/lab/weather | clock | JSONResponse | 200,401,403,409,422,503 | nein | nein | nein | nein | tests/test_lab_tools_weather.py |
| webgui | POST | /api/lab/weather | record | JSONResponse | 200,401,403,409,422,503 | ja | nein | moeglich | nein | tests/test_lab_tools_weather.py |
| webgui | POST | /api/lab/weather/clear | clear_observation | JSONResponse | 200,401,403,409,422,503 | ja | nein | moeglich | nein | tests/test_lab_tools_weather.py |
| webgui | GET | /api/lab/workbench/devices | devices | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/lab/workbench/devices/{device_id}/listening.csv | listening | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | GET | /api/lab/workbench/devices/{device_id}/overview | overview | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/workbench/devices/{device_id}/qr | remote_qr | handler-defined JSON | 200,401,403,404,409,422,503 | ja | nein | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/workbench/devices/{device_id}/recent/{history_id}/play | replay | handler-defined JSON | 200,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/workbench/devices/{device_id}/snapshots | snapshots | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | POST | /api/lab/workbench/devices/{device_id}/snapshots | capture | handler-defined JSON | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| webgui | DELETE | /api/lab/workbench/devices/{device_id}/snapshots/{snapshot_id} | remove | handler-defined JSON | 200,401,403,404,409,422,503 | ja | nein | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/lab/workbench/devices/{device_id}/snapshots/{snapshot_id}/compare | compare | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | GET | /api/lab/workbench/devices/{device_id}/snapshots/{snapshot_id}/download | download | handler-defined JSON | 200,401,403,404,409,422,503 | nein | nein | nein | ja | kein statischer Treffer |
| webgui | GET | /api/lab/workbench/formats | formats | handler-defined JSON | 200,401,403,409,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/lab/workbench/room-transfer-preview | preview_rooms | RoomTransferPreview | 200,401,403,404,409,422,503 | ja | nein | nein | ja | kein statischer Treffer |
| webgui | GET | /api/languages | languages | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/maintenance/cleanup-preview | cleanup_preview | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| webgui | POST | /api/maintenance/cleanup/dry-run | maintenance_cleanup_dry_run | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_polish.py |
| webgui | POST | /api/maintenance/cleanup/run | maintenance_cleanup_run | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_polish.py |
| webgui | POST | /api/maintenance/clear-logs | clear_logs | dict | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/maintenance/clear-test-devices | clear_test_devices | dict | 200,401,403,409,503 | ja | nein | moeglich | nein | tests/test_lab_room_state.py |
| webgui | POST | /api/maintenance/reconcile-devices | reconcile_devices | dict | 200,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/maintenance/storage | maintenance_storage | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_release_polish.py |
| webgui | GET | /api/media-library/capabilities | media_library_capabilities | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | DELETE | /api/media-playlists | clear_media_playlists | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/media-playlists | media_playlists | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/media-playlists | save_media_playlist | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/media-types | media_types | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/media/library/roots | media_root_create | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/media/library/roots/{root_id}/scan | media_root_scan | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/media/library/search | media_search | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/media/library/status | media_library_status | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/media/library/validate-root | media_root_validate | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/multiroom/clear | multiroom_clear | dict | 200,401,403,404,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_router.py, tests/test_zone_changes.py, tests/test_zone_fault_sequences.py |
| webgui | POST | /api/multiroom/clear-all | multiroom_clear_all | dict | 200,401,403,503 | ja | moeglich | moeglich | ja | tests/test_zone_changes.py |
| webgui | POST | /api/multiroom/latency | multiroom_latency | dict | 200,400,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_latency_write_safety.py |
| webgui | GET | /api/multiroom/methods | multiroom_methods | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_play_history_robustness.py |
| webgui | POST | /api/multiroom/preview | multiroom_preview | dict | 200,400,401,403,404,409,503 | ja | moeglich | nein | ja | tests/test_multiroom_router.py, tests/test_phase2_activation.py, tests/test_room_favorites.py, tests/test_safety_fixes_160.py, tests/test_zone_creation_safety.py |
| webgui | GET | /api/multiroom/recent-stations | multiroom_recent_stations | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_play_history_robustness.py |
| webgui | POST | /api/multiroom/remote-start | remote_multiroom_start | dict | 200,400,401,403,404,409,502,503 | ja | moeglich | moeglich | ja | tests/test_remote_260.py |
| webgui | POST | /api/multiroom/remove-device | multiroom_remove_device | dict | 200,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_router.py, tests/test_zone_changes.py |
| webgui | GET | /api/multiroom/scenarios | multiroom_scenarios | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_multiroom_router.py |
| webgui | POST | /api/multiroom/scenarios | save_multiroom_scenario | dict | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_final_hardware_gate.py, tests/test_multiroom_router.py, tests/test_multiroom_volume_defaults.py |
| webgui | GET | /api/multiroom/scenarios-safe | multiroom_scenarios_safe | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/multiroom/scenarios-safe | multiroom_scenario_safe_create | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | DELETE | /api/multiroom/scenarios/{scenario_id} | delete_multiroom_scenario | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | tests/test_multiroom_router.py |
| webgui | POST | /api/multiroom/scenarios/{scenario_id}/activate | activate_multiroom_scenario | dict | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_browser_safety.py, tests/test_scenario_confirmation.py |
| webgui | POST | /api/multiroom/scenarios/{scenario_id}/preview | preview_multiroom_scenario | dict | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | tests/test_multiroom_browser_safety.py, tests/test_multiroom_router.py, tests/test_scenario_confirmation.py |
| webgui | POST | /api/multiroom/set | multiroom_set | dict | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_authenticated_workflows.py, tests/test_final_hardware_gate.py, tests/test_multiroom_router.py, tests/test_room_favorites.py, tests/test_safety_fixes_160.py, tests/test_zone_changes.py, tests/test_zone_creation_safety.py, tests/test_zone_fault_sequences.py, tests/test_zone_interleavings.py |
| webgui | GET | /api/multiroom/status/{device_id} | multiroom_status | dict | 200,401,403,404,502,503 | nein | moeglich | nein | ja | tests/test_remote_260.py, tests/test_safety_fixes_160.py, tests/test_zone_changes.py |
| webgui | POST | /api/offline/preflight | offline_preflight | dict | 200,401,403,404,503 | ja | nein | nein | nein | tests/test_phase2_activation.py |
| webgui | GET | /api/offline/status | get_offline_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| webgui | GET | /api/play-history | play_history | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_history_timestamps.py, tests/test_play_history_robustness.py, tests/test_release_polish.py |
| webgui | POST | /api/play-history/event | record_play_history_event | dict | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_history_evidence_boundary.py |
| webgui | POST | /api/play-history/start | start_play_history | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_history_evidence_boundary.py, tests/test_history_timestamps.py, tests/test_play_history_robustness.py |
| webgui | POST | /api/play-history/{history_id}/stop | stop_play_history | dict | 200,401,403,404,409,503 | ja | nein | nein | nein | tests/test_history_evidence_boundary.py, tests/test_history_timestamps.py |
| webgui | GET | /api/preset-profiles | preset_profiles | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/preset-profiles | create_preset_profile | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/preset-profiles/{profile_id}/apply/{device_id} | apply_preset_profile | dict | 200,401,403,404,409,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/presets/clone | clone_presets | dict | 200,400,401,403,404,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/presets/{device_id} | get_presets | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/presets/{device_id}/plan | preset_plan | dict | 200,400,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/presets/{device_id}/status | preset_status | dict | 200,401,403,404,422,503 | nein | moeglich | moeglich | ja | tests/test_high_impact_architecture.py, tests/test_preset_cloud.py |
| webgui | POST | /api/presets/{device_id}/sync | sync_local_presets | dict | 200,400,401,403,502,503 | ja | moeglich | moeglich | ja | tests/test_bugfix_251.py, tests/test_high_impact_architecture.py |
| webgui | DELETE | /api/presets/{device_id}/{button} | delete_preset | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_preset_transactions_200.py |
| webgui | POST | /api/presets/{device_id}/{button} | set_preset | dict | 200,400,401,403,404,503 | ja | moeglich | moeglich | ja | tests/test_authenticated_workflows.py, tests/test_bugfix_251.py, tests/test_final_hardware_gate.py, tests/test_high_impact_architecture.py, tests/test_preset_cloud.py |
| webgui | GET | /api/providers | providers | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_provider_framework_api.py |
| webgui | POST | /api/providers/{provider_id}/browse | browse | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| webgui | GET | /api/providers/{provider_id}/health | cached_health | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_provider_framework_api.py |
| webgui | POST | /api/providers/{provider_id}/health | health | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| webgui | POST | /api/providers/{provider_id}/metadata | metadata | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| webgui | POST | /api/providers/{provider_id}/resolve | resolve | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| webgui | POST | /api/providers/{provider_id}/search | search | Response | 200,401,403,503 | ja | nein | nein | ja | tests/test_provider_framework_api.py |
| webgui | GET | /api/quick-fixes | quick_fixes | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| webgui | POST | /api/quick-fixes/{quick_fix_id}/execute | quick_fix_execute | dict | 200,400,401,403,409,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/quick-fixes/{quick_fix_id}/preview | quick_fix_preview | dict | 200,400,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/radio-problems | recent_radio_problems | ProblemHistory | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/radio-reboots | configuration | handler-defined JSON | 200,401,403,503 | nein | nein | nein | nein | tests/test_radio_reboots_265.py |
| webgui | GET | /api/radio-reboots/jobs/{job_id} | status | handler-defined JSON | 200,401,403,404,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/radio-reboots/preview | preview | handler-defined JSON | 200,401,403,503 | ja | nein | nein | nein | tests/test_radio_reboots_265.py |
| webgui | PUT | /api/radio-reboots/schedule | schedule | handler-defined JSON | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_radio_reboots_265.py |
| webgui | POST | /api/radio-reboots/start | start | handler-defined JSON | 202,401,403,409,503 | ja | moeglich | moeglich | ja | tests/test_radio_reboots_265.py |
| webgui | GET | /api/readiness | readiness | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_phase4b_hardening.py, tests/test_release_candidate.py, tests/test_release_polish.py, tests/test_update_candidate_runtime_300.py |
| webgui | GET | /api/reference-setups | reference_setups | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/reference-setups/from-device/{device_id} | create_reference_setup | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/reference-setups/{setup_id}/apply/{device_id} | apply_reference_setup | dict | 200,401,403,404,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/restore/prepare | restore_prepare | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/restore/preview | restore_preview | dict | 200,400,401,403,503 | ja | nein | nein | nein | tests/test_large_system_backup.py |
| webgui | DELETE | /api/schedules | clear_schedules | dict | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_alarm_occurrences.py |
| webgui | GET | /api/schedules | schedules | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_alarm_occurrences.py, tests/test_multiroom_router.py, tests/test_play_history_robustness.py |
| webgui | POST | /api/schedules | create_schedule | dict | 200,401,403,422,503 | ja | nein | moeglich | ja | tests/test_alarm_occurrences.py, tests/test_final_hardware_gate.py, tests/test_multiroom_router.py |
| webgui | DELETE | /api/schedules/{schedule_id} | delete_schedule | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | tests/test_multiroom_router.py |
| webgui | POST | /api/schedules/{schedule_id} | update_schedule | dict | 200,401,403,404,422,503 | ja | nein | moeglich | ja | tests/test_alarm_occurrences.py, tests/test_multiroom_router.py |
| webgui | POST | /api/schedules/{schedule_id}/enable | enable_schedule | dict | 200,401,403,404,422,503 | ja | nein | moeglich | nein | tests/test_alarm_occurrences.py, tests/test_multiroom_router.py |
| webgui | POST | /api/schedules/{schedule_id}/trigger | trigger_schedule_now | dict | 200,400,401,403,404,409,422,502,503 | ja | moeglich | moeglich | ja | tests/test_multiroom_router.py, tests/test_station_playback_safety.py |
| webgui | GET | /api/services/catalog | services_catalog | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/settings/catalog | settings_catalog | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/setup-jobs | setup_jobs | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/setup-jobs | setup_job_create | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/setup-jobs/{job_id}/status | setup_job_status | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/setup/account/{device_id} | setup_local_account | dict[str, Any] | 200,400,401,403,404,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/setup/activation-playback/{device_id} | retry_setup_activation_playback | dict[str, Any] | 200,401,403,404,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/setup/cloud-route/{device_id} | setup_cloud_route | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/setup/cloud-route/{device_id}/apply | apply_setup_cloud_route | dict[str, Any] | 200,400,401,403,404,409,410,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/setup/cloud-route/{device_id}/rollback | rollback_setup_cloud_route | dict[str, Any] | 401,403,410,422,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/setup/cloud-route/{device_id}/verify | verify_setup_cloud_route | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | GET | /api/setup/devices | setup_devices | list[dict[str, Any]] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_batch_jobs.py |
| webgui | GET | /api/setup/jobs/latest | latest_setup_job | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_preview_shutdown.py |
| webgui | POST | /api/setup/jobs/start | start_setup_job | dict[str, Any] | 200,400,401,403,404,410,422,503 | ja | moeglich | moeglich | ja | tests/test_preview_shutdown.py, tests/test_setup_batch_jobs.py |
| webgui | GET | /api/setup/jobs/{job_id} | get_setup_job | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_preview_shutdown.py, tests/test_setup_batch_jobs.py |
| webgui | POST | /api/setup/jobs/{job_id}/cancel | cancel_setup_job | dict[str, Any] | 200,401,403,404,503 | ja | nein | moeglich | nein | tests/test_setup_batch_jobs.py |
| webgui | GET | /api/setup/plans/{device_id} | setup_plan | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/setup/plans/{device_id} | save_setup_plan | dict[str, Any] | 200,401,403,404,422,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/setup/rebuild/devices | available_devices | list[dict[str, Any]] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py, tests/test_setup_saved_marge_target.py |
| webgui | POST | /api/setup/rebuild/devices/{device_id}/audio-safety/verify | verify_audio_safety | dict[str, Any] | 200,400,401,403,502,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/setup/rebuild/devices/{device_id}/ssh/activation/preview | ssh_activation_preview | dict[str, Any] | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/setup/rebuild/devices/{device_id}/ssh/activation/start | ssh_activation_start | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/setup/rebuild/devices/{device_id}/ssh/status | ssh_status_live | dict[str, Any] | 200,401,403,502,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/setup/rebuild/devices/{device_id}/ssh/status | ssh_status_preview | dict[str, Any] | 200,401,403,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/setup/rebuild/discover | discover_connected_radios | dict[str, Any] | 200,400,401,403,503 | ja | moeglich | moeglich | ja | tests/test_setup_rebuild_160.py |
| webgui | GET | /api/setup/rebuild/jobs/latest | latest_job | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py |
| webgui | GET | /api/setup/rebuild/jobs/{job_id} | job_status | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py |
| webgui | POST | /api/setup/rebuild/jobs/{job_id}/cancel | cancel | dict[str, Any] | 200,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/setup/rebuild/jobs/{job_id}/rollback | rollback | dict[str, Any] | 200,401,403,404,503 | ja | moeglich | moeglich | ja | tests/test_setup_rebuild_160.py |
| webgui | POST | /api/setup/rebuild/network-reset/apply | network_reset_apply | dict[str, Any] | 200,401,403,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/setup/rebuild/network-reset/preview | network_reset_preview | dict[str, Any] | 200,401,403,409,422,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | POST | /api/setup/rebuild/preview | preview | dict[str, Any] | 200,400,401,403,503 | ja | moeglich | nein | ja | tests/test_setup_rebuild_160.py, tests/test_setup_saved_marge_target.py |
| webgui | GET | /api/setup/rebuild/profiles | profiles | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/setup/rebuild/server-targets | available_server_targets | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_setup_rebuild_160.py |
| webgui | POST | /api/setup/rebuild/start | start | dict[str, Any] | 200,400,401,403,409,422,503 | ja | moeglich | moeglich | ja | tests/test_presentation_restore.py, tests/test_setup_presentation.py, tests/test_setup_rebuild_160.py |
| webgui | GET | /api/setup/rebuild/state-machine | machine | list[dict[str, object]] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/setup/wizard/apply/{device_id} | setup_wizard_apply | dict[str, Any] | 200,400,401,403,404,409,410,422,503 | ja | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/setup/wizard/preflight/{device_id} | setup_wizard_preflight | dict[str, Any] | 200,400,401,403,404,409,422,503 | ja | moeglich | moeglich | ja | tests/test_legacy_setup_preview.py |
| webgui | GET | /api/setup/wizard/server-info | setup_wizard_server_info | dict[str, Any] | 200,401,403,503 | nein | moeglich | nein | ja | tests/test_recovery_profiles_setup.py |
| webgui | POST | /api/setup/wizard/service-status | record_browser_service_status | dict[str, Any] | 200,400,401,403,422,503 | ja | nein | nein | nein | tests/test_recovery_profiles_setup.py |
| webgui | GET | /api/ssh/remote-services-file | download_remote_services_file | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_ssh_remote_services.py |
| webgui | GET | /api/stations | stations | list[dict] | 200,401,403,503 | nein | nein | nein | nein | tests/test_internal_activation_streams.py, tests/test_station_entry.py |
| webgui | POST | /api/stations | add_station | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | tests/test_multiroom_router.py, tests/test_preset_cloud.py, tests/test_station_entry.py |
| webgui | GET | /api/stations/online-artwork | online_station_artwork | RedirectResponse | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_bugfix_251.py |
| webgui | GET | /api/stations/search-online | search_online_stations | list[dict] | 200,401,403,409,503 | nein | moeglich | nein | ja | tests/test_offline_mode.py |
| webgui | POST | /api/stations/upload | upload_station_file | dict | 200,400,401,403,413,503 | ja | nein | moeglich | nein | tests/test_phase4b_hardening.py |
| webgui | GET | /api/stations/{station_id}/artwork | station_artwork | dict[str, Any] | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| webgui | GET | /api/stations/{station_id}/artwork/image | station_artwork_image | RedirectResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_artwork_webui_160.py |
| webgui | GET | /api/stations/{station_id}/logo-status | station_logo_status | dict | 200,401,403,404,503 | nein | nein | nein | nein | tests/test_offline_inventory_journey.py |
| webgui | GET | /api/stats/playback | playback_stats | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_history_timestamps.py, tests/test_lab_learning_302.py, tests/test_listening_stats_300.py, tests/test_multiroom_router.py, tests/test_play_history_robustness.py, tests/test_room_observations.py, tests/test_stats_internal_playback_exclusion.py |
| webgui | GET | /api/stereo-pairing/research | stereo_pairing_research | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/support-bundle | global_support_bundle | StreamingResponse | 200,401,403,413,503 | nein | nein | nein | nein | tests/test_release_hardening.py |
| webgui | GET | /api/system/healthcheck | system_healthcheck | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_passive_system_health.py, tests/test_release_hardening.py, tests/test_release_polish.py |
| webgui | GET | /api/system/service-health | system_service_health | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_webui_smoke.py |
| webgui | GET | /api/system/service-preview | service_preview | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py |
| webgui | GET | /api/system/settings | system_settings | dict | 200,401,403,503 | nein | nein | nein | ja | tests/test_high_impact_architecture.py, tests/test_ui_languages_300.py, tests/test_version_metadata.py, tests/test_webui_smoke.py |
| webgui | POST | /api/system/settings | save_system_settings | dict | 200,400,401,403,503 | ja | nein | moeglich | ja | tests/test_bugfix_251.py, tests/test_final_hardware_gate.py, tests/test_lab_hub_playback_browser.py, tests/test_lab_tools_browser.py, tests/test_offline_inventory_journey.py, tests/test_smart_player_browser.py, tests/test_ui_languages_300.py, tests/test_webui_smoke.py |
| webgui | POST | /api/system/warnings/ack | acknowledge_first_run_warning | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/telemetry | telemetry | list[dict] | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/telemetry | ingest_telemetry | dict | 200,400,401,403,503 | ja | moeglich | moeglich | ja | kein statischer Treffer |
| webgui | GET | /api/telemetry/summary | telemetry_summary | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/telnet/commands | telnet_commands | list[dict] | 200,401,403,503 | nein | moeglich | nein | ja | kein statischer Treffer |
| webgui | POST | /api/update/admin/install | install | handler-defined JSON | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_scope_300.py, tests/test_update_admin_300.py |
| webgui | GET | /api/update/admin/status | status | handler-defined JSON | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/update/check | run_update_check | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_offline_mode.py, tests/test_update_check.py |
| webgui | GET | /api/update/official | official_update_status | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_official_updates_300.py |
| webgui | POST | /api/update/official/check | official_update_check | dict | 200,401,403,503 | ja | nein | nein | nein | tests/test_official_updates_300.py |
| webgui | GET | /api/update/status | update_status | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /api/updates/local/prepare | update_local_prepare | dict | 200,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/updates/local/preview | update_local_preview | dict | 200,401,403,503 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /api/version | api_version | dict[str, Any] | 200,401,403,503 | nein | nein | nein | nein | tests/test_phase4b_hardening.py, tests/test_release_candidate.py, tests/test_release_polish.py, tests/test_release_publication_300.py, tests/test_token_boundary.py |
| webgui | POST | /api/version/publication-refresh | version_publication_refresh | dict[str, Any] | 200,401,403,503 | ja | nein | nein | nein | tests/test_release_publication_300.py |
| webgui | GET | /api/webhooks | list_webhooks | dict | 200,401,403,503 | nein | nein | nein | nein | tests/test_local_test_expansion.py |
| webgui | POST | /api/webhooks | create_webhook | dict | 200,400,401,403,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /api/webhooks/validate | webhook_validate | dict | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | DELETE | /api/webhooks/{endpoint_id} | delete_webhook | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | PUT | /api/webhooks/{endpoint_id} | update_webhook | dict | 200,400,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /api/webhooks/{endpoint_id}/test | test_webhook | dict | 200,401,403,404,503 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | GET | /auth/automation | management_page | Response | 200,400,401,403,404,503 | nein | nein | nein | nein | tests/test_browser_security_headers.py |
| webgui | GET | /auth/login | login_page | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py |
| webgui | POST | /auth/login | login | Response | 200,400,401,403,404,429,503 | ja | nein | moeglich | nein | tests/test_admin_boundary.py, tests/test_admin_request_limits.py, tests/test_lab_tools_weather.py, tests/test_runtime_probe.py |
| webgui | POST | /auth/logout | logout | Response | 200,401,403,503 | ja | nein | moeglich | nein | tests/test_admin_boundary.py, tests/test_authenticated_workflows.py |
| webgui | GET | /auth/session | session | Response | 200,401,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py |
| webgui | GET | /auth/tokens | list_tokens | Response | 200,400,401,403,404,503 | nein | nein | nein | nein | tests/test_admin_request_limits.py, tests/test_token_boundary.py |
| webgui | POST | /auth/tokens | issue_token | Response | 200,201,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_admin_request_limits.py, tests/test_token_boundary.py |
| webgui | DELETE | /auth/tokens/{identifier} | revoke_token | Response | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_token_boundary.py |
| webgui | POST | /auth/tokens/{identifier}/rotate | rotate_token | Response | 200,400,401,403,404,503 | ja | nein | moeglich | nein | tests/test_token_boundary.py |
| webgui | GET | /bmx/orion/now-playing | now_playing | handler-defined JSON | 200 | nein | moeglich | nein | ja | kein statischer Treffer |
| webgui | GET | /bmx/orion/now-playing/station/{station_id} | now_playing | handler-defined JSON | 200 | nein | moeglich | nein | ja | tests/test_airplay_display_session_315.py, tests/test_airplay_timed_lab_station_500.py, tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_research_state_api_160.py, tests/test_station_metadata.py |
| webgui | POST | /bmx/orion/reporting | reporting | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_research_state_api_160.py |
| webgui | POST | /bmx/orion/reporting/station/{station_id} | reporting | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_airplay_display_session_315.py, tests/test_airplay_timed_lab_station_500.py, tests/test_display_layout.py, tests/test_patch_display_api.py, tests/test_release_polish.py, tests/test_reporting_resilience_260.py, tests/test_research_state_api_160.py, tests/test_station_metadata.py |
| webgui | GET | /bmx/radiobrowser/v1/now-playing/station/{uuid} | bmx_radiobrowser_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /bmx/radiobrowser/v1/playback/station/{uuid} | bmx_radiobrowser_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | POST | /bmx/radiobrowser/v1/reporting/station/{uuid} | bmx_radiobrowser_station | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /bmx/registry/servicesAvailability | bmx_services_availability | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /bmx/registry/v1/introspect | provider_discovery | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| webgui | GET | /bmx/registry/v1/services | bmx_registry | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_preset_cloud.py |
| webgui | GET | /bmx/registry/v1/servicesAvailability | bmx_services_availability | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_high_impact_architecture.py |
| webgui | GET | /bmx/resolve | bmx_resolve | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | POST | /bmx/resolve | bmx_resolve | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /bmx/tunein/v1/favorite/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | POST | /bmx/tunein/v1/favorite/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /bmx/tunein/v1/now-playing/station/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /bmx/tunein/v1/playback/station/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | POST | /bmx/tunein/v1/reporting/station/{station_id} | bmx_tunein_station | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /core02/svc-bmx-adapter-orion/prod/orion/station | orion_station | handler-defined JSON | 200 | nein | nein | moeglich | nein | tests/test_live_radio_reconnect_260.py, tests/test_research_state_api_160.py |
| webgui | POST | /core02/svc-bmx-adapter-orion/prod/orion/token | orion_token | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /getServiceSettings | service_settings | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /getServiceSettings | service_settings | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /group | group_state | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| webgui | POST | /group/create | group_create | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| webgui | POST | /group/delete | group_delete | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| webgui | POST | /group/update | group_update | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_cloud_group_boundary.py, tests/test_release_polish.py |
| webgui | GET | /live | live | dict[str, bool] | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_route_authorization.py, tests/test_update_health_routing.py |
| webgui | GET | /ready | ready | JSONResponse | 200,403,503 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_request_observability.py, tests/test_route_authorization.py, tests/test_runtime_probe.py, tests/test_update_health_routing.py |
| webgui | GET | /reboots | reboot_page | handler-defined JSON | 200,401,403,503 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /remote/{device_id} | remote | HTMLResponse | 200,401,403,503 | nein | nein | nein | nein | tests/test_browser_security_headers.py, tests/test_remote_browser_260.py, tests/test_version_metadata.py, tests/test_webui_smoke.py |
| webgui | GET | /serviceSettings | service_settings | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_release_polish.py |
| webgui | POST | /serviceSettings | service_settings | handler-defined JSON | 200 | ja | nein | nein | nein | kein statischer Treffer |
| webgui | POST | /setMusicServiceAccount | set_music_service_account | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| webgui | POST | /setMusicServiceOAuthAccount | set_music_service_oauth_account | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| webgui | GET | /stationInfo | station_info | handler-defined JSON | 200 | nein | moeglich | nein | ja | tests/test_release_polish.py |
| webgui | POST | /streaming/account/{account_id}/device/ | streaming_add_device | handler-defined JSON | 201 | ja | nein | moeglich | nein | tests/test_preset_cloud.py, tests/test_protocol_identity.py |
| webgui | DELETE | /streaming/account/{account_id}/device/{device_id} | streaming_delete_device | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| webgui | GET | /streaming/account/{account_id}/device/{device_id} | streaming_get_device | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_release_polish.py |
| webgui | PUT | /streaming/account/{account_id}/device/{device_id} | streaming_put_device | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py, tests/test_request_log_privacy.py |
| webgui | POST | /streaming/account/{account_id}/device/{device_id}/heartbeat | streaming_device_keepalive | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| webgui | POST | /streaming/account/{account_id}/device/{device_id}/keepalive | streaming_device_keepalive | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_release_polish.py |
| webgui | PUT | /streaming/account/{account_id}/device/{device_id}/preset/{button} | put_preset | handler-defined JSON | 200 | ja | nein | moeglich | nein | tests/test_preset_transactions_200.py |
| webgui | GET | /streaming/account/{account_id}/device/{device_id}/presets | streaming_device_presets | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_preset_projection.py, tests/test_preset_cloud.py |
| webgui | POST | /streaming/account/{account_id}/device/{device_id}/presets/{button} | put_preset | handler-defined JSON | 200 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | PUT | /streaming/account/{account_id}/device/{device_id}/presets/{button} | put_preset | handler-defined JSON | 200 | ja | nein | moeglich | nein | kein statischer Treffer |
| webgui | POST | /streaming/account/{account_id}/device/{device_id}/recent | streaming_device_recent | handler-defined JSON | 201 | ja | moeglich | nein | ja | tests/test_preset_cloud.py |
| webgui | GET | /streaming/account/{account_id}/device/{device_id}/recents | streaming_device_recents | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /streaming/account/{account_id}/full | streaming_account_full | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_device_documents.py, tests/test_cloud_preset_projection.py, tests/test_preset_cloud.py, tests/test_release_polish.py |
| webgui | GET | /streaming/account/{account_id}/presets/all | streaming_account_presets | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_protocol_identity.py |
| webgui | GET | /streaming/account/{account_id}/provider_settings | streaming_provider_settings | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py, tests/test_provider_observation.py, tests/test_release_polish.py |
| webgui | GET | /streaming/account/{account_id}/sources | streaming_account_sources | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /streaming/device/{device_id}/streaming_token | streaming_token | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /streaming/provider-discovery | provider_discovery | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /streaming/sourceproviders | streaming_sourceproviders | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_admin_boundary.py, tests/test_browser_security_headers.py, tests/test_device_ingress.py, tests/test_preset_cloud.py, tests/test_release_polish.py, tests/test_route_authorization.py |
| webgui | POST | /streaming/support/power_on | streaming_power_on | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_admin_boundary.py |
| webgui | GET | /v1/blacklist/{device_id} | device_blacklist | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_device_ingress.py, tests/test_preset_cloud.py |
| webgui | POST | /v1/blacklist/{device_id} | device_blacklist | handler-defined JSON | 200 | ja | nein | nein | nein | tests/test_preset_cloud.py |
| webgui | GET | /v1/systems/devices/{device_id} | marge_full | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |
| webgui | GET | /v1/systems/devices/{device_id}/presets | marge_presets | handler-defined JSON | 200 | nein | nein | nein | nein | tests/test_cloud_preset_projection.py, tests/test_phase2_activation.py, tests/test_preset_cloud.py |
| webgui | GET | /v1/systems/devices/{device_id}/sources | marge_sources | handler-defined JSON | 200 | nein | nein | nein | nein | kein statischer Treffer |

## Sonderfaelle

- Der Cloud-Catch-all /{path:path} ist kompatibilitaetsorientiert und
  kann unbekannte Pfade mit 200/204 beantworten.
- /serviceSettings und /getServiceSettings sind bestehende Aliasse.
- POST /api/devices/{device_id}/telnet/reboot ist aktuell doppelt in
  api.py und fulltest.py montiert; dies ist als Uebergangspfad markiert.
- Die optionale HTTPS-App nutzt dieselbe WebGUI-Routenmenge und ist
  nur bei BASSWIESN_ENABLE_HTTPS=true aktiv.
- Die Phase 4A implementiert keine Authentifizierung.
