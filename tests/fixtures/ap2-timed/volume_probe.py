"""An in-memory amplifier. Only the receiver, slider, owner and control socket are real."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from basswiesn.app.services.airplay_bridge.timed_lab_control import timed_control_request
from basswiesn.app.services.airplay_bridge.timed_provider_contract import MUTED_MICRODB
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TimedOutputGeneration
from basswiesn.app.services.airplay_bridge.timed_volume_control import TimedLevelControl

if TYPE_CHECKING:
    from basswiesn.app.services.airplay_bridge.timed_lab_source import TimedPilotSource


@dataclass(frozen=True)
class Snapshot:
    volume: tuple[int, bool]


class LevelProbe:
    """Drive the real owner policy, replacing only its device source."""

    def __init__(
        self,
        *,
        room: int,
        generation: TimedOutputGeneration,
        instance: str,
        owner_digest: str,
        deployment_digest: str,
        socket: Path,
    ) -> None:
        self.room = room
        self.listening_volume = (37, 59)[room]
        self.levels = [self.listening_volume]
        self.slider: list[tuple[int, int, int]] = []
        self._next_poll = 0.0
        self._runner = asyncio.Runner()
        self.generation = generation

        async def exchange(request: Mapping[str, object]) -> dict[str, object]:
            reply = timed_control_request(
                socket,
                uid=os.geteuid(),
                deployment_digest=deployment_digest,
                request=request,
            )
            sample = reply["volume"]
            if isinstance(sample, dict):
                observation = (sample["sequence"], sample["anchor_microdb"], sample["current_microdb"])
                if not self.slider or self.slider[-1] != observation:
                    self.slider.append(observation)
            return reply

        self.owner = TimedLevelControl(
            instance=instance,
            owner_digest=owner_digest,
            deployment_digest=deployment_digest,
            source=cast("TimedPilotSource", self),
            generation=generation,
            exchange=exchange,
            guard=lambda: None,
        )

    async def observe_output(self) -> Snapshot:
        return Snapshot((self.levels[-1], False))

    async def apply_airplay_level(
        self,
        *,
        previous: int,
        target: int,
        check_latest: Callable[[], Awaitable[bool]],
        observed: Snapshot,
    ) -> int | None:
        if previous != self.levels[-1] or observed.volume != (previous, False) or not 0 <= target <= 100:
            raise RuntimeError("STALE_FAKE_AMPLIFIER_STATE")
        if not await check_latest():
            return None
        self.levels.append(target)
        return (await self.observe_output()).volume[0]

    def poll(self, generation: TimedOutputGeneration) -> None:
        if generation != self.generation:
            raise RuntimeError("PROBE_GENERATION_CHANGED")
        now = time.monotonic()
        if now >= self._next_poll:
            self._next_poll = now + 0.02
            self._runner.run(self.owner.poll())

    def verify(self) -> None:
        anchor, changed = -15_000_000, (-21_000_000, -18_000_000)[self.room]
        if self.slider != [
            (1, anchor, anchor),
            (2, anchor, changed),
            (3, anchor, MUTED_MICRODB),
            (4, anchor, anchor),
        ]:
            raise RuntimeError("SLIDER_SEQUENCE_UNVERIFIED")
        # A lower radio starting level compresses the lower slider range;
        # above the 50% anchor the other room keeps a one-step mapping.
        expected = ([37, 22, 37], [59, 49, 59])[self.room]
        if (
            self.levels != expected
            or self.owner.verified_changes != 2
            or self.owner.mutes != 1
            or self.owner.resumes != 1
        ):
            raise RuntimeError("AMPLIFIER_PROJECTION_UNVERIFIED")

    def close(self) -> dict[str, object]:
        self.owner.close()
        self._runner.close()
        return {
            "room": self.room,
            "simulated_levels": self.levels,
            "bwvl": self.slider,
            **self.owner.summary(),
        }
