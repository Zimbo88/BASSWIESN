"""Private LAB observations: ASGI requests, isolated SQLite, no sockets."""

import asyncio
from datetime import UTC, datetime, timedelta
import json

import pytest

from basswiesn.app.core.device_ingress import MAX_TARGET, SharedIngressBudget
from basswiesn.app.models import DeviceActionJournal
from basswiesn.app.services.radio_problems import problem_history
from basswiesn.app.services.airplay_bridge import timed_lab_station
from basswiesn.app.services.airplay_bridge.pilot_provider import PilotProvider
from basswiesn.app.services.airplay_bridge.timed_lab_source import _failure_summary
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.orion import ORION_STATION_PATH
from basswiesn.app.services.station_playback import StationPlaybackError, _timed_conflict
from test_airplay_timed_lab_app_500 import _during_final_unmute, rig, trial
from test_airplay_timed_lab_station_500 import _arm, _client, _progress, provider, target
from test_maintenance_reboot_safety import now, volume

pytestmark = pytest.mark.integration

_FIELDS = {
    "requests", "http_200", "http_403", "http_429", "http_503", "http_other", "http_no_status",
    "http_total_ms", "http_max_ms", "gate_started", "gate_verified", "gate_timeout",
    "gate_failed", "gate_cancelled", "gate_total_ms", "gate_max_ms",
}


def test_private_orion_http_separates_scope_denial_timeout_and_success(provider):
    async def run():
        async with _client(provider) as http, _client(provider, "10.77.0.44") as stranger, _progress():
            assert (await stranger.get(provider.location)).status_code == 403
            assert (await http.get("/not-a-station")).status_code == 403
            assert (await http.get(provider.now_path, headers={"Host": "invalid"})).status_code == 403
            assert not any(provider.orion.snapshot().values())
            wrong = await http.get(ORION_STATION_PATH, params={"data": "private-song-or-token"})
            assert wrong.status_code == 403
            assert (await http.get(provider.location)).status_code == 503
            _arm(provider)
            assert (await http.get(provider.location)).status_code == 200

    asyncio.run(run())
    stats = provider.orion.snapshot()
    assert set(stats) == _FIELDS and all(type(value) is int for value in stats.values())
    assert stats["requests"] == 3
    assert stats["http_403"] == stats["http_503"] == stats["http_200"] == 1
    assert stats["gate_started"] == 2 and stats["gate_verified"] == stats["gate_timeout"] == 1
    assert stats["http_total_ms"] >= stats["gate_total_ms"] >= stats["gate_max_ms"] > 0
    assert stats["http_max_ms"] >= stats["gate_max_ms"]
    assert not stats["http_no_status"] and not stats["gate_failed"]


def test_ingress_rejections_are_not_private_gate_failures(provider, monkeypatch):
    async def exhausted(self, peer):
        return None

    monkeypatch.setattr(SharedIngressBudget, "acquire", exhausted)

    async def run():
        async with _client(provider) as http, _progress():
            assert (await http.get(provider.location)).status_code == 429
            assert (await http.get(provider.location + "a" * MAX_TARGET)).status_code == 413

    asyncio.run(run())
    stats = provider.orion.snapshot()
    assert set(stats) == _FIELDS
    assert stats["requests"] == 2 and stats["http_429"] == stats["http_other"] == 1
    assert not stats["gate_started"] and not stats["gate_failed"]


@pytest.mark.parametrize("error", [asyncio.CancelledError, ValueError])
def test_private_orion_gate_does_not_swallow_cancellation_or_publish_errors(provider, monkeypatch, error):
    async def fail(*args):
        raise error("do-not-publish-this")

    monkeypatch.setattr(PilotProvider, "_await_gate", fail)
    ticks = iter([1, 2_000_001, 12_000_001, 20_000_001])
    monkeypatch.setattr(timed_lab_station, "monotonic_ns", lambda: next(ticks))

    async def run():
        async with _client(provider) as http, _progress():
            if error is asyncio.CancelledError:
                with pytest.raises(asyncio.CancelledError):
                    await http.get(provider.location)
            else:
                assert (await http.get(provider.location)).status_code == 503

    asyncio.run(run())
    stats = provider.orion.snapshot()
    assert stats["gate_started"] == 1 and not stats["gate_verified"]
    assert stats["gate_cancelled"] == stats["http_no_status"] == int(error is asyncio.CancelledError)
    assert stats["gate_failed"] == stats["http_503"] == int(error is ValueError)
    assert stats["http_total_ms"] == stats["http_max_ms"] == 20
    assert stats["gate_total_ms"] == stats["gate_max_ms"] == 10
    assert "do-not-publish-this" not in json.dumps(stats)


def test_failed_radio_readback_keeps_private_orion_evidence_in_final_receipt(trial, rig, monkeypatch):
    make, sidecar, config = trial

    async def invalidate():
        rig.raw["/now_playing"] = now("INVALID_SOURCE", "INVALID_SOURCE", "")

    _during_final_unmute(rig, sidecar, invalidate, monkeypatch)
    receipt = asyncio.run(make(current=True).run())
    assert receipt["status"] in {"FAILED", "MANUAL_REQUIRED"}
    assert "release" not in sidecar.events
    saved = json.loads(config.receipt_path.read_text())
    stats, = saved["orion"]
    assert set(stats) == _FIELDS and all(type(value) is int for value in stats.values())
    assert stats["requests"] == stats["http_200"] == stats["gate_verified"] == 1
    assert stats["gate_started"] == 1 and not stats["gate_failed"]


