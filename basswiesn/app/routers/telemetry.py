import asyncio
import json
import re
import socket
import subprocess
import time
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StrictBool, ConfigDict
from sqlalchemy.orm import Session

from basswiesn.app.db import get_db
from basswiesn.app.db.settings import read_settings
from basswiesn.app.core.setup_mode import is_yes_confirmation
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.repositories.diagnostics import DiagnosticsRepository
from basswiesn.app.models import ConfigBackup, Device, TelemetryEvent, utc_now
from basswiesn.app.routers.shared import device_or_404, summarize_payload
from basswiesn.app.services.catalogs import (
    RADIO_LOG_CLI17000_COMMANDS,
    RADIO_LOG_GUARDED_HTTP_ENDPOINTS,
    RADIO_LOG_HTTP_ENDPOINTS,
    RADIO_LOG_SSH_CLASSIFICATION_COMMANDS,
    RADIO_LOG_SSH_PLAN,
)
from basswiesn.app.services.native_log_analysis import (
    NativeLogLimitError,
    analyze_native_log_lines,
    compact_native_log_summary,
    native_log_analysis_has_evidence,
)
from basswiesn.app.services.network_security import validate_outbound_host
from basswiesn.app.services.protected_devices import is_protected_ip, reject_protected_write_ip
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.device_state import pending_recovery, recover_verified_endpoint, runtime_from_now_playing
from basswiesn.app.services.device_settings_writer import IdentityMismatch
from basswiesn.app.services.remote_playback import radio_xml, selected_preset, transport
from basswiesn.app.services.settings_contract import read_actual_mute, read_actual_volume
from basswiesn.app.services.action_journal import record_transport_attempt
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.adapters.ssh import build_legacy_ssh_command

router = APIRouter(prefix="/api", tags=["telemetry"])


class ReconnectPreferenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


@router.get("/devices/{device_id}/live-reconnect")
def live_reconnect_preference(device_id: str, db: Session = Depends(get_db)) -> dict:
    from basswiesn.app.services.live_radio_reconnect import preference
    device = device_or_404(db, device_id)
    return preference(db, device.device_id)


@router.put("/devices/{device_id}/live-reconnect")
def set_live_reconnect_preference(device_id: str, body: ReconnectPreferenceBody, db: Session = Depends(get_db)) -> dict:
    from basswiesn.app.services.live_radio_reconnect import save_preference
    device = device_or_404(db, device_id)
    require_unprotected_device(device, action="live_reconnect_preference")
    return save_preference(db, device.device_id, body.enabled)


@router.get("/devices/{device_id}/remote-state")
async def remote_state(device_id: str, db: Session = Depends(get_db)) -> dict:
    """Small, identity-verified readback; never select a source or change volume.

    A truncated telemetry summary is not parseable XML and must not be used as
    the remote's user-facing playback state. Keep the complete readback separate
    from its structured fields. No background scan or device-wide settings probe.
    """
    device = device_or_404(db, device_id)
    require_unprotected_device(device, action="remote_state", requester="remote", method="GET", endpoint="/info")
    recovery = pending_recovery(db, device)
    identity, address = device.device_id, device.ip_address
    # Slow radios must not occupy the whole SQLite pool. Pin the target, not
    # the ORM object: rollback expires its attributes and a new IP may appear.
    db.rollback()
    client = SoundTouchClient(address, device_id=identity, request_purpose="remote_state")
    raw = {}
    try:
        radio_xml(await client.get_xml("/info"), "info", identity)
        raw["/now_playing"] = await client.get_xml("/now_playing")
        root = radio_xml(raw["/now_playing"], "nowPlaying", identity)
        controls = transport(root)
        slot = await selected_preset(client, root, identity) if controls else None
        if slot and root.find("ContentItem/preset") is not None:
            controls["reportedPreset"] = slot
        radio_xml(await client.get_xml("/info"), "info", identity)
        raw["/volume"] = await client.get_xml("/volume")
        volume_root = radio_xml(raw["/volume"], "volume", identity)
        actual = read_actual_volume(volume_root)
    except HTTPException:
        raise
    except IdentityMismatch:
        raise HTTPException(status_code=409, detail={"error": "identity_mismatch"}) from None
    except (ET.ParseError, ValueError):
        raise HTTPException(status_code=502, detail={"error": "invalid_radio_readback"}) from None
    except Exception:
        # Do not leak transport internals or treat a failed read as volume zero.
        raise HTTPException(status_code=502, detail={"error": "radio_unreachable"}) from None
    try:
        muted: bool | None = read_actual_mute(volume_root)
    except ValueError:
        # Older devices can still supply an exact volume without a mute flag.
        # Keep the observation usable without claiming the speaker is audible.
        muted = None
    runtime = runtime_from_now_playing(raw["/now_playing"])
    current = device_or_404(db, identity)
    require_unprotected_device(current, action="remote_state", requester="remote", method="GET", endpoint="/info")
    if current.ip_address != address:
        # A move is not an identity mismatch. Keep the read contract, but
        # neither remote may use this observation to unlock the new endpoint.
        db.rollback()
        return {"device_id": identity, "verified": False, "reason": "endpoint_changed"}
    if controls.get("seekSupported") and read_settings(db, ("ui_mode",)).get("ui_mode") == "lab":
        controls["seekPreview"] = True
    if recover_verified_endpoint(db, current, recovery):
        db.commit()
    else:
        db.rollback()
    # The generic runtime parser keeps the first status in playback_state
    # and the last in now_playing. Neither is authoritative on duplicates.
    if len(root.findall("playStatus")) > 1:
        runtime["playback_state"] = ""
        runtime["now_playing"].pop("playStatus", None)
    # An ad break can still carry the previous song. Project only station
    # context into both remotes; leave diagnostics and stored history intact.
    if controls.get("isAdvertisement") is True:
        runtime["now_playing"] = {"stationName": runtime["now_playing"].get("stationName")}
    return {"device_id": identity, "verified": True, "observed_at": utc_now().isoformat(),
            "source": runtime["current_source"], "play_status": runtime["playback_state"],
            "transport": controls, "selected_preset": slot,
            "now_playing": runtime["now_playing"], "volume": actual,
            "muted": muted, "raw": raw}


