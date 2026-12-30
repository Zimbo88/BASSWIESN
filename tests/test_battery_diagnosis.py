from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device
from basswiesn.app.routers import media, setup
from basswiesn.app.services.battery import battery_bucket, battery_state, parse_battery_cli, parse_power_management, portable_battery_diagnosis


CLI_SAMPLE = """->DC present; true
->Battery voltage: 12.365 V
->Battery temperature: 29.8 deg. C; 302.9 deg. K
->Battery current: +0.000 A
->Battery status is  : 0x40e0 -  Discharging; Fully Charged; Error Code: OK
->Battery build date: raw=20522, 01/10/2020
->Battery serial number: 165
->Battery version: H
->Battery relative state of charge: 100% (calc'ed: 99.72 %)
->Battery Fault Code: 0x0000
->Battery charger: on
->Manufacturer name: BOSE_A
"""

CLI_BATTERY_ONLY_SAMPLE = """->DC present; false
->Battery voltage: 12.046 V
->Battery temperature: 33.3 deg. C; 306.4 deg. K
->Battery current: -0.366 A
->Battery status is  : 0x40e0 -  Discharging; Fully Charged; Error Code: OK
->Battery relative state of charge: 40% (calc'ed: 40.00 %)
->Battery Fault Code: 0x2000
->Battery charger: on
->Manufacturer name: BOSE_SANYO
"""


def test_parse_power_management_high_level_mirror():
    parsed = parse_power_management("<powerManagementResponse><powerState>FullPower</powerState><battery><capable>true</capable><present>true</present><runningOnBattery>false</runningOnBattery><percentCharge>94</percentCharge></battery></powerManagementResponse>")
    assert parsed["power_state"] == "FullPower"
    assert parsed["percent_charge"] == 94
    assert parsed["level_bucket"] == 100


def test_parse_power_management_keeps_unknown_boolean_unknown_and_does_not_echo_bad_xml():
    parsed = parse_power_management(
        "<powerManagementResponse><battery><capable>UNKNOWN</capable>"
        "<present>maybe</present></battery></powerManagementResponse>"
    )
    assert parsed["capable"] is None
    assert parsed["present"] is None

    invalid = parse_power_management("<powerManagementResponse><private>do-not-echo")
    assert invalid == {"parse_error": "invalid or unsafe powerManagement XML"}

    unsafe = parse_power_management(
        '<!DOCTYPE powerManagementResponse [<!ENTITY secret SYSTEM "file:///etc/passwd">]>'
        "<powerManagementResponse><powerState>&secret;</powerState></powerManagementResponse>"
    )
    assert unsafe == {"parse_error": "invalid or unsafe powerManagement XML"}


def test_parse_cli_battery_hardware_fields():
    parsed = parse_battery_cli(CLI_SAMPLE)
    assert parsed["dc_present"] is True
    assert parsed["voltage_v"] == 12.365
    assert parsed["temperature_c"] == 29.8
    assert parsed["current_a"] == 0.0
    assert parsed["relative_state_of_charge"] == 100
    assert parsed["fault_code"] == "0x0000"
    assert parsed["manufacturer"] == "BOSE_A"


def test_ba8_wins_over_http_and_ship_command_is_excluded():
    state = battery_state("<powerManagementResponse><battery><percentCharge>92</percentCharge></battery></powerManagementResponse>", CLI_SAMPLE)
    assert state["percent_charge"] == 100
    assert state["source_of_truth"] == "cli17000.ba8"
    assert state["percent_sources_match"] is False
    assert state["safety"]["excluded_command"] == "ba s"


def test_dc_presence_and_http_mirror_identify_external_power_consistently():
    state = battery_state(
        "<powerManagementResponse><powerState>FullPower</powerState><battery>"
        "<runningOnBattery>false</runningOnBattery><percentCharge>43</percentCharge>"
        "</battery></powerManagementResponse>",
        CLI_SAMPLE.replace("100% (calc'ed: 99.72 %)", "43% (calc'ed: 43.01 %)"),
    )
    assert state["power_input"] == {
        "status": "EXTERNAL_POWER",
        "external_power_present": True,
        "sources_match": True,
        "evidence": ["cli17000.ba_p", "http.powerManagement.runningOnBattery"],
    }
    # Charger enable is not proof of active charging; this retained status says
    # Discharging and reports zero current despite external power being present.
    assert state["charger_enabled"] is True
    assert state["charging"] is False
    assert state["brownout_evidence"] == "NOT_ESTABLISHED"


