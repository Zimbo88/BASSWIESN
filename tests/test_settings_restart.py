"""The selected UI mode must agree with the LAB API, including after a restart."""
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from basswiesn.app import db
from basswiesn.app.config import get_settings
from basswiesn.app.models import Setting
from test_mobile_release import _LiveServer

pytestmark = pytest.mark.integration
SETTINGS = "/api/system/settings"
WORKBENCH = "/api/lab/workbench/devices"


@pytest.fixture(autouse=True)
def isolated_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    monkeypatch.setattr(get_settings(), "update_validation_mode", True)


@contextmanager
def start() -> Iterator[httpx.Client]:
    # The next app must open fresh connections to the same file-backed fixture.
    db.engine.dispose()
    with _LiveServer() as server, httpx.Client(base_url=server.url, trust_env=False) as client:
        yield client


def assert_mode(client: httpx.Client, mode: str, language: str | None = None) -> None:
    settings = client.get(SETTINGS, headers={"Accept-Language": "es"}).raise_for_status().json()
    assert settings["ui_mode"] == mode
    if language:
        assert settings["web_language"] == language
    rooms = client.get(WORKBENCH)
    if mode == "lab":
        assert rooms.raise_for_status().json() == {"devices": [], "radio_contacted": False}
    else:
        assert rooms.status_code == 409
        assert "LAB_MODE_REQUIRED" in rooms.text


def test_preference_writes_are_atomic_across_server_restarts() -> None:
    with start() as client:
        assert_mode(client, "easy")
        client.post(SETTINGS, json={"ui_mode": "lab", "web_language": "de"}).raise_for_status()
        for bad in ({"ui_mode": "missing", "web_language": "en"},
                    {"ui_mode": "", "web_language": "en"},
                    {"ui_mode": "standard", "web_language": ""},
                    {"lab_mode": "maybe", "web_language": "fr"}):
            assert client.post(SETTINGS, json=bad).status_code == 400
            assert_mode(client, "lab", "de")

    with start() as client:
        assert_mode(client, "lab", "de")
        client.post(SETTINGS, json={"ui_mode": "standard", "web_language": "fr"}).raise_for_status()
    with start() as client:
        assert_mode(client, "standard", "fr")


def test_legacy_flag_alone_never_promises_lab_and_read_does_not_opt_in() -> None:
    with db.SessionLocal() as session:
        session.add(Setting(key="lab_mode", value="true"))
        session.commit()
    with start() as client:
        assert_mode(client, "standard")
        with db.SessionLocal() as session:
            assert session.query(Setting).filter_by(key="ui_mode").first() is None
            assert session.query(Setting).filter_by(key="lab_mode").one().value == "true"
        client.post(SETTINGS, json={"ui_mode": "lab"}).raise_for_status()
        assert_mode(client, "lab")


def test_legacy_mode_switch_accepts_json_booleans_and_explicit_ui_wins() -> None:
    with start() as client:
        for payload, expected in (({"lab_mode": True}, "lab"), ({"lab_mode": False}, "standard"),
                                  ({"lab_mode": "on"}, "lab"), ({"lab_mode": "0"}, "standard"),
                                  ({"lab_mode": True, "ui_mode": "easy"}, "easy")):
            saved = client.post(SETTINGS, json=payload).raise_for_status().json()
            assert saved["lab_mode"] == ("true" if expected == "lab" else "false")
            assert_mode(client, expected)


def test_boolean_preferences_and_start_volume_never_silently_change_on_bad_input() -> None:
    with start() as client:
        switches = ("ip_write_guard", "guided_hints", "show_startup_warning",
                    "first_run_warning_required", "update_check_enabled", "support_latest_firmware_only")
        for enabled in (False, True):
            fields = dict.fromkeys(switches, enabled)
            saved = client.post(SETTINGS, json={**fields, "safe_startup_volume": 0}).raise_for_status().json()
            assert {key: saved[key] for key in fields} == dict.fromkeys(switches, str(enabled).lower())
        for bad in ({"ip_write_guard": "maybe"}, {"ip_write_guard": None},
                    {"safe_startup_volume": ""}, {"safe_startup_volume": "invalid"},
                    {"safe_startup_volume": False}, {"safe_startup_volume": 1.5}):
            assert client.post(SETTINGS, json={**bad, "guided_hints": False}).status_code == 400
            current = client.get(SETTINGS).raise_for_status().json()
            assert current["ip_write_guard"] == current["guided_hints"] == "true"
            assert current["safe_startup_volume"] == 0
