"""Configuration audit for AirPlay timing; no sockets, receivers or radios."""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from basswiesn.app.services.airplay_bridge.audio import PCMFormat, PCMRelay
from basswiesn.app.services.airplay_bridge.control_owner import AudioControl
from basswiesn.app.services.airplay_bridge.group_controller import (
    GroupController,
    MIN_VOLUME_READBACK_INTERVAL,
    OUTPUT_READBACK_INTERVAL,
)
from basswiesn.app.services.airplay_bridge.latency_budget import (
    LEGACY_HTTP_TIMING_TERMS,
    TimingKind,
    configured_poll_envelope_ms,
    latency_budget_snapshot,
)
from basswiesn.app.services.playback_safety_gate import (
    PROVIDER_POLL_SECONDS,
    PROVIDER_WAIT_SECONDS,
)
from basswiesn.app.services.station_playback import (
    SOURCE_ACK_PHASE_TIMEOUT_SECONDS,
    STATION_READBACK_ATTEMPTS,
    STATION_READBACK_INTERVAL_SECONDS,
)


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[1]


def _literal_constant(path: Path, name: str) -> object:
    tree = ast.parse(path.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"missing {name} in {path}")


def _terms() -> dict[str, tuple[int, TimingKind]]:
    return {term.key: (term.milliseconds, term.kind) for term in LEGACY_HTTP_TIMING_TERMS}


def test_budget_matches_runtime_configuration() -> None:
    terms = _terms()
    receiver = ROOT / "modules/airplay-bridge/receiver_probe.py"
    output = ROOT / "modules/airplay-bridge/radio_output.py"

    assert terms["receiver_event_coalescing"] == (
        round(_literal_constant(receiver, "OWNER_EVENT_INTERVAL_SECONDS") * 1000),
        TimingKind.SCHEDULER,
    )
    assert terms["output_control_poll"] == (
        round(_literal_constant(output, "CONTROL_POLL_SECONDS") * 1000),
        TimingKind.SCHEDULER,
    )
    assert terms["controller_observation_poll"][0] == round(
        inspect.signature(GroupController).parameters["interval"].default * 1000
    )
    assert terms["volume_readback_cooldown"][0] == round(MIN_VOLUME_READBACK_INTERVAL * 1000)
    assert terms["volume_output_audit"][0] == round(OUTPUT_READBACK_INTERVAL * 1000)
    assert terms["control_ack_failure"][0] == round(
        inspect.signature(AudioControl).parameters["timeout"].default * 1000
    )
    assert terms["provider_gate_poll"][0] == round(PROVIDER_POLL_SECONDS * 1000)
    assert terms["provider_gate_failure"][0] == round(PROVIDER_WAIT_SECONDS * 1000)
    assert terms["station_readback_poll"][0] == round(STATION_READBACK_INTERVAL_SECONDS * 1000)
    assert terms["firmware_source_ack_phase"][0] == round(
        SOURCE_ACK_PHASE_TIMEOUT_SECONDS * 1000
    )
    assert terms["station_readback_failure"][0] == round(
        STATION_READBACK_ATTEMPTS * STATION_READBACK_INTERVAL_SECONDS * 1000
    )

    pcm = PCMRelay()
    assert terms["pcm_frame"][0] == 20
    assert pcm.available_bytes // PCMFormat().frame_bytes * terms["pcm_frame"][0] == (
        terms["pcm_queue_capacity"][0]
    )


def test_scheduler_envelopes_exclude_buffers_audits_and_failure_timeouts() -> None:
    assert configured_poll_envelope_ms("native_pause_resume") == 25
    assert configured_poll_envelope_ms("owner_hold_release") == 50
    assert configured_poll_envelope_ms("volume") == 1050
    excluded = {TimingKind.CAPACITY, TimingKind.FAILURE, TimingKind.PERIODIC}
    included = {term.key for term in LEGACY_HTTP_TIMING_TERMS if term.kind not in excluded}
    # Frame pacing is not an owner/control scheduling wait either.
    included.remove("pcm_frame")
    assert "pcm_queue_capacity" not in included
    assert "master_start_failure" not in included
    assert "volume_output_audit" not in included
    with pytest.raises(ValueError):
        configured_poll_envelope_ms("startup")


def test_snapshot_does_not_claim_acoustic_or_fixed_5150ms_latency() -> None:
    snapshot = latency_budget_snapshot()
    assert snapshot["acoustic_latency"] == "NOT_ESTABLISHED"
    assert "radio_player_buffer" in snapshot["not_included"]
    assert all(
        term["milliseconds"] != 5150 or term["kind"] != "SCHEDULER_BOUND"
        for term in snapshot["configured_terms"]
    )
    assert snapshot["configured_poll_envelopes_ms"] == {
        "native_pause_resume": 25,
        "owner_hold_release": 50,
        "volume_before_radio_io": 1050,
    }
