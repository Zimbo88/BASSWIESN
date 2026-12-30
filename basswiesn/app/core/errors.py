"""Minimal structured error layer for operational diagnostics."""

from xml.etree import ElementTree as ET

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from basswiesn.app.core import rejections as reject
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.redaction import redact_text
from basswiesn.app.core.request_context import REQUEST_ID_HEADER, request_id_from_scope


class BasswiesnError(Exception):
    code = "BASSWIESN_ERROR"
    status_code = 500

    def __init__(self, message: str = "BASSWIESN operation failed") -> None:
        super().__init__(message)
        self.message = message


class DeviceUnavailable(BasswiesnError):
    code = "DEVICE_UNREACHABLE"
    status_code = 503


class InvalidXML(BasswiesnError):
    code = "INVALID_XML"
    status_code = 502


class CLICommandFailed(BasswiesnError):
    code = "CLI_COMMAND_FAILED"
    status_code = 502


class UnsafeActionBlocked(BasswiesnError):
    code = "UNSAFE_ACTION_BLOCKED"
    status_code = 409


class ProtectionPolicyUnavailable(BasswiesnError):
    code = "PROTECTION_POLICY_UNAVAILABLE"
    status_code = 503

    def __init__(self) -> None:
        super().__init__("Device access blocked: protection policy could not be loaded")


def error_response(error: BasswiesnError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={
            "ok": False,
            "error": {"code": error.code, "message": redact_text(error.message, anonymize_ips=False)},
        },
    )


_STATUS_BY_REJECTION: dict[type[reject.OperationRejected], int] = {
    reject.InvalidInput: 400,
    reject.TargetNotFound: 404,
    reject.StateConflict: 409,
    reject.FeatureRetired: 410,
    reject.PayloadTooLarge: 413,
    reject.InvalidSelection: 422,
    reject.ReadbackUnavailable: 502,
}


def rejection_status(error: reject.OperationRejected) -> int:
    return _STATUS_BY_REJECTION.get(type(error), 500)


def install_rejection_handler(app: FastAPI) -> None:
    @app.exception_handler(reject.OperationRejected)
    async def handle_rejection(request: Request, error: reject.OperationRejected) -> JSONResponse:
        # Keep the existing detail payload. Only constant codes go in headers;
        # selection identifiers and radio messages never belong there.
        status = rejection_status(error)
        if status == 500:
            return error_response(BasswiesnError())
        headers = {"X-BASSWIESN-Error": error.code}
        correlation = request_id_from_scope(request.scope)
        if correlation:
            headers[REQUEST_ID_HEADER] = correlation
        return JSONResponse(status_code=status, content={"detail": error.detail}, headers=headers)


def install_exception_handlers(app: FastAPI) -> None:
    install_rejection_handler(app)

    @app.exception_handler(BasswiesnError)
    async def handle_domain_error(
        _request: Request, error: BasswiesnError
    ) -> JSONResponse:
        write_masterlog("handled_exception", code=error.code, message=error.message)
        return error_response(error)

    @app.exception_handler(httpx.HTTPError)
    async def handle_http_error(
        _request: Request, error: httpx.HTTPError
    ) -> JSONResponse:
        write_masterlog("handled_exception", code=DeviceUnavailable.code, exception_type=type(error).__name__)
        return error_response(DeviceUnavailable(str(error) or "Device is unreachable"))

    @app.exception_handler(ET.ParseError)
    async def handle_xml_error(
        _request: Request, error: ET.ParseError
    ) -> JSONResponse:
        write_masterlog("handled_exception", code=InvalidXML.code, exception_type=type(error).__name__)
        return error_response(InvalidXML(str(error) or "Device returned invalid XML"))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request, error: Exception
    ) -> JSONResponse:
        write_masterlog(
            "unexpected_exception",
            route=getattr(request.scope.get("route"), "path", "<unmatched>"),
            exception_type=type(error).__name__,
            message=str(error),
            request_id=request_id_from_scope(request.scope),
        )
        request_id = request_id_from_scope(request.scope)
        return JSONResponse(
            status_code=500,
            headers={REQUEST_ID_HEADER: request_id} if request_id else None,
            content={
                "ok": False,
                "error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error"},
            },
        )
