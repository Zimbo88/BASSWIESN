"""Volume evidence and refusal rules. A plausible correction never authorizes a write."""
from __future__ import annotations

from typing import Final, TypedDict


class VolumeObservation(TypedDict):
    before: int
    before_muted: bool
    requested: int | None
    activation: int | None
    activation_muted: bool | None
    final: int | None
    final_muted: bool | None
    woke: bool
    low: int | None
    high: int | None
    matches_wake_threshold: bool


# BoseApp 27.0.6 OnState invokes BoundVol with the model's BoseApp-*.xml
# thresholds. These are not limits on a user's volume control. Keep the
# observed builds explicit: a newly supported setup profile is not evidence
# for the same thresholds. In particular rhino is diagnostic data only.
_WAKE_BOUNDS: Final = {
    "soundtouch-10-sm2-27.0.6.46330.5043500": (10, 70),
    "soundtouch-20-scm-27.0.6.46330.5043500": (10, 70),
    "soundtouch-20-sm2-27.0.6.46330.5043500": (10, 70),
    "soundtouch-30-scm-27.0.6.46330.5043500": (10, 70),
    "soundtouch-30-sm2-27.0.6.46330.5043500": (10, 70),
    "soundtouch-portable-scm-27.0.6.46330.5043500": (30, 70),
}


def wake_bounds(profile_key: str) -> tuple[int, int] | None:
    """Look up an exact profile key, not a radio name or a firmware prefix."""
    return _WAKE_BOUNDS.get(profile_key)


def unsafe_ceiling_wake(source: str, ceiling: int | None) -> bool:
    """No supported profile guarantees a muted wake below a strict limit.

    On wake the firmware can undo both the preselection mute and volume.
    The diagnostic thresholds above are not guarantees, even for known builds.
    An exact start target is a different contract and supplies no ceiling.
    """
    return ceiling is not None and source == "STANDBY"


def unmuted_above_ceiling(
    ceiling: int | None, effective_limit: int | None, observed: tuple[int, bool],
) -> bool:
    """A later correction cannot undo a transient unmuted excursion."""
    level, muted = observed
    return ceiling is not None and not muted and (
        effective_limit is None or level > min(ceiling, effective_limit)
    )


def volume_observation(
    *,
    profile_key: str,
    before: tuple[int, bool],
    requested: int | None,
    activation: tuple[int, bool] | None,
    final: tuple[int, bool] | None,
    woke: bool,
) -> VolumeObservation:
    """Use only identity-checked readbacks, never infer a missing measurement.

    A safe start has already verified the requested level *before* selecting
    the source. It is that level, not the original room level, which may be
    raised on wake. A matching transition is a hint, not proof of its cause.
    """
    bounds = wake_bounds(profile_key)
    start = before[0] if requested is None else requested
    matches = False
    if woke and activation is not None and bounds is not None:
        low, high = bounds
        matches = (start < low and activation[0] == low) or (start > high and activation[0] == high)
    return {
        "before": before[0],
        "before_muted": before[1],
        "requested": requested,
        "activation": activation[0] if activation is not None else None,
        "activation_muted": activation[1] if activation is not None else None,
        "final": final[0] if final is not None else None,
        "final_muted": final[1] if final is not None else None,
        "woke": woke,
        "low": bounds[0] if bounds is not None else None,
        "high": bounds[1] if bounds is not None else None,
        "matches_wake_threshold": matches,
    }
