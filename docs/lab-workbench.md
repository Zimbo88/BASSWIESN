# LAB listening workbench and offline practice

Open **LAB → Listening workbench** to inspect saved observations. No update or Pi
installation is performed by opening it. Easy and Standard do not expose it;
every workbench API also requires the saved LAB mode. Mode selection is a
feature boundary, **not a substitute for authentication or a guest role**.

For explicitly requested readings from a radio, see the separate
[Radio inspector and offline display comparisons](firmware-lab.md).
For saved scenes, timers, the music diary and network diagnostics, see
[LAB → Radio hub](LAB_RADIO_TOOLS.md).

## Tools

1. **Playback diagnosis:** compare saved control, playback, provider, reporting
   and restriction observations. Warnings are independent. Reporting failure,
   expired metadata or an inactivity deadline alone does not establish why
   audio stopped. The conclusion remains “Cause not established”; no automatic
   restart or repair is attempted. A chronological event window retains up to
   the newest 100 events over 1–168 hours and explicitly reports truncation.
2. **Metadata origin and freshness:** inspect saved station/title/artist/album,
   provenance, age and presence of an artwork reference. Records older than
   five minutes, future timestamps and mismatched sources are identified.
   Source equality does not prove session equality. No external image is
   fetched by this panel; artwork failure is not playback failure.
   Expand **Why is there a clock instead of a song?** to compare the
   chosen display fields and clock mode with the last saved station metadata.
   A station can send a programme description instead of a song. Missing,
   stale or failed observations differ from a report with no track. ICY and
   separate programme data are distinct sources. This is not a screenshot,
   proof of patch installation or a test of the audio. A SoundTouch 10 has
   no text display.
3. **Recently listened:** up to 40 distinct stations from the newest 2,000
   confirmed non-internal history records. Deleted/unmapped stations remain
   visible but cannot start. Replay uses the current Station mapping, never a
   historical expiring URL. A revision check rejects a changed mapping.
   **Switch on the radio yourself and check its volume first.** The
   confirmation names the radio, station and maximum start volume. Replay
   requests at most **1**; a device already at 0 stays at 0. An evening limit
   of 0 on this radio also takes precedence. The existing playback transaction
   checks identity, policy, the audio lock and actual device readback. This is a
   real playback action, **not automatic restore** of a previous source or
   volume. Hardware audio acceptance is still pending.
   The last matching local station may also appear in a disabled button.
   **Return from standby is blocked** because the radio can exceed the
   volume limit before BASSWIESN can check it. This shortcut never starts
   playback. Use the separate **Recently listened** list as described above.
4. **Remote QR shortcut:** generate an SVG locally, encoding the current web
   origin and stable radio ID. No external QR service or LAN query is used.
   There are no administrator codes or credentials in the code, but the server
   address and radio ID are private household information. Opening the linked
   remote can query the radio. Reverse-proxy URL subpaths are not supported.
5. **Cached-state snapshots and differences:** save up to 10 diagnostic
   snapshots per radio, 200 globally, in the existing application database.
   Compare the saved subset against the current cache, export JSON with its
   SHA256, or explicitly delete a selected snapshot. No rolling deletion takes
   place when the limit is reached. Integrity is checked before export/compare.
   Labels and identifiers are omitted from exports; raw XML, URLs, account
   identifiers and arbitrary log payloads are never captured. Track/model text
   may still be personal: review exports before sharing. Observation timestamps
   and age are excluded from content comparison. This is **not a hardware
   backup**, configuration snapshot, rollback or EXACT restore certificate.
   The SHA256 covers the UTF-8 JSON `snapshot` object serialized with sorted
   keys, `ensure_ascii=False` and compact `(',', ':')` separators, not the
   pretty-printed download envelope or its optional local label.
6. **Listening CSV:** export 1–365 days of UTC history, with overlap clipping,
   bounded open intervals, explicit estimated durations and truncation status.
   The diary and CSV use the same per-radio intervals: a new session cuts off
   an older one. An open session requires a playback confirmation between
   its start and now; the estimate extends at most six minutes past that
   confirmation. CSV uses rolling UTC days, the diary local calendar days.
   Internal/unconfirmed/failed rows are excluded. Spreadsheet formula prefixes
   are escaped. No stream URLs, IP addresses or device IDs are exported; station
   names can still be personal. Durations do not measure audible output.