def test_charger_enabled_does_not_override_confirmed_battery_operation():
    state = battery_state(
        "<powerManagementResponse><powerState>FullPower</powerState><battery>"
        "<runningOnBattery>true</runningOnBattery><percentCharge>40</percentCharge>"
        "</battery></powerManagementResponse>",
        CLI_BATTERY_ONLY_SAMPLE,
    )
    assert state["power_input"]["status"] == "BATTERY"
    assert state["power_input"]["external_power_present"] is False
    assert state["power_input"]["sources_match"] is True
    assert state["charger_enabled"] is True
    assert state["charging"] is False


def test_power_source_disagreement_is_reported_without_guessing():
    state = battery_state(
        "<powerManagementResponse><battery><runningOnBattery>false</runningOnBattery>"
        "<percentCharge>40</percentCharge></battery></powerManagementResponse>",
        CLI_BATTERY_ONLY_SAMPLE,
    )
    assert state["power_input"]["status"] == "CONFLICT"
    assert state["power_input"]["external_power_present"] is None
    assert state["power_input"]["sources_match"] is False
    # Charge direction is still explicit in the independent CLI status.
    assert state["charging"] is False


def test_battery_buckets_match_firmware_image_ranges():
    assert [battery_bucket(value) for value in (0, 20, 21, 40, 41, 60, 61, 75, 76, 100)] == [20, 20, 40, 40, 60, 60, 75, 75, 100, 100]


def test_unknown_name_and_agreeing_charge_counters_do_not_justify_a_patch():
    diagnosis = portable_battery_diagnosis("SoundTouch Portable", "<powerManagementResponse><battery><present>true</present><percentCharge>64</percentCharge></battery></powerManagementResponse>", "Manufacturer name: THIRD_PARTY\nBattery relative state of charge: 64%", media.BATTERY_MONITOR_PATCH["expected_original_sha256"], "53 41 4e 59 4f", "")
    assert diagnosis["supported_portable"] is True
    assert diagnosis["battery_detected"] is True
    assert diagnosis["battery_profile_known"] is False
    assert diagnosis["fix_recommended"] is False
    assert diagnosis["pack_compatibility"] == "UNVERIFIED"
    assert diagnosis["backup_matches_stock"] is None


def test_portable_manufacturer_is_an_identifier_not_a_pack_or_backup_approval():
    stock = media.BATTERY_MONITOR_PATCH["expected_original_sha256"]
    for name in ("BOSE_SANYO", "ICC", "SANYO", "BOSE_A"):
        result = portable_battery_diagnosis("Portable", cli_text=f"Manufacturer name: {name}", backup_sha256="b" * 64)
        assert result["battery_profile_known"] is True
        assert result["pack_compatibility"] == "UNVERIFIED"
        assert result["fix_recommended"] is False
        assert result["backup_matches_stock"] is False
    result = portable_battery_diagnosis("Portable", cli_text="Manufacturer name:\nBattery status is: Ready", backup_sha256=stock)
    assert result["battery_id"] == ""
    assert result["backup_matches_stock"] is True


def test_legacy_image_recognition_does_not_authorize_a_mismatching_probe():
    legacy = media.BATTERY_MONITOR_PATCH["known_custom_patch_sha256"]
    result = portable_battery_diagnosis("Portable", monitor_sha256=legacy, monitor_bytes_hex="ff ff ff ff ff")
    assert result["monitor_image"] == "LEGACY"
    assert result["patch_status"] == "unknown"
    assert not result["fix_recommended"]


def test_portable_battery_diagnosis_known_profile_needs_no_fix():
    diagnosis = portable_battery_diagnosis("SoundTouch Portable", "<powerManagementResponse><battery><present>true</present><percentCharge>94</percentCharge></battery></powerManagementResponse>", CLI_SAMPLE, media.BATTERY_MONITOR_PATCH["expected_original_sha256"], "53 41 4e 59 4f", "")
    assert diagnosis["battery_profile_known"] is True
    assert diagnosis["fix_recommended"] is False


def _add_portable(device_id: str):
    db = app_db.SessionLocal()
    db.add(Device(device_id=device_id, name="Portable", ip_address="192.0.2.80", model="SoundTouch Portable"))
    db.commit()
    db.close()


