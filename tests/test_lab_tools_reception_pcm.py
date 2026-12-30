"""Offline-only RF fixtures. No device discovery or real audio."""
from collections.abc import Iterator
from io import BytesIO
import math
import struct
import wave

from basswiesn.app.services.lab_sdr_signal import DAB, FRAME, RATE, Signal, parse_signal, tuning

BLOCKS = 30


def _test_frequency(signal: Signal) -> int:
    """An audible identifier for the fixture; not a station measurement."""
    mode, carrier = tuning(signal)
    offset = signal.service_id if isinstance(signal, DAB) else carrier // 100_000
    # Whole periods in each frame avoid seams when the PCM block repeats.
    return {"am": 300, "nfm": 450, "wbfm": 600, "dab": 750}[mode] + 50 * (offset % 3)


def _analogue(mode: str, tone: int) -> list[float]:
    # Baseband fixture centred at zero. Oversample so wide-FM phase advances
    # by less than pi; a conjugate-product discriminator recovers the tone.
    oversample = 15
    rate = RATE * oversample
    deviation = 2500 if mode == "nfm" else 75000
    step = math.tau * deviation / rate
    phase = 0.0
    previous = complex(1, 0)
    samples: list[float] = []
    for index in range(FRAME * oversample):
        audio = math.sin(math.tau * tone * index / rate)
        if mode == "am":
            iq = complex(1 + 0.5 * audio, 0)
            recovered = (abs(iq) - 1) / 0.5
        else:
            phase += audio * step
            iq = complex(math.cos(phase), math.sin(phase))
            delta = iq * previous.conjugate()
            recovered = math.atan2(delta.imag, delta.real) / step
            previous = iq
        if index % oversample == 0:
            # The known fixture contains one tone well below the output Nyquist
            # limit. Real, noisy RF would need filtering before decimation.
            samples.append(recovered)
    return samples


class SyntheticReceiver:
    def frames(self, signal: Signal) -> Iterator[bytes]:
        mode, _ = tuning(signal)
        tone = _test_frequency(signal)
        if isinstance(signal, DAB):
            # Model the output *after* service selection. No OFDM or AAC decoder.
            samples = [math.sin(math.tau * tone * i / RATE) for i in range(FRAME)]
        else:
            samples = _analogue(mode, tone)
        # A low-level, short sample with no clicks at the boundaries.
        block = [round(x * 1536) for x in samples]
        yield struct.pack(f"<{FRAME}h", *(round(x * i / FRAME) for i, x in enumerate(block)))
        steady = struct.pack(f"<{FRAME}h", *block)
        for _ in range(BLOCKS - 2):
            yield steady
        yield struct.pack(f"<{FRAME}h", *(round(x * (FRAME - i) / FRAME) for i, x in enumerate(block)))


def preview_wav(signal: Signal) -> bytes:
    output = BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        for block in SyntheticReceiver().frames(signal):
            stream.writeframesraw(block)
    return output.getvalue()


def test_synthetic_signed_pcm_is_bounded():
    signal = parse_signal({"mode":"fm","hz":94_100_000})
    with wave.open(BytesIO(preview_wav(signal))) as reader:
        assert reader.getframerate() == RATE
        assert reader.getnframes() == BLOCKS * FRAME
