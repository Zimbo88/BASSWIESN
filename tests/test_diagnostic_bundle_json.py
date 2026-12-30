"""Support ZIPs must redact structured data without corrupting its JSON."""

import asyncio
import json
from zipfile import ZipFile

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.core.redaction import REDACTED
from basswiesn.app.models import Device, Setting
from basswiesn.app.services import diagnostics


@pytest.mark.integration
def test_device_bundle_preserves_provider_types_and_redacts_secrets(monkeypatch):
    class Reader:
        def __init__(self, _address, **context):
            assert context["device_id"] == "EXPORT"
            assert context["request_purpose"] == "manual_diagnostics"

        async def get_xml(self, _endpoint):
            return "<response/>"

    async def read_state(_device, _db):
        return {"runtime_state": {"provider_state": [{
            "credential_present": False, "password": 917313,
            "service_available": False, "source_available": None,
            "detail": 'Link "https://example.invalid/?token=canary-hidden"',
        }]}}

    monkeypatch.setattr(diagnostics, "SoundTouchClient", Reader)
    monkeypatch.setattr(diagnostics, "read_device_state", read_state)
    with app_db.SessionLocal() as db:
        device = Device(device_id="EXPORT", ip_address="192.0.2.65", name="Observer")
        db.add_all([device, Setting(key="room[192.0.2.65]", value="Bearer canary-hidden")])
        db.commit()
        bundle = asyncio.run(diagnostics.build_support_bundle(device, db))

    with ZipFile(bundle) as archive:
        files = {name: json.loads(archive.read(name)) for name in archive.namelist() if name.endswith(".json")}
    exported = json.dumps(files)
    assert "canary-hidden" not in exported
    assert "192.0.2.65" not in exported
    assert files["runtime_state.json"]["provider_state"] == files["provider_state.json"]
    (provider,) = files["provider_state.json"]
    assert provider["credential_present"] == provider["password"] == REDACTED
    assert provider["service_available"] is False
    assert provider["source_available"] is None
