.PHONY: test-fast test-integration test-ui test-browser test-release test-hardware test-mutations release check-js check-version check-lock quality

PYTHON ?= $(if $(BASSWIESN_PYTHON),$(BASSWIESN_PYTHON),python3)

check-js:
	bash tools/check_js.sh

check-version:
	"$(PYTHON)" tools/check_version.py

check-lock:
	"$(PYTHON)" tools/check_dependency_lock.py

.PHONY: check-checkout check-contracts lint-app
check-checkout:
	bash tools/check_checkout.sh

check-contracts:
	"$(PYTHON)" tools/generate_phase4a_contracts.py --check

lint-app:
	"$(PYTHON)" -m ruff check --select C901 basswiesn/app/services/preset_writer.py \
		basswiesn/app/services/system_settings.py basswiesn/app/services/native_log_analysis.py \
		basswiesn/app/services/native_album.py basswiesn/app/services/orion_reporting.py
	"$(PYTHON)" -m ruff check --extend-select F401,F811,F841,B006,B023 basswiesn
	"$(PYTHON)" -m ruff check --select C901 basswiesn/app/services/key_actions.py basswiesn/app/services/station_playback.py basswiesn/app/services/setup_rebuild/device_flow.py
	"$(PYTHON)" -m ruff check --select C901 basswiesn/app/services/zone_start.py basswiesn/app/services/zone_request.py \
		basswiesn/app/services/history_read.py basswiesn/app/services/playback_statistics.py \
		basswiesn/app/services/playback_keepalive.py basswiesn/app/services/playback_heartbeat.py \
		basswiesn/app/services/playback_incidents.py basswiesn/app/services/playback_projection.py \
		basswiesn/app/services/maintenance_reboot.py basswiesn/app/services/radio_snapshot.py \
		basswiesn/app/services/setup_rebuild/job_runner.py
	"$(PYTHON)" -m ruff check --select C901 basswiesn/app/core/lan_interfaces.py basswiesn/app/routers/setup.py \
		basswiesn/app/services/display_preview.py basswiesn/app/services/setup_inspection.py basswiesn/app/services/setup_planning.py \
		basswiesn/app/services/legacy_setup_jobs.py basswiesn/app/services/legacy_setup_preview.py basswiesn/app/services/setup_rebuild/server_target.py \
		basswiesn/app/services/preset_bindings.py basswiesn/app/services/preset_status.py basswiesn/app/services/preset_checks.py
	"$(PYTHON)" -m ruff check --select C901 \
		basswiesn/app/services/cloud_presets.py basswiesn/app/services/cloud_accounts.py \
		basswiesn/app/services/station_artwork.py basswiesn/app/services/airplay_projection.py \
		basswiesn/app/services/report_delivery.py basswiesn/app/services/recovery_execution.py \
		basswiesn/app/services/research_runtime.py basswiesn/app/services/live_radio_ledger.py \
		basswiesn/app/services/live_radio_reports.py basswiesn/app/services/live_radio_reconnect.py \
		basswiesn/app/services/setup_rebuild/http_baseline.py basswiesn/app/services/setup_rebuild/reconnect.py \
		basswiesn/app/services/setup_rebuild/radio_adapter.py \
		basswiesn/app/services/setup_rebuild/audio_station.py basswiesn/app/services/setup_rebuild/rollback_outcome.py

quality: check-version check-lock check-contracts check-js lint-app
	"$(PYTHON)" -m compileall -q basswiesn tests tools
	git diff --check
	"$(PYTHON)" -m ruff check .
	"$(PYTHON)" -m mypy

test-mutations:
	"$(PYTHON)" tools/check_safety_mutations.py

test-fast:
	bash tools/test_fast.sh

test-integration:
	bash tools/test_integration.sh

test-ui:
	bash tools/test_ui.sh

# Backwards-compatible alias. Human/browser QA documentation uses test-ui.
test-browser:
	bash tools/test_ui.sh

test-release:
	bash tools/test_release.sh

test-hardware:
	bash tools/test_hardware.sh

release:
	bash tools/package_release.sh
