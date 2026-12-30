# Firmware functions: twelve LAB checks

These tools separate four kinds of evidence: saved records, a manual radio
read, local audio processing and a test heard by a person. No page load
starts discovery, plays audio or contacts a radio through these controls.
Three separate, confirmed LAB actions can interrupt playback: an album
start, an MP3 announcement and the two-radio channel trial.

| # | Task | Available now | Boundary |
| --- | --- | --- | --- |
| 1 | [Explain firmware codes](radio-watch.md) | Search all 337 names in English and German | Four numeric aliases need the event name. |
| 2 | [Trace battery changes](firmware-accessories.md) | Compare saved charge readings, power transitions and faults | Not a live poll or a battery replacement recommendation. |
| 3 | [Select a NAS library](native-media.md) | Choose among ready accounts and recheck the account while browsing | No account identifiers in the UI; no silent fallback to a different library. |
| 4 | [Open an album and play in order](native-media.md) | Play local files here or explicitly select an eligible album on a radio | A matching track confirms a start, not the whole album. |
| 5 | [Check Bluetooth](firmware-accessories.md) | Compare the pairing count with the connection and player state | Does not pair or forget a phone. |
| 6 | [Observe device changes](radio-watch.md) | Start a bounded sequence of event and readback windows | Gaps are possible; not a permanent background service. |
| 7 | [Diagnose a physical remote](firmware-accessories.md) | Read capability and component flags; inspect captured key sequences | A sender label does not prove a physical keypress. |
| 8 | [Compare announcement state](#compare-an-announcement) | Compare actual readings or separately [try an MP3 interruption](smart-announcement.md) | No native notification request. Only the MP3 trial can return to a live station. |
| 9 | [Inspect a stereo pair](#inspect-a-stereo-pair) | Compare two reported profiles, capabilities, roles and group identity | Does not create or remove a pair. |
| 10 | [Separate the channels](#separate-the-channels) | Render dual-mono WAVs or explicitly [try two radio streams](stereo-trial.md) | Independent receivers, not a native pair. |
| 11 | [Adjust timing and test a dropout](#adjust-timing-and-test-a-dropout) | Preview with independent levels and signed time trim; stop both on simulated failure | One local clock; does not measure wireless drift. |
| 12 | [Verify the integration](#verify-the-integration) | API, browser and signal checks with fixtures | Real-device acceptance remains separate. |

## Compare an announcement

In **LAB → Stereo and announcements → Check stereo pair or announcement**,
load saved radios, select only the first one and press **Measure before**.
Leave the second selector at **No partner**. After an independently
initiated event ends, select **Compare afterwards**. Do not select another
room between reads. No event is triggered by BASSWIESN.

Each sample checks the identity at both ends and reads the player on
both sides of the volume sample. A station change or a moving volume
target is not a stable baseline. The comparison uses an opaque,
process-local fingerprint of device, source, account and location.
Restarting the server or switching workers can invalidate it. If the
selection changes, take a fresh baseline instead of trying to undo the
change. A volume difference alone cannot distinguish a manual adjustment
from a failed restore. Matching readings do not prove that the event was
audible, that it caused the transition or that a track resumed in position.

The firmware describes a notification operation and a resume volume;
neither establishes a supported sending identity, request, stop or
rollback contract for each radio. A listed route is only a candidate.
Portable units are not classified as confirmed notification targets.

## Inspect a stereo pair

Select the intended **left** and **right** radios and choose **Check pair**.
Selection order is not a command. Both targets must be distinct, eligible
for inspection, and bound to their saved identities and addresses. The
service does not follow any devices named by the radio. An out-of-scope
zone member or a failed identity check blocks the result.

- A SoundTouch Zone coordinator distributes audio. It is not necessarily
  the left speaker. A zone alone does not establish a stereo pair.
- The narrow candidate profile is SoundTouch 10, Rhino, SM2, product
  0x0939, firmware 27.0.6.46330.5043500. Both units must report stereo
  capability and list the relevant group operations. A profile match
  does not add a write permission.
- The group read is limited to eligible units advertising stereo and the
  read route. It is not probed on a Portable. Both responses must agree
  on the group, coordinator and exactly one left and one right member.
  A cloud-only, partial or connecting status is not a confirmed pair.
- A swapped result reports the existing orientation relative to your
  selection. It does not swap hardware channels. Confirm acoustics separately.

Both checks use a single explicit `POST /api/lab/audio/observe` with
`confirm: true` and one or two saved `device_ids`. The radio operations
are bounded reads, never group creation or playback. The response omits
raw XML, group IDs and addresses. The browser discards results when you
change the selection or leave the panel.

## Separate the channels

Under **Virtual channels** leave the file field empty to generate a short
pulse first on the left and then on the right, one second apart. Or choose
a local stereo WAV file (PCM 16-bit, 44.1 or 48 kHz, at most 30 seconds,
6 MB including headers). The audio stays in the browser unless you confirm
**Send once and return** in the [wireless trial](stereo-trial.md).

Choose **Generate channels** and then **Quiet preview**. Use headphones
at low volume to check the assignment. OS mono playback and audio
enhancements can change what you hear. **Save left** duplicates only the
left signal into both channels of a WAV; **Save right** does the same for
the right. The files are for offline analysis, not a radio codec claim.
Any change to input or controls discards both prepared downloads.

## Adjust timing and test a dropout

A positive trim delays the right channel; a negative trim delays the left.
If the right side arrives 15 ms early in a separate measurement, start with
+15 ms. The limit is 100 ms in either direction. A silence pad preserves
the tail of each channel. Both outputs have the same number of frames.
Swap changes the source assignment before adjusting the level of each
output. A level of 50% is half the sample amplitude, not a radio volume.
The quiet preview has an extra gain reduction that is not in the files.

To estimate the offset, start with zero trim, equal gains and no swap.
Capture the two **separate** outputs into the left and right channels of
one stereo PCM WAV on a common recording clock. Select it as the measurement
file. **Measure pulse** runs in the browser without microphone access or
upload. It checks for one isolated 600 Hz pulse of the expected shape on
each side. It subtracts the intentional one-second interval from the
distance between the energy centres. A right channel arriving 20 ms late
gives +20 ms and suggests −20 ms (delay the left). The tool does not
change the controls. The dB value compares recorded pulse energies, not
calibrated loudness. Reversed channels require a routing check first.
Clipping, room noise, mixed channels, missing pulses and offsets outside
the range can prevent a measurement. A single capture cannot establish
absolute latency or stability over time.

**Simulate dropout** terminates both local sources. Closing the panel,
leaving LAB, hiding the page or changing an input also stops the preview.
The browser never creates a zone, forwards files to a radio or retries.
An actual two-radio renderer would need independently addressed outputs,
a shared clock or continuous drift compensation, measured channel alignment,
and verified per-room recovery if either radio switches source. Two HTTP
starts or a conventional multiroom group do not establish this.

## Verify the integration

- API tests: `tests/test_audio_lab.py`, `tests/test_radio_watch.py`,
  `tests/test_native_browse.py`, `tests/test_accessory_history.py` and
  `tests/test_firmware_accessories.py`. Use the normal isolated test database.
- Browser tests include mobile layouts in Chromium and WebKit. They use
  simulated rooms, local test media and no real device writes.
- Signal tests: `node --test tests/js/stereo-engine.test.mjs`.
- On hardware, compare output against two known non-paired radios and,
  separately, a pre-existing compatible pair. Reverse the selectors;
  verify that reported sides change and no membership changes. Compare
  an existing notice with the state before and after it. Use the linked
  checklists for NAS, event, battery, Bluetooth and remote acceptance.
  A software pass never counts as hardware acceptance.