7. **Stream-format inventory:** inspect the saved codec/format hints of up to
   500 stations. MP3/AAC are candidates, not fresh playback confirmations. HLS
   is marked as requiring adaptation for this path; no native-HLS claim,
   stream probe or transcoder is started.
8. **Move music · Preview:** choose a different destination, then check saved
   states. The origin must be playing a mapped local radio station and the
   destination must look idle. The app checks both device policies and rejects
   duplicate IDs or addresses. A group hint or busy target blocks the plan.
   Missing, inconsistent or old evidence (over two minutes) cannot establish
   readiness. A missing group hint is **not** proof that a radio is ungrouped.
   Even the best result still requires live checks. Nothing is sent to either
   radio. The intended policy is to keep the target volume and leave the
   origin playing until the destination is confirmed. This is not a request
   to create a zone or to resume at an exact point in a live broadcast.

## Evening limit

On either remote in LAB, choose a radio and set **Evening limit** to 0–5.
Changing this preference sends no command. The choice is kept per radio in
this browser. It applies to explicit station and local Internet radio preset
starts through the remotes and station controls in LAB. **Recently listened**
also uses the same limit, with a stricter maximum of 1. Even with the evening
limit off, replay never requests an increase. For older clients, omitting
`safe_volume` or sending the integer `1` on this replay route now means
`{"ceiling": 1}`. This is different from an exact start volume:

| Radio before start | Requested ceiling | Optional exact setting | Intended volume |
|---|---|---|---|
| 2 | 4 | off | 2 |
| 18 | 4 | off | 4 |
| 0 | 4 | 3 | 0 |
| 12 | 4 | 1 | 1 |

With the ceiling off, the existing exact setting still means **set this
level**, which can raise the volume. The numeric field in Stations is
optional and clears on a room change. A different remote's control is not
silently reused. If a preference cannot be read, select it again.

The server reads the actual level under its device lock and uses the lower
value. An unsettled target volume, an unexpected group or a changed level
can block the start. The check is not atomic with physical button presses.
If the state diverges after a command, refresh the radio before deciding
what to do; it can still be muted. Do not retry blindly.

This is a **real playback action**, not a simulator, schedule or ongoing
limiter. It does not control hardware buttons, AirPlay, alarms, an existing
zone or group volume. It does not apply outside LAB.

## Plan music without playing it

* **LAB → Media/NAS → Local queue:** load up to 500 entries from the stored
  library. Filter by title, artist or album, add tracks and change their
  order. Refreshing compares against the returned catalogue, not the disk:
  an absent track may simply be outside that result. If your selection is
  missing after a refresh, choose a track again before adding it. A failed
  refresh cannot prove deletion. Reloading the page or leaving LAB clears the
  queue. No automatic playback, file scan or radio selection takes place.
* **LAB → Stations → Preview podcast episodes from RSS:** paste the RSS 2.0
  XML itself, not the feed URL (up to 256 KiB and 100 items). Select an
  episode to inspect a direct MP3/AAC address. Credentials and query strings
  are not accepted. The feed can be wrong: its dates, titles and audio
  hints are not a playback test. Nothing is downloaded or subscribed to,
  and there is no position tracking. Closing the preview clears the feed
  and selected address.

## Announcements are plans, not playback

The LAB API accepts a draft at `POST /api/announcements/preview`. It validates
the stored target, protection and limits without contacting a device. Volume
zero stays zero. The job endpoint additionally requires the experimental
announcements switch and an explicit confirmation; both requests recheck the
target. A plan records its local target, language and level but does not keep
the message text. Its event is `announcement_planned`, never playback started.
There is no speech engine, speaker command or automatic restore. Existing
historical entries have not been rewritten.

## Read a saved radio status

The status view separates network, provider, stream, playback, metadata
and reporting. It does not probe a radio to populate this overview. A missing
or stale reading is not a failure. The advice highlights the strongest stored
symptom, not necessarily the root cause. A network failure can supersede an
older positive player reading.

