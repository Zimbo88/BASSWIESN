"""Strict receive-plan parameters. No USB, driver, playback or tuner commands."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from .media_fanout import AudioHub

RATE = 16_000
FRAME = RATE // 50  # 20 ms, signed 16-bit mono

# EBU TR 021, table 5.1. A fixed 7 MHz step would be wrong on every other block.
DAB_HZ = {
    f"{channel}{letter}": (base + index * 1712) * 1000
    for channel, base in enumerate((174928, 181936, 188928, 195936, 202928, 209936, 216928, 223936), 5)
    for index, letter in enumerate("ABCD")
}


class _Tune(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", revalidate_instances="always")


class FM(_Tune):
    mode: Literal["fm"]
    hz: int = Field(ge=87_500_000, le=108_000_000, multiple_of=100_000)


class DAB(_Tune):
    mode: Literal["dab"]
    block: str
    service_id: int = Field(ge=1, le=65535)


class Custom(_Tune):
    mode: Literal["custom"]
    # A configuration window, not a promise that a particular stick can tune here.
    hz: int = Field(ge=24_000_000, le=1_766_000_000)
    modulation: Literal["am", "nfm", "wbfm"]


Signal = FM | DAB | Custom
_signal: TypeAdapter[Signal] = TypeAdapter(Annotated[Signal, Field(discriminator="mode")])


def parse_signal(raw: object) -> Signal:
    try:
        signal = _signal.validate_python(raw)
    except ValidationError:
        raise ValueError("SDR_INVALID_SIGNAL") from None
    if isinstance(signal, DAB) and signal.block not in DAB_HZ:
        raise ValueError("SDR_INVALID_BLOCK")
    return signal


def tuning(signal: Signal) -> tuple[str, int]:
    """One shared RF input. A DAB programme is selected *after* tuning."""
    if isinstance(signal, DAB):
        return "dab", DAB_HZ[signal.block]
    return ("wbfm" if isinstance(signal, FM) else signal.modulation), signal.hz


class Receiver(Protocol):
    """An already selected programme producing bounded, mono PCM16LE frames."""

    def frames(self, signal: Signal) -> Iterator[bytes]: ...


class LocalOutput:
    """One source, bounded in-memory readers. The caller owns pacing."""

    def __init__(self, receiver: Receiver, signal: Signal) -> None:
        self.hub = AudioHub(max_clients=4, buffer_chunks=8, max_chunk_bytes=FRAME * 2)
        self._source = receiver.frames(parse_signal(signal))

    def tick(self) -> bool:
        if self.hub.closed:
            return False
        try:
            block = next(self._source)
            if len(block) != FRAME * 2:
                raise ValueError("SDR_BAD_AUDIO_FRAME")
            self.hub.publish(block)
        except StopIteration:
            if not self.hub.stats().published_chunks:
                self.hub.fail()
                raise ValueError("SDR_SHORT_INPUT") from None
            self.hub.close()
            return False
        except Exception:
            self.hub.fail()
            raise
        return True
