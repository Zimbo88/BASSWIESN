import math
import re
import xml.etree.ElementTree as ET

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.radio_patch_policy import BATTERY_LEGACY, BATTERY_PATCHED, BATTERY_STOCK


def _bool(value: str | None) -> bool | None:
    if value is None or value == "":
        return None
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False
    return None


def _number(pattern: str, text: str) -> float | None:
    match = re.search(pattern, text, re.IGNORECASE)
    try:
        value = float(match.group(1)) if match else None
    except ValueError:
        return None
    return value if value is not None and math.isfinite(value) else None


def battery_bucket(percent: int | None) -> int | None:
    if percent is None:
        return None
    for upper in (20, 40, 60, 75, 100):
        if percent <= upper:
            return upper
    return 100


def parse_power_management(xml_text: str) -> dict:
    try:
        root = parse_xml(xml_text or "")
    except ET.ParseError:
        # A diagnostic response must never echo attacker-controlled XML, DTDs,
        # local paths or a possibly very large malformed payload.
        return {"parse_error": "invalid or unsafe powerManagement XML"}
    battery = root.find(".//battery")
    percent_text = battery.findtext("percentCharge", "") if battery is not None else ""
    try:
        measurement = float(percent_text) if percent_text else None
        percent = int(measurement) if measurement is not None and 0 <= measurement <= 100 else None
    except ValueError:
        percent = None
    return {
        "power_state": root.findtext("powerState", ""),
        "capable": _bool(battery.findtext("capable") if battery is not None else None),
        "present": _bool(battery.findtext("present") if battery is not None else None),
        "running_on_battery": _bool(battery.findtext("runningOnBattery") if battery is not None else None),
        "percent_charge": percent,
        "level_bucket": battery_bucket(percent),
    }


def parse_battery_cli(text: str) -> dict:
    relative = _number(r"relative state of charge:\s*([+-]?[0-9.]+)%", text)
    if relative is not None and not 0 <= relative <= 100:
        relative = None
    build = re.search(r"Battery build date:\s*raw=([^,\r\n]+),\s*([^\r\n]+)", text, re.IGNORECASE)
    serial = re.search(r"Battery serial number:\s*([^\r\n]+)", text, re.IGNORECASE)
    version = re.search(r"Battery version:\s*([^\r\n]+)", text, re.IGNORECASE)
    status = re.search(r"Battery status is\s*:\s*([^\r\n]+)", text, re.IGNORECASE)
    fault = re.search(r"Battery Fault Code:\s*([^\s\r\n]+)", text, re.IGNORECASE)
    charger = re.search(r"Battery charger:\s*(on|off)", text, re.IGNORECASE)
    manufacturer = re.search(r"Manufacturer name:[ \t]*([^\r\n]+)", text, re.IGNORECASE)
    dc_present = re.search(r"DC present;\s*(true|false)", text, re.IGNORECASE)
    percent = int(round(relative)) if relative is not None else None
    charger_enabled = charger.group(1).lower() == "on" if charger else None
    return {
        "dc_present": _bool(dc_present.group(1)) if dc_present else None,
        "voltage_v": _number(r"Battery voltage:\s*([+-]?[0-9.]+)\s*V", text),
        "temperature_c": _number(r"Battery temperature:\s*([+-]?[0-9.]+)\s*deg\.\s*C", text),
        "current_a": _number(r"Battery current:\s*([+-]?[0-9.]+)\s*A", text),
        "status_raw": status.group(1).strip() if status else "",
        "build_date_raw": build.group(1).strip() if build else "",
        "build_date": build.group(2).strip() if build else "",
        "serial": serial.group(1).strip() if serial else "",
        "version": version.group(1).strip() if version else "",
        "relative_state_of_charge": percent,
        "relative_state_of_charge_exact": relative,
        "level_bucket": battery_bucket(percent),
        "fault_code": fault.group(1) if fault else "",
        # The retained Portable captures prove this is the charger-enable
        # signal.  It can remain "on" while DC is absent and the pack is
        # discharging, so it must not be treated as external-power evidence.
        "charger_enabled": charger_enabled,
        "charger_on": charger_enabled,
        "manufacturer": manufacturer.group(1).strip() if manufacturer else "",
    }


def _power_input_evidence(http: dict, cli: dict) -> dict:
    """Reconcile independent, read-only power-source observations.

    ``ba p`` directly reports DC presence while ``runningOnBattery`` is the
    public HTTP mirror.  Retained Sideboard captures contain both matching
    states.  A mismatch is intentionally surfaced as CONFLICT rather than
    resolved by guessing which observation is stale.
    """

    dc_present = cli.get("dc_present")
    running_on_battery = http.get("running_on_battery")
    http_external = None if running_on_battery is None else not running_on_battery
    if dc_present is not None and http_external is not None:
        if dc_present != http_external:
            return {
                "status": "CONFLICT",
                "external_power_present": None,
                "sources_match": False,
                "evidence": ["cli17000.ba_p", "http.powerManagement.runningOnBattery"],
            }
        return {
            "status": "EXTERNAL_POWER" if dc_present else "BATTERY",
            "external_power_present": dc_present,
            "sources_match": True,
            "evidence": ["cli17000.ba_p", "http.powerManagement.runningOnBattery"],
        }
    if dc_present is not None:
        return {
            "status": "EXTERNAL_POWER" if dc_present else "BATTERY",
            "external_power_present": dc_present,
            "sources_match": None,
            "evidence": ["cli17000.ba_p"],
        }
    if http_external is not None:
        return {
            "status": "EXTERNAL_POWER" if http_external else "BATTERY",
            "external_power_present": http_external,
            "sources_match": None,
            "evidence": ["http.powerManagement.runningOnBattery"],
        }
    return {
        "status": "UNKNOWN",
        "external_power_present": None,
        "sources_match": None,
        "evidence": [],
    }


