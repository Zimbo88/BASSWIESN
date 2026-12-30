"""HTTP → real setup receipts → emulated SoundTouch XML/CLI → durable audit."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import DeviceActionJournal, Setting
from basswiesn.app.routers import setup_rebuild
from basswiesn.app.services import factory_reset, radio_patch_policy as policy
from basswiesn.app.services.setup_rebuild import cli17000, network_reset, network_reset_radio, radio_adapter
from basswiesn.app.services.setup_rebuild import backup, network_reset_source, presentation
from basswiesn.app.services.setup_rebuild.network_reset_review import review_reference
from basswiesn.app.services.setup_rebuild.rollback import RollbackReviewRequired
from basswiesn.app.services.setup_rebuild.presentation_transport import PresentationTransport
from basswiesn.app.services.setup_rebuild.presentation_model import BASE
from test_network_reset_source import ORIGINAL, history  # noqa: F401
from test_setup_presentation import FIRST_BOOT, SECOND_BOOT, THIRD_BOOT, snapshot
from test_setup_rebuild_160 import _device, example_server_target
from test_setup_rollback_evidence import AFTER, RADIO

pytestmark = pytest.mark.integration
PREVIEW = "/api/setup/rebuild/network-reset/preview"
APPLY = "/api/setup/rebuild/network-reset/apply"


class Wire:
    def __init__(self, info: str) -> None:
        self.routes = AFTER.copy()
        self.digest = network_reset_source.STOCK_DIGEST
        self.writes: list[str] = []
        self.reads: list[str] = []
        self.fault = ""
        self.presentation = snapshot(enabled="no", mounted="no", selection="none", interrupted="no")
        self.post_boot: list[dict[str, str]] = []
        self.xml = {
            "/info": info,
            "/networkInfo": '<networkInfo wifiProfileCount="1"><interfaces><interface '
                            'type="WIFI_INTERFACE" state="NETWORK_WIFI_CONNECTED" ssid="Example" '
                            'signal="GOOD_SIGNAL"/></interfaces></networkInfo>',
            "/getZone": "<zone/>",
            "/now_playing": f'<nowPlaying deviceID="{RADIO}" source="STANDBY">'
                            '<ContentItem source="STANDBY"/></nowPlaying>',
            "/presets": '<presets><preset id="1"><ContentItem source="LOCAL_INTERNET_RADIO" '
                        'location="https://example.invalid/stream"/></preset></presets>',
            "/volume": "<volume><actualvolume>17</actualvolume></volume>",
        }

    async def get_xml(self, endpoint):
        self.reads.append(endpoint)
        return self.xml.get(endpoint, f"<{endpoint[1:]}/>")

    async def config(self, address, identity):
        assert address == "192.0.2.61" and identity == RADIO
        self.reads.append("config")
        raw = "".join(f"<{k}>{v}</{k}>" for k, v in self.routes.items())
        return cli17000.CliResult("read", (), raw)

    async def restore(self, address, identity, values):
        assert address == "192.0.2.61" and identity == RADIO
        assert values == ORIGINAL
        with app_db.SessionLocal() as db:
            assert db.query(DeviceActionJournal).filter_by(
                phase="network_reset_prepared", device_id=RADIO).one().backup_ref
        self.writes.append("restore")
        self.routes = values.copy()
        if self.fault == "partial":
            self.routes["margeServerUrl"] = AFTER["margeServerUrl"]
        if self.fault == "lost":
            raise TimeoutError("do-not-return")

    async def reboot(self, address, identity):
        assert address == "192.0.2.61" and identity == RADIO
        self.writes.append("reboot")
        self.presentation["boot"] = SECOND_BOOT
        if self.fault == "identity":
            self.xml["/info"] = self.xml["/info"].replace(RADIO, "FFFF00001111")
        self.xml["/networkInfo"] = self.xml["/networkInfo"].replace("GOOD_SIGNAL", "MARGINAL_SIGNAL")


@pytest.fixture
def api_radio(history, monkeypatch, tmp_path):  # noqa: F811
    db, device, _, setup = history
    setup()
    yield from _api(db, device, monkeypatch, tmp_path)


@pytest.fixture
def no_archive(monkeypatch, tmp_path):
    with app_db.SessionLocal() as db:
        device = _device(RADIO)
        db.add(device)
        db.commit()
        monkeypatch.setattr(network_reset_source, "resolve_server_target", example_server_target)
        yield from _api(db, device, monkeypatch, tmp_path)


def _api(db, device, monkeypatch, tmp_path):
    db.add(Setting(key="ui_mode", value="lab"))
    db.commit()
    wire = Wire(device.info_xml)
    for module in (factory_reset, backup, presentation):
        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path))

    async def exchange(self, operation):
        assert self.target.identity == RADIO
        wire.reads.append(operation)
        if operation == "inspect":
            if "reboot" in wire.writes and wire.post_boot:
                wire.presentation.update(wire.post_boot.pop(0))
            return "".join(f"{key}={value}\n" for key, value in wire.presentation.items()).encode("ascii")
        assert operation in {"factory_route_digest", "reference_route_digest"}
        return wire.digest

    monkeypatch.setattr(PresentationTransport, "exchange", exchange)
    monkeypatch.setattr(setup_rebuild, "get_settings", lambda: SimpleNamespace(test_mode=False))
    monkeypatch.setattr(radio_adapter.RadioSetupAdapter, "_client", lambda *args: wire)
    monkeypatch.setattr(cli17000, "read_current_config", wire.config)
    monkeypatch.setattr(radio_adapter, "read_current_config", wire.config)
    monkeypatch.setattr(cli17000, "apply_route_values", wire.restore)
    monkeypatch.setattr(radio_adapter, "cli_reboot", wire.reboot)
    monkeypatch.setattr(radio_adapter.RadioSetupAdapter, "_wait_for_reboot_identity",
                        radio_adapter.RadioSetupAdapter.identify)
    with TestClient(create_web_app(background_tasks=False)) as client:
        yield client, wire


def request_body(client):
    preview = client.post(PREVIEW, json={"device_ids": [RADIO]})
    assert preview.status_code == 200 and preview.json()["ready"], preview.text
    assert "Example" not in preview.text and "192.0.2." not in preview.text
    return {"device_id": RADIO, "revision": preview.json()["devices"][0]["revision"],
            "confirmation": "RESET SETUP"}


def managed_display(wire):
    wire.presentation.update(base=BASE, control="a" * 64, rc="b" * 64, rc_installed="b" * 64,
                             app=policy.APP_DISPLAY, splash_a=policy.SPLASH_LOGO, splash_b=policy.SPLASH_LOGO,
                             enabled="yes", mounted="yes", selection="11", bind_ro="yes", healthy=FIRST_BOOT)
    registry = presentation.SetupPresentation(None).registry(RADIO)
    backup.write_json_artifact(registry, "receipt.json", {
        "identity": RADIO, "verified": True, "app": policy.APP_DISPLAY, "control": "a" * 64, "rc": "b" * 64,
    })


def test_backup_source_never_silently_gains_ssh_access(api_radio):
    client, wire = api_radio
    managed_display(wire)
    preview = client.post(PREVIEW, json={"device_ids": [RADIO]}).json()
    assert not preview["ready"] and preview["devices"][0]["reason"] == "NETWORK_RESET_REVIEW_REQUIRED"
    assert not wire.writes and "inspect" not in wire.reads


@pytest.mark.parametrize("damage", [
    {"pending": "yes"}, {"interrupted": "yes"}, {"mounted": "no"}, {"bind_ro": "no"},
    {"healthy": THIRD_BOOT}, {"control": "c" * 64},
])
def test_unstable_display_after_preview_prevents_reset(no_archive, damage):
    client, wire = no_archive
    managed_display(wire)
    preview = client.post(PREVIEW, json={"device_ids": [RADIO], "source": "reference"}).json()
    assert preview["ready"]
    wire.presentation.update(damage)
    outcome = client.post(APPLY, json={"device_id": RADIO, "source": "reference",
                                      "revision": preview["devices"][0]["revision"],
                                      "confirmation": "RESET SETUP"}).json()
    assert outcome["status"] == "BLOCKED" and not wire.writes


@pytest.mark.parametrize("source", ["reference", "firmware"])
@pytest.mark.parametrize("fault", ["", "timeout", "reboot", "same", "battery", "unbound", "logo", "app"])
def test_reset_verification_waits_for_the_same_display_on_one_new_boot(no_archive, monkeypatch, source, fault):
    client, wire = no_archive
    managed_display(wire)
    monkeypatch.setattr(network_reset_radio, "_POLL_SECONDS", 0)
    preview = client.post(PREVIEW, json={"device_ids": [RADIO], "source": source}).json()
    assert preview["ready"]
    wire.post_boot = [{"pending": "yes"}]
    if fault == "timeout":
        monkeypatch.setattr(network_reset_radio, "_POLL_SECONDS", 5)
        monkeypatch.setattr(network_reset_radio, "_GUARD_SECONDS", 0.1)
    else:
        damage = {
            "": {}, "reboot": {"boot": THIRD_BOOT, "healthy": THIRD_BOOT},
            "same": {"boot": FIRST_BOOT, "healthy": FIRST_BOOT},
            "battery": {"battery": policy.BATTERY_PATCHED}, "unbound": {"mounted": "no"},
            "logo": {"splash_a": policy.SPLASH_STOCK}, "app": {"app": policy.APP_STOCK},
        }
        wire.post_boot.append({"pending": "no", "healthy": SECOND_BOOT} | damage[fault])
    outcome = client.post(APPLY, json={"device_id": RADIO, "source": source,
                                      "revision": preview["devices"][0]["revision"],
                                      "confirmation": "RESET SETUP"}).json()
    assert wire.writes == ["restore", "reboot"]
    assert outcome["status"] == ("DIVERGED" if fault else "VERIFIED")
    assert not outcome["automatic_retry"]
    if not fault:
        assert not wire.post_boot and wire.presentation["healthy"] == SECOND_BOOT


@pytest.mark.parametrize("fault", ["", "lost", "partial", "identity"])
def test_network_reset_apply(api_radio, fault):
    client, wire = api_radio
    body = request_body(client)
    assert not wire.writes
    wire.fault = fault
    response = client.post(APPLY, json=body)
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == ("DIVERGED" if fault else "VERIFIED"), result
    assert result["verified"] is (not fault) and not result["automatic_retry"]
    assert "do-not-return" not in response.text
    assert wire.writes == (["restore"] if fault in {"partial", "lost"} else ["restore", "reboot"])
    reads = wire.reads.copy()
    assert client.post(APPLY, json=body).json()["status"] == "BLOCKED"
    assert wire.reads == reads
    assert wire.writes.count("restore") == 1
    assert "/getActiveWirelessProfile" not in wire.reads
    if fault:
        assert not client.post(PREVIEW, json={"device_ids": [RADIO]}).json()["ready"]


@pytest.mark.parametrize("change", ["ssid", "preset", "zone", "playing", "routes", "revision", "expired"])
def test_changed_preconditions_do_not_write(api_radio, change):
    client, wire = api_radio
    body = request_body(client)
    if change == "ssid":
        wire.xml["/networkInfo"] = wire.xml["/networkInfo"].replace("Example", "Other")
    elif change == "preset":
        wire.xml["/presets"] = "<presets/>"
    elif change == "zone":
        wire.xml["/getZone"] = '<zone master="BB22CC33DD44"/>'
    elif change == "playing":
        wire.xml["/now_playing"] = '<nowPlaying source="AUX"><playStatus>PLAY_STATE</playStatus></nowPlaying>'
    elif change == "routes":
        wire.routes["statsServerUrl"] = "https://foreign.invalid"
    elif change == "revision":
        body["revision"] = "a" * 64
    else:
        with app_db.SessionLocal() as db:
            row = db.query(DeviceActionJournal).filter_by(result="PREVIEW", action="setup_network_reset").one()
            row.ts = row.ts.replace(year=2001)
            db.commit()
    assert client.post(APPLY, json=body).json()["status"] == "BLOCKED"
    assert not wire.writes


def test_network_reset_preview(api_radio, monkeypatch):
    client, wire = api_radio
    for selection in ([], [RADIO] * 2, ["*"], ["192.0.2.61"], [RADIO] * 5):
        assert client.post(PREVIEW, json={"device_ids": selection}).status_code == 422
    for extra in ({"preserve_network": True}, {"keep_wifi": True}):
        destructive = {"dry_run": False, "acknowledged": True, "confirmation": "FACTORY RESET RADIO"}
        assert client.post(f"/api/lab/devices/{RADIO}/factory-reset", json=destructive | extra).status_code == 422
    invalid = {"device_id": RADIO, "revision": "a" * 64, "confirmation": "FACTORY RESET RADIO"}
    assert client.post(APPLY, json=invalid).status_code == 422
    assert client.post(APPLY, json={**invalid, "confirmation": "RESET SETUP", "ip": "192.0.2.61"}).status_code == 422
    monkeypatch.setattr(network_reset, "is_device_access_protected", lambda *args: True)
    assert not client.post(PREVIEW, json={"device_ids": [RADIO]}).json()["ready"]
    monkeypatch.setattr(setup_rebuild, "get_settings", lambda: SimpleNamespace(test_mode=True))
    assert client.post(PREVIEW, json={"device_ids": [RADIO]}).status_code == 409
    assert not wire.reads and not wire.writes


@pytest.mark.parametrize("case", ["interrupted", "setup_running", "lab_off", "superseded"])
def test_interlocks_stop_before_transport(api_radio, case):
    client, wire = api_radio
    body = request_body(client)
    if case == "superseded":
        assert body != request_body(client)
    with app_db.SessionLocal() as db:
        if case == "interrupted":
            record = db.query(DeviceActionJournal).filter_by(action="setup_network_reset").one()
            db.add(DeviceActionJournal(action=record.action, job_id=record.job_id,
                                       device_id=RADIO, result="PREPARED"))
        elif case == "setup_running":
            assert network_reset.lease.acquire(db, owner_id="operator", job_id="ongoing-setup")
        elif case == "lab_off":
            db.query(Setting).filter_by(key="ui_mode").one().value = "standard"
        db.commit()
    wire.reads.clear()
    response = client.post(APPLY, json=body)
    if case == "lab_off":
        assert response.status_code == 409
    else:
        assert response.json()["status"] == "BLOCKED"
    if case == "interrupted":
        assert not client.post(PREVIEW, json={"device_ids": [RADIO]}).json()["ready"]
    assert not wire.reads and not wire.writes


@pytest.mark.parametrize("change", ["", "digest", "source", "current"])
def test_firmware_template_requires_explicit_choice_and_live_proof(no_archive, change):
    client, wire = no_archive
    requested = {"device_ids": [RADIO]}
    assert not client.post(PREVIEW, json=requested).json()["ready"]
    assert not wire.reads
    requested["source"] = "firmware"
    wire.digest = b"0" * 64
    result = client.post(PREVIEW, json=requested).json()
    assert not result["ready"] and result["devices"][0]["reason"] == "NETWORK_RESET_FIRMWARE_UNVERIFIED"
    wire.digest = network_reset_source.STOCK_DIGEST
    result = client.post(PREVIEW, json=requested).json()
    assert result["ready"] and result["source"] == "firmware", result
    assert not wire.writes
    if change == "digest":
        wire.digest = b"1" * 64
    if change == "current":
        wire.routes = ORIGINAL.copy()
    body = {"device_id": RADIO, "revision": result["devices"][0]["revision"],
            "confirmation": "RESET SETUP", "source": "backup" if change == "source" else "firmware"}
    outcome = client.post(APPLY, json=body).json()
    if change:
        assert outcome["status"] == "BLOCKED" and not wire.writes
    else:
        assert outcome["status"] == "VERIFIED" and wire.routes == ORIGINAL
        assert wire.reads.count("factory_route_digest") == 3
        assert wire.writes == ["restore", "reboot"]


@pytest.mark.parametrize("change", ["", "digest", "source", "unreadable"])
def test_reference_is_explicit_and_binds_modified_xml_to_preview(no_archive, change):
    client, wire = no_archive
    requested = {"device_ids": [RADIO], "source": "firmware"}
    wire.digest = b"2" * 64
    assert not client.post(PREVIEW, json=requested).json()["ready"]
    requested["source"] = "reference"
    if change == "unreadable":
        wire.digest = b""
    result = client.post(PREVIEW, json=requested).json()
    if change == "unreadable":
        assert not result["ready"] and not wire.writes
        assert result["devices"][0]["reason"] == "NETWORK_RESET_REFERENCE_UNVERIFIED"
        return
    assert result["ready"] and result["source"] == "reference" and not wire.writes
    if change == "digest":
        wire.digest = b"3" * 64
    body = {"device_id": RADIO, "revision": result["devices"][0]["revision"],
            "confirmation": "RESET SETUP", "source": "firmware" if change == "source" else "reference"}
    outcome = client.post(APPLY, json=body).json()
    if change:
        assert outcome["status"] == "BLOCKED" and not wire.writes
    else:
        assert outcome["verified"] and wire.routes == ORIGINAL
        assert wire.reads.count("reference_route_digest") == 5
        assert wire.writes == ["restore", "reboot"]


def test_review_requires_new_verified_setup_and_live_original_state(history, monkeypatch, tmp_path):
    db, device, _, setup = history
    monkeypatch.setattr(network_reset_source, "resolve_server_target", example_server_target)
    for client, wire in _api(db, device, monkeypatch, tmp_path):
        body = {"device_ids": [RADIO], "source": "reference"}
        preview = client.post(PREVIEW, json=body).json()
        wire.fault = "partial"
        outcome = client.post(APPLY, json={"device_id": RADIO, "source": "reference",
                                          "revision": preview["devices"][0]["revision"],
                                          "confirmation": "RESET SETUP"}).json()
        assert outcome["status"] == "DIVERGED"
        failed = db.query(DeviceActionJournal).filter_by(result="DIVERGED").one().job_id
        with pytest.raises(RollbackReviewRequired):
            asyncio.run(review_reference(db, RADIO, failed, "no-recovery"))
        recovery = setup(paired=True)
        wire.routes = AFTER.copy()
        wire.digest = b"1" * 64
        with pytest.raises(RollbackReviewRequired):
            asyncio.run(review_reference(db, RADIO, failed, recovery))
        wire.digest = network_reset_source.STOCK_DIGEST
        asyncio.run(review_reference(db, RADIO, failed, recovery))
        assert wire.writes == ["restore"]
        assert db.query(DeviceActionJournal).filter_by(result="DIVERGED").count() == 1
        assert db.query(DeviceActionJournal).filter_by(result="RECONCILED", verified=False).count() == 1
        assert client.post(PREVIEW, json=body).json()["ready"]
