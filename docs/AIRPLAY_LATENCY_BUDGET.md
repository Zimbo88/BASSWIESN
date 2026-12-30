# AirPlay control and latency budget

Status: **software measurements and listening tests on one radio;
instrumented acoustic measurement still required**

The earlier HTTP/MP3 bridge was observed with start and transport responses in
the seconds range. A value near 5.15 seconds was reported during listening, but
the current product path contains no deliberate fixed 5.15-second wait. The
only 5.1-second sleep in the AirPlay tests is a deliberate fault injection: it
holds a simulated radio read longer than the independent five-second control
lease to prove that audio fails closed.

Four different concepts must not be added as though they were all audible
delay:

1. **scheduler bounds** say how often local control state is observed;
2. **rate limits** coalesce slider writes so a drag cannot flood a radio;
3. **buffer capacity** limits queued data but is not a required prefill;
4. **failure timeouts** are maximum abort windows and return early on success.

The side-effect-free function
`airplay_bridge.latency_budget.latency_budget_snapshot()` exposes these values
without an address, receiver identity or radio identifier.

## Configured terms in the legacy HTTP/MP3 pilot

| Term | Value | Type | Effect |
| --- | ---: | --- | --- |
| receiver event coalescing | 50 ms | scheduler | publishes a changed playback/volume observation |
| controller observation poll | 500 ms | scheduler | observes the receiver; a change wakes foreground work |
| output control poll | 25 ms | scheduler | applies hold/release and playback epochs |
| exact acknowledgement poll | 25 ms | scheduler | observes the worker receipt for that command |
| volume readback cooldown | 500 ms | rate limit | coalesces slider changes before another verified radio transaction |
| play-state poll | 250 ms | scheduler | samples a selected source while it is buffering |
| provider safety-gate poll | 50 ms | scheduler | releases the provider response once safe readback exists |
| station readback poll | 500 ms | scheduler | samples the result of the single `/select` write; a match returns early |
| PCM frame | 20 ms | frame period | clocks the compatibility encoder |
| PCM queue | 200 ms | capacity | fails closed on overflow; it is not deliberately prefilled |
| periodic output audit | 2 s | periodic audit | fallback verification; control events can wake earlier |
| control acknowledgement | 2 s | failure timeout | aborts if the exact worker receipt never arrives |
| receiver read | 2 s | failure timeout | aborts a stuck private receiver read |
| master PLAY_STATE | 15 s | failure timeout | aborts/restores if actual playback never becomes ready |
| firmware source-ack phase | 5 s | failure timeout | evidence used to size readback, not a sleep after every write |
| station readback window | 12 s | failure timeout | two source phases plus margin; exits as soon as state matches |
| provider safety gate | 10 s | failure timeout | aborts if post-select volume/mute verification never arrives |
| HTTP request header | 3 s | failure timeout | rejects an incomplete relay request |

Ignoring I/O and process scheduling, native pause/resume reaches the output
worker through its direct playback-state file on the next 25 ms worker poll; it
does **not** wait for the 500 ms group-controller poll. An owner-requested
hold/release has a 50 ms poll envelope including its exact acknowledgement. A
volume event that arrives immediately after the previous volume transaction
has a 1,050 ms envelope before radio I/O (50 ms publication, 500 ms observation
and at most 500 ms cooldown). Those numbers are diagnostic envelopes, not
acoustic latency promises. Radio HTTP readback, provider resolution and
hardware output are outside them.

## What can explain seconds of real delay

The compatibility bridge terminates Apple timing on the Pi, converts decoded
PCM to MP3, and gives that continuous HTTP stream to the Bose player. It does
not carry the original presentation timestamp through the HTTP boundary. Local
tests measured first MP3 output after roughly 0.09 seconds after unnecessary
FFmpeg probing was removed, while a cold generic decoder required more time to
produce sustained tone. Neither decoder models the Bose player.

The modeled application owner provides a second, independent clue. With two
simulated radios and 5 ms injected per request, complete source/zone/volume
readback released audio after about 4.38 seconds at test volume 1 and 5.02
seconds at test volume 10. The latter path intentionally starts at the safety
ceiling 5 and only applies 10 after source readiness, with another verified
transaction. This can explain a start observation near 5.15 seconds without a
hard-coded delay. It does not explain an equally long pause response: the
modeled radios, database and request count differ from physical hardware, and
the test explicitly reports audible output as `NOT_MEASURED`.