def _charging_evidence(cli: dict, power_input: dict) -> bool | None:
    """Return only an evidence-backed charge direction.

    Charger enable alone is not enough: it was observed enabled with DC absent,
    negative current and an explicit Discharging status.  Unknown combinations
    stay unknown instead of becoming a false positive.
    """

    external_power = power_input.get("external_power_present")
    status = str(cli.get("status_raw") or "").lower()
    current = cli.get("current_a")
    if external_power is False or "discharging" in status:
        return False
    if external_power is not True:
        return None
    if re.search(r"(?:^|[;\s-])charging(?:[;\s]|$)", status):
        return True
    if isinstance(current, (int, float)):
        if current > 0.01:
            return True
        if current < -0.01:
            return False
    return None


def battery_state(power_xml: str, cli_text: str = "") -> dict:
    http = parse_power_management(power_xml)
    cli = parse_battery_cli(cli_text) if cli_text else {}
    cli_percent = cli.get("relative_state_of_charge")
    http_percent = http.get("percent_charge")
    effective_percent = cli_percent if cli_percent is not None else http_percent
    power_input = _power_input_evidence(http, cli)
    charging = _charging_evidence(cli, power_input)
    return {
        **http,
        "percent_charge": effective_percent,
        "level_bucket": battery_bucket(effective_percent),
        "charging": charging,
        "charger_enabled": cli.get("charger_enabled"),
        "power_input": power_input,
        # No retained transition contains a voltage-collapse/reboot signature,
        # and the static strings alone cannot prove a brownout threshold.
        "brownout_evidence": "NOT_ESTABLISHED",
        "source_of_truth": ("cli17000.ba8" if cli_percent is not None else
                            "http.powerManagement" if http_percent is not None else "unknown"),
        "http": http,
        "cli17000": cli,
        "percent_sources_match": None if cli_percent is None or http_percent is None else cli_percent == http_percent,
        "safety": {"excluded_command": "ba s", "reason": "ship/storage-mode command; never run automatically"},
    }


KNOWN_BATTERY_PROFILES = {
    "BOSE_A": "BOSE_A identifier",
    "BOSE_SANYO": "BOSE_SANYO identifier",
    "SANYO": "SANYO identifier",
    "ICC": "ICC identifier",
}


def portable_battery_diagnosis(device_model: str, power_xml: str = "", cli_text: str = "", monitor_sha256: str = "", monitor_bytes_hex: str = "", backup_sha256: str = "") -> dict:
    state = battery_state(power_xml, cli_text)
    manufacturer = (state.get("cli17000") or {}).get("manufacturer", "").strip().upper()
    profile_known = manufacturer in KNOWN_BATTERY_PROFILES
    supported = "portable" in (device_model or "").lower()
    present = state.get("present")
    if present is None and state.get("percent_charge") is not None:
        present = True
    patch_status = "unknown"
    probe = "".join(monitor_bytes_hex.lower().split())
    if monitor_sha256 == BATTERY_STOCK and probe == "53414e594f":
        patch_status = "unpatched"
    if monitor_sha256 in {BATTERY_PATCHED, BATTERY_LEGACY} and probe == "4100000000":
        patch_status = "patched"
    # Neither a manufacturer string nor matching charge counters establish
    # pack compatibility. Even the original packs report different names.
    return {
        "portable_model": device_model or "",
        "supported_portable": supported,
        "battery_detected": present,
        "battery_id": manufacturer,
        "battery_profile": KNOWN_BATTERY_PROFILES.get(manufacturer, "unknown"),
        "battery_profile_known": profile_known,
        "pack_compatibility": "UNVERIFIED",
        "battery_values": state,
        "battery_monitor_sha256": monitor_sha256,
        "battery_monitor_bytes": monitor_bytes_hex,
        "patch_status": patch_status,
        # Legacy images can differ at the additional probe. Identify the
        # archive for diagnosis without changing the existing write gate.
        "monitor_image": {
            BATTERY_LEGACY: "LEGACY",
            BATTERY_STOCK: "STOCK",
            BATTERY_PATCHED: "PATCHED",
        }.get(monitor_sha256, "UNKNOWN"),
        "backup_status": "present" if backup_sha256 else "missing",
        "backup_sha256": backup_sha256,
        "backup_matches_stock": backup_sha256 == BATTERY_STOCK if backup_sha256 else None,
        "fix_recommended": False,
        "without_fix": [
            "Eine unbekannte Kennung allein belegt weder einen Defekt noch die Notwendigkeit eines Patches.",
        ],
        "with_fix": [
            "Der Patch ändert die Kennungserkennung. Eine sichere Ladung oder korrekte Anzeige ist damit nicht nachgewiesen.",
        ],
        "risk_notes": [
            "Nur SoundTouch Portable mit unterstütztem BatteryMonitor-Checksum patchen.",
            "Backup und Byte-Verify sind Pflicht.",
            "Rollback ist nur mit gültigem Backup möglich.",
        ],
    }