def _probe_output(sha: str, bytes_hex: str = "53 41 4e 59 4f", backup_sha: str = "") -> str:
    backup = f"{backup_sha} /mnt/nv/BatteryMonitor.basswiesn-backup" if backup_sha else ""
    return f"__SHA__\n{sha} /opt/Bose/BatteryMonitor\n__BYTES__\n{bytes_hex}\n__BACKUP__\n{backup}\n"


def test_battery_status_detects_supported_portable_and_patched(monkeypatch):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    monkeypatch.setattr(media, "_run_battery_ssh", lambda *args, **kwargs: _probe_output(media.BATTERY_MONITOR_PATCH["expected_patched_sha256"], "41 00 00 00 00"))

    class Client:
        def __init__(self, ip):
            self.ip = ip

        async def get_xml(self, endpoint):
            return "<powerManagementResponse><battery><present>true</present><percentCharge>90</percentCharge></battery></powerManagementResponse>"

    monkeypatch.setattr(media, "SoundTouchClient", Client)
    with TestClient(create_web_app()) as client:
        result = client.get(f"/api/battery/status/{device_id}").json()
    assert result["supported_portable"] is True
    assert result["patch_status"] == "patched"


def test_battery_patch_dry_run_writes_nothing(monkeypatch):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    calls = []
    monkeypatch.setattr(media, "_run_battery_ssh", lambda *args, **kwargs: calls.append(args[1]) or _probe_output(media.BATTERY_MONITOR_PATCH["expected_original_sha256"]))

    class Client:
        def __init__(self, ip):
            self.ip = ip

        async def get_xml(self, endpoint):
            return "<powerManagementResponse><battery><present>true</present><percentCharge>50</percentCharge></battery></powerManagementResponse>"

    monkeypatch.setattr(media, "SoundTouchClient", Client)
    with TestClient(create_web_app()) as client:
        result = client.post(f"/api/battery/patch/{device_id}/dry-run").json()
    assert result["dry_run"] is True
    assert result["will_write"] is False
    assert all("dd of=" not in command for command in calls)


def test_battery_patch_apply_blocks_without_yes_and_unsupported_checksum(monkeypatch):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    monkeypatch.setattr(media, "_run_battery_ssh", lambda *args, **kwargs: _probe_output("0" * 64))

    class Client:
        def __init__(self, ip):
            self.ip = ip

        async def get_xml(self, endpoint):
            return "<powerManagementResponse><battery><present>true</present><percentCharge>50</percentCharge></battery></powerManagementResponse>"

    monkeypatch.setattr(media, "SoundTouchClient", Client)
    with TestClient(create_web_app()) as client:
        assert client.post(f"/api/battery/patch/{device_id}/apply", json={"confirmation": "no"}).status_code == 409
        unsupported = client.post(f"/api/battery/patch/{device_id}/apply", json={"confirmation": media.BATTERY_PATCH_CONFIRMATION, "memory_checked": True})
    assert unsupported.status_code == 409
    assert unsupported.json()["detail"]["error"] == "unsupported checksum"


@pytest.mark.parametrize("operation", ["apply", "rollback"])
def test_battery_writes_require_explicit_memory_confirmation_even_without_preview_flag(monkeypatch, operation):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    phrase = media.BATTERY_PATCH_CONFIRMATION if operation == "apply" else media.BATTERY_ROLLBACK_CONFIRMATION

    async def no_probe(*args, **kwargs):
        pytest.fail("invalid confirmation must fail before contacting the radio")

    monkeypatch.setattr(media, "_battery_monitor_status", no_probe)
    with TestClient(create_web_app(background_tasks=False)) as client:
        for extra, code in [
            ({}, 409), ({"memory_checked": False}, 409), ({"memory_checked": "false"}, 409),
            ({"memory_checked": 1}, 409), ({"memory_checked": True, "dry_run": True}, 400),
            ({"memory_checked": True, "dry_run": 0}, 400),
        ]:
            result = client.post(f"/api/battery/patch/{device_id}/{operation}",
                                 json={"confirmation": phrase, **extra})
            assert result.status_code == code


