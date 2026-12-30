"""Create a radio client with an explicit target, purpose and policy context."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.models import Device

if TYPE_CHECKING:
    from basswiesn.app.services.device_policy import DeviceInteractionPolicy


def radio_client_for(
    device: Device, *, purpose: str, trigger: str = "",
    policy: DeviceInteractionPolicy | None = None,
    factory: Callable[..., SoundTouchClient] = SoundTouchClient,
) -> SoundTouchClient:
    # A constructor or policy error must not trigger a retry with only an IP.
    return factory(
        device.ip_address,
        device_id=device.device_id,
        request_purpose=purpose,
        trigger=trigger,
        policy_context=policy.to_dict() if policy is not None else None,
    )