The seven-day history shows the latest recorded transport error, playback
warning/error and verified restart receipt for that radio. Up to 100 recent
restart batches are considered. The timestamp is the receipt update, not the
exact power-on time. Gaps in retained evidence are possible; this is not a
continuous uptime monitor.

## Compare a local station list

If a station fails, first check **LAB → Stations** for another saved version.
The alternatives panel compares up to 1,000 loaded entries and shows up to ten
other direct MP3/AAC candidates. It normalizes spacing, case and narrow format
suffixes, not region or programme names. The catalogue position identifies
the row even when the names match. Bitrates are hints, not measurements.
No link is opened, no audio is probed, and no preset is changed. Even an exact
name match is not proof of an identical programme.

For **one explicit start**, the separate station form offers a LAB backup
stream. Save a second direct stream under the same broadcaster name, select
the primary in the form, then choose its backup by catalogue position and
codec. Check that the programmes actually match. The default is Off.

Preview neither probes the streams nor plays anything. After confirmation,
the server checks the primary first. Only HTTP 404 or 410 can select the
backup. The selected stream needs a successful direct MP3/AAC response; a
timeout, server error, stale catalogue, or inconclusive result stops this
start before any radio command. Strict offline mode disallows this option.
Use public direct URLs without query parameters on standard web ports.

Only the selected entry goes through the normal guarded start, backup and
radio readback. A lost command reply is not a reason to send a second
selection. A stream response is not proof of audible output. The choice
does not rewrite a preset, monitor or switch ongoing playback, or affect
alarms, row shortcuts or other devices.

**I confirm the same programme** enables a different mode in the same form.
After choosing the backup, check the box only if you know it carries the
same programme, including the region. Both addresses must pass a bounded
public MP3/AAC check and lead to different endpoints. A failed check blocks
this start, **including** a 404/410; uncheck the box for the original
404/410 behaviour. Preview still makes no requests to stations or radios.

One manual selection authorizes the matching radio's first eligible BMX
request for up to 30 seconds. Only then can it receive two entries in
`audio.streams`, with the original URL retained as `audio.streamUrl`.
No extra selection, preset write or background retry is issued. A later
replay of that ContentItem receives the original single stream. The player
chooses the variant; BASSWIESN does not know which URL was decoded.
The contract is tested in simulation. On hardware, verify start selection
and behaviour after a mid-stream disconnect separately. **Automatic
failover is not established**, nor is a six-hour playback issue resolved
by offering alternatives.

Open **LAB → Stations → M3U / PLS**. Choose a UTF-8 file (up to 64 KiB,
100 entries). Only direct HTTP(S) addresses are accepted. Nested playlists,
HLS, credentials, query strings, IP literals and ambiguous entries are rejected.
The browser compares the list with the loaded catalogue, without uploading it
or fetching the streams. Refresh the catalogue first if another user edited it.

- A repeated address points back to its first entry in the file. A saved
  address cannot be added a second time under another title from this preview.
- The same title with another address can be a different bitrate or codec.
  File extensions are hints, not a listening test. FLAC, Opus and WMA station
  URLs cannot be imported here. This does not change local file support.
- Select one entry and fill an empty station form. Only **Save station** submits
  the address for server validation. It does not start playback or write a preset.

## One source, multiple receivers

In LAB select two to eight simulated readers. First run the check normally.
Then deliberately stall the last reader. A bounded queue should isolate that
reader while the others receive the complete data, checked by length and digest.
This tests distribution of 128 KiB of generated bytes, not music or timing.