async def send_cli17000(ip_address: str, commands: list[str], timeout: float = 8.0) -> str:
    reject_protected_write_ip(
        ip_address,
        action="telemetry_cli17000",
        requester="telemetry",
        method="TELNET",
        endpoint="cli17000",
    )
    validation = validate_outbound_host(ip_address, port=17000)
    if not validation.ok:
        raise PermissionError(validation.reason)
    target = validation.addresses[0]

    def run() -> str:
        chunks: list[bytes] = []
        with socket.create_connection((target, 17000), timeout=timeout) as sock:
            sock.settimeout(0.8)
            time.sleep(0.25)
            for command in commands:
                sock.sendall((command + "\n").encode("utf-8"))
                time.sleep(0.75)
                while True:
                    try:
                        data = sock.recv(4096)
                    except socket.timeout:
                        break
                    if not data:
                        break
                    chunks.append(data)
        return b"".join(chunks).decode("utf-8", errors="replace")

    def is_write(command: str) -> bool:
        normalized = " ".join(str(command or "").strip().lower().split())
        return not (
            normalized.startswith("getpdo ")
            or normalized.endswith(" get")
            or normalized == "sys configuration"
        )

    writes = [command for command in commands if is_write(command)]
    started = time.monotonic()
    try:
        output = await asyncio.to_thread(run)
        if writes:
            record_transport_attempt(
                ip_address=ip_address,
                action="CLI17000 telemetry batch",
                trigger="telemetry",
                requested_state={"commands": writes},
                result="command_sent",
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        return output
    except Exception as exc:
        if writes:
            record_transport_attempt(
                ip_address=ip_address,
                action="CLI17000 telemetry batch",
                trigger="telemetry",
                requested_state={"commands": writes},
                result="failed",
                duration_ms=int((time.monotonic() - started) * 1000),
                error_category=exc.__class__.__name__,
            )
        raise


async def run_ssh_readonly_command(ip_address: str, username: str, command: str, timeout: int = 12) -> dict:
    if is_protected_ip(ip_address):
        write_masterlog(
            "protected_device_write_blocked",
            radio_ip=ip_address,
            action="telemetry_ssh_readonly",
            requester="telemetry",
            method="SSH",
            endpoint="ssh",
        )
        return {
            "returncode": 126,
            "stdout": "",
            "stderr": "protected device: SSH is blocked by PROTECTED_DEVICE_IPS",
        }
    validation = validate_outbound_host(ip_address, port=22)
    if not validation.ok:
        return {
            "returncode": 126,
            "stdout": "",
            "stderr": validation.reason,
        }
    target = validation.addresses[0]

    def run() -> dict:
        proc = subprocess.run(
            build_legacy_ssh_command(target, username, command),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}

    return await asyncio.to_thread(run)


async def capture_ssh_readonly_logs(device: Device, db: Session, reason: str = "manual", username: str = "root") -> dict:
    # A configured device ID stays protected even after a DHCP address change.
    require_unprotected_device(device, action="radio_log_ssh_capture", requester="telemetry")
    captured: list[dict] = []
    failed: list[dict] = []
    classification_lines: list[str] = []
    for command in RADIO_LOG_SSH_PLAN:
        try:
            result = await run_ssh_readonly_command(device.ip_address, username, command)
        except Exception as exc:
            failed.append({"command": command, "error": str(exc)})
            continue
        payload = json.dumps({"command": command, **result}, ensure_ascii=False)
        event = TelemetryEvent(
            device_id=device.device_id,
            event_type=f"radio_log_ssh:{reason}",
            endpoint="ssh-readonly",
            payload=payload,
            parsed_summary=summarize_payload(result.get("stdout") or result.get("stderr") or payload),
        )
        db.add(event)
        db.add(ConfigBackup(device_id=device.device_id, path=f"radio-log/{reason}/ssh/{len(captured)+1}.json", content=payload))
        item = {"command": command, "returncode": result["returncode"], "stdout_bytes": len(result.get("stdout", "")), "stderr_bytes": len(result.get("stderr", ""))}
        if result["returncode"] == 0:
            captured.append(item)
            if command in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS:
                classification_lines.extend(str(result.get("stdout") or "").splitlines())
        else:
            failed.append({**item, "stderr": result.get("stderr", "")[:500]})
    native_analysis: dict = {}
    if classification_lines:
        try:
            # Every classifier input command is independently bounded by both
            # ``tail -N`` and ``tail -c 524288``.  Their combined worst case is
            # larger than the old 2,000-line router override but remains well
            # inside the classifier's 20,000-line / 8-MiB fail-closed defaults.
            # Use that single authoritative limit instead of silently dropping
            # a valid, noisy capture at an inconsistent lower boundary.
            native_analysis = analyze_native_log_lines(classification_lines)
        except NativeLogLimitError:
            native_analysis = {
                "schema": "basswiesn-native-log-analysis-v1",
                "status": "LIMIT_EXCEEDED",
                "raw_evidence_included": False,
                "automatic_action": "NONE",
            }
        if native_log_analysis_has_evidence(native_analysis):
            db.add(
                TelemetryEvent(
                    device_id=device.device_id,
                    event_type=f"radio_log_analysis:{reason}",
                    endpoint="ssh-readonly/native-log-analysis",
                    payload=json.dumps(native_analysis, ensure_ascii=False, sort_keys=True),
                    parsed_summary=compact_native_log_summary(native_analysis),
                )
            )
    # Failed or blocked SSH attempts are not evidence that the radio was seen.
    if captured:
        device.last_seen = utc_now()
    return {
        "reason": reason,
        "username": username,
        "captured": captured,
        "failed": failed,
        "native_log_analysis": native_analysis,
    }


async def capture_radio_logs_for_device(device: Device, db: Session, reason: str = "manual", include_cli: bool = True) -> dict:
    require_unprotected_device(device, action="radio_log_capture", requester="telemetry")
    client = SoundTouchClient(device.ip_address, device_id=device.device_id)
    captured: list[dict] = []
    failed: list[dict] = []
    for endpoint in RADIO_LOG_HTTP_ENDPOINTS:
        try:
            payload = await client.get_xml(endpoint)
        except Exception as exc:
            failed.append({"source": "http", "endpoint": endpoint, "error": str(exc)})
            continue
        event = TelemetryEvent(
            device_id=device.device_id,
            event_type=f"radio_log_http:{reason}",
            endpoint=endpoint,
            payload=payload,
            parsed_summary=summarize_payload(payload),
        )
        db.add(event)
        db.add(ConfigBackup(device_id=device.device_id, path=f"radio-log/{reason}/http{endpoint}", content=payload))
        captured.append({"source": "http", "endpoint": endpoint, "bytes": len(payload)})
        if endpoint == "/info":
            device.info_xml = payload
        elif endpoint in {"/supportedURLs", "/capabilities"} and not device.capabilities_xml:
            device.capabilities_xml = payload
    if include_cli:
        try:
            cli_output = await send_cli17000(device.ip_address, RADIO_LOG_CLI17000_COMMANDS, timeout=5.0)
        except Exception as exc:
            failed.append({"source": "cli17000", "endpoint": "commands", "error": str(exc), "commands": RADIO_LOG_CLI17000_COMMANDS})
        else:
            event = TelemetryEvent(
                device_id=device.device_id,
                event_type=f"radio_log_cli17000:{reason}",
                endpoint="cli17000",
                payload=cli_output,
                parsed_summary=summarize_payload(cli_output),
            )
            db.add(event)
            db.add(ConfigBackup(device_id=device.device_id, path=f"radio-log/{reason}/cli17000.txt", content=cli_output))
            captured.append({"source": "cli17000", "endpoint": "commands", "bytes": len(cli_output), "commands": RADIO_LOG_CLI17000_COMMANDS})
    if captured:
        device.last_seen = utc_now()
    return {"reason": reason, "captured": captured, "failed": failed, "ssh_readonly_plan": RADIO_LOG_SSH_PLAN}


@router.get("/telemetry")
def telemetry(limit: int = 200, db: Session = Depends(get_db)) -> list[dict]:
    rows = DiagnosticsRepository(db).telemetry(limit)
    return [
        {
            "id": row.id,
            "ts": row.ts.isoformat(),
            "device_id": row.device_id,
            "event_type": row.event_type,
            "endpoint": row.endpoint,
            "parsed_summary": row.parsed_summary,
            "payload": row.payload,
        }
        for row in rows
    ]


@router.get("/telemetry/summary")
def telemetry_summary(db: Session = Depends(get_db)) -> dict:
    rows = DiagnosticsRepository(db).telemetry()
    by_type: dict[str, int] = {}
    by_device: dict[str, int] = {}
    for row in rows:
        by_type[row.event_type or "unknown"] = by_type.get(row.event_type or "unknown", 0) + 1
        by_device[row.device_id or "unknown"] = by_device.get(row.device_id or "unknown", 0) + 1
    return {"total": len(rows), "by_type": by_type, "by_device": by_device}


@router.post("/telemetry")
async def ingest_telemetry(payload: dict, db: Session = Depends(get_db)) -> dict:
    event_type = str(payload.get("event_type", "manual"))
    endpoint = str(payload.get("endpoint", ""))
    # These rows are server-owned evidence produced only after bounded native
    # log classification.  Letting the generic/manual ingest route mint the
    # same namespace would allow an arbitrary payload to fabricate diagnostic
    # status even though aggregate_native_log_analyses canonicalizes metadata.
    if event_type.startswith("radio_log_analysis:") or endpoint == (
        "ssh-readonly/native-log-analysis"
    ):
        raise HTTPException(status_code=400, detail="reserved telemetry namespace")
    raw = payload.get("payload", "")
    if not isinstance(raw, str):
        raw = str(raw)
    row = TelemetryEvent(
        device_id=payload.get("device_id", ""),
        event_type=event_type,
        endpoint=endpoint,
        payload=raw,
        parsed_summary=payload.get("parsed_summary") or summarize_payload(raw),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id}


@router.post("/devices/{device_id}/telemetry/probe")
async def probe_device_telemetry(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = device_or_404(db, device_id)
    endpoint = payload.get("endpoint", "/netStats")
    if endpoint not in {"/netStats", "/info", "/networkInfo", "/now_playing", "/nowPlaying", "/volume", "/getZone"}:
        raise HTTPException(status_code=400, detail="unsupported telemetry probe endpoint")
    if payload.get("dry_run", True):
        return {"dry_run": True, "device_id": device.device_id, "target": device.ip_address, "endpoint": endpoint}
    xml = await SoundTouchClient(device.ip_address).get_xml(endpoint)
    row = TelemetryEvent(device_id=device.device_id, event_type="probe", endpoint=endpoint, payload=xml, parsed_summary=summarize_payload(xml))
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"dry_run": False, "id": row.id, "endpoint": endpoint, "summary": row.parsed_summary}


@router.get("/devices/{device_id}/radio-log/sources")
async def radio_log_sources(device_id: str, db: Session = Depends(get_db)) -> dict:
    device = device_or_404(db, device_id)
    return {
        "device_id": device.device_id,
        "radio_ip": device.ip_address,
        "http_endpoints": RADIO_LOG_HTTP_ENDPOINTS,
        "guarded_http_endpoints": RADIO_LOG_GUARDED_HTTP_ENDPOINTS,
        "cli17000_commands": RADIO_LOG_CLI17000_COMMANDS,
        "ssh_readonly_plan": RADIO_LOG_SSH_PLAN,
        "note": "HTTP/XML and CLI17000 sources can be captured by basswiesn now. Full syslog/logread requires SSH read-only access on the radio.",
    }


@router.post("/devices/{device_id}/radio-log/capture")
async def capture_radio_logs(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = device_or_404(db, device_id)
    reason = str(payload.get("reason") or "manual").strip()[:64] or "manual"
    if payload.get("dry_run", True):
        return {
            "dry_run": True,
            "device_id": device.device_id,
            "radio_ip": device.ip_address,
            "http_endpoints": RADIO_LOG_HTTP_ENDPOINTS,
            "guarded_http_endpoints": RADIO_LOG_GUARDED_HTTP_ENDPOINTS,
            "cli17000_commands": RADIO_LOG_CLI17000_COMMANDS if payload.get("include_cli", True) else [],
            "ssh_readonly_plan": RADIO_LOG_SSH_PLAN,
            "storage": ["telemetry_events", "config_backups"],
        }
    result = await capture_radio_logs_for_device(device, db, reason=reason, include_cli=bool(payload.get("include_cli", True)))
    db.commit()
    return {"dry_run": False, "device_id": device.device_id, **result}


@router.post("/devices/radio-log/capture-batch")
async def capture_radio_logs_batch(payload: dict, db: Session = Depends(get_db)) -> dict:
    device_ids = [str(item).strip() for item in (payload.get("device_ids") or []) if str(item).strip()]
    if not device_ids:
        raise HTTPException(status_code=400, detail="device_ids is required")
    reason = str(payload.get("reason") or "batch").strip()[:64] or "batch"
    include_cli = bool(payload.get("include_cli", True))
    include_ssh = bool(payload.get("include_ssh", False))
    username = str(payload.get("username") or "root").strip() or "root"
    devices = [device_or_404(db, device_id) for device_id in device_ids]
    if payload.get("dry_run", True):
        return {
            "dry_run": True,
            "devices": [{"device_id": device.device_id, "radio_ip": device.ip_address} for device in devices],
            "http_endpoints": RADIO_LOG_HTTP_ENDPOINTS,
            "cli17000_commands": RADIO_LOG_CLI17000_COMMANDS if include_cli else [],
            "ssh_readonly_plan": RADIO_LOG_SSH_PLAN if include_ssh else [],
            "note": "Batch capture stores results per device in telemetry_events/config_backups. SSH still needs per-device confirmation when enabled.",
        }
    if include_ssh:
        provided = [str(item).strip() for item in (payload.get("ssh_confirmations") or [])]
        if len(provided) != len(devices) or not all(is_yes_confirmation(item) for item in provided):
            raise HTTPException(status_code=409, detail={"error": "ssh read confirmations required", "expected": ["YES"] * len(devices)})
    # Reject a protected selection before opening even the first transport in
    # the batch; otherwise a failed request could already have captured others.
    for device in devices:
        require_unprotected_device(device, action="radio_log_batch_capture", requester="telemetry")
    results = []
    for device in devices:
        http_result = await capture_radio_logs_for_device(device, db, reason=reason, include_cli=include_cli)
        item = {"device_id": device.device_id, "radio_ip": device.ip_address, "radio_log": http_result}
        if include_ssh:
            item["ssh_log"] = await capture_ssh_readonly_logs(device, db, reason=reason, username=username)
        results.append(item)
    db.commit()
    return {"dry_run": False, "reason": reason, "results": results}


@router.post("/devices/{device_id}/ssh-log/capture")
async def capture_ssh_logs(device_id: str, payload: dict, db: Session = Depends(get_db)) -> dict:
    device = device_or_404(db, device_id)
    username = str(payload.get("username") or "root").strip() or "root"
    reason = str(payload.get("reason") or "manual-ssh").strip()[:64] or "manual-ssh"
    if not re.match(r"^[A-Za-z0-9_.-]{1,32}$", username):
        raise HTTPException(status_code=400, detail="invalid ssh username")
    if payload.get("dry_run", True):
        return {"dry_run": True, "device_id": device.device_id, "radio_ip": device.ip_address, "username": username, "commands": RADIO_LOG_SSH_PLAN, "confirmation_required_for_write": "YES", "note": "Read-only SSH capture uses fixed commands only and stores outputs in telemetry_events/config_backups."}
    expected = "YES"
    if not is_yes_confirmation(payload.get("confirmation")):
        raise HTTPException(status_code=409, detail={"error": "ssh read confirmation required", "expected": expected})
    result = await capture_ssh_readonly_logs(device, db, reason=reason, username=username)
    db.commit()
    return {"dry_run": False, "device_id": device.device_id, "radio_ip": device.ip_address, **result}
