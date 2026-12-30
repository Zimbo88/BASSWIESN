"""Synthetic, cached-only evidence. No network or device adapters."""
from datetime import UTC, datetime, timedelta
import json

import pytest

from basswiesn.app.services.playback_connectivity import (
    CachedObservations, assess_connectivity, endpoint_hints, runtime_playback_at,
)
from basswiesn.app.models import Device


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _at(seconds: float) -> str:
    return (NOW + timedelta(seconds=seconds)).isoformat()


def _cache() -> CachedObservations:
    return {
        "captured_at": NOW.isoformat(),
        "device": {"identity_verified": True, "cached_reachable": True, "observed_at": _at(-5)},
        "playback": {"source": "LOCAL_INTERNET_RADIO", "status": "PLAYING", "observed_at": _at(-60)},
        "health": {"state": "STALLED", "stream_alive": False, "source_valid": True, "observed_at": _at(-10)},
        "providers": [{"source": "LOCAL_INTERNET_RADIO", "state": "HEALTHY", "observed_at": _at(-20)}],
        "reporting": [],
    }


def test_stream_and_provider_hints_require_reachable_verified_target() -> None:
    cache = _cache()
    assert assess_connectivity(cache, [])[0] == {
        "focus": "STREAM_ONLY", "control": "REACHABLE", "address": "UNKNOWN",
        "identity": "VERIFIED", "channel_change": "NOT_ESTABLISHED", "inbound_after_failure": False,
    }
    cache["providers"] = [dict(cache["providers"][0], state="SERVICE_UNAVAILABLE")]
    assert assess_connectivity(cache, [])[0]["focus"] == "PROVIDER_UNAVAILABLE"
    cache["device"] = dict(cache["device"], identity_verified=False)
    assert assess_connectivity(cache, [])[0]["focus"] == "IDENTITY_UNCONFIRMED"
    cache["device"] = dict(cache["device"], cached_reachable=False)
    assert assess_connectivity(cache, [])[0]["focus"] == "CONTROL_FAILED"


def test_provider_source_mismatch_ambiguity_and_incomplete_window_are_not_diagnoses() -> None:
    cache = _cache()
    healthy = cache["providers"][0]
    down = dict(healthy, state="SERVICE_UNAVAILABLE")
    other = dict(down, source="DIFFERENT")
    for providers in ([], [other], [healthy, down], [down] + [other] * 29,
                      [dict(down, observed_at=_at(-601))], [dict(healthy, state="DEGRADED")]):
        cache["providers"] = providers
        assert assess_connectivity(cache, [])[0]["focus"] == "UNKNOWN"


def test_missing_stream_evidence_and_user_stop_are_not_stream_failures() -> None:
    cache = _cache()
    health = cache["health"]
    assert health
    for observation in (None, dict(health, source_valid=False), dict(health, stream_alive=None),
                        dict(health, observed_at=_at(-61)),
                        dict(health, observed_at=_at(0.1)), dict(health, state="STOPPED")):
        cache["health"] = observation
        assert assess_connectivity(cache, [])[0]["focus"] == "UNKNOWN"
    cache["health"] = health
    playback = cache["playback"]
    assert playback
    for state in ("STANDBY", "STOP_STATE", "PAUSED", "UNKNOWN"):
        cache["playback"] = dict(playback, status=state)
        assert assess_connectivity(cache, [])[0]["focus"] == "UNKNOWN"


@pytest.mark.parametrize(("offset", "expected"), [(-600, "REACHABLE"), (-600.01, "STALE"), (0.01, "UNKNOWN")])
def test_control_age_is_not_rounded_into_freshness(offset: float, expected: str) -> None:
    cache = _cache()
    cache["device"] = dict(cache["device"], observed_at=_at(offset))
    result, _ = assess_connectivity(cache, [])
    assert result["control"] == expected
    if expected != "REACHABLE":
        assert result["focus"] == "UNKNOWN"
    cache["device"] = dict(cache["device"], failure_since_seen=True)
    assert assess_connectivity(cache, [])[0]["focus"] == "UNKNOWN"


