# Radio inspector

See the [twelve LAB checks](firmware-expansion.md) for stereo roles, channel
tests, notification comparisons, library playback and diagnostic coverage.

Open **LAB → Radio inspector → Load saved radios** and choose a room. Loading
the list uses the saved inventory, not discovery. Each diagnostic button
authorizes one bounded observation of that device. Nothing starts on page
load. No new radio write, pairing action, scheduled job or firmware image is
part of this feature. These are development tools, not hardware acceptance.

## Radio Intelligence: “Service not available”

Choose **Inspect services and wake volume** before changing a preset or
restarting the radio. This takes one snapshot. The radio must list each
requested path exactly once in `/supportedURLs`. Only `/now_playing`,
`/volume` and `/serviceAvailability` can be read from that list. A second
`/info` checks the room again because some service replies omit the ID.
No provider, station URL or account is contacted by this check.

* **Source:** selection is not evidence that the audio stream is working.
  Standby and a rejected source are not active services.
* **Service:** if local internet radio is selected but Bluetooth reports an
  invalid source type, expand **Other services not selected** to see it. That
  Bluetooth error does not explain an internet radio outage. Conversely, if
  the selected service reports unavailable, look for its specific reason
  before changing the preset. An unlisted or contradictory status is unknown.
* **Level:** zero, mute and a target that differs from the measured level are
  distinct observations. The model's wake thresholds are a reference, not a
  measurement of a past volume change. See [Smart Volume](DEVICE_TRANSACTIONS.md#smart-volume).

**Observe next change** and the local log reader share a catalog of 45
recognized firmware error names. Numbers 1003, 1004 and 3908 each have two
meanings. Only an explicit matching name can disambiguate them. A reason is
not an HTTP status or authorization to retry. Unknown text is not forwarded
to the inspector. Test with simulated replies; verify menu availability
and readings against the individual hardware before relying on them.

## Playing but no sound?

Leave the radio in the problem state. Choose **Playing but no sound?** in
the inspector. It reads `/info → /now_playing → /volume → /now_playing → /info`
for **one** saved room. Nothing is played or adjusted. The middle sample
cannot explain a different selection: a changed source, account, location
or player state invalidates the combined observation.

1. Check standby, rejected source, pause, stop and buffering first. None
   of them establishes ongoing playback.
2. Read the actual level and mute flag. Zero, mute and a change in progress
   have different meanings. A missing value does not mean zero. Check the
   level before unmuting; do not turn up a silent speaker to diagnose it.
3. Check for a setup lock, a pending or failed local provider release or
   audio withheld in the last five minutes. These are BASSWIESN observations,
   not amplifier states or proof the current session was blocked.
4. If the radio reports playback at a nonzero, unmuted level, the result
   remains **unexplained**. The firmware distinguishes user and internal
   mute; the public volume read does not report both independently.
   Compare [saved XML](smart-diagnostics.md) and [time-ordered events](smart-timeline.md)
   for that room. An amplifier mute transition can be normal; a fault or
   battery audio block is a different report.

## Inspect Wi-Fi

Select one saved radio in **LAB → Radio inspector → Inspect Wi-Fi**.
The inspector reads `/info → /networkInfo → /netStats → /info`. It never
requests a profile, starts a site survey or changes network settings.
If the identity or module profile changes, discard the observation. Missing optional
data leaves that reading unconfirmed; it does not mean Wi-Fi is off.

- Interface rows describe one instant. A connected station can coexist
  with an idle second interface. Neither row order nor a saved profile
  count establishes an outage. Multiple plausible stations are ambiguous.
- Some radios call their active wireless interface Ethernet. If both
  responses identify a single interface with matching name, IPv4 and MAC,
  and the wireless statistics show a running interface with an SSID, LAB
  explains the shared label. The identifiers stay out of the report.
  Without that match, keep both observations separate. Neither an Ethernet
  label nor a signal reading proves which route carried a stream.
- Signal labels are categories, not percentages. A frequency of zero gives no
  channel hint. A hint on its own cannot establish a router channel change.
- For intermittent failures, use the [saved timeline](smart-timeline.md)
  to distinguish association, network readiness and playback events.
- The last hint identifies the research path, not whether a patch is installed.
  The SoundTouch 30 SCM trial is emulation-only. Portable SCM needs separate
  observations on battery and mains power. SoundTouch 20 SM2 uses a different
  platform. Unknown builds have no matching recovery profile. None of these
  results starts a repair or proves a change of router channel.

## Responding to an observed change

**Device changes → Watch changes** listens only when asked. Group and
zone events invalidate an affected room preview. If the selected radio
advertises exactly one `/getZone`, a burst prompts at most one read of
that radio's role per sample. The UI never follows peer addresses from a
notification. This cannot establish that all members agree or sound in sync.

Critical reports such as amplifier faults and battery temperature events
stop the window early. Only allowlisted codes are displayed. An unknown
code is not mapped to a guessed cause. The selected identity is checked
again before results are returned.

In the open native library choose **Watch for 6 s and reload root on
change**. This option checks identity on either side of one bounded
event window. A catalog or library hint can trigger one root read.
Unrelated events do not trigger catalog requests. Critical reports,
connection or account changes suppress the reload. Without this explicit
action, a relevant change only invalidates old results. A quiet window
does not prove that the NAS is unchanged: some names occur in firmware
descriptors but may never be delivered on a given device.

## Observe multiroom

In LAB mode open **Multiroom → Observe multiroom → Load saved radios**.
Choose two to eight rooms and start observation. This does not create,
repair or dissolve a group. The browser requests at most six snapshots in
one minute, with at least ten seconds between a reply and the next request.
The times in the list are browser receipt times, not synchronized radio
clocks. Stop, change the selection, hide the tab or leave the view to stop
future samples. An in-flight read may finish on the server.

Each snapshot is one `POST /api/lab/firmware/zone/observe` with
`{"confirm":true,"device_ids":["ROOM-A","ROOM-B"]}`. All targets are checked
before opening a transport. Rooms are read in parallel under a 12-second
deadline. Within each room, `/info` brackets `/getZone` and `/now_playing`.
The master must list its members. A member can report only the master.
An unselected participant makes the observation incomplete; the application
never follows an address received in zone XML.

Look for a master change, conflicting membership or the name of a room
that reported buffering. A confirmed topology can coexist with a failed
player read. A buffering sample is not a buffer underrun. Neither a matching
group nor matching player states prove that speakers sound aligned. Short
changes between samples can be missed. For hardware acceptance, compare
the room roles and playback with the actual radios and listen separately.

## 1–2. Event reception and feedback

1. **Receive a notification.** After a manual request and matching
   `/info`, the server opens the local event channel on port 8080 using
   `gabbo`. A fixed address, identity and device policy are checked. The
   connection is not redirected, proxied or repeatedly re-opened.
2. **Observe next change.** The first update ends the subscription. Volume
   and player state are read back separately; other topics are hints only.
   The passive window lasts up to eight seconds including connection setup.
   A greeting or activity marker does not restart it. `NO_CHANGE_OBSERVED`
   means no change notification arrived before the receive deadline on an
   open channel. This can happen in standby and neither proves nor disproves
   reliable delivery. A transport timeout, disconnect or unexpected frame
   is reported separately. The overall 12-second budget includes identity
   and read-back. If changing rooms,
   the browser discards a late result. A previous read can still finish
   on the server. No notification confirms audible output.

## 3–6. Equipment and inputs

3. **Inspect audio.** Only explicitly advertised DSP, tone and speaker-level
   paths are read. Check the current value and range. Sliders simulate a
   different setting in the browser; there is no Apply button. A malformed
   or inconsistent step is not converted into an editable range.
4. **Inspect Bluetooth.** Compare stored pairings, the selected source's
   connection and playback. A missing count does not mean zero. A connected
   phone can be paused; a paired one need not even be present. See
   [accessory checks and power history](firmware-accessories.md) for what
   each observation establishes.
5. **Remote labels.** Give AUX a name such as Turntable. In LAB, check
   **Remote → More buttons** for the selected radio. The browser stores
   labels by stable radio ID and input, not by IP or account. Save an empty
   value to remove one. Shared browser profiles share these preferences.
   This does not rename a source on the radio.
6. **Stereo capability.** Read the explicit `lrStereoCapable` flag. Missing,
   conflicting or unrecognized values mean unknown. It neither creates nor
   proves an active stereo pair. SoundTouch Zone is a separate mechanism.

## 7–9. Device diagnostics and long-running displays

7. **Wi-Fi profiles → Read.** The existing manual read now summarizes profile
   count, interface and signal instead of dumping network names. A nonzero
   frequency on a known grid while the interface runs gives a *calculated*
   channel hint only. Zero, inactive or missing data are not channel evidence.
   A single snapshot does not prove a router channel change or clear a pending
   write reconciliation.
8. **BatteryMonitor → Status.** The software probe does not measure charge.
   Unknown presence is distinct from absence. Software classification requires
   both a recognized file digest and matching probe bytes; a partial match
   cannot confirm a patch. There is no new background polling.
9. **Display emulator → Langzeitvergleich · OLED.** From a development
   checkout run `python tools/display_emulator.py` and open the printed
   loopback address. Compare 49 and 50 days. The current relative timer
   rejects 4,294,967,000 ms from its origin. The wider model simulates
   longer playback, standby dimming, clock expiry and recovery after a time
   reversal. No existing patch binary, approved fingerprint or installation
   procedure is changed. Hardware layout and long-term behavior remain open.

## 10–12. Selection and metadata

10. **Read recent selections.** Show up to ten entries in radio order for
    the requested device only. No account or media location is displayed.
    Mixed identities invalidate the result. A selection does not enter
    listening history, and cannot start playback.
11. **Track.** Start with `/now_playing`. When the radio advertises
    `/trackInfo` and the selection is identifiable, compare the state before
    and after reading it. A changed selection or track discards the result.
    A structured `nowPlaying` response can supply track details; a free-form
    `trackInfo/text` response stays separate. A programme announcement is
    not automatically an artist or song. This does not modify the radio display.
12. **Station information.** The compatibility endpoint `/stationInfo`
    no longer returns the first catalog row. A current, unique local provider
    selection must match the request peer and known inventory. Stale,
    conflicting, protected, private or ambiguous records give the neutral
    five-field response. No artwork URL is exported here. This is a server
    correction, not a radio command or an additional LAB control.

## Why did playback stop?

Press **Inspect playback stop** before restarting a station to check the
current player state and stop markers. For transient errors, use **Observe
next change** or review a saved log: examples are a disconnected source
(1041), an audio URL, decoder, timeout or playlist error (3101–3104), or a
provider HTTP or JSON error (4501–4502). A snapshot with no error does not
exclude a past interruption.

An explicit `inactivityTimeoutExpired` marker differs from a configured
timeout. It and `userAccountSuspended` block automatic reconnect attempts;
an ambiguous marker also blocks the restart without confirming the cause.
A local HTTP 503 when BASSWIESN withheld audio for the same radio in the
last five minutes is a separate clue, not proof it caused this interruption.
Use the [listening workbench](lab-workbench.md) to compare saved events.

## What can this room control?

**Inspect hardware remote** checks advertised Lightswitch support and
whether the component entry has a serial number. Neither proves pairing.
The [saved history](firmware-accessories.md) can match a press with a release
and identify pairing errors without sending a key or starting pairing.

**Bluetooth and stereo channel** reads the reported connection state when
Bluetooth is selected. Pairing count alone cannot show an active connection.
A zone member's LEFT, RIGHT or NORMAL assignment is independent of which
room coordinates the group. No channel assignment is inferred from volume.

**Inspect audio** checks for balance in `/capabilities`. Use **Balance**
to check the separate `/supportedURLs` list. A route alone is insufficient:
the radio must report availability, bounds and an actual value in range.
Moving the preview does not write that value to the radio.

Both remotes check a radio-reported preset number against its current
content. Without a number, only one matching slot may be shown. Neither
proves a physical key was pressed. Elapsed and remaining time are snapshots;
the [seek preview](smart-player.md) is local. For setup, standby clock
and saved fault checks see [Radio tools](smart-lab.md). Previous, next,
shuffle and repeat depend on what the current selection reports. See the
[radio library](native-media.md) for catalog queries and local favorites.

## Verification boundary

The Bluetooth pairing count and **Multiroom → Status → Output latency**
are optional. With model and firmware information, the radio must advertise
the exact path once in its live `/supportedURLs` list. A missing directory
(HTTP 404) or incomplete profile permits a single compatibility read.
An unlisted path differs from a path returning HTTP 404. Neither is a
measurement, nor does either disable Bluetooth or zone synchronization.
Output latency is not the selected `/rebroadcastlatencymode`.

The process pauses these optional reads per radio, address, profile and
path for 15 minutes after an unlisted path or HTTP 404, and for one minute
after a timeout or unreadable response. A paused check shows the prior
reason, not a fresh result. No value is cached and no retry is scheduled.

The manual inspector uses `POST /api/lab/firmware/{device_id}/{operation}`
with JSON `{"confirm":true}`. Operations: `events`, `audio`, `bluetooth`,
`stereo`, `recents`, `track`, `media`, `connections`, `balance`, `recovery`,
`intelligence`, `silence`, `wifi`, `bluetooth-check` and `remote`. The original
`bluetooth` operation remains available for a count-only check.
Inspect the report status and each individual
reading: HTTP success only delivers a report. A saved LAB mode is required;
normal administration protections still apply. The inspection does not
grant a general URL, transport or automation token.

Offline tests use synthetic radios and isolated loopback services. On real
hardware, verify one unprotected room at a time: record the model and
firmware, compare readings with the actual controls and screen, then check
one different model for unavailable features. Check that the selected room
and audible playback are unchanged after reads. Verify the default station
response separately from a real provider selection. A simulation is not
evidence of a firmware update or hardware approval.
