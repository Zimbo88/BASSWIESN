"""Rejected station fields must never leave a partial row or edit a duplicate."""

import pytest
from fastapi.testclient import TestClient

from basswiesn.app.main import create_web_app
from basswiesn.app.routers import stations_presets
from basswiesn.app.services.stream_compat import analyze_stream_url

pytestmark = pytest.mark.integration
STREAM = "https://radio.example/listen.mp3"


@pytest.fixture
def web(monkeypatch):
    async def offline(stream):
        return analyze_stream_url(stream, mime="audio/mpeg")

    monkeypatch.setattr(stations_presets, "resolve_stream_url", offline)
    with TestClient(create_web_app(background_tasks=False), raise_server_exceptions=False) as api:
        yield api


@pytest.mark.parametrize("invalid", [
    {"name": None}, {"name": "  "}, {"image_url": {}}, {"provider": []},
    {"provider_station_id": {"id": 3}}, {"stream_url": ["invalid"]},
])
def test_bad_entry_is_a_client_error_and_cannot_change_existing_station(web, invalid):
    url = "/api/stations"
    original = {"name": "Music", "stream_url": STREAM}
    assert web.post(url, json=original).status_code == 200
    before = web.get(url).json()
    for stream in (STREAM, STREAM + "?another"):
        response = web.post(url, json={**original, "stream_url": stream, "image_url": "https://example.invalid/a.png", **invalid})
        assert response.status_code in {400, 422}
        assert web.get(url).json() == before


def test_empty_station_post_cannot_store_a_nameless_station(web):
    result = web.post("/api/stations", json={"stream_url": STREAM})
    assert result.status_code in {400, 422}
    assert not web.get("/api/stations").json()


def test_save_normalizes_whitespace_and_reuses_the_existing_name(web):
    saved = web.post("/api/stations", json={"name": "  Morning\t", "stream_url": " " + STREAM + " "})
    assert saved.status_code == 200 and saved.json()["station"]["name"] == "Morning"
    alias = web.post("/api/stations", json={"name": "Alias", "stream_url": STREAM}).json()
    assert alias["created"] is False
    assert alias["id"] == saved.json()["id"] and alias["station"]["name"] == "Morning"
    assert len(web.get("/api/stations").json()) == 1
