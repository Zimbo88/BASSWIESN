"""Allowlisted evidence from the 27.0.6 player/status descriptors."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import NamedTuple
from xml.etree.ElementTree import Element


class RadioReason(NamedTuple):
    number: int
    name: str
    plane: str
    recommendation: str


# ErrorType is *not* an HTTP status table. A typed radio message can carry a
# reason even when HTTP succeeded. No reason grants permission for a retry.
REASONS = (
    RadioReason(1003, "CLIENT_JSON_ERROR", "CONTROL", "Check the format of the client request."),
    RadioReason(1003, "MARGE_UNAUTHORIZED_ERROR", "PROVIDER_CONTROL", "Check the account connection."),
    RadioReason(1004, "SERVER_JSON_ERROR", "CONTROL", "Check the format of the server response."),
    RadioReason(1004, "MARGE_WRONG_PASSWORD_ERROR", "PROVIDER_CONTROL", "Review the account sign-in."),
    RadioReason(1005, "UNKNOWN_SOURCE_ERROR", "PLAYBACK", "Compare the requested source with /sources."),
    RadioReason(1009, "PANDORA_GEO_RESTRICTION_ERROR", "PROVIDER_CONTROL", "Check service availability in your region."),
    RadioReason(1013, "DLNA_NOT_PLAYABLE_ERROR", "UPNP_RENDERER", "Check the selected media and its format."),
    RadioReason(1023, "INVALID_SOURCE_TYPE", "PLAYBACK", "Check the source type against this radio's capabilities."),
    RadioReason(1035, "WIFI_PROFILE_SETUP_FAILED", "NETWORK_SESSION", "Check the selected Wi-Fi profile."),
    RadioReason(1037, "DEVICE_UNABLE_TO_RESPOND_NOT_READY", "CONTROL", "Wait for the radio to become ready and read its status."),
    RadioReason(1041, "SOURCE_DISCONNECTED", "PLAYBACK", "Check the current source and playback state."),
    RadioReason(1042, "ERROR_ACCESSING_VOLUME", "CONTROL", "Check the current volume and mute state before changing either."),
    RadioReason(1604, "STORED_MUSIC_RENDERER_BAD_FORMAT", "UPNP_RENDERER", "Check the file's codec and container."),
    RadioReason(1607, "STORED_MUSIC_SERVER_NO_RESPONSE", "UPNP_RENDERER", "Check if the media server responds."),
    RadioReason(1608, "STORED_MUSIC_SERVER_NOT_FOUND", "UPNP_RENDERER", "Check if the radio can find the media server."),
    RadioReason(1614, "STORED_MUSIC_EMPTY_CONTAINER", "UPNP_RENDERER", "Check the selected folder and its contents."),
    RadioReason(1618, "STORED_MUSIC_RENDERER_NOT_AVAILABLE", "UPNP_RENDERER", "Check the selected playback device."),
    RadioReason(1619, "STORED_MUSIC_SOURCE_NOT_ACTIVATED", "UPNP_RENDERER", "Check whether the library source is active."),
    RadioReason(1620, "STORED_MUSIC_SERVER_IS_INDEXING", "UPNP_RENDERER", "Wait for the library to finish indexing."),
    RadioReason(1642, "STORED_MUSIC_MISSING_ACCOUNT", "UPNP_RENDERER", "Check which library was selected."),
    RadioReason(1644, "STORED_MUSIC_UNKNOWN_ACCOUNT", "UPNP_RENDERER", "Compare the library with the current source list."),
    RadioReason(1652, "STORED_MUSIC_AP_DECODER", "PLAYBACK_DECODER", "Check the file's codec and container."),
    RadioReason(1653, "STORED_MUSIC_AP_UNDERRUN", "PLAYBACK_BUFFER", "Compare media delivery and buffer warnings."),
    RadioReason(3000, "CONTENT_ITEM_SELECT_TO_MULTIROOM_MASTER_FAILED", "MULTIROOM_CONTROL", "Verify the selection on the master radio."),
    RadioReason(3001, "OPERATION_NOT_COMPLETED_NOT_MASTER", "MULTIROOM_CONTROL", "Read the zone to identify the current master."),
    RadioReason(3002, "OPERATION_NOT_COMPLETED_UNSUPPORTED_ACTION", "MULTIROOM_CONTROL", "Check which actions this source supports."),
    RadioReason(3003, "OPERATION_NOT_COMPLETED_NOT_IN_ZONE_MODE", "MULTIROOM_CONTROL", "Check zone membership on each radio."),
    RadioReason(3101, "AUDIO_ERROR_BAD_URL", "PLAYBACK", "Verify the current media address, not just the saved preset label."),
    RadioReason(3102, "AUDIO_ERROR_DECODER", "PLAYBACK", "Check codec and container against the radio model."),
    RadioReason(3103, "AUDIO_ERROR_TIMEOUT", "PLAYBACK", "Compare stream reachability with the last player readback."),
    RadioReason(3104, "AUDIO_ERROR_BAD_MEDIA_PLAYLIST", "PLAYBACK", "Check whether the playlist resolves to a supported stream."),
    RadioReason(3908, "SIRIUSXM_PRESETS_REQUEST_ERROR", "PROVIDER_CONTROL", "Check the provider's presets."),
    RadioReason(3908, "SIRIUSXM_FAVORITES_REQUEST_ERROR", "PROVIDER_CONTROL", "Check the provider's favorites."),
    RadioReason(4501, "BMX_HTTP_ERROR", "PROVIDER_PLAYBACK", "Compare provider status and audio safety timeline. HTTP alone cannot identify the cause."),
    RadioReason(4502, "BMX_JSON_PARSE_ERROR", "PROVIDER_PLAYBACK", "Check the provider response format independently of stream reachability."),
    RadioReason(5030, "NETWORK_ANALYSIS_MARGE_IS_DOWN", "PROVIDER_CONTROL", "Check the account service separately from playback."),
    RadioReason(5040, "NETWORK_ANALYSIS_INTERMITTENT_DNS", "NETWORK_SESSION", "Compare name resolution with connection times."),
    RadioReason(5050, "NETWORK_ANALYSIS_MISSING_UPLINK", "NETWORK_SESSION", "Check the upstream connection."),
    RadioReason(5060, "NETWORK_ANALYSIS_WAITING_FOR_DHCP_SERVER", "NETWORK_SESSION", "Check whether the router assigned an address."),
    RadioReason(5070, "NETWORK_ANALYSIS_NETWORK_BRIDGE_DOWN", "NETWORK_SESSION", "Check the network bridge."),
    RadioReason(5100, "NETWORK_ANALYSIS_NETWORK_CONNECTION_LOST", "NETWORK_SESSION", "Compare link loss and reconnection times."),
    RadioReason(5110, "NETWORK_ANALYSIS_SETUP_NOT_DONE", "NETWORK_SESSION", "Check the radio's setup state."),
    RadioReason(5120, "NETWORK_ANALYSIS_SSID_NOT_IN_RANGE", "NETWORK_SESSION", "Check Wi-Fi coverage and network visibility."),
    RadioReason(5560, "GROUP_BUSY_WITH_PREVIOUS_REQUEST_ERROR", "MULTIROOM_CONTROL", "Wait and read back the current group before another action."),
    RadioReason(5570, "GROUP_MEMBER_MISSING_ERROR", "MULTIROOM_CONTROL", "Compare the group members reported by each radio."),
)
# 1003, 1004 and 3908 have multiple meanings. Never resolve these by
# dictionary insertion order or infer which service a bare number referred to.
_COUNTS = Counter(reason.number for reason in REASONS)
ERRORS = {r.number: r.name for r in REASONS if _COUNTS[r.number] == 1}
_BY_VALUE = {str(r.number): r for r in REASONS if r.number in ERRORS}
_BY_NAME = {r.name: r for r in REASONS}


def reason_code(reason: str | None) -> int | None:
    """Map a /serviceAvailability reason by exact name, never by free text."""
    entry = _BY_NAME.get(reason) if reason else None
    return entry.number if entry else None


def radio_reason(value: str, name: str | None) -> RadioReason | None:
    """Require a matching pair whenever a name was supplied, even if empty."""
    if name is None:
        return _BY_VALUE.get(value)
    entry = _BY_NAME.get(name)
    return entry if entry and value == str(entry.number) else None


STOP_SIGNALS = {
    "inactivityTimeoutExpired": "RADIO_INACTIVITY_EXPIRED",
    "userAccountSuspended": "RADIO_ACCOUNT_SUSPENDED",
}


def blocks_automatic_restart(node: Element) -> bool:
    # Even an ambiguous marker is sufficient reason to withhold a write.
    # Reporting it as a fact requires stronger evidence below.
    return any(node.find(tag) is not None for tag in STOP_SIGNALS)


def stop_signals(node: Element, identity: str) -> tuple[str, ...]:
    """Only explicit empty markers, not strings such as 'false' or a timer setting."""
    if (node.tag != "nowPlaying" or not identity.strip()
            or node.get("deviceID", "").strip().upper() != identity.strip().upper()):
        return ()
    result = []
    for tag, code in STOP_SIGNALS.items():
        matches = node.findall(tag)
        if len(matches) == 1:
            flag = matches[0]
            if not (len(flag) or flag.attrib or (flag.text or "").strip()):
                result.append(code)
    return tuple(result)


def error_fields(node: Element, identity: str) -> Iterator[tuple[str, str | None]]:
    """Only direct error nodes. Callers must resolve both untrusted fields before use."""
    for child in node:
        if child.tag not in ("err", "errorNotification", "errorUpdate"):
            continue
        if child.get("deviceID", identity).strip().upper() != identity.strip().upper():
            raise ValueError("IDENTITY_MISMATCH")
        errors = [child] if child.tag == "err" else child.findall("error")
        if len(errors) != 1:
            continue
        error = errors[0]
        if error.get("deviceID", identity).strip().upper() != identity.strip().upper():
            raise ValueError("IDENTITY_MISMATCH")
        yield error.get("value", ""), error.get("name")


def reported_reasons(node: Element, identity: str) -> tuple[RadioReason, ...]:
    """Only curated operational reasons affect existing health-plane diagnostics."""
    found: dict[RadioReason, None] = {}
    for value, name in error_fields(node, identity):
        reason = radio_reason(value, name)
        if reason is not None:
            found[reason] = None
    return tuple(found)


def reported_errors(node: Element, identity: str) -> tuple[int, ...]:
    """Numeric-only consumers cannot disambiguate aliases."""
    return tuple(r.number for r in reported_reasons(node, identity) if r.number in ERRORS)