Static firmware analysis also found a first-member branch that adds three
seconds to a configured minimum ring-buffer value. The selected runtime branch
and its base value were not captured in the listening trial, so this is a
static indicator—not proof that the radio added exactly three seconds. The
SoundTouch player's buffering, DSP/output delay and the moment of first audible
sound remain hardware-only observations.

## Single-radio observation

On 2026-12-20 an iPhone sent music through the private timed ARM64 bridge
to one standalone SoundTouch 30 running 27.0.6.46330.5043500. The listener
confirmed music and title display and estimated about five seconds of lag
during the pause/resume exercise. There was no microphone or synchronized
recording of the button press. This is not a measurement of multiroom skew.

| Boundary | Observation | Interpretation |
| --- | --- | --- |
| Private station request | One HTTP 200; 2,007 ms waiting for the safety gate | The radio reached the callback and the post-select level and mute checks succeeded. |
| Radio player | Wi-Fi, realtime true, log printed `low_latency=0`; decoded buffer threshold 4.500 s, reached at 4.503 s | A concrete downstream buffering contribution, even with a timed stream. |
| Producer to release | 10,281 ms including radio preparation | Excludes waiting for the user to connect. Includes the initial buffer fill. |
| Release to first signal sent | 20 ms | Local transport observation, not acoustic latency. |

These intervals overlap. Do not add them. In particular, a realtime flag
in the provider response did not select the player's low-latency profile.
The buffer threshold is consistent with the reported delay; it does not
prove the exact queue depth when the user paused.

The preceding attempt ended in `INVALID_SOURCE`. About 11.7 s elapsed
between the selection response and the last mute-key response, longer
than the provider's 10 s wait budget. No callback timing was captured
on that attempt, so a provider timeout is plausible but unconfirmed.
The next trial grouped up to six successful read-only diagnostic records
per disk sync during preparation. The corresponding interval was about
1.8 s. This pair of trials is not a controlled storage benchmark.
Backups, write intents and actual device checks were retained.

### Same radio, different buffering hint

The second successful trial used the same private single-room path, but
requested `isRealtime=false` for both the audio object and its stream.
The radio logged `realtime=false`, selected the **non-realtime** profile
and reached its 1.500 s threshold at 1.508 s. The listener reported stable
music and about two seconds of lag in the pause/resume exercise, compared
with about five seconds previously. These are estimates, not two separately
timed button presses. The trial does not establish a safe minimum buffer
under poor Wi-Fi, or support for any other model or group.

| Boundary | Realtime | Non-realtime |
| --- | ---: | ---: |
| Radio: buffered duration when ready | 4.503 s | 1.508 s |
| Private station: time in safety gate (one HTTP 200 each) | 2.007 s | 1.967 s |
| Producer seen to verified output release | 10.281 s | 10.140 s |
| Release to first signal sent | 20 ms | 24 ms |

Reducing the player's buffer did **not** solve cold start. In the shorter
profile trial the radio was prepared at 8.817 s and the final readback
completed at 10.139 s. The first title was missing at startup; it became
visible after pause/play. The private projection also changed from absent
to present. That distinguishes the symptom from a permanently blank panel,
but does not prove when the sender delivered its first track. The trial
ended with verified cleanup and unchanged identity, volume, standby, zone
and presets. A producer END was not independently witnessed in this run.

A subsequent single-room test kept the non-realtime profile, batched
diagnostic updates and used the experimental startup-title receiver.
Preparation completed at 7.991 s, output release at 8.215 s and the
first signal was sent 16 ms after release. These are controller timings,
not a measurement from tapping Play to sound. The player again buffered
1.508 s. The listener heard music but saw neither the first Apple Music
title nor the next title after skipping. No display text was projected.
Producer END and cleanup were observed, with the original standby state,
volume, zone and presets verified afterward. One faster trial does not
isolate the cause of the timing change.

### First song and skip (Apple Music, one SoundTouch 30)

The two follow-up trials distinguish early text from lost text. The same
listener checked the radio display before pausing and after a skip.

| Private receiver | First song | Skip without pause | Producer to release |
| --- | --- | --- | ---: |
| Bounded binary drain, DMAP startup only | Blank, two title markers before FIFO binding | Correct title and artist | 9.216 s |
| Same drain, plus connection-bound AP2 command snapshot | Correct title and artist | Correct title and artist | 8.504 s |

