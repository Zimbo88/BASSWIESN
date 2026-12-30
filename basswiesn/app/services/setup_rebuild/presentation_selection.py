"""The setup installer owns only display and boot lettering, never battery or WLAN.

An empty list is explicit normal setup for one radio in a mixed job. Missing
device IDs are never shorthand for enabling (or skipping) a component.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

Components = tuple[str, ...]
BOTH: Components = ("display", "bootlogo")
FLAGS = {BOTH: "11", ("display",): "10", ("bootlogo",): "01"}
KEY = "presentation_by_device"


def components(raw: object, *, allow_empty: bool = False) -> Components:
    if not isinstance(raw, list) or not all(isinstance(item, str) and item in BOTH for item in raw):
        raise ValueError("PRESENTATION_COMPONENT_INVALID")
    result = tuple(item for item in BOTH if item in raw)
    if len(result) != len(raw) or (not result and not allow_empty):
        raise ValueError("PRESENTATION_SELECTION_INVALID")
    return result


def validated_selection(
    options: Mapping[str, Any], ids: Sequence[str],
) -> dict[str, list[str]] | None:
    # Never turn a misspelled per-device opt-out into the legacy full install.
    allowed = {KEY, "presentation_mode", "presentation_acknowledged"}
    if any(key.startswith("presentation_") and key not in allowed for key in options):
        raise ValueError("PRESENTATION_UNKNOWN_OPTION")
    if KEY not in options:
        # Backwards compatibility: an explicit old 'patched' job meant both.
        # No mode at all remains normal setup, not an installer opt-in.
        return None
    raw = options[KEY]
    if options.get("presentation_mode") != "patched" or not isinstance(raw, dict) or set(raw) != set(ids):
        raise ValueError("PRESENTATION_TARGETS_MISMATCH")
    result = {key: list(components(raw[key], allow_empty=True)) for key in ids}
    if not any(result.values()):
        raise ValueError("PRESENTATION_EMPTY_SELECTION_USE_NORMAL")
    return result


def requested(options: Mapping[str, Any], identity: str) -> Components:
    if KEY in options:
        return components(options[KEY][identity], allow_empty=True)
    return BOTH if options.get("presentation_mode") == "patched" else ()
