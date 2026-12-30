import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, Setting, Station
from basswiesn.app.routers import setup
from basswiesn.app.services import legacy_setup_jobs as jobs, setup_inspection
from basswiesn.app.config import Settings


def _add_devices():
    db = app_db.SessionLocal()
    db.add_all([
        Device(device_id="BATCH1", name="Batch One", ip_address="192.0.2.11", model="SoundTouch 10"),
        Device(device_id="BATCH2", name="Batch Two", ip_address="192.0.2.12", model="SoundTouch 20"),
    ])
    db.commit()
    db.close()


def _wait_job(client: TestClient, job_id: str) -> dict:
    deadline = time.time() + 5
    last = {}
    while time.time() < deadline:
        last = client.get(f"/api/setup/jobs/{job_id}").json()
        if not last["running"]:
            return last
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {last}")


def test_retired_setup_device_snapshot_never_probes_ssh_or_cli(monkeypatch):
    _add_devices()

    def forbidden_port_probe(*args, **kwargs):
        raise AssertionError("passive setup snapshot opened a network probe")

    monkeypatch.setattr(setup_inspection, "_tcp_port_open", forbidden_port_probe)
    with TestClient(create_web_app()) as client:
        rows = client.get("/api/setup/devices").json()

    by_id = {row["device_id"]: row for row in rows}
    assert by_id["BATCH1"]["network_probe"] is False
    assert by_id["BATCH1"]["ssh_status"] == "not_probed"
    assert by_id["BATCH2"]["port_17000_status"] == "not_probed"
    assert by_id["BATCH2"]["ready_status"] == "not_probed"


def test_explicit_setup_host_overrides_stale_configured_lan_host(monkeypatch):
    monkeypatch.setattr(setup, "get_settings", lambda: Settings(lan_host="192.168.50.50", lan_host_configured=True))

    class Request:
        class URL:
            hostname = "127.0.0.1"
        url = URL()

    assert setup._setup_target_host({"host": "192.168.50.77"}, Request()) == "192.168.50.77"


def test_private_server_host_is_allowed_even_when_it_was_a_previous_live_target():
    class Request:
        url = type("URL", (), {"hostname": "127.0.0.1"})()

    assert setup._setup_target_host({"host": "192.168.50.200"}, Request()) == "192.168.50.200"


def test_successful_setup_job_is_stale_after_20_minutes_but_failed_job_stays_visible():
    now = datetime(2026, 6, 27, 12, 30, tzinfo=UTC)
    success = {
        "running": False,
        "finished_at": (now - timedelta(minutes=21)).isoformat(),
        "summary": {"successful": 1, "failed": 0, "cancelled": 0},
    }
    failed = {
        "running": False,
        "finished_at": (now - timedelta(hours=2)).isoformat(),
        "summary": {"successful": 0, "failed": 1, "cancelled": 0},
    }

    assert jobs.stale_success(success, now=now) is True
    assert jobs.stale_success(failed, now=now) is False


def test_setup_job_processes_devices_sequentially(monkeypatch):
    _add_devices()
    order = []

    async def fake_run(job, item):
        device_id = item['device_id']
        order.append(device_id)
        item.update(status="running", started_at=jobs._iso_now(), step="verify")
        await asyncio.sleep(0.01)
        item.update(status="ready", finished_at=jobs._iso_now(), step="done")

    monkeypatch.setattr(jobs, "preview_device", fake_run)
    with TestClient(create_web_app()) as client:
        job = client.post("/api/setup/jobs/start", json={"device_ids": ["BATCH1", "BATCH2"], "host": "192.0.2.10", "dry_run": True}).json()
        final = _wait_job(client, job["job_id"])

    assert order == ["BATCH1", "BATCH2"]
    assert final["summary"]["successful"] == 2
    assert [item["status"] for item in final["devices"]] == ["ready", "ready"]


