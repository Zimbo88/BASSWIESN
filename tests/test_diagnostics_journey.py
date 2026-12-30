"""Exercise the diagnostic HTTP routes against disposable data and simulated radios."""
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.core.redaction import REDACTED
from basswiesn.app.main import create_web_app
from basswiesn.app.models import (
    Device, DeviceActionJournal, DeviceInteraction, DiagnosticEvent, Event, PlayHistory, RuntimeState, Setting,
)
from basswiesn.app.services import device_state, diagnostic_export, diagnostics

pytestmark = pytest.mark.integration
SUPPORT = "/api/diagnostics/support-bundle"
PREVIEW = "/api/diagnostics/system/preview"
EXPORT = "/api/diagnostics/system/export"
ROOMS = {"DESK": "192.0.2.61", "STUDIO": "192.0.2.62"}
PRIVATE = "synthetic-not-for-export"


@pytest.fixture
def journey(tmp_path, monkeypatch):
    root = tmp_path / "synthetic"
    monkeypatch.setattr(get_settings(), "data_dir", root)
    monkeypatch.setattr(diagnostic_export, "platform", SimpleNamespace(
        platform=lambda: "fixture", machine=lambda: "virtual", python_version=lambda: "test",
    ))
    reads = []

    class Radio:
        def __init__(self, address, **kwargs):
            self.room = next(room for room, ip in ROOMS.items() if ip == address)
            assert kwargs.get("device_id", self.room) == self.room

        async def get_xml(self, endpoint):
            reads.append((self.room, endpoint))
            if endpoint == "/info":
                raise OSError("offline fixture")
            return {
                "/sources": '<sources><sourceItem source="SPOTIFY" status="READY"/></sources>',
                "/serviceAvailability": '<services><service type="SPOTIFY" isAvailable="true"/></services>',
                "/now_playing": f'<nowPlaying deviceID="{self.room}" source="SPOTIFY">'
                                '<playStatus>PLAY_STATE</playStatus></nowPlaying>',
                "/presets": "<presets/>",
            }.get(endpoint, "<other/>")

    for service in (diagnostics, device_state):
        monkeypatch.setattr(service, "SoundTouchClient", Radio)
    with TestClient(create_web_app(background_tasks=False), raise_server_exceptions=False) as client:
        yield client, root, reads


def _seed():
    with app_db.SessionLocal() as db:
        for index, (room, ip) in enumerate(ROOMS.items()):
            db.add_all([
                Device(device_id=room, ip_address=ip, name=f"Room {room}", model="Test radio",
                       info_xml=f'<info deviceID="{room}">cached</info>',
                       last_seen=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=index)),
                DiagnosticEvent(event_id=f"issue-{room}", device_id=room, code="DEVICE_OFFLINE"),
                RuntimeState(key=device_state.runtime_state_key(room),
                             value=json.dumps({"current_station_id": 41, "playback_pending": PRIVATE})),
            ])
        db.add_all([
            DeviceInteraction(device_id="DESK", event_id="read-01", endpoint="/volume",
                              result="error", status_code=503, duration_ms=17),
            Event(event_id="event-01", event_type="test", payload_json=json.dumps({"note": PRIVATE})),
            Setting(key="fixture_token", value=PRIVATE),
            Setting(key="fixture_label", value="Küche"),
        ])
        db.commit()


def _snapshot(*, allow_observations=False):
    # A support read may record provider health, but never owns playback or settings.
    tables = [Device, DeviceInteraction, DeviceActionJournal, Event, PlayHistory, RuntimeState, Setting]
    if not allow_observations:
        tables.append(DiagnosticEvent)
    with app_db.SessionLocal() as db:
        return {model.__tablename__: db.execute(select(model.__table__).order_by(model.id)).all()
                for model in tables}


def _contents(raw):
    with ZipFile(BytesIO(raw)) as archive:
        files = {path: archive.read(path) for path in archive.namelist()}
    assert PRIVATE.encode() not in b"".join(files.values())
    manifest = json.loads(files.pop("support-manifest.json"))
    checksums = files.pop("SHA256SUMS")
    assert {item["path"] for item in manifest["files"]} == set(files)
    for item in manifest["files"]:
        data = files[item["path"]]
        assert item["size_bytes"] == len(data)
        assert item["sha256"] == sha256(data).hexdigest()
        assert f"{item['sha256']}  {item['path']}\n".encode() in checksums
    return manifest["metadata"], files


def test_device_bundle_defaults_to_last_seen_but_never_substitutes_an_unknown_room(journey):
    client, root, reads = journey
    assert client.get(SUPPORT).status_code == 404
    _seed()
    before = _snapshot(allow_observations=True)
    assert client.get(SUPPORT, params={"device_id": "MISSING"}).status_code == 404
    assert not reads
    for params, room in (({}, "STUDIO"), ({"device_id": "DESK"}, "DESK")):
        reads.clear()
        response = client.get(SUPPORT, params=params)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert response.headers["content-disposition"] == f'attachment; filename="basswiesn-support-{room}.zip"'
        assert {target for target, _ in reads} == {room}
        metadata, files = _contents(response.content)
        assert metadata == {"kind": "device-support", "device_id": room}
        assert files["info.xml"] == f'<info deviceID="{room}">cached</info>'.encode()
        assert json.loads(files["runtime_state.json"])["current_source"] == "SPOTIFY"
        config = json.loads(files["sanitized_config.json"])
        assert config["device"]["device_id"] == room and "fixture_token" not in config
        history = json.loads(files["research_diagnostics.json"])["timeline"]
        assert {row["device_id"] for row in history} == {room}
        assert f"issue-{room}" in {row["event_id"] for row in history}
        assert _snapshot(allow_observations=True) == before
    assert not list(root.rglob("*.zip"))


