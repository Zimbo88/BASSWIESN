# Two radios, two channels · LAB

This is a short listening experiment for two independent radios, including
models that do not advertise native pairing. It does **not** make a permanent
pair, use the SoundTouch zone clock, change a DSP profile or install firmware.
Both radios must already be eligible for guarded playback. A matching model
name or successful HTTP response alone is not enough.

## Try it

1. Use a Linux server with the Web and cloud services running as the same
   user in the same network namespace, FFmpeg and the libmp3lame encoder.
   Each radio must independently play a saved BASSWIESN radio station at
   volume 1–5, within its configured limit. No mute, standby or group.
2. Open **LAB → Stereo and announcements → Virtual channels and wireless
   trial**. Leave the input empty for two short test pulses. Set trim to
   zero. **Generate channels** and check **Quiet preview** first. An
   optional input is a stereo 16-bit PCM WAV at 44.1 or 48 kHz, up to 30 s.
   The local preview never sends the recording.
3. Open **Wireless trial on two radios**. Choose the left and right rooms
   separately. **Check both radios** reads both actual states. Verify the
   names and levels. The preview expires after 90 seconds; changing the
   order or either source requires a new check.
4. Only after explicit confirmation does **Send once and return** send
   the sample to your BASSWIESN server. It briefly interrupts both stations.
   Listen for left only, then right only one second later. No volume
   commands are issued. The station returns at the live edge; missed
   programming cannot be recovered.
5. Check both return results. After cancellation or a lost browser connection,
   read each radio again. Previously buffered sound can still play briefly.
   If a user changed a source, level or group, BASSWIESN must not overwrite
   that choice. A failed return requires manual reconciliation, not another
   press of the trial button.

## What the server can prove

The server rechecks identities, profiles, protection, solo state, the
station catalog and actual volume before dispatch. It uses the existing
backed-up selection path. Each side gets a short-lived MP3 stream containing
only its channel duplicated into both outputs, at one quarter signal gain.
Only the matching radio address can request that side. The two HTTP
consumers receive silence until both have connected and the players have
reported the expected selection. The server then paces equal-duration
blocks on one clock. It does not record a new permanent station.

A disconnect, stale state or missed programme deadline interrupts the
trial. Return is attempted separately for each side, only while the matching
session is still in control. A server crash cannot guarantee return.
“Both streams delivered” means that both consumers opened the streams
and the server fed the programme. It says nothing about amplifier output,
the delay in either decoder, or long-term clock drift.

## Before considering a firmware change

The 27.0.6 family contains common group logic but distinct audio profiles.
The SoundTouch 10 has dedicated side-specific profiles. Saved SoundTouch
20, 30 and Portable observations do not advertise left/right pairing.
One Portable configuration flag alone contradicts neither the missing
side profiles nor the actual negative capability responses. A mono/stereo
setting for one enclosure is not a two-enclosure channel assignment.

A native solution would need model-specific evidence that both channels
survive distribution up to a point where the local device can select one
**before** its own speaker tuning. If the member only receives a downmix,
no downstream channel switch can recover the lost separation. Do not copy
another model's amplifier or DSP profile. Begin with two identical devices
and verify rollback to normal output after a partner disappears, source
change, standby and reboot. No native modification is part of this test.

## Acceptance

Automated tests use simulated devices with real local encoding and streaming.
On physical devices, record the test pulses on separate channels of one
recording clock. Use the [timing check](firmware-expansion.md#adjust-timing-and-test-a-dropout)
with zero trim. Repeat after returning to the stations. Compare offset
and leakage across runs, then repeat with the rooms swapped. A fixed trim
can correct a stable offset, not changing drift. Check display, volume and
station on each device after the trial. Hardware acceptance remains open.
