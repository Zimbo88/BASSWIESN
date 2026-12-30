"""Interpret a single saved SoundTouch XML sample without device or storage access."""
from __future__ import annotations

import re
from xml.etree.ElementTree import Element, ParseError

from basswiesn.app.core.xml_safety import parse_xml

MAX_XML_BYTES = 16_384
_INVALID = "INVALID_DIAGNOSTIC_XML"

# WebInterface/PowerManagementResponse.proto and SoundTouchInterface/SystemService.proto.
# These are distinct enums. Never infer one from another or from descriptive text.
_FAULTS = {
    "Precharge", "Failed", "CannotCharge", "TempOutOfRange",
    "VoltageTooHigh", "BatteryCommError", "AudioDisabled",
}
_CRITICAL = {
    "ERROR_NONE", "ERROR_BATTERY_EXTREME_TEMP", "ERROR_BATTERY_PRECHARGE",
    "ERROR_AMP_FAULT", "ERROR_FACTORY_RESET", "ERROR_PRODUCT_UPDATE_REQUIRED",
}
_CONFIG = {"SOUNDTOUCH_CONFIGURED", "SOUNDTOUCH_NOT_CONFIGURED", "SOUNDTOUCH_CONFIGURING"}


def _child(parent: Element, tag: str) -> Element | None:
    children = parent.findall(tag)
    if len(children) > 1:
        raise ValueError(_INVALID)
    return children[0] if children else None


def _field(parent: Element, name: str) -> str:
    """Accept an attribute or scalar child, never a choice between conflicting copies."""
    child = _child(parent, name)
    if child is None:
        return parent.get(name, "").strip()
    if name in parent.attrib or len(child):
        raise ValueError(_INVALID)
    return (child.text or "").strip()


def _percent(value: str) -> int | None:
    if not re.fullmatch(r"[0-9]{1,3}", value):
        return None
    number = int(value)
    return number if number <= 100 else None


def _boolean(value: str) -> bool | None:
    return {"true": True, "false": False, "1": True, "0": False}.get(value.lower())


def _fault_codes(battery: Element) -> list[str]:
    faults = _child(battery, "faults")
    if faults is None:
        return ["FAULTS_MISSING"]
    codes: list[str] = []
    if (faults.text or "").strip() or faults.attrib:
        codes.append("UNKNOWN")
    for node in faults:
        value = (node.text or "").strip()
        if node.tag != "fault" or len(node) or value not in _FAULTS:
            value = "UNKNOWN"
        codes.append(value)
        if (node.tail or "").strip():
            codes.append("UNKNOWN")
    return list(dict.fromkeys(codes)) or ["FAULTS_EMPTY"]


def critical_code(root: Element) -> str:
    if root.tag != "criticalErrorUpdate":
        raise ValueError(_INVALID)
    error = _child(root, "criticalError")
    code = _field(error, "type") if error is not None else ""
    return code if code in _CRITICAL else "UNKNOWN"


def inspect(xml: str) -> dict[str, object]:
    """Only return allowlisted codes and bounded scalar observations, never raw XML."""
    try:
        if not isinstance(xml, str) or len(xml) > MAX_XML_BYTES or len(xml.encode()) > MAX_XML_BYTES:
            raise ValueError
        root = parse_xml(xml)
    except (ParseError, ValueError, LookupError):
        raise ValueError(_INVALID) from None

    values: dict[str, int | bool | None] = {}
    if root.tag in {"powerManagementResponse", "powerManagement"}:
        battery = _child(root, "battery")
        if battery is None:
            raise ValueError(_INVALID)
        kind = "battery"
        codes = _fault_codes(battery)
        values = {
            "percent_charge": _percent(_field(battery, "percentCharge")),
            "running_on_battery": _boolean(_field(battery, "runningOnBattery")),
            "present": _boolean(_field(battery, "present")),
            "capable": _boolean(_field(battery, "capable")),
        }
    elif root.tag == "criticalErrorUpdate":
        kind = "critical"
        codes = [critical_code(root)]
    elif root.tag in {"soundTouchConfigurationStatus", "SoundTouchConfigurationStatus",
                      "soundTouchConfigurationUpdated", "updates"}:
        kind = "configuration"
        if root.tag == "updates":
            update = _child(root, "soundTouchConfigurationUpdated")
            if update is None:
                raise ValueError(_INVALID)
            root = update
        status = (_child(root, "soundTouchConfigurationStatus")
                  if root.tag == "soundTouchConfigurationUpdated" else root)
        code = _field(status, "status") if status is not None else ""
        codes = [code if code in _CONFIG else "UNKNOWN"]
    elif root.tag in {"clockDisplay", "clockConfig"}:
        kind = "clock"
        clock = _child(root, "clockConfig") if root.tag == "clockDisplay" else root
        if clock is None:
            raise ValueError(_INVALID)
        level = _percent(_field(clock, "brightnessLevel"))
        values = {"brightness_level": level, "user_enable": _boolean(_field(clock, "userEnable"))}
        codes = ["UNKNOWN" if level is None else "BRIGHTNESS_ZERO" if level == 0 else "BRIGHTNESS_SET"]
    else:
        raise ValueError(_INVALID)
    return {"source": "saved_xml", "kind": kind, "codes": codes, "values": values}