In the last trial the receiver accepted one native startup hint. At that
point there were three pre-binding title markers but no title in the bound
FIFO yet. After the skip, six complete batch starts and ends, six title
markers and two picture markers were observed with no decoder discards.
Repeated markers are **not** a count of songs. Receiver observations,
application projection and the listener's visual check agreed. The
temporary station was removed, producer END was seen and standby, volume,
presets, identity and zone matched the initial readback in both trials.
These results do not validate other senders, models, persistent startup or
group playback. Release time excludes the radio's subsequent playout delay.

### Separating buffer profiles in the emulator

The original 27.0.6 ARM player under QEMU, isolated on loopback with a
simulated audio device, reproduced the same threshold for the Wi-Fi
profile. The input was a synthetic framed stream, not an iPhone. No
absolute start time was included.

| Realtime | Optional start offset (ms) | Buffer profile | Threshold |
| --- | --- | --- | ---: |
| Yes | Absent | Realtime | 4.500 s |
| No | Absent | Non-realtime | 1.500 s |
| Yes | Explicit 0 | Low latency | 0.030 s |
| Yes | Explicit 150 | Low latency | 0.180 s |

Omitting the optional offset is **not** equivalent to serializing a zero.
With the offset absent, changing the low-latency Boolean alone did not
select the short profile. The diagnostic named `low_latency` also printed
numeric values matching the offset. Do not infer the Boolean from this
line. The internal player message and the station JSON are different
contracts: the observed BMX stream schema includes `isRealtime`, not
the player's start offset. The emulator does not establish that the radio
will honor a different provider hint, or that a 30 ms buffer would be
stable over Wi-Fi. None of these thresholds measures acoustic delay.

## Two independent receivers: start, pause and exit

On 20 December 2026 a listener tested Apple Music on an iPhone with a
SoundTouch 30 and a SoundTouch Portable, both on 27.0.6.46330.5043500.
The private Pi bridge exposed two independent receivers, not a Bose
zone. Both runs preserved the initial radio levels. Room timings are
from each producer's detection to verified output release, **not** from
the tap to speaker output.

| Requested profile | Room 1 | Room 2 | Listener's estimate to first sound |
| --- | ---: | ---: | ---: |
| Normal realtime | 11.717 s | 10.532 s | about 10 s |
| Paired non-realtime comparison | 9.237 s | 7.734 s | about 9 s |

With the paired hint the listener reported about two seconds to silence
and about two seconds to music after a ten-second pause. Both speakers
sounded synchronized after resume. This is not a measurement of acoustic
skew. No radio buffer log was captured to establish the selected buffer
threshold on either model. The first run also had a roughly one-second
XML outlier in each room. A single comparison cannot isolate the effect
of the hint from changing radio and network delays.

Returning output to the phone ended both producers in both runs without
an operator stop or deadline. All four room receipts recorded
`PRODUCER_END_RECEIVED`, exact station removal and restored state.
Standby, volume, mute, standalone topology and preset digests matched.
One first-run room also flagged degraded metadata despite successful
projection; neither room flagged it in the second run. Display contents
were not independently checked. This is LAB evidence, not proof of
unattended reconnection or general receiver compatibility.

## Timed receiver: where did the time go?

Measure the [timed LAB](airplay-timed-runtime.md) at three boundaries. These
are separate experiments, **not** three numbers to add together.

1. **Control:** the foreground owner reports `producer_wait_ms` separately
   from its cumulative `since_producer_ms` values: held, radio prepared,
   silent pull verified, radio readback verified, output released. Do not
   count time waiting for the user to select a receiver as transport delay.
2. **Data:** the Linux fixture sends known stereo signals to native receivers,
   reassembles fragmented APRT/WAV data at simulated APServer clients and
   checks the signal's level, channel and duration. It simulates the radio's
   approval delay. It does **not** execute the radio's control transaction.
3. **Acoustic:** the physical speaker, firmware and iPhone are absent from
   both of these tests. The earlier 5.15-second observation is not cleared.

### Reading the final XML timings

For a one- or two-room timed LAB trial, inspect `rooms[].xml_latency_ms`
in the **final host report**, including after an orderly abort. The private
app receipt keeps the same summaries in target order. Use the filtered host
report for sharing: the rest of the private receipt contains identifiers.
No timing entry starts an extra probe or refreshes a lease.

Each entry belongs to the stage in which the existing XML call **started**:

| Phase | What to look for |
| --- | --- |
| `PREPARING_RADIO` | Identity, snapshots, source selection, mute and any volume staging |
| `VERIFYING_RADIO` | Final readback after the verified silent pull, before PCM release |
| `STREAMING` | Periodic checks while output is released, not startup time |
| `CLOSING` | Restore and verification, not pause latency |

For example, one simulated `PREPARING_RADIO.GET_INFO` entry was
`{"calls":24,"raised":0,"total":1004,"max":51}`. The group took 1,004 ms
in total; the slowest call took 51 ms. Sum before truncating to whole
milliseconds, so sub-millisecond calls can accumulate. `raised` counts
exceptions including cancellations. A timed-out write may have arrived;
even zero exceptions cannot replace state verification.

The timer spans the awaited XML client call, including any client-side
policy, scheduling and logging work. It does not isolate Wi-Fi round-trip
time. Paired read-only calls can overlap in preparation, so even one
room's summed timings can exceed wall time. Compare the preparation and verification totals with the cumulative
`output_released` milestone; do **not** add them to it. A large gap warrants
checking station readiness, control waits and database work outside the
client. If release is fast, inspect `first_pcm_sent_ms` and
`first_signal_sent_ms` separately. Those start at release, not at Play.

Only ten fixed method/route labels and four phases are admitted. There are
no addresses, XML, request parameters, error messages, device identifiers or
per-call traces in these summaries. A missing bucket is not a zero-duration
call: unused, invalid and out-of-budget observations are omitted. Each
bucket is limited to 10,000 calls and 700 seconds including cleanup. A hard
process loss may leave no final report.

### Control experiment

`python -m pytest -q -s tests/test_airplay_timed_startup_latency.py` runs
the application, real SQLite catalog, backup, readback and restore against
in-memory XML clients. At a verified initial level of 5 the current-volume
path used 91 startup requests instead of 117 and no volume writes. It reuses
the confirmed mute snapshot for the immediately following intent. It still
checks the state again after recording that intent, before sending the
selection, and reads the actual source back after sending it. A higher
initial level (29) previously needed 111 exchanges, including the low staging
level and verified return to 29. At 5 ms injected latency the release milestones
were 1.03 and 1.26 seconds respectively before combining the protection
queries. A repeat with one fresh database statement for the two deny
lists and the target address took 0.70 and 0.80 seconds. These are sample
timings, not hard thresholds. The number of radio exchanges did not change.
No authorization decision is reused on the next access.

A second simulated room with 111 exchanges showed the following times
from producer detection to release. The other room kept its own lease.

| Injected delay per request | Before combined query | After combined query | Injected delay alone |
| --- | ---: | ---: | ---: |
| 5 ms | 1.16 s | 0.81 s | 0.555 s |
| 15 ms | 2.29 s | 2.03 s | 1.665 s |
| 30 ms | 4.04 s | 3.65 s | 3.330 s |

These are sample runs on a development machine, not Pi timings or network
requirements. Unexpected pre-selection dial changes must abort the attempt;
after a verified start a later manual level must survive restoration.

The current higher-level path adds five reads to check the full state
immediately before changing the staging volume. With 5 ms per simulated
request, a repeat measured 657 ms to release at level 5 (91 requests) and
778 ms at level 29 (116 requests). To isolate a slow first room, run:

```bash
python -m pytest -q -s tests/test_airplay_timed_startup_latency.py -k slow_first
```

In this two-room test only the first room incurs 40 ms per startup XML
call. Its 116 calls account for 4.64 seconds of injected delay. One run
released that room after 5.269 s and the other after 350 ms. The second
room paused and resumed while the first was still held. In both rooms the
first zero-PCM reply to a pending pull arrived 0.48 ms after the local
BWAP pause command. On resume the fixture withheld fresh input for at least
80 ms and verified that old audio did not replace it. The pause measurement
excludes Apple transport, upstream decoding and buffers beyond the simulated
APServer. **A slow XML path can explain a slow start in this model; this
does not identify the cause of the earlier audible pause delay.**

### Native transport experiment

