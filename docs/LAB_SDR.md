# Local radio · LAB

**LAB → Radio hub → Local radio** stores a shared reception plan. This
does not start a receiver or turn a SoundTouch speaker into a radio tuner.
No stick is opened, no audio driver is installed and no port is opened.
There is no background polling or station discovery.

## Plan reception

1. Assign an alias to one of four tuner slots. Choose the decoder you intend
   to use. The alias is a label, not a command, device path or USB claim.
2. Save up to 24 programmes across the plan. FM accepts 87.5–108 MHz in
   0.1 MHz steps. Custom frequencies accept 24–1766 MHz with up to six
   decimals and a modulation (AM, NFM or WBFM). These are input limits, not
   the operating range of a particular receiver.
3. DAB+ uses a Band III block (5A–12D) and a four-digit hexadecimal service
   ID, for example 5C / A001. Programmes on the same multiplex share one
   carrier, but concurrent service decoding depends on actual hardware and
   software. Two different frequencies need separate tuners for simultaneous
   listening. A saved assignment is not an active tuner lease.
4. If an external receiver already supplies a direct local MP3 or AAC
   stream, you can link its existing **Stations** record. Only non-internal
   direct station entries on eligible literal private LAN addresses qualify.
   The plan stores a station ID and fingerprint, not a URL. Changed or
   missing entries are marked stale. To change the assignment remove the
   programme and add it again. Removing it never deletes the station.

To try an existing stream use the regular **Stations** workflow, select the
target and follow its playback checks. Linking a station here verifies no
signal, stream availability, service identity or audible output. The tuner
configuration itself cannot trigger playback or set a radio preset.

## Decoder boundaries

- [rtl_fm](https://github.com/osmocom/rtl-sdr/blob/master/debian/rtl_fm.1)
  is an analogue receiver option. It does not decode DAB+ services.
- [welle-cli](https://github.com/AlbrechtL/welle.io) is a DAB/DAB+ option.
  The plan associates a service with its block, not with a decoder process.
- [EBU TR 021, table 5.1](https://tech.ebu.ch/docs/techreports/tr021.pdf#page=61)
  provides the Band III centre frequencies. A uniform 7 MHz step would not
  describe all blocks correctly.

Neither receiver is bundled. A real tuning adapter still needs explicit
opt-in, hardware identity checks, measured decoder capacity, signal-loss
handling and a separately authorised stream output. Synthetic receiver
samples live only in tests.

## Local PCM output for integrators

`basswiesn.app.services.lab_sdr_output.ProgrammeOutput` accepts a caller's
already decoded **raw signed little-endian 16-bit mono PCM, 16,000 Hz**.
This is a Python adapter, not an endpoint or a tuner driver. The caller
supplies the decoder's declared signal and the signal selected in the plan.
Both must match exactly, including modulation or the DAB programme ID.
This checks the assignment, not the physical origin of the samples.

Subscribe before explicitly running the output. For example, inside an
async function with a caller-owned binary file and an async PCM consumer:

```python
import asyncio

from basswiesn.app.services.lab_sdr_output import ProgrammeOutput
from basswiesn.app.services.lab_sdr_signal import parse_signal


async def forward(source, decoder_signal, selected_programme, consume):
    output = ProgrammeOutput(
        source,
        supplied=parse_signal(decoder_signal),
        requested=selected_programme.signal,
    )
    async with output.pcm.subscribe() as reader:
        async with asyncio.TaskGroup() as jobs:
            jobs.create_task(output.run())
            async for frame in reader:
                await consume(frame)
```

Use an opened local regular file in binary mode, `io.BytesIO`, or an
unbuffered, non-blocking `io.FileIO` pipe with its writer already connected.
The adapter never opens paths, changes descriptor flags or closes your
stream. Use one reader of the source; fan out via the hub, not by sharing
the file offset. Never supply network input or an untrusted decoder.

Each 20 ms frame contains 640 bytes. Split reads are reassembled; an empty
source, an incomplete final frame or a three-second frame timeout is an
error. Clean EOF lets readers drain; cancellation discards queued frames.
Each hub admits four readers; a lagging reader is detached without slowing
the rest. A new session requires a new output instance.

For a **finite local MP3 excerpt**, set `clip_seconds=1` through `60`
when constructing the output and subscribe to `output.mp3`. This limits
both outputs to exactly that interval of input; additional input remains
unread. The optional encoder requires trusted FFmpeg with libmp3lame.
One process serves all readers; the existing file transcoder receives
only a fixed WAV wrapper and PCM through a pipe. MP3 framing is validated
before publication. Encoder delay and padding may affect the final length.
Treat failed excerpts as incomplete. No listener, playback, background
service, long-running MP3 relay or hardware approval is provided.

## Shared, time-limited MP3 session (Python LAB)

For a live feed of **1–240 seconds** use `LiveProgramme` with the same
trusted PCM input and signal checks. This is a separate, explicitly started
adapter. Use one instance per selected programme and decoder. Never share
its input descriptor with another reader. The caller must enforce tuner
ownership, permission and the actual tuning outside this adapter.

```python
import asyncio

from basswiesn.app.services.lab_sdr_live import LiveProgramme


async def forward_live(source, decoder_signal, selected_programme, consume):
    session = LiveProgramme(
        source,
        supplied=decoder_signal,
        requested=selected_programme.signal,
        seconds=120,
    )
    async with asyncio.TaskGroup() as jobs:
        async with session.subscribe() as audio:
            sender = jobs.create_task(session.run())
            async for frame in audio:
                await consume(frame)
    return sender.result()
```

Attach additional readers with `session.subscribe()` on the same event
loop. One local encoder serves up to four readers. Late readers start with
the next checked frame (128 kbps, 44.1 kHz stereo, no bit reservoir), not
the start of the programme. A reader more than 16 frames behind is detached
with `SlowConsumer`; the others continue. Independent entry is not a
guarantee of instant sound or synchronized speakers.

Call `session.stop()` on the owning loop to abort and **await the sender**
before closing or reusing the input. Leaving the final subscription also
requests a stop. A stop discards queues, wakes active readers with
`SourceFailed` and returns `False` from the sender. A complete run returns
`True` and readers can drain. Input loss, a broken encoder, loss of all
readers to overflow or a timeout abort the session with an exception.
Never use an incomplete output as a verified recording.

`SDR_SHORT_INPUT` means early EOF, `SDR_PARTIAL_FRAME` means EOF inside
a 640-byte block and `SDR_PCM_TIMEOUT` means a block took over three
seconds. Other local read failures report `SDR_PCM_INPUT_FAILED`. These
describe the decoder feed; none establishes a weak radio signal.

The time limit counts PCM input, not wall time. Startup probing and encoder
padding add latency. MP3 progress must occur within 10 seconds; the overall
deadline allows 20 extra seconds while keeping the existing 300-second
local converter limit. There is no auto-renewal, segment stitching or
gapless handoff. This does not open a port, provide a station URL, decode
radio frequencies or start anything in the installed application.