def test_battery_patch_apply_creates_backup_before_write(monkeypatch):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    commands = []

    def fake_ssh(device, command, **kwargs):
        commands.append(command)
        if "dd of=" in command:
            assert command.index("cp /opt/Bose/BatteryMonitor /mnt/nv/BatteryMonitor.basswiesn-backup") < command.index("dd of=/opt/Bose/BatteryMonitor")
            backup = media.BATTERY_MONITOR_PATCH["backup_file"]
            assert f"if test ! -e {backup}" in command
            assert command.index(f"sha256sum {backup}") < command.index("mount -o remount,rw")
            return _probe_output(media.BATTERY_MONITOR_PATCH["expected_patched_sha256"], "41 00 00 00 00", media.BATTERY_MONITOR_PATCH["expected_original_sha256"])
        if len(commands) >= 2:
            return _probe_output(media.BATTERY_MONITOR_PATCH["expected_patched_sha256"], "41 00 00 00 00", media.BATTERY_MONITOR_PATCH["expected_original_sha256"])
        return _probe_output(media.BATTERY_MONITOR_PATCH["expected_original_sha256"], "53 41 4e 59 4f")

    monkeypatch.setattr(media, "_run_battery_ssh", fake_ssh)

    class Client:
        def __init__(self, ip):
            self.ip = ip

        async def get_xml(self, endpoint):
            return "<powerManagementResponse><battery><present>true</present><percentCharge>50</percentCharge></battery></powerManagementResponse>"

    monkeypatch.setattr(media, "SoundTouchClient", Client)
    with TestClient(create_web_app()) as client:
        result = client.post(f"/api/battery/patch/{device_id}/apply", json={"confirmation": media.BATTERY_PATCH_CONFIRMATION, "memory_checked": True})
    assert result.status_code == 200
    assert result.json()["changed"] is True


def test_existing_non_stock_backup_is_not_overwritten_or_restored(monkeypatch):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    calls = []

    def fake_ssh(device, command, **kwargs):
        calls.append(command)
        return _probe_output(media.BATTERY_MONITOR_PATCH["expected_original_sha256"], backup_sha="7" * 64)

    monkeypatch.setattr(media, "_run_battery_ssh", fake_ssh)
    with TestClient(create_web_app(background_tasks=False)) as client:
        for action, confirm in [("apply", media.BATTERY_PATCH_CONFIRMATION), ("rollback", media.BATTERY_ROLLBACK_CONFIRMATION)]:
            result = client.post(f"/api/battery/patch/{device_id}/{action}",
                                 json={"confirmation": confirm, "memory_checked": True})
            assert result.status_code == 409
            assert "backup differs" in result.json()["detail"]
    assert len(calls) == 2 and not any("remount" in command for command in calls)


def test_battery_rollback_blocks_without_backup_or_yes(monkeypatch):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    monkeypatch.setattr(media, "_run_battery_ssh", lambda *args, **kwargs: _probe_output(media.BATTERY_MONITOR_PATCH["expected_patched_sha256"], "41 00 00 00 00", ""))

    with TestClient(create_web_app()) as client:
        assert client.post(f"/api/battery/patch/{device_id}/rollback", json={"confirmation": "no"}).status_code == 409
        missing = client.post(f"/api/battery/patch/{device_id}/rollback", json={"confirmation": media.BATTERY_ROLLBACK_CONFIRMATION, "memory_checked": True})
    assert missing.status_code == 409
    assert "backup" in str(missing.json()).lower()


def test_normal_setup_flow_never_uses_battery_patch():
    assert all("battery" not in step for step in setup.SETUP_JOB_STEPS)
    assert "battery_patch" not in open("basswiesn/app/routers/setup.py", encoding="utf-8").read()
pytestmark = pytest.mark.integration


def _power_xml(fields: str) -> str:
    return f"<powerManagementResponse><battery>{fields}</battery></powerManagementResponse>"


@pytest.mark.parametrize("phase", ["preflight", "wrong-bytes", "wrong-digest", "backup-lost", "rollback"])
def test_inconsistent_monitor_readback_never_confirms_or_repeats_a_write(monkeypatch, phase):
    device_id = f"BAT{uuid4().hex[:8]}"
    _add_portable(device_id)
    patch = media.BATTERY_MONITOR_PATCH
    stock = patch["expected_original_sha256"]
    patched = patch["expected_patched_sha256"]
    changed = patch["patch_bytes_hex"]
    probe = _probe_output(stock)
    if phase == "rollback":
        probe = _probe_output(patched, changed, stock)
    elif phase == "preflight":
        probe = _probe_output(stock, changed)
    after = {
        "wrong-bytes": _probe_output(patched, backup_sha=stock),
        "wrong-digest": _probe_output("0" * 64, changed, stock),
        "backup-lost": _probe_output(patched, changed),
        "rollback": _probe_output(stock, changed, stock),
        "preflight": "",
    }
    calls = []

    def fake_ssh(device, command, **kwargs):
        calls.append(command)
        return [probe, "sent", after[phase]][len(calls)-1]

    monkeypatch.setattr(media, "_run_battery_ssh", fake_ssh)
    action = "rollback" if phase == "rollback" else "apply"
    confirm = media.BATTERY_ROLLBACK_CONFIRMATION if phase == "rollback" else media.BATTERY_PATCH_CONFIRMATION
    with TestClient(create_web_app(background_tasks=False)) as client:
        result = client.post(f"/api/battery/patch/{device_id}/{action}",
                             json={"confirmation": confirm, "memory_checked": True})
    assert result.status_code == (409 if phase == "preflight" else 502)
    assert len(calls) == (1 if phase == "preflight" else 3)
    assert all("remount" not in calls[i] for i in {0, len(calls)-1})


