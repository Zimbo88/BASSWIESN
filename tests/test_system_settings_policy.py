"""Compatibility of partial system settings updates, isolated from radio settings."""
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Setting

pytestmark = pytest.mark.integration
PATH = "/api/system/settings"


def stored():
    with app_db.SessionLocal() as db:
        return {row.key: row.value for row in db.query(Setting).all()}


def test_legacy_and_current_settings_only_patch_allowlisted_keys():
    with TestClient(create_web_app()) as client:
        patch = {
            "protected_device_ids": "one-1, two-2; one-1", "safe_startup_volume": " 005 ",
            "offline_allowed_stream_hosts": "EXAMPLE.org,example.org",
            "ip_write_allowed_ips": "192.0.2.9;192.0.2.1,192.0.2.9",
            "protected_device_ips": "192.0.2.9;192.0.2.1,192.0.2.9",
            "ui_mode": "easy", "lab_mode": True, "unknown_test_key": "ignored",
        }
        assert client.post(PATH, json=patch).status_code == 200
        rows = stored()
        assert rows["ip_write_allowed_ips"] == "192.0.2.9,192.0.2.1,192.0.2.9"
        assert rows["protected_device_ips"] == "192.0.2.1,192.0.2.9"
        assert rows["protected_device_ids"] == "ONE-1,TWO-2"
        assert rows["offline_allowed_stream_hosts"] == "example.org"
        assert rows["safe_startup_volume"] == "5"
        assert rows["lab_mode"] == "false" and "unknown_test_key" not in rows
        assert client.post(PATH, json={"lab_mode": True}).status_code == 200
        assert stored()["ui_mode"] == "lab"
        assert stored()["protected_device_ids"] == rows["protected_device_ids"]


@pytest.mark.parametrize("key,invalid", [
    ("ip_write_guard", "perhaps"), ("safe_startup_volume", 101),
    ("protected_device_ids", "one-1,bad!"), ("offline_allowed_stream_hosts", "bad?"),
    ("protected_device_ips", "192.0.2.9,invalid"), ("lan_host", "127.0.0.1"),
    ("default_timezone", "Unknown/Bad"), ("device_language_default", "xx"),
])
def test_invalid_settings_reject_entire_patch(key, invalid):
    with TestClient(create_web_app()) as client:
        before = stored()
        assert client.post(PATH, json={key: invalid, "web_language": "th"}).status_code == 400
        assert stored() == before