def test_system_preview_and_export_do_not_modify_the_source_or_earlier_exports(journey):
    client, root, reads = journey
    _seed()
    before = _snapshot()
    log = root / "logs/master.log"
    original = ("outside-the-tail\n" + "fixture\n" * 998 + f"token={PRIVATE}\nlatest\n").encode()
    log.write_bytes(original)
    directory = root / "diagnostics"
    saved = {}
    for params in ({}, {"include_logs": False}, {"anonymize": False}):
        include_logs = params.get("include_logs", True)
        anonymize = params.get("anonymize", True)
        response = client.get(PREVIEW, params=params)
        assert response.status_code == 200
        preview = response.json()
        assert preview["include_logs"] is include_logs and preview["anonymize"] is anonymize
        assert preview["logs"] == (
            [{"path": "logs/master.log", "max_lines": 1000, "redacted": True}] if include_logs else []
        )
        assert "devices" in preview["tables"] and "device_interactions" in preview["sections"]
        assert all(value not in response.text for value in (PRIVATE, *ROOMS))
        assert set(directory.iterdir()) == set(saved)
        assert _snapshot() == before

        response = client.post(EXPORT, params=params)
        assert response.status_code == 200
        result = response.json()
        assert result["ok"] is True
        path = Path(result["path"])
        assert path.parent == directory and path.name == result["filename"] and path not in saved
        raw = path.read_bytes()
        assert sha256(raw).hexdigest() == result["sha256"]
        metadata, files = _contents(raw)
        manifest = json.loads(files["manifest.json"])
        assert manifest == result["preview"]
        assert metadata == {"kind": "diagnostic-export", "diagnostic_id": manifest["diagnostic_id"]}
        for field in ("tables", "sections", "include_logs", "anonymize", "logs"):
            assert manifest[field] == preview[field]
        payload = json.loads(files["diagnostic.json"])
        assert payload["database"]["quick_check"] == "ok"
        assert payload["database"]["table_stats"]["devices"] == 2
        assert payload["settings"]["fixture_token"] == REDACTED
        assert payload["settings"]["fixture_label"] == "Küche"
        assert payload["recent_events"][0]["event_id"] == "event-01"
        interaction, = payload["recent_device_interactions"]
        assert interaction["status_code"] == 503 and interaction["duration_ms"] == 17
        desk, studio = payload["devices"]
        assert desk["device_id"] == interaction["device_id"] != studio["device_id"]
        tail = "logs/master.log.redacted.tail"
        if anonymize:
            assert all(value.encode() not in files["diagnostic.json"] for value in (*ROOMS, *ROOMS.values()))
        else:
            assert desk["device_id"] == "DESK" and desk["name"] == "Room DESK"
        if include_logs:
            assert len(files[tail].splitlines()) == 1000 and b"outside-the-tail" not in files[tail]
            assert b"latest" in files[tail] and REDACTED.encode() in files[tail]
        else:
            assert tail not in files
        saved[path] = raw
        assert {file: file.read_bytes() for file in directory.iterdir()} == saved
        assert log.read_bytes() == original and _snapshot() == before
        assert not reads


def test_oversized_export_does_not_replace_a_previous_archive(journey, monkeypatch):
    client, root, reads = journey
    monkeypatch.setattr(get_settings(), "diagnostic_max_size_mb", 1)
    _seed()
    previous = client.post(EXPORT).json()
    assert previous["ok"] and not previous["preview"]["logs"]
    directory = root / "diagnostics"
    first = directory / previous["filename"]
    assert first.parent == directory
    original = first.read_bytes()
    with app_db.SessionLocal() as db:
        db.add_all(Setting(key=f"fixture_{i}", value="z" * 4000) for i in range(270))
        db.commit()
    before = _snapshot()
    response = client.post(EXPORT)
    assert response.status_code == 200
    rejected = response.json()
    assert rejected["ok"] is False and "size limit" in rejected["error"]
    assert rejected["preview"]["max_size_mb"] == 1
    assert "path" not in rejected and "filename" not in rejected
    assert list(directory.iterdir()) == [first] and first.read_bytes() == original
    assert _snapshot() == before and not reads


def test_interrupted_publication_cleans_up_and_allows_retry(journey, monkeypatch):
    client, root, reads = journey
    _seed()
    before = _snapshot()
    directory = root / "diagnostics"
    attempts = []

    def interrupt(source, target):
        attempts.append((source, target))
        raise OSError("simulated publication failure")

    with monkeypatch.context() as patch:
        # Replace only the exporter's final move, not the process-wide filesystem API.
        patch.setattr(diagnostic_export, "os", SimpleNamespace(fsync=os.fsync, replace=interrupt))
        response = client.post(EXPORT)
    assert response.status_code == 500 and response.json()["ok"] is False
    (source, target), = attempts
    assert source != target and source.parent == target.parent == directory
    assert not list(directory.iterdir()) and _snapshot() == before
    retry = client.post(EXPORT).json()
    assert retry["ok"] and list(directory.iterdir()) == [Path(retry["path"])]
    assert _snapshot() == before and not reads
