"""One web policy and per-application provider manager for catalog and player."""
from fastapi import Request
from starlette.responses import JSONResponse, Response

from basswiesn.app.core.admin_store import AdminSession
from basswiesn.app.services.providers.contracts import ProviderError, ProviderErrorCode
from basswiesn.app.services.providers.manager import ProviderManager
from basswiesn.app.services.providers.runtime import build_provider_manager


def authorized(request: Request) -> bool:
    settings = getattr(request.app.state, "admin_settings", None)
    return (
        getattr(settings, "admin_auth_mode", "legacy") == "required"
        and isinstance(getattr(request.state, "admin_session", None), AdminSession)
    )


def manager_for(request: Request) -> ProviderManager:
    manager = getattr(request.app.state, "provider_manager", None)
    if not isinstance(manager, ProviderManager):
        manager = build_provider_manager()
        request.app.state.provider_manager = manager
    return manager


def error_response(error: ProviderError) -> Response:
    statuses = {
        ProviderErrorCode.NOT_FOUND: 404, ProviderErrorCode.DISABLED: 409,
        ProviderErrorCode.UNSUPPORTED: 409, ProviderErrorCode.INVALID_REQUEST: 400,
        ProviderErrorCode.UNSAFE_TARGET: 403, ProviderErrorCode.AUTH_REQUIRED: 503,
        ProviderErrorCode.BUSY: 429, ProviderErrorCode.TIMEOUT: 504,
    }
    return JSONResponse({"error": {"code": error.code.value}}, status_code=statuses.get(error.code, 502),
                        headers={"Cache-Control": "no-store"})
