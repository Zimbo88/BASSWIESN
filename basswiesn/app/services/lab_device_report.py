"""Historical device findings. Read the local database, never refresh a radio."""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
import json
import re
from typing import Any
from xml.etree.ElementTree import ParseError

from sqlalchemy import func
from sqlalchemy.orm import Session

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Device, DeviceActionJournal, RuntimeState, TelemetryEvent
from basswiesn.app.services import smart_diagnostics
from basswiesn.app.services.battery import parse_battery_cli
from basswiesn.app.services.catalogs import RADIO_LOG_SSH_PLAN
from basswiesn.app.services.device_state import runtime_state_key
from basswiesn.app.services.lab_firmware_signals import firmware_signal
from basswiesn.app.services.native_audio_signals import audio_marker
from basswiesn.app.services.radio_reboots import JOB_PREFIX
from basswiesn.app.services.recovery import RecoveryStatus

_UPTIME = re.compile(
    r"\s*(?:[01]?[0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]\s+up\s+"
    r"(?:(?P<days>[0-9]{1,5}) days?,\s+)?"
    r"(?:(?P<hours>[01]?[0-9]|2[0-3]):(?P<minutes>[0-5][0-9])|(?P<short>[0-9]{1,2}) min),"
    r"\s*(?:[0-9]+ users?,\s*)?load average:\s*[0-9.]+,\s*[0-9.]+,\s*[0-9.]+\s*"
)
_LIMIT = 131072
_FAULTS = frozenset({
    "AMPLIFIER_FAULT", "BATTERY_COMM_ERROR", "BATTERY_TEMPERATURE_FAULT", "BATTERY_FAULT",
    "BATTERY_OVERVOLTAGE", "BATTERY_TEMPERATURE_UNREADABLE", "BATTERY_VOLTAGE_UNREADABLE",
    "BATTERY_CHARGE_UNREADABLE", "BATTERY_ID_UNREADABLE", "BATTERY_FAULT_UNREADABLE",
    "BATTERY_DC_UNREADABLE", "AUDIO_OUTPUT_INIT_FAILED", "AUDIO_OUTPUT_WRITE_FAILED",
})


def _stamp(value: datetime) -> int:
    return int((value if value.tzinfo else value.replace(tzinfo=UTC)).timestamp())


