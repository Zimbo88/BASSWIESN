"""Build the installation-wide support export without owning a radio transport."""
from __future__ import annotations

from io import BytesIO
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.core.redaction import redact_text
from basswiesn.app.models import Device, RuntimeState
from basswiesn.app.services.device_service import device_summary
from basswiesn.app.services.diagnostics import research_diagnostics_snapshot
from basswiesn.app.services.runtime_health import release_healthcheck
from basswiesn.app.services.support_export import build_support_bundle, tail_text
from basswiesn.app.services.telemetry_analysis import emulation_gaps, redact_mapping


def _json_bytes(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def _redact_payload(data: object) -> object:
    if isinstance(data, dict):
        return redact_mapping(data)
    if isinstance(data, list):
        return [_redact_payload(item) for item in data]
    if isinstance(data, str):
        return re.sub(r"(?i)(password|token|credential|secret|authorization)([\"'=:\\s]+)([^\\s\"',}]+)", r"\1\2***REDACTED***", data)
    return data


def _setup_job_snapshots(db: Session) -> list[object]:
    # SQL LIKE treats "_" as a wildcard and SQLite folds ASCII case. Use
    # a bounded, literal prefix in the key index, not a pattern match.
    prefix = "setup_job:"
    query = select(RuntimeState.key, RuntimeState.value).where(
        RuntimeState.key >= prefix, RuntimeState.key < "setup_job;",
        RuntimeState.key != prefix + "latest",
    ).order_by(RuntimeState.id)
    jobs: list[object] = []
    for key, value in db.execute(query):
        if not key.startswith(prefix):
            continue
        try:
            jobs.append(json.loads(value or "{}"))
        except (ValueError, RecursionError):
            jobs.append({"key": key, "parse_error": True})
    return jobs


def build_global_support(db: Session, *, manifest: dict[str, Any]) -> BytesIO:
    settings = get_settings()
    masterlog_path = settings.data_dir / "logs" / "master.log"
    devices = [_redact_payload(device_summary(device)) for device in db.query(Device).order_by(Device.name).all()]
    files = {
        "version.json": {"version": settings.version, "update_channel": settings.update_channel},
        "manifest.json": manifest,
        "healthcheck.json": release_healthcheck(db),
        "devices.json": devices,
        "emulator_gaps.json": emulation_gaps(db),
        "setup_jobs.json": _setup_job_snapshots(db),
        "battery_polling_removed.json": [{
            "feature": "battery_polling",
            "status": "removed",
            "version": settings.version,
            "message": ("Regelmaessige Batterieabfragen sind im aktuellen BASSWIESN-Release deaktiviert. "
                        "Historische Telemetrie bleibt in der Datenbank, wird aber nicht aktiv aktualisiert."),
        }],
        "research_diagnostics.json": research_diagnostics_snapshot(db),
    }
    masterlog = tail_text(masterlog_path, max_lines=1000) or "master.log not available\n"
    entries = {filename: _json_bytes(_redact_payload(payload)) for filename, payload in files.items()}
    entries["masterlog.txt"] = redact_text(str(_redact_payload(masterlog)))
    return build_support_bundle(
        entries,
        max_bytes=max(1, int(getattr(settings, "support_bundle_max_mb", 50))) * 1024 * 1024,
        metadata={"kind": "global-support", "version": settings.version},
    )