@pytest.mark.parametrize("xml,detected", [
    ("", None),
    (_power_xml("<capable>true</capable>"), None),
    (_power_xml("<present>false</present>"), False),
])
def test_missing_battery_measurements_are_not_evidence_of_absence(xml: str, detected: bool | None) -> None:
    diagnosis = portable_battery_diagnosis("SoundTouch Portable", xml)
    assert diagnosis["battery_detected"] is detected
    assert diagnosis["fix_recommended"] is False
    state = diagnosis["battery_values"]
    assert state["source_of_truth"] == "unknown"
    assert state["percent_charge"] is None
    assert state["percent_sources_match"] is None


@pytest.mark.parametrize("xml,cli", [
    (_power_xml("<present>true</present><percentCharge>64</percentCharge>"), ""),
    ("", "Manufacturer name: THIRD_PARTY"),
])
def test_verified_original_monitor_alone_cannot_justify_a_fix(xml: str, cli: str) -> None:
    patch = media.BATTERY_MONITOR_PATCH
    diagnosis = portable_battery_diagnosis(
        "SoundTouch Portable", xml, cli, patch["expected_original_sha256"], patch["expected_original_bytes_hex"]
    )
    assert diagnosis["fix_recommended"] is False


@pytest.mark.parametrize("digest", ["", "0" * 64])
@pytest.mark.parametrize("reported_bytes", ["41 00 00 00 00", "4100000000", "53 41 4e 59 4f"])
def test_monitor_byte_pattern_cannot_replace_a_known_hash(digest: str, reported_bytes: str) -> None:
    diagnosis = portable_battery_diagnosis(
        "SoundTouch Portable", _power_xml("<present>true</present><percentCharge>64</percentCharge>"),
        "Manufacturer name: THIRD_PARTY\nBattery relative state of charge: 64%", digest, reported_bytes,
    )
    assert diagnosis["battery_detected"] is True
    assert diagnosis["patch_status"] == "unknown"
    assert diagnosis["fix_recommended"] is False


@pytest.mark.parametrize("value", [
    "-1", "-0.1", "100.1", "101", ".", "4..2", "unknown", "nan", "inf", "-inf", "9" * 400,
])
def test_invalid_charge_is_not_rounded_into_range_or_reported_as_a_measurement(value: str) -> None:
    xml = _power_xml(f"<percentCharge>{value}</percentCharge>")
    cli = f"Battery relative state of charge: {value}%"
    diagnosis = portable_battery_diagnosis("SoundTouch Portable", xml, cli)
    state = diagnosis["battery_values"]
    assert state["http"]["percent_charge"] is None
    assert state["cli17000"]["relative_state_of_charge"] is None
    assert state["cli17000"]["relative_state_of_charge_exact"] is None
    assert state["percent_charge"] is None
    assert state["level_bucket"] is None
    assert state["source_of_truth"] == "unknown"
    assert state["percent_sources_match"] is None
    assert diagnosis["battery_detected"] is None
    assert diagnosis["fix_recommended"] is False


@pytest.mark.parametrize("http,cli,percent,source", [
    ("0", "101", 0, "http.powerManagement"),
    ("inf", "100", 100, "cli17000.ba8"),
])
def test_one_valid_charge_reading_cannot_corroborate_itself(
    http: str, cli: str, percent: int, source: str
) -> None:
    diagnosis = portable_battery_diagnosis(
        "SoundTouch Portable", _power_xml(f"<percentCharge>{http}</percentCharge>"),
        f"Battery relative state of charge: {cli}%",
    )
    state = diagnosis["battery_values"]
    assert state["percent_charge"] == percent
    assert state["source_of_truth"] == source
    assert state["percent_sources_match"] is None
