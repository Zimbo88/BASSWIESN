"""Native clock and provider text settings for the three-region layout.

Set the system language and enable the standby clock. Timezone, brightness
and other observed clock attributes are preserved and verified on readback.
"""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from typing import Any

from defusedxml import ElementTree as SafeET  # type: ignore[import-untyped]
from sqlalchemy.orm import object_session

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting, SetupRebuildDeviceState, SetupRebuildJob
from basswiesn.app.services.display_composition import DisplayPreference
from basswiesn.app.services.settings_contract import LANGUAGE_IDS
from .defaults import setup_defaults
from .backup import write_json_artifact
from .presentation import SetupPresentation, read_private
from .presentation_model import PresentationError, digest


def clock(raw: str) -> dict[str, str]:
    root = SafeET.fromstring(raw)
    nodes = root.findall("clockConfig")
    if root.tag != "clockDisplay" or len(nodes) != 1 or nodes[0].get("userEnable") not in {"true", "false"}:
        raise PresentationError("PRESENTATION_CLOCK_SCHEMA_UNKNOWN")
    return dict(nodes[0].attrib)


def language(raw: str) -> int:
    root = SafeET.fromstring(raw)
    value = (root.text or "").strip()
    # Zero is a real, uninitialized factory state and must be backed up, not
    # mistaken for English. Never guess an unknown firmware enum.
    if root.tag != "sysLanguage" or len(root) or not value.isdecimal() or int(value) not in range(26):
        raise PresentationError("PRESENTATION_LANGUAGE_SCHEMA_UNKNOWN")
    return int(value)


def _keys(identity: str) -> tuple[str, str]:
    return "radio_display:" + identity, "research.clock_metadata." + identity


def read_preferences(path: Path, identity: str, expected_sha256: str | None) -> dict[str, Any]:
    """Validate the exact radio and DB keys before accepting any restore values."""
    try:
        raw = read_private(path, 65536)
        if expected_sha256 is not None and digest(raw) != expected_sha256:
            raise PresentationError("PRESENTATION_PREFERENCE_DIGEST_MISMATCH")
        saved: dict[str, Any] = json.loads(raw)
    except (OSError, ValueError, RecursionError) as exc:
        raise PresentationError("PRESENTATION_PREFERENCE_BACKUP_UNREADABLE") from exc
    if not isinstance(saved, dict) or saved.get("identity") != identity:
        raise PresentationError("PRESENTATION_PREFERENCE_IDENTITY_MISMATCH")
    for field in ("before", "desired"):
        settings = saved.get(field)
        if (not isinstance(settings, dict) or set(settings) != set(_keys(identity))
                or any(v is not None and not isinstance(v, str) for v in settings.values())):
            raise PresentationError("PRESENTATION_PREFERENCE_BACKUP_INVALID")
    if not {"clock_before", "clock_desired"} <= saved.keys():
        raise PresentationError("PRESENTATION_CLOCK_BACKUP_INVALID")
    before, desired = saved["clock_before"], saved["clock_desired"]
    if before is not None or desired is not None:
        if (not isinstance(before, dict) or before.get("userEnable") not in ("true", "false")
                or not all(isinstance(v, str) for v in before.values())
                or desired != {**before, "userEnable": "true"}):
            raise PresentationError("PRESENTATION_CLOCK_BACKUP_INVALID")
    # Legacy snapshots predating language writes have neither language field.
    if expected_sha256 is not None or "language_before" in saved or "language_desired" in saved:
        for field in ("language_before", "language_desired"):
            if type(saved.get(field)) is not int or saved[field] not in range(26):
                raise PresentationError("PRESENTATION_LANGUAGE_BACKUP_INVALID")
    return saved


def _checkpoint_preferences(row: SetupRebuildDeviceState, checksum: str) -> None:
    # A timeout after a successful language write loses the callback's return
    # value. Commit the digest in the coordinator's session before that write,
    # so both interruption recovery and its error handler retain the same proof.
    owner = object_session(row)
    if owner is None:
        raise PresentationError("PRESENTATION_PREFERENCE_CHECKPOINT_MISSING")
    try:
        owner.refresh(row, attribute_names=["evidence_json"])
        evidence = json.loads(row.evidence_json)
        if (not isinstance(evidence, dict) or evidence.get("device_id") != row.device_id
                or evidence.get("preferences_write_started") is not True or "preferences_sha256" in evidence):
            raise PresentationError("PRESENTATION_PREFERENCE_CHECKPOINT_CONFLICT")
        evidence["preferences_sha256"] = checksum
        row.evidence_json = json.dumps(evidence)
        owner.commit()
        owner.refresh(row, attribute_names=["evidence_json"])
        if json.loads(row.evidence_json) != evidence:
            raise PresentationError("PRESENTATION_PREFERENCE_CHECKPOINT_UNVERIFIED")
    except Exception:
        owner.rollback()
        raise


