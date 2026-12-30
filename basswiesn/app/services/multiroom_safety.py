from __future__ import annotations

import json
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.core import rejections as reject
from basswiesn.app.models import Device, MultiroomScenario
from basswiesn.app.services.protected_devices import is_protected_device, require_unprotected_device
from basswiesn.app.services.zone_request import known_devices_or_404, members_or_404, scene_playback


def scenario_to_dict(db: Session, scenario: MultiroomScenario) -> dict[str, Any]:
    member_ids = [item for item in (scenario.member_device_ids or "").split(",") if item]
    devices = {device.device_id: device for device in db.query(Device).filter(Device.device_id.in_([scenario.master_device_id, *member_ids])).all()}
    warnings = []
    allowed = scenario.master_device_id not in member_ids
    for device_id in dict.fromkeys([scenario.master_device_id, *member_ids]):
        device = devices.get(device_id)
        if device is None or is_protected_device(device):
            allowed = False
            warnings.append({"device_id": device_id, "warning": "Gerät fehlt oder ist geschützt"})
        elif not device.reachable:
            warnings.append({"device_id": device_id, "warning": "Gerät ist offline oder schläft"})
    return {
        "id": scenario.id,
        "name": scenario.name,
        "leader": scenario.master_device_id,
        "members": member_ids,
        "station_id": scenario.station_id,
        "volume": scenario.volume,
        "warnings": warnings,
        "device_policy_respected": allowed,
        "lock_strategy": "per_device",
        "last_success": "",
        "last_error": "",
    }


def list_multiroom_scenarios_safe(db: Session) -> list[dict[str, Any]]:
    rows = db.query(MultiroomScenario).order_by(MultiroomScenario.name).all()
    return [scenario_to_dict(db, row) for row in rows]


def save_multiroom_scenario(db: Session, payload: dict[str, Any], *, scenario_id: int | None = None) -> dict[str, Any]:
    # This compatibility API creates entries in the normal scene catalogue.
    # It never authorizes activation and historically preserved room levels.
    name = str(payload.get("name") or "").strip()
    master_id = str(payload.get("master_device_id") or "").strip()
    if not name or not master_id:
        raise reject.InvalidInput("scenario name and master are required")
    master, = known_devices_or_404(db, [master_id], role="master")
    members = members_or_404(db, payload.get("member_device_ids"), master)
    for radio in [master, *members]:
        require_unprotected_device(radio, action="multiroom_scenario_save", requester="multiroom_batch",
                                   method="POST", endpoint="batch")
    station, volume, _, _ = scene_playback(db, payload)
    scenario = db.query(MultiroomScenario).filter(MultiroomScenario.id == scenario_id).one_or_none() if scenario_id else None
    if scenario_id is not None and scenario is None:
        raise reject.TargetNotFound("scenario not found")
    same = db.query(MultiroomScenario).filter_by(name=name).one_or_none()
    if same is not None and same is not scenario:
        raise reject.StateConflict("scenario name already exists")
    if scenario is None:
        scenario = MultiroomScenario(name=name, preserve_volumes=True)
        db.add(scenario)
    scenario.name = name
    scenario.master_device_id = master.device_id
    scenario.member_device_ids = ",".join(device.device_id for device in members)
    scenario.station_id = station
    scenario.volume = volume
    scenario.description = json.dumps({"device_policy_respected": True, "manual_test_required": True}, ensure_ascii=False)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise reject.StateConflict("scenario could not be saved") from exc
    return scenario_to_dict(db, scenario)
