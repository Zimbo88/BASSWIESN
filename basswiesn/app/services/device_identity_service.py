"""Business rules for reconciling local and radio device identities."""

from xml.etree import ElementTree as ET

from sqlalchemy.orm import Session

from basswiesn.app.models import (
    ConfigBackup, Device, MultiroomScenario, PlayHistory, Preset, ReferenceSetup,
    ScheduledAction, SetupPlan, TelemetryEvent,
)
from basswiesn.app.db.repositories import DeviceIdentityRepository


def delete_local_device_data(db: Session, device: Device) -> None:
    """Same cleanup for a confirmed removal and for maintenance test devices."""
    from basswiesn.app.services.lab_room_state import forget_room

    device_id = device.device_id
    for model in (Preset, SetupPlan, PlayHistory, TelemetryEvent, ConfigBackup):
        db.query(model).filter(getattr(model, "device_id") == device_id).delete(synchronize_session=False)
    db.query(ReferenceSetup).filter(ReferenceSetup.source_device_id == device_id).delete(synchronize_session=False)
    db.query(MultiroomScenario).filter(
        (MultiroomScenario.master_device_id == device_id) | (MultiroomScenario.trigger_device_id == device_id)
    ).delete(synchronize_session=False)
    for row in db.query(MultiroomScenario).all():
        row.member_device_ids = ",".join(item for item in (row.member_device_ids or "").split(",") if item and item != device_id)
    for row in db.query(ScheduledAction).all():
        row.device_ids = ",".join(item for item in (row.device_ids or "").split(",") if item and item != device_id)
        row.multiroom_member_ids = ",".join(item for item in (row.multiroom_member_ids or "").split(",") if item and item != device_id)
        if row.multiroom_master_id == device_id:
            row.multiroom_master_id = ""
    forget_room(db, device)
    db.delete(device)


def change_identity(db: Session, device: Device, new_id: str) -> None:
    from basswiesn.app.services.lab_room_state import suspend_room

    if device.device_id != new_id:
        suspend_room(db, device)
        device.device_id = new_id


class DeviceIdentityService:
    def __init__(self, repository: DeviceIdentityRepository) -> None:
        self.repository = repository

    def merge(self, source: Device, target: Device) -> dict:
        from basswiesn.app.services.lab_room_state import suspend_room

        if source.id != target.id:
            suspend_room(self.repository.session, source)
        return self.repository.merge(source, target)

    def reconcile(self, device: Device, info_xml: str) -> tuple[Device, dict]:
        try:
            root = ET.fromstring(info_xml or "")
        except ET.ParseError:
            root = None
        radio_id = root.attrib.get("deviceID", "").strip() if root is not None else ""
        if not radio_id or radio_id == device.device_id:
            return device, {"merged": False, "canonical_id": device.device_id}
        canonical = self.repository.get_by_device_id(radio_id)
        if canonical is not None:
            result = self.merge(device, canonical)
            return canonical, {**result, "canonical_id": radio_id}
        old_id = device.device_id
        change_identity(self.repository.session, device, radio_id)
        return device, {
            "merged": False,
            "migrated": True,
            "old_device_id": old_id,
            "canonical_id": radio_id,
        }