@pytest.mark.parametrize("phase,source_class,reply", [
    ("NORMALIZATION", "INVALID_SOURCE", now("INVALID_SOURCE", "INVALID_SOURCE", "")),
    ("NORMALIZATION", "OTHER_SOURCE", now("PRIVATE_NAME", "PLAY_STATE", "private-location")),
    ("NORMALIZATION", "INCOMPLETE_ITEM", now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "")),
    ("NORMALIZATION", "ITEM_CONFLICT", now("LOCAL_INTERNET_RADIO", "PLAY_STATE", "private-location")),
    ("CORRECTION", "OTHER_SOURCE", now("PRIVATE_NAME", "PLAY_STATE", "private-location")),
    ("SELECTION_POLL", "STANDBY", now()),
], ids=["invalid", "foreign", "incomplete", "other-location", "during-correction", "during-poll"])
def test_timed_source_mismatch_receipt_locates_failure_without_replaying_select(
    trial, rig, phase, source_class, reply,
):
    make, sidecar, config = trial
    rig.raw["/volume"] = volume(5)

    def after_write():
        path = rig.posts[-1][0]
        if path == "/select":
            if phase == "NORMALIZATION":
                rig.raw["/now_playing"] = reply
            elif phase == "CORRECTION":
                rig.raw["/volume"] = volume(17, "true")
            else:
                # The initial sparse observation can progress to PLAY_STATE
                # but is not sufficient to release the held provider.
                rig.raw["/now_playing"] = '<nowPlaying source="LOCAL_INTERNET_RADIO"/>'
        elif path == "/volume" and phase == "CORRECTION":
            rig.raw["/now_playing"] = reply

    def after_read(path):
        if (phase == "SELECTION_POLL" and path == "/presets"
                and rig.posts and rig.posts[-1][0] == "/select"):
            rig.raw["/now_playing"] = reply

    rig.after_write, rig.after_read = after_write, after_read
    asyncio.run(make(current=True).run())
    serialized = config.receipt_path.read_text()
    receipt = json.loads(serialized)
    target, = receipt["targets"]
    assert receipt["status"] in {"FAILED", "MANUAL_REQUIRED"}
    assert target["trial_stage"] == "PREPARING_RADIO"
    assert target["source_failure"] == {
        "error_type": "StationPlaybackError", "error_code": "STATION_READBACK_MISMATCH",
        "changed_fields": ["source"], "readback_phase": phase, "source_class": source_class,
        **({"item_conflict": "OTHER_LOCATION", "item_state": "PLAY_STATE"} if source_class == "ITEM_CONFLICT" else {}),
    }
    assert not target["timed_output_released"] and "release" not in sidecar.events
    assert sum(path == "/select" for path, _ in rig.posts) == 1
    assert "private-location" not in serialized and "PRIVATE_NAME" not in serialized
    # A successful rollback has no reconciliation entry. The original
    # station record must suffice, without showing two cards on failure.
    history = problem_history(rig.db, datetime.now(UTC) - timedelta(days=1))
    problem, = [item for item in history.items if item.code == "AIRPLAY_SOURCE_MISMATCH"]
    assert problem.airplay_readback.model_dump() == {"phase": phase, "source": source_class}
    entry = rig.db.query(DeviceActionJournal).filter_by(
        action="station_playback", trigger="explicit_airplay_test", phase="DIVERGED",
    ).one()
    assert json.loads(entry.readback) == {"readback_phase": phase, "source_class": source_class}


@pytest.mark.parametrize("location,account,expected", [
    ("station%3D", "other", "ACCOUNT"), ("station%3D", "", "ROOT_ATTRIBUTES"),
    ("station", "", "LOCATION_PREFIX"), ("station=", "", "LOCATION_ENCODING"),
    ("other", "", "OTHER_LOCATION"),
])
def test_timed_conflict_is_diagnostic_only(location, account, expected):
    observed = Selection("LOCAL_INTERNET_RADIO", account, location)
    desired = Selection("LOCAL_INTERNET_RADIO", "", "station%3D")
    assert _timed_conflict(observed, desired) == expected
    result = _failure_summary(StationPlaybackError({
        "code": "STATION_READBACK_MISMATCH", "changed_fields": ["source"],
        "readback_phase": "CORRECTION", "source_class": "ITEM_CONFLICT", "item_conflict": location,
    }))
    assert "item_conflict" not in result


@pytest.mark.parametrize("phase,source", [
    ("private-phase", "ITEM_CONFLICT"), ("NORMALIZATION", "private-source"),
    (["NORMALIZATION"], "ITEM_CONFLICT"), ("NORMALIZATION", {"source": "ITEM_CONFLICT"}),
])
def test_timed_failure_receipt_requires_both_known_categories(phase, source):
    detail = {"code": "STATION_READBACK_MISMATCH", "changed_fields": ["source"],
              "readback_phase": phase, "source_class": source}
    summary = _failure_summary(StationPlaybackError(detail))
    assert "readback_phase" not in summary and "source_class" not in summary


@pytest.mark.parametrize("code,fields", [
    ("STATION_PRE_DISPATCH_STATE_CHANGED", ["source"]), ("STATION_READBACK_MISMATCH", ["volume"]),
])
def test_unrelated_errors_do_not_inherit_source_categories(code, fields):
    detail = {"code": code, "changed_fields": fields, "readback_phase": "CORRECTION", "source_class": "STANDBY"}
    summary = _failure_summary(StationPlaybackError(detail))
    assert summary == {"error_type": "StationPlaybackError", "error_code": code, "changed_fields": fields}
