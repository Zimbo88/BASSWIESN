"""Cold updater probes must not build the unrelated application routers."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import main
from basswiesn.app.core import runtime_probe
from basswiesn.app.main import create_cloud_app, create_debug_app, create_web_app
from test_runtime_probe import runtime  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("factory", "listener"), [
    (create_web_app, "web"), (create_cloud_app, "cloud"), (create_debug_app, "debug"),
])
def test_cold_health_dispatch_avoids_deferred_routers(runtime, factory, listener, monkeypatch):
    app = factory()
    branches = [route for route in app.routes if hasattr(route, "original_router")]
    assert branches
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 12345))

    def unexpected_build(*args):
        pytest.fail("A health request forced FastAPI to build an unrelated route")

    # Measure work, not host speed. Both the admin policy and dispatch must
    # reach the registered route objects before the first deferred router.
    with monkeypatch.context() as patch:
        for branch in branches:
            patch.setattr(branch, "_build_effective_context", unexpected_build)
        response = client.get("/ready", headers={runtime_probe.HEADER: runtime_probe._token()})
        assert response.status_code == 200
        assert response.json() == {"ready": True, **runtime_probe.attestation(listener)}
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/ready").json() == {"ready": True}
        assert client.get("/live").json() == {"live": True}
        denied = client.get("/ready", headers={runtime_probe.HEADER: "invalid"})
        assert denied.status_code == 403 and denied.json() == {"ready": False}

    assert client.post("/ready").status_code == 403


@pytest.mark.parametrize("factory", [
    create_web_app, create_cloud_app, create_debug_app,
    pytest.param(lambda: create_web_app(background_tasks=False, role=main.RuntimeRole.HTTPS), id="https"),
])
def test_temporary_database_failure_cannot_cache_an_outage(factory, monkeypatch):
    client = TestClient(factory())

    def unavailable():
        raise sqlite3.OperationalError("temporary storage failure")

    with monkeypatch.context() as patch:
        patch.setattr(main, "SessionLocal", unavailable)
        assert client.get("/live").json() == {"live": True}
        failed = client.get("/ready")
        assert failed.status_code == 503
        assert failed.json() == {"ready": False}
        assert failed.headers.get("cache-control") == "no-store"

    recovered = client.get("/ready")
    assert recovered.status_code == 200 and recovered.json() == {"ready": True}
    assert recovered.headers.get("cache-control") == "no-store"
