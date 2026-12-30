import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient
from xml.etree import ElementTree as ET

from basswiesn.app.core import rejections as reject
from basswiesn.app.core.errors import (
    CLICommandFailed,
    DeviceUnavailable,
    InvalidXML,
    UnsafeActionBlocked,
)
from basswiesn.app.main import create_web_app


def test_report_rejects_oversize_stream_without_reading_the_tail():
    from basswiesn.app.services.orion_reporting import parse_bmx_report

    async def body():
        yield b" " * 65536
        yield b"!"
        pytest.fail("the report was already over budget")

    with pytest.raises(reject.PayloadTooLarge):
        asyncio.run(parse_bmx_report(body()))


@pytest.mark.parametrize(("category", "status", "code"), [
    (reject.InvalidInput, 400, "INVALID_INPUT"),
    (reject.TargetNotFound, 404, "TARGET_NOT_FOUND"),
    (reject.StateConflict, 409, "STATE_CONFLICT"),
    (reject.FeatureRetired, 410, "FEATURE_RETIRED"),
    (reject.PayloadTooLarge, 413, "PAYLOAD_TOO_LARGE"),
    (reject.InvalidSelection, 422, "INVALID_SELECTION"),
    (reject.ReadbackUnavailable, 502, "READBACK_UNAVAILABLE"),
])
def test_operation_rejection_retains_public_detail_and_correlation(category, status, code):
    app = create_web_app(background_tasks=False)
    detail = {"code": "TEST_PRECONDITION", "missing_device_ids": ["SYNTHETIC"]}

    @app.get("/_test/rejection")
    async def fail():
        raise category(detail)

    with TestClient(app) as client:
        response = client.get("/_test/rejection")
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert response.headers["X-BASSWIESN-Error"] == code
    assert response.headers["X-Request-ID"]


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (DeviceUnavailable("radio offline"), 503, "DEVICE_UNREACHABLE"),
        (InvalidXML("bad payload"), 502, "INVALID_XML"),
        (CLICommandFailed("CLI failed"), 502, "CLI_COMMAND_FAILED"),
        (UnsafeActionBlocked("confirmation required"), 409, "UNSAFE_ACTION_BLOCKED"),
        (httpx.ConnectError("connection refused"), 503, "DEVICE_UNREACHABLE"),
        (ET.ParseError("malformed XML"), 502, "INVALID_XML"),
    ],
)
def test_exception_handlers_return_structured_errors(error, status, code):
    app = create_web_app()

    async def fail():
        raise error

    app.add_api_route("/_test/error", fail)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/error")

    assert response.status_code == status
    assert response.json() == {
        "ok": False,
        "error": {"code": code, "message": str(error)},
    }
import pytest as _pytest_marker
pytestmark = _pytest_marker.mark.integration