def _json(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _uptime(stdout: str) -> int | None:
    # BusyBox uptime reports elapsed minutes, not the radio's boot timestamp.
    matches = [m for line in stdout.splitlines() if (m := _UPTIME.fullmatch(line))]
    if len(matches) != 1:
        return None
    fields = matches[0].groupdict("0")
    if int(fields["short"]) >= 60:
        return None
    hours = int(fields["days"]) * 24 + int(fields["hours"])
    return 60 * (hours * 60 + int(fields["minutes"]) + int(fields["short"]))


def _last_reboot(db: Session, key: str, now: datetime) -> tuple[int | None, str | None]:
    # Job completion is evidence of a verified return, not the moment of boot.
    completed = db.query(func.max(DeviceActionJournal.ts)).filter_by(
        device_id=key, action="maintenance_reboot", phase="completed", result="VERIFIED", verified=True,
    ).filter(DeviceActionJournal.ts <= now).scalar()
    jobs = db.query(RuntimeState.updated_at, RuntimeState.key, RuntimeState.value).filter(
        RuntimeState.key.startswith(JOB_PREFIX, autoescape=True), RuntimeState.updated_at <= now,
        func.length(RuntimeState.value) <= _LIMIT, RuntimeState.value.contains(key, autoescape=True),
    ).order_by(RuntimeState.updated_at.desc()).limit(32)
    for when, name, raw in jobs:
        if completed and _stamp(when) <= _stamp(completed):
            break
        job = _json(raw)
        if name != JOB_PREFIX + str(job.get("id", "")) or not isinstance(job.get("results"), list):
            continue
        results = [r for r in job["results"] if isinstance(r, dict) and r.get("device_id") == key]
        if (len(results) == 1 and results[0].get("verified") is True
                and results[0].get("status") == "VERIFIED"
                and results[0].get("endpoint_restart_observed") is True):
            return _stamp(when), "REBOOT_JOB"
    return (_stamp(completed), "MAINTENANCE") if completed else (None, None)


def _cli_sample(text: str) -> dict[str, Any]:
    # Restrict the existing parser to unambiguous battery records. Never
    # export serials or match an arbitrary line containing a title or a URL.
    records = [line.strip().removeprefix("->").strip() for line in text.splitlines()]
    values = []
    for label, pattern in (
        ("Battery voltage:", r"[0-9]{1,2}(?:\.[0-9]{1,6})?\s*V"),
        ("Battery temperature:", r"[+-]?[0-9]{1,3}(?:\.[0-9]{1,6})?\s*deg\. C(?:;\s*[0-9.]+ deg\. K)?"),
        ("Battery relative state of charge:", r"[0-9]{1,3}(?:\.[0-9]{1,6})?%(?: \(calc'ed: [0-9.]+ %\))?"),
        ("DC present;", r"true|false"),
    ):
        lines = [line for line in records if line.startswith(label)]
        if len(lines) == 1 and re.fullmatch(pattern, lines[0][len(label):].strip()):
            values.append(lines[0])
    parsed = parse_battery_cli("\n".join(values))
    temp = parsed["temperature_c"]
    return {"temperature_c": temp if temp is not None and temp >= -273.15 else None,
            "voltage_v": parsed["voltage_v"], "battery_pct": parsed["relative_state_of_charge"],
            "power": {True: "AC", False: "BATTERY"}.get(parsed["dc_present"], "UNKNOWN")}


def _power_sample(text: str, identity: str) -> tuple[dict[str, Any], set[str]]:
    try:
        if len(text) > smart_diagnostics.MAX_XML_BYTES:
            return {}, set()
        # Legacy captures may omit IDs. A conflicting one anywhere in the
        # single-radio response invalidates both measurements and fault codes.
        if any(value.strip().upper() != identity.upper() for node in parse_xml(text).iter()
               for key, value in node.attrib.items() if key.lower() == "deviceid"):
            return {}, set()
        parsed = smart_diagnostics.inspect(text)
    except (ValueError, ParseError, LookupError):
        return {}, set()
    fields, codes = parsed["values"], parsed["codes"]
    if parsed["kind"] != "battery" or not isinstance(fields, dict) or not isinstance(codes, list):
        return {}, set()
    faults = set(codes).difference({"FAULTS_MISSING", "FAULTS_EMPTY", "UNKNOWN"})
    if fields["present"] is False or fields["capable"] is False:
        return {}, faults
    return {"battery_pct": fields["percent_charge"],
            "power": {True: "BATTERY", False: "AC"}.get(fields["running_on_battery"], "UNKNOWN")}, faults


def _past(value: object, now: datetime) -> int | None:
    if not isinstance(value, str) or not 19 <= len(value) <= 40:
        return None
    try:
        timestamp = _stamp(datetime.fromisoformat(value))
    except (ValueError, OverflowError, OSError):
        return None
    return timestamp if 0 < timestamp <= _stamp(now) else None


def _counter(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**53 else None


def _watchdog(db: Session, key: str, now: datetime) -> dict[str, Any]:
    # Keepalive polls and confirmed live-stream FINISH reports are independent.
    # A long playing session is neither a failure nor a reconnect trigger.
    raw = db.query(RuntimeState.value).filter(
        RuntimeState.key == runtime_state_key(key), RuntimeState.updated_at <= now,
        func.length(RuntimeState.value) <= _LIMIT,
    ).scalar()
    saved = _json(raw).get("playback_keepalive") if raw else None
    info = saved if isinstance(saved, dict) and _past(saved.get("last_keepalive_at"), now) else {}
    failures = _counter(info.get("consecutive_failures"))
    check = info.get("last_safe_recovery")
    check_status = None
    if (isinstance(check, dict) and check.get("automatic") is True and check.get("radio_write") is False
            and check.get("status") in tuple(RecoveryStatus)):
        check_status = check["status"]

    journal = DeviceActionJournal
    rows = db.query(journal.ts, journal.phase, journal.result, journal.verified).filter_by(
        device_id=key, action="live_radio_reconnect", trigger="confirmed_live_eos",
    ).filter(journal.ts <= now).order_by(journal.id.desc()).limit(5)
    history = []
    for when, phase, result, verified in rows:
        outcome = "UNCONFIRMED"
        if phase == "NO_WRITE_ATTEMPT":
            outcome = "SKIPPED"
        elif phase == "READBACK_COMPLETE":
            if result == "PLAYBACK_VERIFIED" and verified:
                outcome = "PLAYBACK_VERIFIED"
            elif result in ("USER_STANDBY", "READBACK_DIVERGED"):
                outcome = result
        history.append({"at": _stamp(when), "outcome": outcome})
    return {
        "last_poll_at": _past(info.get("last_keepalive_at"), now),
        "last_success_at": _past(info.get("last_heartbeat_at"), now),
        "last_failure_at": _past(info.get("last_failed_at"), now),
        "failures": failures,
        "backoff_seconds": _counter(info.get("backoff_seconds")) if failures else None,
        "longest_playback_seconds": _counter(info.get("longest_playback_seconds")),
        "last_check_status": check_status, "stream_ends": history,
    }


def device_report(db: Session, device: Device) -> dict[str, Any]:
    key, now = device.device_id, datetime.now(UTC)
    reboot, source = _last_reboot(db, key, now)
    result: dict[str, Any] = {
        "radio_contacted": False, "source": "SAVED_EVIDENCE", "status": "UNKNOWN",
        "last_verified_reboot_at": reboot, "reboot_source": source,
        "uptime_observed_at": None, "uptime_seconds": None, "estimated_boot_at": None,
        "sensor_observed_at": None, "sensor_source": None, "temperature_c": None, "voltage_v": None,
        "battery_pct": None, "power": "UNKNOWN", "fault_codes": [], "faults_observed_at": None,
        "temperature_limit_c": None, "voltage_limit_v": None,
        "watchdog": _watchdog(db, key, now),
    }
    # At most the latest capture per evidence type. Do not mix values from
    # different observations into a fictitious simultaneous measurement.
    base = db.query(TelemetryEvent.ts, func.substr(TelemetryEvent.payload, 1, _LIMIT + 1), TelemetryEvent.id).filter(
        TelemetryEvent.device_id == key, TelemetryEvent.ts <= now,
    ).order_by(TelemetryEvent.ts.desc(), TelemetryEvent.id.desc())
    # Both transports can finish in one second. Use the same timestamp and
    # tie-break as the query; round only after selecting the latest evidence.
    sensors: list[tuple[datetime, int, str, dict[str, Any]]] = []
    alerts: list[tuple[datetime, int, set[str]]] = []
    for kind, endpoint in (("cli17000", "cli17000"), ("http", "/powerManagement")):
        capture = base.filter(TelemetryEvent.endpoint == endpoint,
                              TelemetryEvent.event_type.startswith("radio_log_" + kind + ":", autoescape=True)).first()
        if not capture or len(capture[1]) > _LIMIT:
            continue
        when, text, event_id = capture
        if kind == "http":
            fields, codes = _power_sample(text, key)
            if codes:
                alerts.append((when, event_id, codes))
        else:
            fields = _cli_sample(text)
        if any(v is not None and v != "UNKNOWN" for v in fields.values()):
            sensors.append((when, event_id, endpoint, fields))
    if sensors:
        at, _, origin, readings = max(sensors, key=lambda row: row[:2])
        result.update(readings, sensor_source=origin, sensor_observed_at=_stamp(at))
    # The capture plan's first two records store uptime and a bounded log
    # tail. Only compare the stored metadata; never execute a command here.
    for command in RADIO_LOG_SSH_PLAN[:2]:
        capture = base.filter(
            TelemetryEvent.endpoint == "ssh-readonly",
            TelemetryEvent.event_type.startswith("radio_log_ssh:", autoescape=True),
            TelemetryEvent.payload.contains(command, autoescape=True),
        ).first()
        if not capture or len(capture[1]) > _LIMIT:
            continue
        when, payload, event_id = capture[0], _json(capture[1]), capture[2]
        stdout = payload.get("stdout")
        if (payload.get("command") != command or not isinstance(stdout, str)
                or type(payload.get("returncode")) is not int or payload["returncode"] != 0):
            continue
        if command == RADIO_LOG_SSH_PLAN[0]:
            uptime = _uptime(stdout)
            if uptime is not None and uptime <= _stamp(when):
                result.update(uptime_seconds=uptime, uptime_observed_at=_stamp(when), estimated_boot_at=_stamp(when) - uptime)
        else:
            lines = [line for line in stdout.splitlines()[-300:] if len(line) <= 2048]
            codes = {marker.code for line in lines if (marker := audio_marker(line)) and marker.code in _FAULTS}
            messages = Counter(code for line in lines if (code := firmware_signal(line)))
            if messages:
                # The capture timestamp is not an event time. One physical
                # action can generate several lines in the state machines.
                result["firmware_messages"] = {"captured_at": _stamp(when), "counts": dict(messages)}
            if codes:
                alerts.append((when, event_id, codes))
    if alerts:
        at, _, codes = max(alerts, key=lambda row: row[:2])
        result.update(status="FAULT_RECORDED", fault_codes=sorted(codes), faults_observed_at=_stamp(at))
    elif reboot or result["uptime_observed_at"] or sensors:
        result["status"] = "OBSERVED"
    return result
