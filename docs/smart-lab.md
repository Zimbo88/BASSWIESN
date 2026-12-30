# Radio tools · LAB

Open **LAB → Radio tools**. Expanding a section does not discover radios,
start playback or change a setting. Choose a saved report for diagnosis
without a radio, or request a fresh status for one room. These are different
sources of evidence: yesterday's amplifier warning is not today's diagnosis.

## What can I check?

| # | Question | Where and what the result means |
|---|---|---|
| 1 | Is the battery preventing playback? | [Battery, amplifier and clock · XML](smart-diagnostics.md): saved charging, temperature, communication and audio-disable flags. No live battery probe. |
| 2 | Has the amplifier reported a fault? | The same panel recognizes an explicit amplifier event. For a silent room, first check [Playing but no sound?](firmware-lab.md#playing-but-no-sound) in the radio inspector. |
| 3 | Did Wi-Fi reconnect? | [Inspect Wi-Fi](firmware-lab.md#inspect-wi-fi) for one room now. Use [logs](smart-timeline.md) for disconnect episodes, signal changes and network readiness. |
| 4 | Are rooms synchronized? | [Observe multiroom](firmware-lab.md#observe-multiroom) to compare current roles and player states. Compare zone clocks in up to four saved logs. Neither measures acoustic synchrony. |
| 5 | Did the player adjust latency? | The [timeline](smart-timeline.md) compares buffer settings in one stream and separates capacity, low warnings, underruns and refills. No automatic tuning. |
| 6 | Is native setup complete? | Radio status or saved XML: configured, configuring, not configured or unconfirmed. This is separate from BASSWIESN setup. |
| 7 | Can I seek within a track? | [Remotes](smart-player.md): preview a position for an eligible on-demand track; no seek command. |
| 8 | Which preset was selected? | Both remotes cross-check the reported slot with its current content. The inspector can also observe a single selection event. |
| 9 | Can I return to my last source? | Radio status lists return operations reported by the radio. None can start playback here, even if a station matches. |
| 10 | Is this an ad? | Both remotes respond to an explicit ad flag. They do not identify ads by title, skip audio or patch the radio display. |
| 11 | How long should the radio wait? | LAB station start: select connection and buffering deadlines for one offer. |
| 12 | Why is my standby clock dark? | Radio status or saved XML: an enabled clock with brightness zero gets a warning, not an automatic change. |
| 13 | How would a doorbell interrupt playback? | [Announcements](smart-announcement.md) offers a simulation and a separate, opt-in MP3 interruption. [Compare actual readings](firmware-expansion.md#compare-an-announcement) around an independent event. No native notification request. |
| 14 | Is the radio in mono? | Read the advertised DSP mode, [check a stereo pair](firmware-expansion.md#inspect-a-stereo-pair) or [compare mono and stereo](smart-stereo.md) locally. These tools don't change the radio. |
| 15 | Who supplies the track information? | LAB station start: request a stream metadata policy for one offer. Verify separately whether the firmware honors it. |

## Read a room and identify the last station

In **Radio status and last source**, choose **Load saved rooms**, select a room
and press **Check status on radio**. BASSWIESN checks identity before and
after reading the supported URLs, capabilities and eligible status reports.
The optional reads are `/soundTouchConfigurationStatus`, `/clockDisplay`,
`/DSPMonoStereo` and `/recents`. Missing or ambiguous results do not grant
permission to change anything.

The three native return commands do not say which source they would start.
BASSWIESN never calls them. Instead, it checks the newest entry reported by
the room. Tied timestamps, mixed devices, an account-bound entry, another
source or an ambiguous catalog match mean **no station suggestion**. It does not
silently try an older entry. The station must be a local Internet radio
station with matching name and location.

The last selection is for reference only. **Return from standby is disabled**:
the radio can exceed the volume limit as it wakes up. The server also blocks
this start (`STATION_CEILING_WAKE_UNSAFE`); a matching station does not make
waking safe. To listen, turn on the radio yourself and check its volume.
Select the station in **Stations** or confirm a separate replay under
[Recently listened](lab-workbench.md) if it is listed there.

## Compare two starts without editing a preset

In LAB, select a saved station in **Stations**, leave the backup stream
off and expand **Tune this start · LAB**. Use a public direct MP3 or AAC
stream, not a playlist, signed query URL or LAN address. First use the
default settings, then change just one field and repeat the normal
confirmed start. Each test can contact the stream and play audio.

| Setting | Standard | Alternatives |
|---|---|---|
| Connection / buffering | 20 / 30 seconds | 10 / 15 or 20 / 35 seconds |
| Stream metadata | No override | `IGNORE` or `REPLACE` |

The offer sets BMX `connectingTimeout`, `bufferingTimeout` and optionally
`useMetadata`. Deadlines are not buffer depth or a target startup time.
The first matching request can consume the offer within 30 seconds.
It is not a permanent station setting. Check the actual title and artist
at start and on a track change; a parsed response alone does not establish
which policy the radio applied.

## Interpreting provider reports

The service reader now recognizes `serviceAvailability/services/service`
with `type` and `isAvailable`. A named provider marked available is not
proof that a stream is reachable. Conversely, an unavailable service
does not make the entire radio offline. Keep the provider, stream, player
and amplifier observations separate when comparing a failure with a log.

## Manual acceptance still required

Record model and firmware for each supervised test. Compare the room report
with the device and verify that the last selection remains disabled and
reading the status does not change the source or volume. Compare identical
station starts on an already switched-on radio with and without overrides. Keep
native seek, arbitrary source changes, native notification playback and DSP writes
disabled until their request, readback and recovery paths are verified.
The automated checks use fixtures and simulated devices.