The [fixture commands](airplay-timed-runtime.md#sending-audio-to-the-simulated-pull-clients)
require a cached native build and a pinned test sender. Example results
for two independent streams, using cliairplay 0.5.30. Start is measured
**after connection**, from issuing START to the leading block of sustained
signal. Pause is measured to verified quiet PCM; resume is measured after
ten seconds of continuous quiet. Values are rounded milliseconds.

| Receiver / sender mode | Connect | Start | Pause | Resume |
| --- | ---: | ---: | ---: | ---: |
| AMD64 buffered | 506–507 | 818–820 | 7–16 | 979–986 |
| ARM64 emulated, buffered | 586–607 | 810–841 | 8–19 | 967–978 |
| ARM64 emulated, real-time | 586–588 | 816–827 | 458–462 | 458–464 |

Buffered inputs use 48 kHz, 24 bits in 32-bit stereo containers; real-time
inputs use 44.1 kHz, 16 bits. The receiver supplies 44.1 kHz S16LE to the
provider in both cases. Do not infer universal codec negotiation from these
two combinations. A separate burst test exposed a scheduling delay: a block
due 40 ms after the final wake could otherwise wait for a 250 ms housekeeping
poll. The pull now waits for the earlier of the next due block and the poll.

### Independent rooms and long streams

The shared-clock probe uses two different stereo tones, timed gaps, distinct
titles and a common Linux monotonic clock for measuring packet arrival. In
a ten-minute 0.5.11 run all 24 corresponding edges arrived within 1.24 ms
of each other. Both NQPTP mappings reported the same advancing source in
4,332 distinct updates. The remaining room delivered tone for 3.78 s after
the other stopped. This is a transport measurement on one machine.

An ARM64-emulated 0.5.30 ten-minute run had two outliers (241 and
420 ms) among 24 transitions. Both clients were late on the same pair of
edges; the clocks continued to advance. The original fixture counted
edges but did not reject this skew. Replaying those timings now fails.
The cause of that stall is **unknown**. A repeat with independent PCM
cursor and arrival checks measured up to 12.61 ms between peers, 18.06 ms
arrival cadence error and 13.33 ms sample-position cadence error across
the whole run. The later result does not invalidate the earlier failure.
The fixture limits (50 ms between room edges, 100 ms cumulative arrival
error, 50 ms cumulative PCM error) are engineering alarms for the local
simulation, not listening criteria.

Another ARM64 run, concurrent with other tests, stopped after about
583 seconds of accepted PCM with `PROVIDER_FAILED`. The amount of
unaccounted data was near the connection capacity, but the original
run did not distinguish the two buffers. A separate short run lost a
producer. Neither failure proves a hardware or Wi-Fi fault. The cause
remains open; do not infer stability under load from an isolated pass.

With the high-water counters, per-channel checks and clock-liveness gate
enabled, an isolated ARM64 repeat passed all 24 changes. Maximum observed
skew was 7.37 ms, worst arrival cadence error 23.88 ms, worst PCM cadence
error 12.68 ms. Peak serialized queues were 14,763 and 16,827 bytes;
each pending PCM queue peaked at 1,296 bytes. Room one continued for
4.16 s after room two left. Both ended via a matched producer END. These
are local transport observations, not simultaneous microphone recordings.

For comparison, a two-room pause on AMD64 produced sustained quiet after
233–234 ms and restored tone after 261–262 ms, with a ten-second pause
and no physical speakers. These measurements use synchronized group
commands, unlike the independent start/pause experiment above.

With the same group commands under ARM64 emulation, quiet took
236–244 ms and resume 265–268 ms. In a separate join test one simulated
client waited an extra 4.2 s before approval. Its first tone arrived
20 ms after release; the other room kept playing for about four seconds
after the late room left. This is not a 20 ms iPhone startup measurement.

The independent-gain exercise started the two sender controls at 80 and
30. Both rooms produced the same initial digital peak (3277 in S16).
Muting the second left the first unchanged. Moving the first from 80 to
60 reduced its peak to 1643 while the other held at 3277. Raising the
second above its initial reference did not amplify it beyond unity.
Equal input samples are intentional here: each physical amplifier would
still have its own starting level. The controller does not know which
level sounds equally loud across two different speaker models.

A separate, test-only sender experiment supplied pre-encoded AAC-LC
tones to the buffered receiver at 44.1 and 48 kHz. Both sample rates
produced the expected stereo signals on the two simulated clients on
AMD64 and emulated ARM64. This is a decoder/transport check, not an
Apple interoperability result. It is not part of the pinned ALAC runner.

Sender clock status alone can mislead. The older sender reported
`stalled` even while both clocks and PCM progressed. The
[0.5.30 sender](https://github.com/music-assistant/airplay-cli/blob/v0.5.30/src/ap2_client.c#L3892-L3913)
uses a time window for passive Shairport receivers. It reported `ready`
in the same setup; this is not a two-way clock-accuracy measurement.

The accelerated provider exercise is a third, network-free stress test:

```bash
python -m tools.ap2_timed_virtual --seconds 28800 --interrupted
python -m tools.ap2_timed_virtual --seconds 28800 --interrupted --implicit
```

Omit `--interrupted` for continuous audio. Each eight-hour **virtual**
run checked 1,440,000 responses and 5,123,520,044 bytes, including an
intentional RTP wrap. With interruptions it rejected 960 late records.
This tests the local cursor across 4 GiB, not the physical player's offset
width, battery, network behavior or ability to stream for eight hours.

### Two-room provider pressure

From the source checkout, run these deterministic tests without a receiver,
container, credentials or network:

```bash
python -m tools.ap2_timed_pressure --scenario slow --seconds 600
python -m tools.ap2_timed_pressure --scenario future --seconds 6
python -m tools.ap2_timed_pressure --scenario boundary --seconds 28800
python -m tools.ap2_timed_pressure --scenario stalls --seconds 28800
python -m pytest -q tests/test_airplay_timed_pressure.py
```

Two independent providers share a virtual clock. A pulls every 20 ms
using explicit 64-bit offsets; B starts at zero and then omits offsets.
Each request fits one APRT packet. The probe checks the room and block
marker in every stereo frame, APRT time, discontinuities and cursors.
For the two deliberate failures, `PASS` means B failed at the expected
block with the expected reason and A kept delivering fresh data.

- **slow**: skipping every hundredth pull without catching up filled
  B's serialized queue after 588 s. Its peak was 294 × 3,558 =
  1,046,052 bytes before `connection_buffer_overflow`
  (`APSERVER_BUFFER_FULL`). Pending PCM peaked at only 3,528 bytes.
  A completed 30,000 pulls, 599 strictly after B failed.
- **boundary**: B's blocks become eligible 2.96 s after submission
  (presentation timestamp minus the provider lead). The first 148
  blocks occupy 522,144 of 524,288 pending bytes. Previously, if the
  producer ran before the pull at that exact instant, block 149 failed
  even though block 1 was due. The provider now moves eligible PCM before
  declaring the pending queue full. Neither byte limit changed.
- **future**: moving eligibility just 1 ns later prevents that drain.
  Block 149 correctly triggered `preroll_overflow`
  (`PRODUCER_BUFFER_FULL`) with zero serialized bytes.
- **stalls**: every five seconds B catches up after 420 ms without
  pulls. A second 420 ms backlog crosses PAUSE and must be discarded.
  The probe checks paced silence, rejects old queue records and requires
  fresh timed audio on resume. For both nonfatal scenarios it issues
  END and models the guarded owner's discard while a pull is reserved.
  Neither that reservation nor late PCM may be used after stop.

In both eight-hour virtual runs A verified 1,440,000 responses
(5,123,520,044 bytes), including 49 pulls strictly after B stopped.
At the eligibility boundary B verified 1,439,802 responses without a
terminal failure. With repeated stalls B verified 1,318,990 responses
and rejected 11,521 stale records. Its serialized queue peaked at
78,276 bytes (22 packets). Both B cursors also crossed 4 GiB.

These are injected scheduling conditions, not measurements of the
earlier ARM64 failure. Similar durations do not identify a cause. The
providers are interleaved in one process: there is no native sender,
socket scheduling, Wi-Fi, device or acoustic timing in this test.

## Volume and the earlier double attenuation

The legacy MP3 pilot offers two mutually exclusive policies:

- `volume_mode=software`: Shairport applies a bounded software curve and
  BASSWIESN does not forward the same slider position to the radio;
- `volume_mode=radio`: Shairport is configured with
  `ignore_volume_control=yes`, and BASSWIESN performs the guarded radio
  write/readback transaction.

The receiver contract emits no software volume curve in radio-forwarding mode,
and the controller refuses forwarding unless the receiver attests
`volume_mode=radio`. This prevents applying one Apple volume value once to PCM
and a second time to the radio. Hardware loudness calibration and independent
per-room acceptance remain manual checks.

## Required physical measurement

For one room and then two rooms, record separate timestamps for:

- Apple Play/Pause/slider action;
- receiver observation publication;
- controller hold/release acknowledgement;
- radio source and `PLAY_STATE` readback;
- first/last audible sample;
- two-radio skew immediately, after 10 minutes and after a long soak.

Only the audible sample measurement can establish the physical latency. A
receiver event, HTTP 200 response, MP3 byte counter or `PLAY_STATE` alone cannot.