async def configure(service: SetupPresentation, row: Any, *, restore: bool = False, patched: bool = True,
                    expected_sha256: str | None = None) -> dict[str, str]:
    root = service.root(row)
    path = root / "preferences.json"
    identity = await service.adapter.identify(row)
    client = service.adapter._client(row)
    # ST10 has no display. Do not send it clock configuration or infer display
    # capability from sharing a firmware family with display-equipped radios.
    has_clock = identity.get("model") != "SoundTouch 10"
    current_clock = clock(await client.get_xml("/clockDisplay")) if has_clock else None
    keys = _keys(row.device_id.upper())
    evidence: dict[str, str] = {}
    db = app_db.SessionLocal()
    try:
        def values() -> dict[str, str | None]:
            return {key: (item.value if (item := db.query(Setting).filter(Setting.key == key).one_or_none()) else None) for key in keys}
        previous = values()
        current_language = language(await client.get_xml("/language"))
        if restore:
            saved = read_preferences(path, row.device_id.upper(), expected_sha256)
            if previous != saved["before"] and previous != saved["desired"]:
                raise PresentationError("PRESENTATION_PREFERENCE_DIVERGED")
            if current_clock != saved["clock_before"] and current_clock != saved["clock_desired"]:
                raise PresentationError("PRESENTATION_CLOCK_DIVERGED")
            desired, desired_clock = saved["before"], saved["clock_before"]
            # Old backups did not change the language. Leave it alone.
            desired_language = saved.get("language_before", current_language)
            if current_language not in (desired_language, saved.get("language_desired", current_language)):
                raise PresentationError("PRESENTATION_LANGUAGE_DIVERGED")
        else:
            if path.exists():
                raise PresentationError("PRESENTATION_PREFERENCE_REPLAY_REFUSED")
            provider_clock = json.loads(previous[keys[1]] or "{}")
            provider_clock.update(enabled=False, mode="OFF")
            desired = {keys[0]: json.dumps(asdict(DisplayPreference("TRACK_ARTIST"))), keys[1]: json.dumps(provider_clock, sort_keys=True)} if patched else previous.copy()
            desired_clock = {**current_clock, "userEnable": "true"} if current_clock is not None else None
            defaults = setup_defaults(db)
            # A multi-radio run uses one published plan, even if another admin
            # changes the UI language while a preceding radio is rebooting.
            job_id = getattr(row, "job_id", None)
            if job_id:
                job = db.query(SetupRebuildJob).filter(SetupRebuildJob.job_id == job_id).one()
                defaults = json.loads(job.plan_json).get("radio_defaults", defaults)
                if defaults.get("language") not in LANGUAGE_IDS or defaults.get("clockDisplay") is not True:
                    raise PresentationError("PRESENTATION_DEFAULTS_INVALID")
            desired_language = LANGUAGE_IDS[str(defaults["language"])]
            artifact = write_json_artifact(root, "preferences.json", {"identity": row.device_id.upper(), "before": previous,
                "desired": desired, "clock_before": current_clock, "clock_desired": desired_clock,
                "language_before": current_language, "language_desired": desired_language,
                "setup_defaults": defaults})
            read_preferences(path, row.device_id.upper(), artifact.sha256)
            if isinstance(row, SetupRebuildDeviceState):
                _checkpoint_preferences(row, artifact.sha256)
                read_preferences(path, row.device_id.upper(), artifact.sha256)
            evidence["preferences_sha256"] = artifact.sha256
        if current_language != desired_language:
            await service.adapter.identify(row)
            if language(await client.get_xml("/language")) != current_language:
                raise PresentationError("PRESENTATION_LANGUAGE_DIVERGED")
            try:
                await client.post_xml("/language", f"<sysLanguage>{desired_language}</sysLanguage>")
            except Exception:
                # The reply can be lost even when the radio accepted a write.
                pass
            if language(await client.get_xml("/language")) != desired_language:
                raise PresentationError("PRESENTATION_LANGUAGE_READBACK_MISMATCH")
        if current_clock != desired_clock:
            if current_clock is None or desired_clock is None:
                raise PresentationError("PRESENTATION_CLOCK_CAPABILITY_CHANGED")
            await service.adapter.identify(row)
            if clock(await client.get_xml("/clockDisplay")) != current_clock:
                raise PresentationError("PRESENTATION_CLOCK_DIVERGED")
            xml = ET.Element("clockDisplay")
            ET.SubElement(xml, "clockConfig", {"userEnable": desired_clock["userEnable"]})
            try:
                await client.post_xml("/clockDisplay", ET.tostring(xml, encoding="unicode"))
            except Exception:
                # A lost write reply is ambiguous. Read once, never replay.
                pass
            if clock(await client.get_xml("/clockDisplay")) != desired_clock:
                raise PresentationError("PRESENTATION_CLOCK_READBACK_MISMATCH")
            # The last clock write can invalidate the earlier language
            # observation. Do not commit provider settings from a stale pair.
            if language(await client.get_xml("/language")) != desired_language:
                raise PresentationError("PRESENTATION_LANGUAGE_READBACK_MISMATCH")
        elif current_language != desired_language and has_clock:
            if clock(await client.get_xml("/clockDisplay")) != desired_clock:
                raise PresentationError("PRESENTATION_CLOCK_READBACK_MISMATCH")
        db.expire_all()
        if values() != previous:
            raise PresentationError("PRESENTATION_PREFERENCE_CONCURRENT_CHANGE")
        for key, value in desired.items():
            item = db.query(Setting).filter(Setting.key == key).one_or_none()
            if value is None:
                if item is not None:
                    db.delete(item)
            elif item is None:
                db.add(Setting(key=key, value=value))
            else:
                item.value = value
        db.commit()
        db.expire_all()
        if values() != desired:
            raise PresentationError("PRESENTATION_PREFERENCE_READBACK_MISMATCH")
        return evidence
    finally:
        db.close()
