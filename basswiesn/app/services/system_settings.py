"""Validate a partial settings update before touching persistence or hardware."""
import ipaddress
import re
from collections.abc import Mapping

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.core.rejections import InvalidInput
from basswiesn.app.services.catalogs import DISPLAY_METADATA_MODES, STOCKHOLM_LANGUAGES, TIME_ZONES

WEB_LANGUAGES = [
    {"code": "ko", "label": "한국어"}, {"code": "th", "label": "ไทย"}, {"code": "zh-Hant", "label": "繁體中文"},
    {"code": "de", "label": "Deutsch"}, {"code": "en", "label": "English"}, {"code": "fr", "label": "Français"}, {"code": "es", "label": "Español"}, {"code": "it", "label": "Italiano"}, {"code": "pt", "label": "Português"}, {"code": "nl", "label": "Nederlands"}, {"code": "da", "label": "Dansk"}, {"code": "sv", "label": "Svenska"}, {"code": "no", "label": "Norsk"}, {"code": "fi", "label": "Suomi"}, {"code": "pl", "label": "Polski"}, {"code": "cs", "label": "Čeština"}, {"code": "sk", "label": "Slovenčina"}, {"code": "hu", "label": "Magyar"}, {"code": "ro", "label": "Română"}, {"code": "bg", "label": "Български"}, {"code": "hr", "label": "Hrvatski"}, {"code": "sl", "label": "Slovenščina"}, {"code": "el", "label": "Ελληνικά"}, {"code": "tr", "label": "Türkçe"}, {"code": "ru", "label": "Русский"}, {"code": "uk", "label": "Українська"}, {"code": "ja", "label": "日本語"}, {"code": "zh", "label": "中文"},
]
WEB_LANGUAGE_CODES = {item["code"] for item in WEB_LANGUAGES}


def normalize_web_language(locale: str) -> str | None:
    """Normalize UI locales only; firmware language codes remain unchanged."""
    code = locale.strip().lower().split(".", 1)[0].split("@", 1)[0].replace("_", "-")
    if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", code):
        return None
    parts = code.split("-")
    if parts[0] == "zh":
        # An explicit script wins over the regional default.
        code = "zh-Hant" if "hant" in parts or ("hans" not in parts and any(p in {"tw", "hk", "mo"} for p in parts)) else "zh"
    else:
        code = "no" if parts[0] == "nb" else parts[0]
    return code if code in WEB_LANGUAGE_CODES else None


_SWITCHES = (
    "first_run_warning_required", "show_startup_warning", "guided_hints",
    "ip_write_guard", "update_check_enabled", "support_latest_firmware_only",
)
_ALLOWED = {
    *_SWITCHES, "lan_host", "web_language", "default_timezone", "device_language_default",
    "display_metadata_mode", "lab_mode", "ui_mode", "safe_startup_volume", "ip_write_allowed_ips",
    "protected_device_ips", "protected_device_ids", "latest_supported_firmware_family",
    "update_channel", "update_manifest_url", "update_repo_url", "offline_mode",
    "offline_allowed_stream_hosts",
}


def _switch_value(key: str, value: str) -> str:
    # Unknown values must never disable the IP write guard.
    normalized = value.strip().lower()
    if normalized in {"true", "on", "1", "yes"}:
        return "true"
    if normalized in {"false", "off", "0", "no"}:
        return "false"
    raise InvalidInput(f"invalid {key} switch")


def _tokens(raw: str) -> list[str]:
    return [item for item in re.split(r"[\s,;]+", raw.strip()) if item]


def _ip_list(raw: str, *, protected: bool) -> str:
    try:
        addresses = [str(ipaddress.ip_address(item)) for item in _tokens(raw)]
    except ValueError as exc:
        label = "protected" if protected else "allowed"
        raise InvalidInput(f"{label} IPs must contain valid IPv4/IPv6 addresses") from exc
    return ",".join(sorted(set(addresses)) if protected else addresses)


def _lan_host(values: dict[str, str]) -> None:
    if "lan_host" in values:
        host = values["lan_host"].strip()
        if host:
            try:
                ip = ipaddress.ip_address(host)
            except ValueError as exc:
                raise InvalidInput("BASSWIESN host must be a LAN IPv4 address") from exc
            if not is_safe_radio_host(str(ip)):
                raise InvalidInput("BASSWIESN host must be a reachable LAN IPv4 address, not localhost or Docker")
        values["lan_host"] = host


def _network(values: dict[str, str]) -> None:
    _lan_host(values)
    for key in ("ip_write_allowed_ips", "protected_device_ips"):
        if key in values:
            values[key] = _ip_list(values[key], protected=key == "protected_device_ips")
    if "protected_device_ids" in values:
        ids = {item.upper() for item in _tokens(values["protected_device_ids"])}
        if not all(re.fullmatch(r"[A-Z0-9_.:-]{4,128}", item) for item in ids):
            raise InvalidInput("protected device IDs contain unsupported characters")
        values["protected_device_ids"] = ",".join(sorted(ids))
    if "offline_allowed_stream_hosts" in values:
        hosts = _tokens(values["offline_allowed_stream_hosts"])
        if not all(re.fullmatch(r"[A-Za-z0-9_.-]{1,253}", item) for item in hosts):
            raise InvalidInput("offline allowed stream hosts must be hostnames")
        values["offline_allowed_stream_hosts"] = ",".join(sorted({item.lower() for item in hosts}))


def _locales(values: dict[str, str]) -> None:
    if "web_language" in values:
        language = normalize_web_language(values["web_language"])
        if not language:
            raise InvalidInput("unsupported web language")
        values["web_language"] = language
    if values.get("default_timezone") and values["default_timezone"] not in TIME_ZONES:
        raise InvalidInput("unsupported timezone")
    if values.get("device_language_default") and values["device_language_default"] not in {item["code"] for item in STOCKHOLM_LANGUAGES}:
        raise InvalidInput("unsupported device language")


def _preferences(values: dict[str, str]) -> None:
    _locales(values)
    if "ui_mode" in values and values["ui_mode"] not in {"easy", "standard", "lab"}:
        raise InvalidInput("ui_mode must be easy, standard or lab")
    if "ui_mode" in values:
        values["lab_mode"] = "true" if values["ui_mode"] == "lab" else "false"
    elif "lab_mode" in values:
        # A deliberate toggle from a legacy client also selects the UI mode.
        values["lab_mode"] = _switch_value("lab_mode", values["lab_mode"])
        values["ui_mode"] = "lab" if values["lab_mode"] == "true" else "standard"
    if values.get("display_metadata_mode") and values["display_metadata_mode"] not in {item["key"] for item in DISPLAY_METADATA_MODES}:
        raise InvalidInput("unsupported display metadata mode")
    if values.get("update_channel") and values["update_channel"] not in {"manual", "stable", "beta"}:
        raise InvalidInput("update channel must be manual, stable or beta")
    if values.get("offline_mode") and values["offline_mode"] not in {"off", "auto", "strict"}:
        raise InvalidInput("offline mode must be off, auto or strict")


def validated_settings(payload: Mapping[str, object]) -> dict[str, str]:
    values = {key: str(payload[key]) for key in _ALLOWED if key in payload}
    _preferences(values)
    _network(values)
    if "safe_startup_volume" in values:
        level = values["safe_startup_volume"].strip()
        if not re.fullmatch(r"[0-9]{1,3}", level) or int(level) > 100:
            raise InvalidInput("safe startup volume must be 0..100")
        values["safe_startup_volume"] = str(int(level))
    for key in _SWITCHES:
        if key in values:
            values[key] = _switch_value(key, values[key])
    return values