def test_setup_job_failure_does_not_stop_next_device(monkeypatch):
    _add_devices()

    async def fake_run(job, item):
        device_id = item['device_id']
        if device_id == "BATCH1":
            item.update(status="failed", finished_at=jobs._iso_now(), error="verify failed")
        else:
            item.update(status="ready", finished_at=jobs._iso_now(), step="done")

    monkeypatch.setattr(jobs, "preview_device", fake_run)
    with TestClient(create_web_app()) as client:
        job = client.post("/api/setup/jobs/start", json={"device_ids": ["BATCH1", "BATCH2"], "host": "192.0.2.10", "dry_run": True}).json()
        final = _wait_job(client, job["job_id"])

    assert [item["status"] for item in final["devices"]] == ["failed", "ready"]
    assert final["summary"]["successful"] == 1
    assert final["summary"]["failed"] == 1


def test_setup_job_cancel_marks_queued_devices_cancelled(monkeypatch):
    _add_devices()
    started = asyncio.Event()

    async def fake_run(job, item):
        item.update(status="running", started_at=jobs._iso_now())
        started.set()
        await asyncio.sleep(0.3)
        item.update(status="ready", finished_at=jobs._iso_now())

    monkeypatch.setattr(jobs, "preview_device", fake_run)
    with TestClient(create_web_app()) as client:
        job = client.post("/api/setup/jobs/start", json={"device_ids": ["BATCH1", "BATCH2"], "host": "192.0.2.10", "dry_run": True}).json()
        time.sleep(0.05)
        cancelled = client.post(f"/api/setup/jobs/{job['job_id']}/cancel").json()

    assert cancelled["devices"][1]["status"] == "cancelled"


def test_setup_job_success_logs_complete_not_cancelled(monkeypatch):
    _add_devices()
    events = []
    monkeypatch.setattr(jobs, "write_masterlog", lambda event, **kwargs: events.append((event, kwargs)))

    async def fake_run(job, item):
        item.update(status="ready", finished_at=jobs._iso_now(), step="done")

    monkeypatch.setattr(jobs, "preview_device", fake_run)
    with TestClient(create_web_app()) as client:
        job = client.post("/api/setup/jobs/start", json={"device_ids": ["BATCH1"], "host": "192.0.2.10", "dry_run": True}).json()
        _wait_job(client, job["job_id"])

    names = [event for event, _ in events]
    assert "setup_batch_complete" in names
    assert "setup_batch_cancelled" not in names


def test_setup_job_cancel_logs_cancelled_not_complete(monkeypatch):
    _add_devices()
    events = []
    monkeypatch.setattr(jobs, "write_masterlog", lambda event, **kwargs: events.append((event, kwargs)))

    async def fake_run(job, item):
        item.update(status="running", started_at=jobs._iso_now())
        while not job.get("cancel_requested"):
            await asyncio.sleep(0.01)

    monkeypatch.setattr(jobs, "preview_device", fake_run)
    with TestClient(create_web_app()) as client:
        job = client.post("/api/setup/jobs/start", json={"device_ids": ["BATCH1", "BATCH2"], "host": "192.0.2.10", "dry_run": True}).json()
        time.sleep(0.05)
        client.post(f"/api/setup/jobs/{job['job_id']}/cancel")
        time.sleep(0.08)

    names = [event for event, _ in events]
    assert "setup_batch_cancelled" in names
    assert "setup_batch_complete" not in names


def test_setup_job_partial_failure_logs_complete_with_failed_count(monkeypatch):
    _add_devices()
    events = []
    monkeypatch.setattr(jobs, "write_masterlog", lambda event, **kwargs: events.append((event, kwargs)))

    async def fake_run(job, item):
        device_id = item['device_id']
        status = "failed" if device_id == "BATCH1" else "ready"
        item.update(status=status, finished_at=jobs._iso_now(), step="done", error="verify failed" if status == "failed" else None)

    monkeypatch.setattr(jobs, "preview_device", fake_run)
    with TestClient(create_web_app()) as client:
        job = client.post("/api/setup/jobs/start", json={"device_ids": ["BATCH1", "BATCH2"], "host": "192.0.2.10", "dry_run": True}).json()
        _wait_job(client, job["job_id"])

    complete = [kwargs for event, kwargs in events if event == "setup_batch_complete"]
    assert complete
    assert complete[-1]["failed_count"] == 1
    assert not [event for event, _ in events if event == "setup_batch_cancelled"]


