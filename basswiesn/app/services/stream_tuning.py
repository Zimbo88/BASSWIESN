"""A LAB experiment scoped to one direct radio start, never a global default."""
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StationTuning(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    timing: Literal["default", "short", "patient"]
    metadata: Literal["default", "IGNORE", "REPLACE"]

    def fields(self) -> dict[str, int | str]:
        # Waiting limits in BMX, not a way to control the player's buffer
        # depth or guarantee a faster start. Stay below the outer 60s budget.
        connect, buffer = {"default": (20, 30), "short": (10, 15), "patient": (20, 35)}[self.timing]
        fields: dict[str, int | str] = {"connectingTimeout": connect, "bufferingTimeout": buffer}
        if self.metadata != "default":
            fields["useMetadata"] = self.metadata
        return fields


@dataclass(frozen=True)
class StreamChoice:
    alternate: str | None = None
    tuning: StationTuning | None = None
