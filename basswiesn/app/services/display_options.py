"""Local provider choices, independent of the two setup/restore preference keys.

Neither a profile nor an inspection authorises installation or a radio write.
On removal or a profile mismatch the original provider settings win again.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, Setting
from basswiesn.app.services.display_composition import PATCH_PROFILES, DisplayPreference
from basswiesn.app.services.display_evidence import DisplayEvidence, display_evidence

OPTION_PREFIX = "radio_patch_display:"


class DisplayChanged(ValueError):
    """The selected device, display evidence or saved selection has changed."""


def _digest(*items: object) -> str:
    return sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class DisplayContext:
    evidence: DisplayEvidence
    revision: str
    profile: str | None
    value: str | None
    binding: str
    observed: bool = False

    @property
    def classic(self) -> bool:
        return (self.evidence.state in {"stock", "bootlogo"} or
                (self.evidence.state == "unknown" and self.evidence.source == "none"))

    def preference(self) -> DisplayPreference | None:
        if self.evidence.state == "patched" and self.profile in PATCH_PROFILES:
            return DisplayPreference("PATCH", fields=PATCH_PROFILES[self.profile])
        return None

    def public(self) -> dict[str, object]:
        return {**self.evidence.as_dict(), "revision": self.revision,
                "profile": self.profile, "previous_inspection": self.observed}


def context_from_value(db: Session, device: Device, raw: str | None) -> DisplayContext:
    evidence = display_evidence(device, db)
    binding = _digest(device.device_id, device.model, device.firmware, evidence.as_dict())
    revision = _digest(binding, raw)
    profile = None
    observed = False
    if raw is not None:
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):
            value = None
        if isinstance(value, dict) and value.get("binding") == binding:
            # A previously inspected, unmanaged legacy installation has no
            # setup receipt. It is never labelled as a current live check.
            if evidence.source == "none" and value.get("observed") is True:
                evidence = DisplayEvidence(state="patched", source="receipt",
                                           zone_labels=value.get("zone_labels") is True)
                observed = True
            name = value.get("profile")
            if evidence.state == "patched" and isinstance(name, str) and name in PATCH_PROFILES:
                profile = name
    return DisplayContext(evidence, revision, profile, raw, binding, observed)


def display_context(db: Session, device: Device) -> DisplayContext:
    raw = db.scalar(select(Setting.value).where(Setting.key == OPTION_PREFIX + device.device_id.upper()))
    return context_from_value(db, device, raw)


def save_choice(db: Session, device: Device, current: DisplayContext, profile: str | None,
                *, verified: DisplayEvidence | None = None) -> None:
    # Only the inspector can record a previously unmanaged installation. A
    # browser-supplied profile, including "song", never asserts patch status.
    observed = current.observed
    evidence = current.evidence
    if verified is not None:
        if not (verified.live_verified and verified.state == "patched" and evidence.source == "none"):
            raise DisplayChanged
        observed, evidence = True, verified
    elif evidence.state != "patched" or profile not in PATCH_PROFILES:
        raise DisplayChanged
    key = OPTION_PREFIX + device.device_id.upper()
    value = json.dumps({"binding": current.binding, "profile": profile, "observed": observed,
                        "zone_labels": evidence.zone_labels})
    try:
        if current.value is None:
            db.add(Setting(key=key, value=value))
        else:
            changed = db.scalar(update(Setting).where(
                Setting.key == key, Setting.value == current.value,
            ).values(value=value).returning(Setting.key))
            if not changed:
                raise DisplayChanged
        db.commit()
    except (IntegrityError, DisplayChanged) as exc:
        db.rollback()
        raise DisplayChanged from exc
    db.expire_all()
    saved = display_context(db, device)
    if saved.value != value or saved.evidence.state != "patched" or saved.profile != profile:
        raise DisplayChanged
