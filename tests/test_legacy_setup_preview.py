"""Compatibility previews, not live setup. No real device, network or job runner."""
import asyncio
from typing import Any

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from basswiesn.app.core.rejections import StateConflict
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.routers import setup
from basswiesn.app.services import legacy_setup_jobs as jobs, legacy_setup_preview, setup_inspection, setup_planning

pytestmark = pytest.mark.integration
RADIO = "AABBCC112233"
HOST = "192.0.2.10"
RADIO_IP = "192.0.2.11"
REQUEST = Request({"type": "http", "path": "/", "headers": [(b"host", HOST.encode())]})


def _device(db: Session) -> Device:
    device = Device(device_id=RADIO, name="Office", model="SoundTouch 20", ip_address=RADIO_IP)
    db.add(device)
    db.commit()
    return device


def test_preview_matches_dry_apply_without_any_optional_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("preview requested a radio or backup")

    for name in ("_read_current_cloud_route", "_safe_http_setup_backups", "SoundTouchClient", "_tcp_port_open"):
        monkeypatch.setattr(setup_inspection, name, forbidden)
    payload = {"host": HOST, "port": 1555, "dry_run": True, "probe_current": False, "reboot": True}
    with app_db.SessionLocal() as db:
        _device(db)
        preview = asyncio.run(setup.setup_cloud_route(RADIO, payload, REQUEST, db))
        apply = asyncio.run(setup.apply_setup_cloud_route(RADIO, payload, REQUEST, db))
        assert all(preview[key] == value for key, value in apply.items())
        assert apply["device_id"] == RADIO and apply["radio_ip"] == RADIO_IP
        assert apply["targets"]["margeServerUrl"] == f"http://{HOST}:1555"
        assert apply["current_radio_settings"] == {"values": {}, "sources": {}}
        assert apply["cli17000_commands"][-1] == "sys reboot"
        assert len(apply["diff"]) == 4 and all(field["changed"] for field in apply["diff"])
        assert db.query(ConfigBackup).count() == 0


def test_preflight_invalid_timeout_rejected_before_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("invalid preflight started a probe")

    monkeypatch.setattr(setup_inspection, "_tcp_port_open", forbidden)
    with app_db.SessionLocal() as db:
        _device(db)
    with TestClient(create_web_app(background_tasks=False)) as web:
        for timeout in ("NaN", "inf", -1, 11):
            response = web.post(f"/api/setup/wizard/preflight/{RADIO}", json={"host": HOST, "timeout": timeout})
            assert response.status_code == 400
            assert response.json() == {"detail": "Invalid preflight timeout"}


@pytest.mark.parametrize("cli", [False, True])
def test_legacy_wizard_preflight_only_captures_backups_on_explicit_request(
    monkeypatch: pytest.MonkeyPatch, cli: bool,
) -> None:
    ports: list[tuple[str, int, float]] = []
    probes: list[str] = []

    def probe(host: str, port: int, timeout: float) -> tuple[bool, str]:
        ports.append((host, port, timeout))
        return port != 17000 or cli, "observed"

    async def current(device: Device) -> dict[str, Any]:
        probes.append("route")
        return {"values": {"margeServerUrl": f"http://{HOST}:1516"}, "sources": {}}

    async def backup(device: Device, db: Session) -> dict[str, Any]:
        probes.append("backup")
        db.add(ConfigBackup(device_id=device.device_id, path="setup-route/before.json", content="{}"))
        return {"saved": ["setup-route/before.json"], "failed": []}

    monkeypatch.setattr(setup_inspection, "_tcp_port_open", probe)
    monkeypatch.setattr(setup_inspection, "_read_current_cloud_route", current)
    monkeypatch.setattr(setup_inspection, "_safe_http_setup_backups", backup)
    with app_db.SessionLocal() as db:
        _device(db)
        payload = {"host": HOST, "port": 1516, "timeout": 1.5, "capture_backup": True}
        dry = asyncio.run(setup.setup_wizard_apply(RADIO, payload, REQUEST, db))
        assert dry["dry_run"] and dry["preflight"]["backup"]["preview"]
        assert probes == ["route"] and db.query(ConfigBackup).count() == 0
        assert ports == [("127.0.0.1", 1516, 0.5), (HOST, 1516, 0.8), (RADIO_IP, 8090, 1.5), (RADIO_IP, 17000, 1.5)]
        result = asyncio.run(setup.setup_wizard_preflight(RADIO, payload, REQUEST, db))
        assert probes == ["route", "route", "backup"]
        assert result["backup_status"]["ready"] and db.query(ConfigBackup).count() == 1
        assert result["ready_for_apply"] is cli
        assert (result["ssh_fallback_plan"] is None) is cli
        assert result["commands"][-1] == "sys reboot"
        assert [row["tag"] for row in result["diff"] if not row["changed"]] == ["margeServerUrl"]


