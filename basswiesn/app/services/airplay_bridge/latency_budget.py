"""Inspectable timing budget for the legacy AirPlay HTTP/MP3 pilot.

This module is descriptive and side-effect free.  It starts no receiver,
listener or device transport.  The values mirror the configured scheduler,
buffer and failure limits in the existing pilot; they are deliberately kept
separate because a timeout or buffer capacity is not an acoustic delay.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum


class TimingKind(StrEnum):
    """How a configured duration may be interpreted."""

    SCHEDULER = "SCHEDULER_BOUND"
    RATE_LIMIT = "RATE_LIMIT"
    FRAME = "FRAME_PERIOD"
    CAPACITY = "BUFFER_CAPACITY"
    FAILURE = "FAILURE_TIMEOUT"
    PERIODIC = "PERIODIC_AUDIT"


@dataclass(frozen=True)
class TimingTerm:
    key: str
    milliseconds: int
    kind: TimingKind
    source: str
    note: str

    def __post_init__(self) -> None:
        if not self.key or type(self.milliseconds) is not int or self.milliseconds <= 0:
            raise ValueError("positive named timing term required")


# These are configuration facts, not a prediction of first audible output.
# Tests cross-check every value against the source that actually enforces it.
LEGACY_HTTP_TIMING_TERMS = (
    TimingTerm(
        "receiver_event_coalescing",
        50,
        TimingKind.SCHEDULER,
        "modules/airplay-bridge/receiver_probe.py:OWNER_EVENT_INTERVAL_SECONDS",
        "Maximum coalescing wait before a changed playback/volume observation is published.",
    ),
    TimingTerm(
        "controller_observation_poll",
        500,
        TimingKind.SCHEDULER,
        "airplay_bridge/group_controller.py:GroupController.interval",
        "Maximum normal poll interval; a published change wakes the foreground path.",
    ),
    TimingTerm(
        "output_control_poll",
        25,
        TimingKind.SCHEDULER,
        "modules/airplay-bridge/radio_output.py:CONTROL_POLL_SECONDS",
        "Worker poll for a new hold/release command and playback epoch.",
    ),
    TimingTerm(
        "control_ack_poll",
        25,
        TimingKind.SCHEDULER,
        "airplay_bridge/control_owner.py:AudioControl._exchange",
        "Owner poll for the exact worker acknowledgement.",
    ),
    TimingTerm(
        "volume_readback_cooldown",
        500,
        TimingKind.RATE_LIMIT,
        "airplay_bridge/group_controller.py:MIN_VOLUME_READBACK_INTERVAL",
        "Coalesces slider events before another guarded radio write/readback transaction.",
    ),
    TimingTerm(
        "play_state_poll",
        250,
        TimingKind.SCHEDULER,
        "airplay_bridge/pilot_source.py:PilotSource._await_master_play_state",
        "Polling interval while a selected source is still buffering.",
    ),
    TimingTerm(
        "provider_gate_poll",
        50,
        TimingKind.SCHEDULER,
        "playback_safety_gate.py:PROVIDER_POLL_SECONDS",
        "Polling interval while the private provider waits for safe post-select readback.",
    ),
    TimingTerm(
        "station_readback_poll",
        500,
        TimingKind.SCHEDULER,
        "station_playback.py:STATION_READBACK_INTERVAL_SECONDS",
        "Polling interval inside the single-shot source-selection readback window.",
    ),
    TimingTerm(
        "pcm_frame",
        20,
        TimingKind.FRAME,
        "airplay_bridge/audio.py:PCMFormat.frame_bytes",
        "Clocked MP3 compatibility relay frame period.",
    ),
    TimingTerm(
        "pcm_queue_capacity",
        200,
        TimingKind.CAPACITY,
        "airplay_bridge/audio.py:PCMRelay.max_buffer_ms",
        "Fail-closed queue capacity, not a required prebuffer or fixed wait.",
    ),
    TimingTerm(
        "volume_output_audit",
        2000,
        TimingKind.PERIODIC,
        "airplay_bridge/group_controller.py:OUTPUT_READBACK_INTERVAL",
        "Fallback audit cadence; fresh playback/volume observations can wake earlier.",
    ),
    TimingTerm(
        "control_ack_failure",
        2000,
        TimingKind.FAILURE,
        "airplay_bridge/control_owner.py:AudioControl.timeout",
        "Fail-closed deadline, not a sleep inserted on successful commands.",
    ),
    TimingTerm(
        "receiver_read_failure",
        2000,
        TimingKind.FAILURE,
        "airplay_bridge/group_controller.py:GroupController._monitor",
        "Fail-closed receiver-read deadline, not normal latency.",
    ),
    TimingTerm(
        "master_start_failure",
        15000,
        TimingKind.FAILURE,
        "airplay_bridge/pilot_source.py:PilotSource._await_master_play_state",
        "Maximum wait for actual PLAY_STATE before abort and restoration.",
    ),
    TimingTerm(
        "firmware_source_ack_phase",
        5000,
        TimingKind.FAILURE,
        "station_playback.py:SOURCE_ACK_PHASE_TIMEOUT_SECONDS",
        "Observed firmware phase bound used to size readback; it is not an inserted sleep.",
    ),
    TimingTerm(
        "station_readback_failure",
        12000,
        TimingKind.FAILURE,
        "station_playback.py:STATION_READBACK_ATTEMPTS",
        "Two source-ack phases plus margin; polling returns immediately when state matches.",
    ),
    TimingTerm(
        "provider_gate_failure",
        10000,
        TimingKind.FAILURE,
        "playback_safety_gate.py:PROVIDER_WAIT_SECONDS",
        "Maximum safety-gate wait before failure; readiness returns immediately.",
    ),
    TimingTerm(
        "http_request_failure",
        3000,
        TimingKind.FAILURE,
        "airplay_bridge/http_relay.py:PCMHTTPRelay._handle",
        "Maximum request-header wait, not a startup prebuffer.",
    ),
)


def configured_poll_envelope_ms(operation: str) -> int:
    """Return only serial configured scheduling waits, excluding all I/O.

    This is not a wall-clock SLA.  Event-loop scheduling, receiver IPC, radio
    HTTP, source selection, provider resolution, encoder output and the Bose
    player/DSP buffer are intentionally outside it.
    """
    # Native pause/resume is written straight to output-playback.json by the
    # receiver process.  It does not wait for the owner-observation coalescer
    # or the GroupController's radio-readback loop.  Owner hold/release uses a
    # different, acknowledged control file.  Keep those paths distinct.
    if operation == "native_pause_resume":
        selected = {"output_control_poll"}
    elif operation == "owner_hold_release":
        selected = {"output_control_poll", "control_ack_poll"}
    elif operation == "volume":
        selected = {
            "receiver_event_coalescing",
            "controller_observation_poll",
            "volume_readback_cooldown",
        }
    else:
        raise ValueError(
            "operation must be native_pause_resume, owner_hold_release or volume"
        )
    return sum(
        term.milliseconds
        for term in LEGACY_HTTP_TIMING_TERMS
        if term.key in selected
    )


def latency_budget_snapshot() -> dict[str, object]:
    """Return a JSON-safe diagnostic without addresses or device identity."""
    return {
        "path": "legacy_http_mp3_pilot",
        "configured_terms": [
            {**asdict(term), "kind": term.kind.value}
            for term in LEGACY_HTTP_TIMING_TERMS
        ],
        "configured_poll_envelopes_ms": {
            "native_pause_resume": configured_poll_envelope_ms("native_pause_resume"),
            "owner_hold_release": configured_poll_envelope_ms("owner_hold_release"),
            "volume_before_radio_io": configured_poll_envelope_ms("volume"),
        },
        "not_included": [
            "apple_receiver_buffer",
            "receiver_ipc_duration",
            "radio_http_readback_duration",
            "provider_resolution_duration",
            "mp3_encoder_first_output",
            "radio_player_buffer",
            "radio_dsp_output_latency",
        ],
        "acoustic_latency": "NOT_ESTABLISHED",
    }
