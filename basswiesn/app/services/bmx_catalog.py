"""Shared BMX wire descriptors. Building a preview is not a device callback."""
from typing import Any

from basswiesn.app.config import get_settings
from basswiesn.app.services.provider_registry import provider_rows


def _icons(base: str) -> dict[str, str]:
    return {
        "largeSvg": f"{base}/static/bmx-icons/orion/monochrome.svg",
        "monochromePng": f"{base}/static/bmx-icons/orion/monochrome_v2.png",
        "monochromeSvg": f"{base}/static/bmx-icons/orion/monochrome.svg",
        "smallSvg": f"{base}/static/bmx-icons/orion/monochrome.svg",
    }


def _bmx_service_descriptor(service: dict[str, Any], base: str, icons: dict[str, str]) -> dict[str, object]:
    """Build one Bose-compatible descriptor from local provider metadata.

    The links are intentionally service-specific.  In particular, Orion is a
    playback adapter and does not advertise TuneIn-style navigation.  Older
    BASSWIESN builds advertised ``/v1/navigate`` for every adapter; some
    firmware then cached the catch-all response as an unavailable source and
    returned UNKNOWN_SOURCE_ERROR on the next ``/select``.
    """

    adapter = str(service.get("adapter") or "")
    links: dict[str, dict[str, str]] = {"self": {"href": "/"}}
    if adapter == "orion":
        links["bmx_token"] = {"href": "/token"}
    elif adapter:
        links["bmx_navigate"] = {"href": "/v1/navigate"}
        links["bmx_token"] = {"href": "/v1/token"}
    return {
        "_links": links,
        "askAdapter": False,
        "id": {"name": service["name"], "value": service["provider_id"]},
        "baseUrl": f"{base}/core02/svc-bmx-adapter-orion/prod/orion" if adapter == "orion" else f"{base}/bmx/{adapter}",
        "assets": {
            "color": "#000000",
            "name": service["name"].replace("_", " ").title(),
            "description": "BASSWIESN local service.",
            "icons": icons,
        },
        "authenticationModel": {
            "anonymousAccount": {
                "enabled": service["auth_model"] == "anonymous",
                "autoCreate": service["auth_model"] == "anonymous",
            }
        },
        "streamTypes": service["stream_types"],
    }


def bmx_registry_payload() -> dict[str, object]:
    """Build the same catalog for the UI without recording a device callback."""
    base = get_settings().local_base_url
    icons = _icons(base)
    registry_services = []
    for service in provider_rows():
        if not service["visible"] or not service["adapter"]:
            continue
        registry_services.append(_bmx_service_descriptor(service, base, icons))
    return {
        "_links": {"bmx_services_availability": {"href": "../servicesAvailability"}},
        "askAgainAfter": 60000,
        "bmx_services": registry_services,
    }


def orion_descriptor() -> dict[str, object]:
    base = get_settings().local_base_url.rstrip("/")
    service = next(item for item in provider_rows() if item["name"] == "LOCAL_INTERNET_RADIO")
    return _bmx_service_descriptor(service, base, _icons(base))