Alternatively choose a late join. In this scenario the initial readers must
receive twelve synthetic MP3 frames. The last joins after frame one. The
next two frames depend on earlier bytes, so it must receive exactly frames
4–12. The two fault settings cannot be combined. One source must open once
and close cleanly. The screen only sends counts and simulation flags, never
addresses or uploads. Try the [local recording rehearsal](CLI.md#joining-a-running-stream)
to check actual audio files with a chosen entry position.

## Check a live playlist

A live playlist often lists the same audio several times as its window
moves. This LAB panel uses fixed examples only. **Normal progress** accepts
five distinct segments across four snapshots. Seven other entries repeat
earlier data, including one completely unchanged snapshot. **Stalled** stops
on the fourth non-final update without progress. **Gap** stops when a sequence
number goes missing. **Conflict** stops when the same number changes meaning.
The list count includes the rejected snapshot, but the segment counters
include only accepted snapshots. The panel neither opens audio nor takes URLs.

For actual local audio, the [offline CLI](CLI.md#replay-a-sequence-of-saved-hls-windows)
can replay a captured sequence after validating all lists. A separate
software test feeds windows on demand from memory and waits for MP3 output
before delivering the final window. Its reader retries a timeout only once,
before any bytes of that read reach the consumer. It enforces a three-second
target-duration ceiling, at most 8 MiB per full segment and 128 MiB total.
Closing the reader stops further polling. These are bounded experiments, not
continuous Internet streaming or a claim of native HLS support on a radio.

## Practise without a radio

Open **LAB → Practice and display profiles → Open offline tools**. This is a
separate, synthetic learning panel, not a live monitor. Choose one of seven
scenarios and press **Next observation**. You can restart the example at any time.

| Scenario | What it teaches |
|---|---|
| Connection lost | An old failed request does not describe the current connection |
| Address changed | Verify the device identity before trusting another address |
| Missing song information | Missing or old titles do not establish an audio failure |
| Reporting failed | Reporting retries and playback are separate observations |
| Provider unavailable | Compare provider and playback at the same time |
| Invalid source | Distinguish the source/account mapping from the stream itself |
| Group only partly joined | A master response does not confirm all members |

Each example has four observations. Explanations distinguish what is known,
what it could mean, a safe next step and what is **not** proven. Recovery in the
example is fictional. The panel performs no discovery, stream probe, radio
command or automatic recovery, and saves no simulated radio state.

### SoundTouch 10 without an OLED

In **Practice and display profiles**, expand **SoundTouch 10 · LED guide
(27.0.6)**. No simulator session is needed. Choose the indicator, its pattern
and what happened just before it changed. For example, a short indication
during volume adjustment can obscure the underlying source indication.
Watch what remains after the adjustment ends. The guide interprets manual
observations for this firmware family only. It cannot read the LEDs, prove
connectivity or confirm a group. No selections are saved or sent to a device.

## Reusable display profiles

In the same panel, enter a name, select the display fields and use **Move up** /
**Move down** to set their order. Preview a normal title, missing metadata or
long text. The preview uses the same title-line composer as the application,
but only fictional values. It does not promise a particular radio font or layout.

**Save profile** stores a layout in BASSWIESN, not in a radio. Up to 30 profiles
can be kept. A blank name or invalid field list is rejected. When full, review
and explicitly delete a profile; no old profile is silently removed.

To apply one later: stay in LAB, open a radio's remote, expand **Named display
profiles**, load the list, select a profile and choose **Copy to display editor**.
This changes only the visible draft. Check it, then use the existing **Save
display** button. That separate operation saves and reads back the per-radio
display preference. Profiles are not snapshots, backups or automatic restore.

## Clearer cached diagnosis

Expand a warning in the listening workbench to see its meaning, a safe next
step and the limit of the evidence. Entries are ordered by the earliest known
observation where a timestamp exists. Earlier evidence may be missing; order
alone does not prove causation. The feature never guesses a hardware defect
from a single timeout and does not replay writes.

Open **Connection and service checks** to see where to investigate first:

| Saved observation | Next step |
|---|---|
| Control unavailable | Check the device address and identity. An incoming report afterwards does not mean direct control recovered. |
| Address changed | A recent rediscovery linked the same radio to a different address. A timeout alone cannot show this. |
| Identity unconfirmed | Confirm the radio before making any change. |
| Provider unavailable | Check the provider for the active source before blaming Wi-Fi. |
| Stream suspected | Control and provider looked available but playback health indicated a stalled or failed stream. Check the station. |

This is a ten-minute evidence window, not a real-time test. The distinction
between provider and stream depends on recent source-specific data. Ambiguous
provider rows or old observations do not justify identifying a cause. Only an
attributed incoming report in the displayed timeline qualifies as a later
inbound signal; a successful outbound reporting attempt does not. No router
events or channel measurements are available here. In particular this panel
cannot establish a Wi-Fi channel change.

Open **Event window** and choose 1, 6, 24 or 168 hours. Above the individual
events, the workbench groups selected playback, provider, metadata and
reporting notices. For example, two inactivity notices at 06:00:00 and
06:03:00 after the start of the same listening interval count as two observations
in one series. They do not prove that the radio stopped twice, or even once.

Only a unique match to a confirmed, non-internal history interval gets an
elapsed time. An open interval ends at the last confirmed sample for this
comparison. A different notice or recovery in the same domain, a change of
interval or a gap over five minutes breaks a series. A successful report does
not reset a playback warning. Overlaps, missing history or more than 100
candidate intervals leave uncertain events separate. The newest 100 events
may cover less than the requested window. The displayed start offset can be
longer than the window if the radio was already playing.

To investigate a possible six-hour pattern, widen the window to include
several sessions. For each domain and code the comparison uses only the first
visible notice per uniquely matched interval. It shows a range only if all
those offsets across at least two intervals fit within five minutes. It does
not pick a convenient subset. A truncated interval search disables this
comparison. Earlier notices may still lie outside the visible event sample.

**Export codes and relative times** saves a local JSON file of these series
only. It includes counts, elapsed seconds, span and limit flags, not actual
clock times, stations, tracks, addresses, device IDs or log payloads. A null
offset means no reliable match. This is not a continuous monitor or a new
source of diagnostic data.

## Background behavior

Opening the application makes **no workbench API calls**. Open the workbench
explicitly to read its local database projections. An optional checkbox refreshes
only these projections every ten seconds while the LAB panel and browser tab
remain visible. It does not subscribe to radios, run discovery, create server
workers, enable playback, restart services or change presets. Leaving LAB
disables this refresh. A pending read may finish, but never starts a radio write.

The cached information may be missing, stale or incomplete. The workbench does
not hide these limitations by probing devices. Protected radios are excluded
from the chooser and rejected by direct per-device APIs as well.

## Local software verification

```sh
.venv/bin/python -m pytest -q tests/test_lab_workbench.py
.venv/bin/python -m pytest -q tests/test_lab_workbench_browser.py
.venv/bin/python -m pytest -q tests/test_playback_notice_series.py tests/test_room_transfer_preview.py
.venv/bin/python -m pytest -q tests/test_playback_connectivity.py tests/test_media_mp3.py tests/test_media_shared.py tests/test_shared_audio_decode.py
.venv/bin/python -m pytest -q tests/test_media_windows.py tests/test_window_properties.py tests/test_media_window_stream.py tests/test_cli_windows.py tests/test_window_audio_decode.py
.venv/bin/python -m pytest -q tests/test_media_lab_browser.py tests/test_station_alternatives_browser.py
.venv/bin/python -m pytest -q tests/test_media_fanout.py tests/test_media_playlist.py tests/test_media_transcode.py tests/test_media_local_audio.py tests/test_cli_media.py
.venv/bin/python -m pytest -q tests/test_lab_learning_302.py tests/test_lab_learning_browser_302.py
.venv/bin/python -m pytest -q tests/test_station_playlist_browser.py tests/test_stream_compat.py
node --test tests/js/station-playlist.test.mjs tests/js/station-alternatives.test.mjs
node --check basswiesn/app/static/js/lab-workbench.js
```

The suite uses synthetic data and loopback-only browser servers. It rejects
household network transport. Chromium and WebKit exercise actual clicks in
English/German, narrow mobile layouts, confirmations, QR rendering, downloads,
snapshot lifecycle and the LAB boundary. The playback call is mocked in browser
tests. Separate tests run replay against a simulated receiver, including a
quiet start at 0, and exercise the safety lock before transport.

## At-home acceptance

First inspect the cached tools without playback. Then, with an approved radio,
verify identity, save its previous source/volume, turn it on yourself,
check the volume and explicitly confirm a single
recent-station replay with a maximum of 1, inspect readback and restore the
prior state. Silence is expected at 0. Check the QR link on the user's phone and compare cached metadata to the
display. Do not interpret a passing software test as that hardware acceptance.

These tools do not enable AirPlay, install updates or turn on the
[DLNA library](dlna-library.md). Single-track DLNA playback is separate
from the LAB queue and radio-side NAS diagnostics.
