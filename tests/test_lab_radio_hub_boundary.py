"""Invoke the registered hub routes with the real local UI role and mode gates."""
import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.main import create_web_app
from basswiesn.app.models import RuntimeState, Setting
from test_admin_boundary import authenticate, secured  # noqa: F401
from test_token_boundary import bearer

pytestmark = pytest.mark.integration
AREAS = ("buttons", "diary", "reception", "routines", "scenes", "tools", "weather")


def test_radio_hub_requires_browser_approval_and_current_lab_mode(secured, monkeypatch):
    def no_device(*args, **kwargs):
        pytest.fail("No radio client should be constructed for a denied request")

    monkeypatch.setattr(SoundTouchClient, "__init__", no_device)
    app = create_web_app(background_tasks=False)
    routes = [(method, ctx.path.format(device_id="020000000041", kind="tuner"))
              for ctx in iter_route_contexts(app.routes)
              if isinstance(ctx.original_route, APIRoute)
              and ctx.path.startswith(tuple("/api/lab/" + area for area in AREAS))
              for method in ctx.methods]
    assert len(routes) == len(set(routes)) == 17
    headers, _ = bearer(secured[1], ["admin", "playback", "read"])
    origin = {"Origin": "https://testserver"}
    with app_db.SessionLocal() as db, TestClient(app, base_url="https://testserver") as client:
        mode = Setting(key="ui_mode", value="lab")
        db.add(mode)
        db.commit()
        before = db.query(RuntimeState).count()
        for method, path in routes:
            assert client.request(method, path, headers=origin).status_code == 401, path
            assert client.request(method, path, headers=headers).status_code == 403, path
        session = {**origin, "X-Basswiesn-CSRF": authenticate(client)}
        for method, path in routes:
            if method == "POST":
                assert client.post(path, headers=origin, json={"revision": 0}).status_code == 403, path
        assert client.get("/api/lab/weather").status_code == 200
        for stage in ("easy", "standard"):
            mode.value = stage
            db.commit()
            for method, path in routes:
                result = client.request(method, path, headers=session, json={"revision": 0})
                assert result.status_code == 409, (path, result.status_code)
                assert "LAB_MODE_REQUIRED" in result.text
        assert db.query(RuntimeState).count() == before


@pytest.mark.parametrize(("mode","switch"), [("lab", False), ("standard", True), ("easy", False)])
def test_lab_status_separates_interface_from_optional_diagnostics(monkeypatch, mode, switch):
    from basswiesn.app.config import get_settings

    monkeypatch.setattr(get_settings(), "lab_mode", switch)
    with TestClient(create_web_app(background_tasks=False)) as web, app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value=mode))
        db.commit()
        status = web.get("/api/lab/status").json()
        assert status["enabled"] is switch
        assert status["ui_lab_active"] is (mode == "lab")
        assert status["read_only"] is True and status["scope"] == "diagnostics"
        assert status["ssh_activation"] is status["telnet_activation"] is False
