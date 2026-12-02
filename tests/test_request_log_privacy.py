"""Legacy protocol diagnostics must redact before storage/truncation."""

import json

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import RequestLog
from basswiesn.app.services import diagnostics
from basswiesn.app.core.request_context import diagnostic_host
from basswiesn.app.main import create_cloud_app
from basswiesn.app.models import DiagnosticEvent
from fastapi.testclient import TestClient


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("header", "logged"), [
    ("", ""), ("Example.Invalid:1516", "example.invalid"), ("[::1]:1516", "::1"),
    ("user@private.invalid", "<invalid>"), ("example.invalid?data=opaque", "<invalid>"),
    ("https://private.invalid", "<invalid>"), ("a" * 262, "<invalid>"),
])
def test_diagnostic_host_preserves_only_routing_names(header, logged):
    assert diagnostic_host(header) == logged


def test_cloud_requests_keep_route_status_not_opaque_target_headers_or_body(tmp_path):
    canary = "opaque-fixture-identifier"
    headers = {"Referer": f"https://example.invalid/?data={canary}", "User-Agent": canary}
    with TestClient(create_cloud_app()) as client:
        known = client.put(f"/streaming/account/{canary}/device/{canary}?data={canary}",
                           headers=headers, content=f"<location>{canary}</location>")
        unknown = client.post(f"/unknown/{canary}?data={canary}", headers=headers, content=canary)
    assert known.status_code == 200
    assert unknown.status_code == 501
    with app_db.SessionLocal() as db:
        rows = db.query(RequestLog).all()
        assert {row.path for row in rows} >= {"/streaming/account/{account_id}/device/{device_id}", "/{path:path}"}
        records = [(row.path, row.body, row.host) for row in rows]
        events = [row.evidence_json for row in db.query(DiagnosticEvent)]
    assert canary not in json.dumps([records, events])
    assert canary not in (tmp_path / "logs" / "master.log").read_text()


@pytest.mark.parametrize("body", [
    json.dumps({"password": "canary-private-prefix-" + "s" * 5000}),
    '<root><password>canary-private-prefix-' + "s" * 5000 + '</password></root>',
    "password='canary-private-prefix-" + "s" * 1000,
    'password="canary-private-prefix-' + "s" * 1000,
    "Authorization: Bearer canary-private-prefix-opaque\nCookie: canary-private-prefix-cookie",
    "https://user:canary-private-prefix-opaque@example.invalid/path?token=canary-private-prefix-query",
])
@pytest.mark.parametrize("binary", [False, True])
def test_protocol_request_log_redacts_secret_before_prefix_is_stored(body, binary):
    with app_db.SessionLocal() as db:
        diagnostics.log_request(db, direction="in", service="fixture", method="POST",
                                path="/token/canary-private-prefix-path", host="fixture.invalid",
                                body=body.encode() if binary else body)
        row = db.query(RequestLog).one()
        assert "canary-private-prefix-" not in row.body + row.path + row.host
        assert len(row.body) <= 4096


@pytest.mark.parametrize("body", ["x" * 65537, b"x" * 65537, "\u00e4" * 40000])
def test_oversized_body_is_omitted_before_redaction(monkeypatch, body):
    seen = []
    original = diagnostics.redact_text

    def bounded(value, **kwargs):
        seen.append(len(value))
        assert len(value) < 4096
        return original(value, **kwargs)

    monkeypatch.setattr(diagnostics, "redact_text", bounded)
    assert diagnostics._request_body(body) == diagnostics._OMITTED_REQUEST_TEXT
    assert seen


def test_structured_secret_types_and_safe_fields_are_preserved():
    body = diagnostics._request_body(json.dumps({"password": 1234, "nested": {"cookie": ["private"]}, "volume": 3}))
    assert json.loads(body) == {"password": "***REDACTED***", "nested": {"cookie": "***REDACTED***"}, "volume": 3}


def test_diagnostics_does_not_accept_an_arbitrary_headers_collection():
    with app_db.SessionLocal() as db:
        with pytest.raises(TypeError):
            diagnostics.log_request(db, direction="in", service="fixture", method="GET", path="/",
                                    headers={"X-Private-Capability": "opaque-canary"})
        assert db.query(RequestLog).count() == 0