def test_setup_job_empty_error_does_not_hide_failure_or_repeat_probe(monkeypatch):
    _add_devices()
    attempts = []

    async def observe(job, item):
        attempts.append(item["device_id"])
        raise TimeoutError()

    monkeypatch.setattr(jobs, "_check_ports", observe)
    with TestClient(create_web_app(background_tasks=False)) as client:
        job = client.post("/api/setup/jobs/start", json={"device_ids": ["BATCH1"], "host": "192.0.2.10"}).json()
        result = _wait_job(client, job["job_id"])
    assert attempts == ["BATCH1"]
    assert result["devices"][0]["error"] == "TimeoutError"
    assert result["summary"]["failed"] == 1


def test_setup_job_worker_rejects_live_job_before_any_port_or_worker(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("the retired worker must not be live even when called directly")

    monkeypatch.setattr(jobs, "preview_device", forbidden)
    with pytest.raises(ValueError, match="Only setup previews"):
        asyncio.run(jobs.run({"job_id": "BLOCKED", "dry_run": False, "devices": [{"device_id": "BATCH1"}]}))


def test_sources_persistence_includes_required_keys_but_no_retired_ssh_fix(monkeypatch):
    from basswiesn.app.core.xml_safety import parse_xml
    from basswiesn.app.services.provider_registry import persistence_sources_xml, RECOMMENDED_SOURCE_TYPES

    xml = parse_xml(persistence_sources_xml())
    sources = {node.get("type") for node in xml.iter("sourceKey")}
    assert {"WBMX", "TUNEIN"} <= sources == set(RECOMMENDED_SOURCE_TYPES)

    def forbidden(*args, **kwargs):
        pytest.fail("the retired factory repair must not dispatch SSH")

    monkeypatch.setattr(setup_inspection, "_run_ssh_readonly_command", forbidden)
    with TestClient(create_web_app(background_tasks=False)) as client:
        result = client.post("/api/devices/BATCH1/factory-fix", json={"dry_run": False})
    assert result.status_code == 410


def test_normal_setup_ui_offers_only_the_rebuild_entry_point():
    with TestClient(create_web_app()) as client:
        html = client.get("/").text
    js = open("basswiesn/app/static/app.js", encoding="utf-8").read()
    assert html.count('id="setup-rebuild-start"') == 1
    assert 'id="setup-rebuild-preview"' in html
    assert "setup-layout-main" not in html and "setup-oneclick" not in html
    assert "Host nicht gesetzt" in html
    assert "Was zeigt das Radio?" not in html
    assert '<section class="panel lab-only"><h3>Bass capabilities</h3>' in html
    assert 'import("./js/setup-controller.mjs")' in js
    js += open("basswiesn/app/static/js/setup-controller.mjs", encoding="utf-8").read()
    assert 'postJson("/api/setup/rebuild/start"' in js
    assert "/api/setup/jobs/start" not in js and "/api/setup/activation-playback" not in js


@pytest.mark.parametrize("with_station", [True, False])
def test_setup_activation_preview_neither_plays_nor_marks_device_complete(monkeypatch, with_station):
    _add_devices()
    with app_db.SessionLocal() as db:
        expected = None
        if with_station:
            station = Station(name="Activation", stream_url="http://example.test/live.mp3")
            db.add(station)
            db.commit()
            expected = station.id

    def forbidden(*args, **kwargs):
        pytest.fail("a preview must not start playback")

    monkeypatch.setattr(setup_inspection, "SoundTouchClient", forbidden)
    with TestClient(create_web_app(background_tasks=False)) as client:
        path = "/api/setup/activation-playback/BATCH1"
        result = client.post(path, json={"dry_run": True}).json()
        assert result["station_id"] == expected and result["dry_run"] is True
        assert client.post(path, json={"dry_run": False}).status_code == 410
    with app_db.SessionLocal() as db:
        assert db.query(Setting).filter(Setting.key.like("device:BATCH1:first_playback_activation%")).count() == 0
        assert db.query(Station).count() == int(with_station)