@pytest.mark.parametrize(("ssh", "cli"), [(True, False), (False, True), (False, False)])
def test_legacy_dry_run_only_probes_ports_and_saves_progress(
    monkeypatch: pytest.MonkeyPatch, ssh: bool, cli: bool,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("dry-run constructed a radio client")

    ports: list[int] = []

    def probe(host: str, port: int, timeout: float) -> tuple[bool, str]:
        assert host == RADIO_IP
        ports.append(port)
        return {22: ssh, 17000: cli}[port], "observed"

    monkeypatch.setattr(setup_inspection, "SoundTouchClient", forbidden)
    monkeypatch.setattr(setup_inspection, "_tcp_port_open", probe)
    with app_db.SessionLocal() as db:
        item = jobs.new_device(_device(db))
    job = {"job_id": "OFFLINE", "devices": [item], "dry_run": True, "running": True, "cancel_requested": False}
    asyncio.run(jobs.run(job))
    assert ports == [22, 17000]
    saved = jobs.load("OFFLINE")
    assert saved == job and not job["running"]
    assert item["ssh_ready"] is ssh and item["port_17000_available"] is cli
    assert item["status"] == ("ready" if ssh or cli else "failed")
    assert job["summary"] == {"successful": int(ssh or cli), "failed": int(not (ssh or cli)), "cancelled": 0}


def _simulated_route(monkeypatch: pytest.MonkeyPatch, failure: str, observed: list[str]) -> str:
    route = setup_planning._cloud_route_targets(HOST, 1516)
    values = "".join(f"<{key}>{route[key]}</{key}>" for key in setup_planning.CLOUD_ROUTE_TAGS)
    info = f'<info deviceID="{RADIO}">{values}</info>'

    class ReadOnly:
        def __init__(self, address: str, *, device_id: str, **kwargs: object):
            assert address == RADIO_IP and device_id == RADIO

        async def get_xml(self, endpoint: str) -> str:
            observed.append(endpoint)
            if endpoint == "/info":
                if failure == "transport":
                    raise TimeoutError("do not expose this")
                if failure == "identity" and observed.count(endpoint) == 2:
                    return info.replace(RADIO, "SOMEONEELSE")
                return info
            return {
                "/sources": "<sources/>", "/getZone": "<zone/>",
                "/presets": '<presets deviceID="SOMEONEELSE"/>' if failure == "foreign-presets" else "<presets/>",
                "/now_playing": "<error>Not ready</error>" if failure == "malformed" else "<nowPlaying/>",
            }[endpoint]

    async def ssh(address: str) -> dict[str, Any]:
        observed.append("ssh")
        return {"available": False}

    async def registry(port: int) -> dict[str, Any]:
        observed.append("registry")
        return {"name": "registry", "ok": failure != "bad-status"}

    async def cli(address: str, commands: list[str], timeout: float) -> str:
        observed.append("cli")
        assert address == RADIO_IP and commands == ["getpdo CurrentSystemConfiguration"]
        return ""

    monkeypatch.setattr(setup_inspection, "SoundTouchClient", ReadOnly)
    monkeypatch.setattr(setup_inspection, "_send_cli17000", cli)
    monkeypatch.setattr(setup_inspection, "_read_ssh_hosts", ssh)
    monkeypatch.setattr(legacy_setup_preview, "_registry_check", registry)
    return info


@pytest.mark.parametrize("failure", ["", "transport", "identity", "foreign-presets", "malformed", "bad-status"])
def test_verification_never_uses_cache_or_probes_ssh_on_an_unconfirmed_radio(
    monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    observed: list[str] = []
    info = _simulated_route(monkeypatch, failure, observed)
    with app_db.SessionLocal() as db:
        device = _device(db)
        device.info_xml = info
        operation = setup.verify_setup_cloud_route(RADIO, {"host": HOST}, REQUEST, db)
        if failure in {"identity", "foreign-presets"}:
            with pytest.raises(StateConflict) as exc:
                asyncio.run(operation)
            detail: object = exc.value.detail
            assert detail == {"code": "SETUP_IDENTITY_MISMATCH"}
            assert observed[-1] == ("/info" if failure == "identity" else "/presets")
            return
        reply = asyncio.run(operation)
        assert reply["status"] == ("needs-attention" if failure else "ready")
        if failure == "transport":
            assert observed == ["/info"]
            assert reply["current_radio_settings"]["values"] == {}
            assert "do not expose this" not in repr(reply)
        else:
            assert observed == ["/info", "cli", "/info", "/sources", "/presets", "/now_playing", "/getZone",
                                "registry", "ssh"]


@pytest.mark.parametrize("operation", ["start", "preflight", "verify"])
def test_protected_identity_blocks_legacy_requests_before_any_probe(
    monkeypatch: pytest.MonkeyPatch, operation: str,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("protected radio reached a port or transport")

    monkeypatch.setattr(setup_inspection, "_tcp_port_open", forbidden)
    monkeypatch.setattr(setup_inspection, "SoundTouchClient", forbidden)
    monkeypatch.setattr(jobs, "start", forbidden)
    with app_db.SessionLocal() as db:
        device = _device(db)
        device.device_id = "CCDDEEFF0011"
        db.commit()
        payload = {"host": HOST, "device_ids": [device.device_id], "dry_run": True}
        with pytest.raises(HTTPException) as exc:
            if operation == "start":
                asyncio.run(setup.start_setup_job(payload, REQUEST, db))
            else:
                action = setup.setup_wizard_preflight if operation == "preflight" else setup.verify_setup_cloud_route
                asyncio.run(action(device.device_id, payload, REQUEST, db))
        assert exc.value.status_code == 403


def test_older_job_cannot_displace_newer_job_and_finished_jobs_do_not_accumulate() -> None:
    old: dict[str, Any] = {"job_id": "older", "devices": [], "dry_run": True, "cancel_requested": False}
    new = {**old, "job_id": "newer"}
    jobs.persist(old, starting=True)
    jobs.persist(new, starting=True)
    asyncio.run(jobs.run(old))
    assert jobs.load() == new
    assert jobs.load("older") == old and not old["running"]
    assert "older" not in jobs._active


@pytest.mark.parametrize("event", ["cancel", "move"])
def test_port_preview_does_not_follow_a_changed_target_or_continue_after_cancel(
    event: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with app_db.SessionLocal() as db:
        item = jobs.new_device(_device(db))
    job = {"job_id": "CHANGE", "dry_run": True, "devices": [item], "cancel_requested": False}
    probes: list[int] = []

    def observe(address: str, port: int, timeout: float) -> tuple[bool, str]:
        probes.append(port)
        if event == "cancel":
            job["cancel_requested"] = True
        else:
            with app_db.SessionLocal() as db:
                db.query(Device).filter_by(device_id=RADIO).update({"ip_address": "192.0.2.90"})
                db.commit()
        return True, "ok"

    monkeypatch.setattr(setup_inspection, "_tcp_port_open", observe)
    asyncio.run(jobs.run(job))
    assert probes == [22]
    assert item["status"] == ("cancelled" if event == "cancel" else "failed")
    assert not job["running"]
