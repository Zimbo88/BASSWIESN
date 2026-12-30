"""Rehearse routing reset and a separate setup using only synthetic radio state."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal, Setting
from basswiesn.app.services.setup_rebuild import coordinator, network_reset
from basswiesn.app.services.setup_rebuild.candidates import SetupCandidate
from basswiesn.app.services.setup_rebuild.network_reset import Observation
from basswiesn.app.services.setup_rebuild.network_reset_radio import _network, _presets
from basswiesn.app.services.setup_rebuild.network_reset_source import _ORIGINAL
from basswiesn.app.services.setup_rebuild.presentation_rollback import PresentationRollback
from basswiesn.app.services.setup_rebuild.rollback import RestorePlan
from basswiesn.app.services.setup_rebuild.server_target import ServerTarget

pytestmark = pytest.mark.integration
PROFILES = (
    ("SoundTouch 30", "mojo", "scm", "0x0924"),
    ("SoundTouch 20", "spotty", "sm2", "0x093B"),
    ("SoundTouch Portable", "taigan", "scm", "0x0925"),
    ("SoundTouch 20", "spotty", "scm", "0x0923"),
)
ROUTES = {
    "bmxRegistryUrl": "http://192.0.2.10:1516/bmx/registry/v1/services",
    "margeServerUrl": "http://192.0.2.10:1516",
    "statsServerUrl": "http://192.0.2.10:1516",
    "swUpdateUrl": "http://192.0.2.10:1516/updates/soundtouch",
}


def wireless(key: str, ssid: str = "Example") -> str:
    return _network(
        f'<networkInfo deviceID="{key}" wifiProfileCount="1"><interfaces>'
        f'<interface type="WIFI_INTERFACE" state="NETWORK_WIFI_CONNECTED" ssid="{ssid}"/>'
        "</interfaces></networkInfo>", key,
    )


def presets(key: str, count: int = 6) -> str:
    slots = "".join(
        f'<preset id="{slot}"><ContentItem source="LOCAL_INTERNET_RADIO" '
        f'location="https://example.invalid/{key}/{slot}"/></preset>'
        for slot in range(1, count + 1)
    )
    return _presets(f'<presets deviceID="{key}">{slots}</presets>', key)


class Fleet:
    def __init__(self) -> None:
        self.target = ServerTarget("192.0.2.10", 1328, 1516, 1860)
        self.state: dict[str, Observation] = {}
        self.snapshots: dict[str, Observation] = {}
        self.events: list[tuple[str, str]] = []
        self.fault = ""

    def source_plan(
        self, db: Session, device: Device, candidate: SetupCandidate,
    ) -> tuple[str, RestorePlan]:
        assert candidate.eligible and candidate.profile_key and candidate.device_id == device.device_id
        identity = {key: getattr(candidate, key) for key in
                    ("device_id", "model", "firmware", "platform", "variant", "product_id")}
        identity["write_profile"] = candidate.profile_key
        plan = RestorePlan(_ORIGINAL.copy(), self.target, identity, PresentationRollback())
        return f"setup-{device.device_id}", plan

    async def observe(self, row: Any, plan: RestorePlan) -> Observation:
        assert row.device_id == plan.identity["device_id"]
        self.events.append((row.device_id, "observe"))
        current = self.state[row.device_id]
        return replace(current, routes=current.routes.copy())

    async def snapshot(self, row: Any, plan: RestorePlan, observed: Observation) -> str:
        assert self.state[row.device_id] == observed
        self.events.append((row.device_id, "snapshot"))
        self.snapshots[row.device_id] = observed
        return f"simulation://{row.device_id}/before"

    async def restore(self, row: Any, plan: RestorePlan) -> None:
        key = row.device_id
        assert self.snapshots[key] == self.state[key]
        # A separate connection must already see the backup reference before
        # the simulated radio receives its first change.
        with app_db.SessionLocal() as db:
            intent = db.query(DeviceActionJournal).filter_by(
                action="setup_network_reset", device_id=key, job_id=row.job_id,
            ).order_by(DeviceActionJournal.id.desc()).first()
            assert intent and not intent.verified and intent.backup_ref == f"simulation://{key}/before"
        self.events.append((key, "restore"))
        self.state[key] = replace(self.state[key], routes=plan.routes.copy())

    async def reboot(self, row: Any, plan: RestorePlan) -> None:
        key = row.device_id
        self.events.append((key, "reboot"))
        # A write can be acknowledged and appear correct before the restart.
        if self.fault == "routes":
            self.state[key] = replace(self.state[key], routes=ROUTES.copy())
        elif self.fault == "network_hash":
            self.state[key] = replace(self.state[key], network_hash=wireless(key, "Guest"))
        elif self.fault == "presets_hash":
            self.state[key] = replace(self.state[key], presets_hash=presets(key, count=5))


@pytest.fixture
def fleet(monkeypatch: pytest.MonkeyPatch) -> Fleet:
    radios = Fleet()
    ips = []
    with app_db.SessionLocal() as db:
        for n, (model, variant, platform, product) in enumerate(PROFILES, start=1):
            key = f"020000AB00{n:02d}"
            ips.append(f"192.0.2.{60 + n}")
            firmware = "27.0.6.46330.5043500"
            xml = (
                f'<info deviceID="{key}"><type>{model}</type><variant>{variant}</variant>'
                f"<productID>{product}</productID><moduleType>{platform}</moduleType>"
                f"<components><component><softwareVersion>{firmware}</softwareVersion></component></components></info>"
            )
            db.add(Device(device_id=key, name=f"Room {n}", ip_address=ips[-1], model=model,
                          firmware=firmware, info_xml=xml, identity_verified=True, reachable=True))
            radios.state[key] = Observation(
                routes=ROUTES.copy(), network_hash=wireless(key), presets_hash=presets(key),
            )
        db.add_all([Setting(key="ui_mode", value="lab"), Setting(key="ip_write_guard", value="true"),
                    Setting(key="ip_write_allowed_ips", value=",".join(ips))])
        db.commit()
    monkeypatch.setattr(network_reset, "source_plan", radios.source_plan)
    monkeypatch.setattr(network_reset, "NetworkResetRadio", lambda: radios)
    return radios


def test_reset_four_then_separately_rehearse_setup(fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> None:
    ids = list(fleet.state)
    before = fleet.state.copy()
    with app_db.SessionLocal() as db:
        preview = asyncio.run(network_reset.preview(db, ids))
    assert preview["ready"] is True
    assert [item["device_id"] for item in preview["devices"]] == ids
    assert set(fleet.events) == {(key, "observe") for key in ids}
    for item in preview["devices"]:
        key = item["device_id"]
        assert item["status"] == "READY" and item["source_job_id"] == f"setup-{key}"
        assert item["revision"]
        fleet.events.clear()
        with app_db.SessionLocal() as db:
            result = asyncio.run(network_reset.apply(db, key, item["revision"]))
        assert result["device_id"] == key and result["status"] == "VERIFIED" and result["verified"] is True
        assert [(radio, action) for radio, action in fleet.events if action != "observe"] == [
            (key, "snapshot"), (key, "restore"), (key, "reboot"),
        ]
        assert fleet.events[-1] == (key, "observe")
        assert fleet.state[key] == replace(before[key], routes=_ORIGINAL)
    assert fleet.snapshots == before
    with app_db.SessionLocal() as db:
        receipts = db.query(DeviceActionJournal).filter_by(action="setup_network_reset", verified=True).all()
        assert sorted(row.device_id for row in receipts) == sorted(ids)

    # Exercise the actual coordinator with the same four states in dry-run mode.
    class SetupAdapter(coordinator.DryRunAdapter):
        async def route(self, row: Any, target: ServerTarget) -> dict[str, Any]:
            assert target == fleet.target
            assert fleet.state[row.device_id].routes == _ORIGINAL
            fleet.state[row.device_id] = replace(fleet.state[row.device_id], routes=ROUTES.copy())
            return await super().route(row, target)

        async def verify_route(self, row: Any, target: ServerTarget) -> dict[str, Any]:
            assert fleet.state[row.device_id] == before[row.device_id]
            return await super().verify_route(row, target)

    monkeypatch.setattr(coordinator, "DryRunAdapter", lambda **kwargs: SetupAdapter())
    setup = coordinator.SetupCoordinator()
    with app_db.SessionLocal() as db:
        job = setup.start(db, device_ids=ids, target=fleet.target, dry_run=True, options={"pair_account": False})
    done = asyncio.run(setup.execute(job["job_id"], dry_run=True))
    assert done["status"] == "completed"
    assert {row["device_id"]: row["state"] for row in done["devices"]} == dict.fromkeys(ids, "VERIFIED")
    assert fleet.state == before


@pytest.mark.parametrize("fault", ["routes", "network_hash", "presets_hash"])
def test_one_radio_diverges_only_after_restart(fleet: Fleet, fault: str) -> None:
    ids = list(fleet.state)
    before = fleet.state.copy()
    with app_db.SessionLocal() as db:
        preview = asyncio.run(network_reset.preview(db, ids))
        assert preview["ready"] is True
        item = preview["devices"][1]
        key = item["device_id"]
        fleet.fault = fault
        result = asyncio.run(network_reset.apply(db, key, item["revision"]))
    assert result["device_id"] == key and result["status"] == "DIVERGED"
    assert result["verified"] is False and result["reason"]
    # Even a client with the other valid revisions must stop this batch.
    pending = preview["devices"][2]
    with app_db.SessionLocal() as db:
        blocked = asyncio.run(network_reset.apply(db, pending["device_id"], pending["revision"]))
    assert blocked["status"] == "BLOCKED" and not blocked["verified"]
    assert fleet.events.count((key, "restore")) == fleet.events.count((key, "reboot")) == 1
    assert fleet.snapshots == {key: before[key]}
    assert all(fleet.state[other] == before[other] for other in ids if other != key)
    with app_db.SessionLocal() as db:
        records = db.query(DeviceActionJournal).filter_by(action="setup_network_reset")
        assert not records.filter_by(verified=True).count()
        assert records.filter_by(result="DIVERGED", device_id=key).count() == 1


def test_missing_fourth_radio_withholds_all_four_revisions(fleet: Fleet) -> None:
    ids = list(fleet.state)
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id=ids[-1]).one().reachable = False
        db.commit()
        preview = asyncio.run(network_reset.preview(db, ids))
    assert preview["ready"] is False
    assert [row["status"] for row in preview["devices"]] == ["READY", "READY", "READY", "BLOCKED"]
    assert not any(row["revision"] for row in preview["devices"])
    assert set(fleet.events) == {(key, "observe") for key in ids[:-1]}