def test_ingress_needs_an_attributed_receipt_strictly_after_failure_not_a_success_stamp() -> None:
    cache = _cache()
    cache["device"] = dict(cache["device"], cached_reachable=False)
    cache["reporting"] = [{"last_success_at": _at(-2), "observed_at": _at(-1), "state": "SUCCESS",
                           "report_url": "https://example.invalid/bmx/orion/reporting"}]
    receipt = {"domain": "REPORTING", "code": "REPORT_OK", "at": _at(-1)}
    for events in ([], [dict(receipt, at=_at(-5))], [dict(receipt, at=_at(0.01))],
                   [dict(receipt, code="UNATTRIBUTED_REPORT_OK")], [dict(receipt, domain="PLAYBACK")],
                   [dict(receipt, code="REPORT_SUCCESS")], [dict(receipt, code="REPORT_RECOVERED")]):
        result, success = assess_connectivity(cache, events)
        assert not result["inbound_after_failure"]
        assert success and success.isoformat() == _at(-2)
    cache["reporting"] = []
    result, success = assess_connectivity(cache, [receipt])
    assert result["inbound_after_failure"] and success is None
    assert result["control"] == "FAILED" and result["channel_change"] == "NOT_ESTABLISHED"
    cache["device"] = dict(cache["device"], observed_at=_at(-601))
    assert not assess_connectivity(cache, [receipt])[0]["inbound_after_failure"]


def test_changed_address_requires_a_fresh_verified_receipt_bound_to_current_endpoint() -> None:
    device = Device(device_id="private-id", name="private-name", ip_address="192.0.2.2",
                    identity_verified=True, last_seen=NOW, discovery_method="ssdp_rediscovery")
    receipt = {"last_rediscovery_at": _at(-30), "rediscovery_status": "ip_changed",
               "rediscovered_from_ip": "192.0.2.1", "rediscovered_to_ip": device.ip_address}
    for rejected in (None, {}, dict(receipt, rediscovery_status="not_found"),
                     dict(receipt, rediscovered_from_ip=device.ip_address),
                     dict(receipt, rediscovered_from_ip="private-name"),
                     dict(receipt, rediscovered_to_ip="192.0.2.3"),
                     dict(receipt, last_rediscovery_at=_at(-601)), dict(receipt, last_rediscovery_at=_at(1))):
        assert not endpoint_hints(device, rejected, NOW, NOW)["address_changed"]
    assert not endpoint_hints(device, receipt, NOW - timedelta(seconds=31), NOW)["address_changed"]
    hints = endpoint_hints(device, receipt, NOW, NOW)
    assert hints == {"identity_verified": True, "address_changed": True, "failure_since_seen": False}
    cache = _cache()
    cache["device"] = {**cache["device"], **hints}
    result, _ = assess_connectivity(cache, [])
    assert result["address"] == "CHANGED"
    assert "private" not in json.dumps(result) and "192.0.2" not in json.dumps(result)
    device.identity_verified = False
    assert not endpoint_hints(device, receipt, NOW, NOW)["address_changed"]


def test_rediscovery_does_not_refresh_a_previous_playback_observation() -> None:
    keepalive = {"last_heartbeat_at": _at(-700), "last_source": "RADIO", "playing": True,
                 "last_rediscovery_at": _at(-1), "rediscovery_status": "ip_changed"}
    payload = {"playback_state": "PLAYING", "current_source": "RADIO", "playback_keepalive": keepalive}
    assert runtime_playback_at(payload, NOW, NOW) == NOW - timedelta(seconds=700)
    for rejected in (dict(payload, playback_pending=True), dict(payload, current_source="OTHER"),
                     dict(payload, playback_state="STOPPED"), dict(payload, playback_keepalive=None),
                     dict(payload, playback_keepalive=dict(keepalive, consecutive_failures=1))):
        assert runtime_playback_at(rejected, NOW, NOW) is None
