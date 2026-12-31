# Changelog

## 6.0.0

See the [English and German release notes](docs/releases/6.0.0/RELEASE_NOTES_6.0.0.md)
for package verification, hardware observations and the remaining LAB limits.

- Start with the flag and language name in the [README](README.md) to find
  setup, everyday use and troubleshooting in any of the 28 interface languages.
  The About page includes the full project story in the selected language.
- The [DLNA guide](docs/DLNA_GUIDE.md) and built-in Media/NAS help explain
  how to enable a media server, import a track and narrow down playback issues.
- AirPlay 2 remains in LAB. The standard installation does not start a receiver.

- On narrow screens the tutorial heading scrolls with the current step,
  so a long heading cannot cover the instructions.
- Conversion of a local ADTS AAC file reports an incomplete final frame
  even if the decoder has already produced some sound.
- The temporary AirPlay receiver leaves a replaced metadata pipe untouched
  and reports that cleanup needs attention.

- A preset write is blocked if the radio could move the station from another
  button. This includes older local station descriptions.
- After a restart, a radio may list some sources late. BASSWIESN now waits
  briefly for missing entries and verifies the whole radio again before
  reporting recovery. A changed volume is shown separately, never reset.

- Classic group alarms preserve each room’s volume when left blank. A
  partial start no longer discards the results of rooms that did start.
  An invalid time or volume is rejected before the schedule changes.
- A damaged listening-history timestamp no longer makes unrelated rooms
  unreadable. The database now indexes open sessions separately so that
  checking a playing room need not scan its closed sessions.
- Remotes distinguish a mute command from a confirmed change. A missing
  or contradictory status is not confirmation.
- Simultaneous remote status reads no longer keep database connections
  busy while waiting for radios. If a radio moves during a read, the old
  address cannot confirm its new state.

- Both remotes use the station catalogue to label saved presets. A missing
  or conflicting assignment keeps its number. Missing mute information is
  no longer reported as unmuted.
- A confirmed remote read or station selection can clear a stale offline
  indication without a new scan. Older discovery results and delayed title
  updates no longer replace newer observations.
- Loss of contact after confirmed standby is reported as a connection
  problem, not an interrupted song. LAB network history includes sampled
  background HTTP timings. An empty history means no measurements.
- The manual preset check tests the saved playback destination when it
  differs from the original station URL. A timeout alone does not establish
  that a station is broken.

- [Radio hub](docs/LAB_RADIO_TOOLS.md) in LAB keeps the selected room when
  you switch languages. The music diary reads approved rooms in batches.
- A dashboard refresh no longer reports a statistics error after a successful
  read. Music Assistant search shares the first results across media types.
- The timed AirPlay LAB bridge can now release audio due at the exact buffer
  limit. A slow room can still overflow. This is a software test result, not
  a guarantee of uninterrupted hardware playback.

- The remote keeps the existing BASSWIESN display as the default. Choose
  title, artist or station with a large clock per radio, preview the result,
  or return to the standard. [Display settings](docs/RADIO_PATCHES.md#radio-display-in-the-remote)
  use the saved installation record and offer an explicit live check.
  Boot-logo-only radios keep the classic editor. SoundTouch 10 hides it.

- Service checks now understand the radio’s provider name and availability
  flag. An unavailable provider no longer has to look like a missing report.
- [Radio tools](docs/smart-lab.md) in LAB reads setup, standby clock and
  supported mono status on request. Inspect saved battery and amplifier
  warnings or compare Wi-Fi, group clock and buffer events across rooms.
- LAB shows an unambiguous last station from the radio’s recent list without
  starting it. A failed read during startup no longer triggers the stop
  sequence for a rejected selection.
- LAB can request different connection and buffering deadlines or a metadata
  policy for one station start. Seek, notification and channel comparisons
  are previews, not native radio controls.
- Both remotes check a reported preset slot against its content and hide
  song details during explicitly flagged advertisements.
- Both remotes show a matching preset and remaining time when the radio
  provides enough information. Playback controls follow the current source.
- The LAB radio inspector separates playback errors, inactivity and recent
  server refusals. It can read Bluetooth state, stereo channel and balance.
- Browse a supported radio library in LAB, or find a song in the local
  index and save a favorite there. Radio presets are not changed.
- Return from standby is disabled in both LAB panels: the wake volume
  cannot be guaranteed. Recently listened allows a separate confirmed
  replay on a radio you have already switched on.
- LAB can offer two checked streams to the player for a single start.
  Switching during an interruption still needs hardware verification.
- Setup now separates confirmed settings, server addresses and optional
  display changes from missing checks and errors for each radio.
- When admin sign-in is enabled, the dashboard reads the registry and
  recent requests through the web port. A missing preview no longer
  suggests that a responding diagnostics service is unavailable.
- Status shows six saved checks per radio without contacting it. Server
  cleanup asks for confirmation and rejects previews older than one minute.
- LAB station starts can use an explicitly selected second direct stream
  with the same station name on HTTP 404 or 410. Presets stay unchanged.
- AirPlay LAB batches log entries for radio reads and honors a stop before
  the first group write. Repeated volume echoes at the same radio step
  no longer reopen a muted stream during the feedback window.
  Buffering is unchanged; audible startup time has not been remeasured.
- If AirPlay LAB preparation stops, temporary stations for several rooms
  are committed together or discarded together. A lost session is not
  evidence that a radio has returned to standby.
- For new AirPlay source mismatches, **Problems & help** shows which
  check failed and what the radio reported. The observation remains
  available after a successful restore. No station URL is shown.
- A private, single-room AirPlay 2 LAB test now handles a radio that still
  reports its previous station during startup. The receiver stays silent
  until the new source, playback and volume are confirmed. One SoundTouch 30
  passed playback, pause/resume, title changes and return to standby.
  This startup option is off by default.
- Enable the [DLNA library](docs/dlna-library.md) in Standard or LAB to add
  individual tracks. Easy can play imported tracks while the library is on.
  It is off by default. IPv4 server search runs only on request. The local
  queue, radio-side NAS probes and AirPlay bridge remain in LAB.
- On a SoundTouch 30 running 27.0.6.46330.5043500, 79 of 84 imported variants
  played in short listening tests. Four additional controls were rejected
  before import. BASSWIESN now blocks the five affected 24-bit FLAC/WAV
  profiles on that build before changing volume or source. See **About →
  Technical specifications · Audio formats** for formats, MP3 bitrates and
  model-specific observations. File completion no longer triggers live-radio
  reconnection.
- DLNA remembers the current folder page, supports multiple artist credits
  and cover alternatives, and rechecks track identity after a rescan.
  Re-importing after a LAN address change can repair a matching station
  without rewriting presets. The relay recognizes AAC/ADTS from MediaExport
  and handles size probes, full byte ranges and player disconnects.
- Display installation and removal wait for the local record to be saved.
  A failed space check does not undo a verified restore or claim free space.
- The package includes an offline Wi-Fi log reader. A second channel change
  can make the first recovery uncertain; one registration is not counted twice.
- The LAN prompt and schedule example follow the selected UI language.
  Each documented HTTP method has its own OpenAPI operation ID.

- A successful refresh of the right radio clears an old reconnect delay.
  An error response or a different device at the same address does not.
- Setup checks the language and standby clock together after applying settings.
  Optional display and boot lettering changes require matching backups and
  evidence of the expected reboot. Normal setup leaves existing patches alone.
- A delayed cancellation can no longer replace the final setup result.
  An unconfirmed restore blocks repeat attempts until the job is checked.
  If setup stopped before changing server addresses, the report no longer
  claims they were restored and verified.
- On phones, temporary messages no longer cover the navigation or intercept taps.
- The LAB patch planner starts with **Keep unchanged**. A plan for one room
  cannot be saved in another, and editing one choice preserves the others.
  Planning never changes the radio.

- Supervised AirPlay LAB trials use the radio's starting level, support
  individual volume feedback and improve the first Apple Music title.
  The normal installation does not start an AirPlay receiver.

- The server container now uses Python 3.12.16 on stable Alpine 3.25.
  Builds and offline startup tests check the installed BusyBox and SQLite
  security updates. The Raspberry Pi operating system is unchanged.

- Preview alarms stay silent, including manual starts and scheduled stops.
  A single weekday no longer runs every day. Overnight timers use the day
  they started. Cleaning up previews leaves real alarms in place.
- The remote passes the chosen room to Multiroom without reusing an old
  station. Changing the evening limit requires a fresh confirmation.
  A confirmed group and an unconfirmed station start are reported separately.
- Setup no longer preselects rooms from an old job. Login, backups, presets,
  file uploads and device settings show which result was actually confirmed.
- A failed status request no longer looks like a healthy service or an empty
  log. Menu labels distinguish setup, presets and settings in all 28 locales.
- Changing an AirPlay profile in LAB clears the previous approval. Switching
  DLNA servers discards selections from the previous library.

- Easy now shows rooms on the home screen. The time belongs to the saved
  playback observation. A recent settings change does not turn an old
  playback record into a current song.
- On small screens, use the Menu picker to reach pages without swiping
  through the tab bar. It offers the same pages as your selected mode.
- Remotes discard obsolete replies when you switch rooms. Changes in a second
  tab invalidate older readings without polling the speaker. Station start
  volume no longer carries over to another room.
- In LAB, an optional [evening limit](docs/lab-workbench.md#evening-limit)
  lowers a loud room for a station or preset start without requesting a
  higher level in a quiet room. It is not a group or all-day limit.
  Recently played stations also respect this choice and never raise zero to one.
- Presets respect the radio's wake policy even when start volume is off.
  If a manual wake is needed, the remote leaves volume and mute alone.
- If the radio selected for presets disappears or becomes protected, select
  another radio explicitly. Old slots cannot start or delete a preset on
  the next radio in the list, even if the two slot revisions match.
- The LAB listening workbench explains missing song information from saved
  observations. You can compare station alternatives, inspect pasted podcast
  feeds and arrange a temporary local music queue. Announcement plans are
  no longer recorded as playback starts.
- The [opt-in media checker](docs/CLI.md#opt-in-https-sample-lab) compares
  simulated listeners on one HTTPS stream. It does not publish an audio
  endpoint or contact radios. The web simulations still run offline.
- AirPlay LAB checks for manual changes before cleanup and reports the time
  spent waiting for radio responses per room. These figures do not measure
  audible delay or certify Apple interoperability.
- The optional update helper checks the candidate against the intended job,
  image, version and backup. A migration mismatch or unexpected restart
  cannot count as a successful installation. The host helper itself must
  be updated separately.

- Live radio: when a speaker recovers from a brief buffer pause on the same
  station, automatic reconnection can still work at the next stream end.
  A manual pause or stop continues to prevent automatic restart.
- Standby without a play status is no longer counted as a playback failure
  when the source was read successfully. A failed read is still not proof
  of standby. Missing provider evidence is shown as unknown, not degraded.
- Repeated unsuccessful device searches retain their increasing delay even
  when a regular poll was skipped. Searches respect the device lock.
- After an interrupted safe start, the setup audio check can clear a matching
  failed playback gate only after a new device verification. Time alone never
  unlocks audio.
- Web, device and diagnostics processes now coordinate log rotation. Manual
  cleanup skips log archives replaced since selection.
- The [offline storage command](docs/CLI.md#storage-planning-and-compact-copies)
  reports reusable database pages and can produce a separately verified
  compact copy without replacing the original or deleting history.

- Playback and setup now wait for the relevant radio responses, not just HTTP
  reachability. Slow source transitions get a bounded readback window; a lost
  reply does not cause a second selection. After reboot, setup verifies the
  required control endpoints before continuing.
- Manual radio diagnostics separate playback, timing, provider, reporting and
  clock events. Known firmware warnings such as an unchanged zone master are
  shown as context, not as instructions to restart a radio. Protected radios
  remain blocked from manual log capture after an IP change.
- Searching for a radio that remains offline now backs off from 5 to 15 and
  then 30 minutes. Verified reachability restores the normal cadence. Optional
  wireless diagnostics distinguish the reported medium from the interface name
  without including network identifiers from `/netStats`.
- Source availability remains unknown without positive evidence. Inbound
  reporting does not mark a failing direct radio connection as healthy, and a
  singular listening-history write receives the observed HTTP 201 response.
- Opt-in live-radio recovery now distinguishes releasing a preset key from
  starting another command. Switching to the same station no longer loses the
  new session when the old session reports its stop. This is a single guarded
  re-selection, not a six-hour timer, a volume change or gapless playback.
- The host observer distinguishes available RAM from unused RAM. A small
  `MemFree` value alone is not a low-memory alarm.
- Every native report still updates the reporting state. Repetitive successful
  heartbeats are sampled in diagnostics instead of adding two rows every few
  seconds. Starts, stops, errors and recoveries remain visible. Expired
  history is removed in bounded batches.
- Normal metadata polling now has time to finish before the title is marked
  stale. The timeline records when staleness was detected, not when the title
  was last seen. This changes neither audio nor the radio display.
- The standard server no longer emits raw HTTP access lines. Cloud request
  diagnostics use route templates; production and updater-managed containers
  use size-limited Docker logs. Existing logs are still private.

For the hardware observation and its limits, see
[device transactions](docs/DEVICE_TRANSACTIONS.md#live-radio-session-boundary).

## 5.0.1

- Improved opt-in live-radio recovery after preset actions and delayed stop reports.
- Gave setup and playback more time to verify the radio without repeating a write.
- Reduced repeated reporting and distinguished radio, provider, playback and metadata failures.

## 5.0.0

### Final security review

- Escape both request parameters and stored values in the HTML telemetry report.
- Reject XML document types and user-defined/external entities in the reviewed
  radio-setting, preset and cloud protocol parsers, retaining existing parse-error handling.
- Limit legacy local-update previews to archives in `data/uploads/updates/`;
  reject traversal and escaping symlinks before hashing server files.
- Replace raw exception details in the affected diagnostic responses with
  bounded failure categories. Device safety and readback checks are unchanged.

### Remote-control fixes

- Fix the compact per-radio remote's On/Standby request: an explicit button
  press now supplies the confirmation required by the device policy. The
  server still checks identity, protection, capability and final state.
- Fix misleading volume errors in the main remote. The settings API returns
  the actual verified number, not a boolean. The UI checks that number against
  the requested value (including zero) and reads the device again; it no longer
  mistakes a correct volume receipt for a failed command.
- Fix a POWER wake transaction rejecting its own BUFFERING-to-PLAYING
  transition before unmuting. Content identity, volume, mute, presets and zone
  invariants remain enforced. No additional POWER command or blind retry.
### Interface and dependency updates

- Translate the remaining preset action labels into English, also available
  as fallback for other interface languages.
- Add a dated development snapshot and thanks to Christian (@scheilch) for
  OpenCloudTouch, with a project link and wording in all 28 UI languages.
  This date is not presented as a GitHub release date.
- Refresh hash-locked certifi, filelock, msgpack and uv dependencies following
  the dependency audit. Existing images require rebuilding to receive them.
- Remove the build-only pip installer from the final runtime image after the
  hash-checked installation and dependency consistency check. Updates continue
  to replace images rather than modifying installed packages in the live service.

AirPlay final Apple acceptance, DLNA and host update installation remain in LAB.
The stable core does not certify all radios or every hardware workflow.
The GitHub release carries the actual publication timestamp.

### Engineering and radio presentation

- Bring the engineering work into one release: checked version
  metadata, hash-locked dependencies, automated software/security gates and
  reproducible source archives, checksums and SBOM evidence.
- Separate large backend and browser components while retaining existing URLs,
  device protection, backups and write/readback/reconciliation behavior.
- Add opt-in local administrator authentication, scoped API access and stronger
  separation from radio-facing services; legacy LAN mode remains unauthenticated.
- Improve local CLI diagnosis, redacted support information, migration checks,
  transaction ownership and explicit recovery after uncertain writes.
- Integrate profile-checked display and boot-lettering installation into setup,
  with language and standby-clock defaults, cold activation and recovery records.
  Normal setup remains default; patches require explicit selection.
  Preserve existing battery modifications. Setup, original-file restoration
  and renewed patching have owner acceptance on the tested fleet, not all models.
  Verified inactive patch files can be cleaned after off-device archival.
- Develop bounded AirPlay LAB sessions with metadata, group ownership and
  restoration checks. Permanent receivers and complete Apple acceptance remain
  unfinished. DLNA and host updater retain their documented LAB boundaries.
- Keep 28-language help and controls, English fallback and existing everyday
  playback, preset, multiroom and display options.

### Known limitations

- Keep AirPlay, DLNA and automatic update installation in LAB; no claim of
  finished permanent receivers or universal NAS support.
- Document cold-start safety-readback timeouts, firmware volume normalization,
  legacy routing overrides and existing test warnings rather than hiding them.
- Keep the MIT license unchanged. No private household data or firmware images
  are distributed.

See the [detailed 5.0.0 release notes](docs/releases/5.0.0/RELEASE_NOTES_5.0.0.md)
for English/German explanations, upgrade instructions and evidence boundaries.
Historical entries describe their original versions, not current approval or
continued availability of historical downloads.

## 3.0.2 — 2026-09-26

### Easier to use

- Add larger text, high contrast and a keyboard shortcut link to the main content.
  Reading preferences stay in your browser and also work in the compact remote.
- Count “Today” from midnight in your chosen timezone, including daylight-saving
  changes. Show open listening sessions and recorded endings separately; these
  statistics do not measure actual sound or prove why playback ended.
- Explain saved diagnosis warnings as observation, meaning, safe next step and
  what is still unknown. No automatic restart or speculative repair.
- Translate the new controls, confirmations, important errors and safety help
  across all 28 languages. Untranslated specialist explanations use English.
- Simplify installation instructions, feature descriptions and the test guide.

### New in LAB

- Practise seven faults with fictional data: lost connection, changed address,
  missing song information, failed reporting, unavailable provider, invalid
  source and a partially joined group. No radio communication is performed.
- Save up to 30 named display layouts and preview missing or long metadata.
  Loading a layout is not a radio write: copy it into the remote editor and
  save explicitly when you want to apply it.
- Include the listening workbench and translated help prepared as 3.0.1 below.
  There was no separate public 3.0.1 release.

AirPlay receiver integration remains disabled. DLNA audio and the production
updater still await their separate acceptance tests. This release was developed
and checked without contacting household radios or installing on the Pi.

## 3.0.1 — local work, first published with 3.0.2

- Include the LAB listening workbench described below; its radio acceptance is
  still separate from the offline software tests.
- Add translated, illustrated guides for ten everyday and LAB workflows in all
  28 interface languages. Help never executes the illustrated action.
- Replace the German-only question-mark drawer with keyboard-accessible help;
  add context for reset, battery experiments, SSH and restart safety.
- Share localization with the compact remote, restart page, DLNA browser,
  updater and workbench. Add 87 localized help/control terms per language.
- Keep untranslated specialist text in English. The language audit reports
  coverage honestly; this is not a claim of complete native-speaker review.
- Prevent a Traditional Chinese translation-observer loop during language changes.

### LAB listening workbench

- Add a listening workbench that explains saved playback warnings without
  guessing a cause or automatically restarting radios.
- Show metadata origin/age and recently heard stations; replay uses today's
  station mapping, explicit confirmation and the existing volume-1 safety path.
- Generate private QR links to individual remotes locally.
- Save, compare and export bounded cached-state snapshots with integrity checks;
  these are diagnostic subsets, not hardware backups.
- Export estimated listening intervals as spreadsheet-safe CSV and inspect saved
  stream-format hints without probing streams.
- Isolate cached test settings between software tests so temporary environment
  overrides cannot contaminate later protection tests. Production protections
  are unchanged.

## 3.0.0 - 2026-09-26

### Everyday use

- Make the mobile More menu fit the screen and keep it out of confirmation dialogs.
- Add light, dark and system appearance, shared with the compact remote.
- Put volume, playback and presets first; read back the radio state after each command.
- Make display settings and the compact remote easier to find. Keep technical output collapsed and internal test tools in LAB.
- Explain whether cached station data contains artist/title, is stale or has not been observed. Opening this status does not contact the radio or the stream.
- Add Korean, Thai and Traditional Chinese core interface text and safety prompts. Recognize device-language aliases without changing the radio language; clearly identify partial translations and English fallback.
- Fix the preset checker's source parsing and separate configuration checks from real listening tests.
- Respect a saved audio-safety lock when starting a station. Explain how to run the safety check before retrying; previews remain available without contacting the radio.
- Let diagnostic timeline entries reveal stored, sanitized details without probing a radio.
- Group estimated listening time by period, radio and station; correctly split sessions at midnight.
- Add an explicit read-only device check. Expired observations become unknown; marker checks do not claim verified startup or routing.
- Replace the technical device-policy line with request/retry status and the last observed response. Keep protocol details collapsed in LAB; permitted requests do not mean confirmed connectivity.
- Check for an official GitHub update in Settings. Experimental installation is LAB-only, with a separate administrator code over HTTPS after explicit host-service enrollment.
- Back up application data before switching versions and restore the previous version with its matching data if startup fails. A browser disconnect reads the saved job status instead of starting another installation.
- Add installer permission checks and isolated tests for the update service, backups and rollback. Production updater acceptance remains open; ordinary installation does not enroll the privileged service.
- In LAB, browse a selected DLNA media server and add MP3/AAC tracks to Stations without changing presets. The bounded relay is tested with synthetic media on an isolated Pi container; radio-audio acceptance is still separate.
- Accept valid DLNA folders when a server does not report the total number of entries. Independent ReadyMedia browsing, track metadata and audio relay checks passed with synthetic test media.
- Include the author's unchanged German statement, an English translation and the real publication date when known.
- Keep the unfinished AirPlay 2 bridge disabled. There is no production AP2 receiver, automatic network-address allocation or claimed Apple multi-speaker support in this release.

### Release boundary

The stable core is released independently of the unfinished LAB work. LAB does
not bypass identity checks, protected targets, backup/readback requirements or
administrator authorization. DLNA audio and the production updater remain
experimental; AirPlay receiver integration remains disabled. No new firmware
patch or claimed fix for unexplained receiver freezes is included.

## 2.6.5 - 2026-09-19

### Display and station metadata

- Choose station, artist, song title, time and other station information in any
  combination and order. Preview before saving; verify the one per-radio
  preference by read-back. All fields share the supported title line.
- Collect ICY metadata only when selected fields require it: bounded public-only
  streams, DNS pinning, redirect validation, shared station cache and backoff.
  No network scan or audio playback from metadata collection.
- Remove the dot before playback time. Preserve canonical song data, skip missing
  station information and retain legacy display choices until explicitly saved.
- Avoid conflicting clock controls when a custom display layout owns the clock.

### Restart controls and diagnostics

- Add a normal radio-restart page with exact selection preview, confirmation,
  required identity/profile checks, complete SHA-verified backup of all targets,
  parallel command dispatch and separate return/read-back results.
- Add an explicitly enabled weekday/timezone schedule. Skip active/unavailable
  radios and active zones as a batch. No missed-time catch-up, command retry,
  replay after service restart or automatic playback resume.
- Show firmware-caused boot-volume/source changes as differences. Tests on two
  researched models observed return but also changed boot volume/source rows;
  unchanged settings are not assumed merely because a radio responds again.
- Add an optional systemd host recorder for memory, CPU, pressure, processes,
  container restarts/OOMs and bounded logs. Private, rotated storage; no radio
  contact, automatic repair, database dump or audio capture.

### Server lifecycle

- Initialize the database once before starting services, avoiding parallel
  migration/background-writer contention.
- Fail and restart the whole container if a required child service exits.
  Check cloud and diagnostics health as well as the WebGUI.
- Retain the Radio Browser IPv4/dual-stack fix, protected-device guards, preset
  contracts, remote quick-group controls and existing backup/restore behavior.

The earlier intermittent radio freeze is not claimed fixed: old receiver logs
did not establish its cause. The new recorder is intended to retain better
evidence for a recurrence. See the release notes for validation boundaries.

## 2.6.0 - 2026-09-13

### Live radio and diagnostics

- Added a per-radio opt-in reconnect after confirmed unexpected live-stream
  FINISH. A fresh session, advancing reports, INVALID_SOURCE read-back, device
  identity and policy, standalone topology, stream validation and a durable
  backup are required. No volume/preset writes or automatic standby wakeup.
- Bounded reconnect attempts, cancel pending work on explicit playback actions,
  and never retry an ambiguous POST or replay a stale job after restart.
- Log STOP reason, media position and device attribution together. Provider
  reports remain accepted when diagnostic database storage is temporarily busy.
- Split playback history on confirmed station changes within the same source,
  preserving uncertainty instead of falsely attributing long sessions.

### Remote, grouping and display

- Show parsed playback state and actual volume in the standalone remote; keep
  XML/JSON details collapsed by default. Added English/German browser coverage.
- Start a SoundTouch group directly from a radio's remote, using that radio as
  master, with identity/backup preflight and distributed read-back. No volume
  alignment is sent; firmware volume changes are disclosed.
- Offer normal-mode time in the playback title, default on for new preferences
  while retaining explicit opt-outs. Respect the application timezone and avoid
  echoing clock projections back into canonical metadata.
- Retain protected-device checks, safe discovery, the dual-stack IPv4 preference,
  preset validation and separate provider/playback/reporting health.

Software, browser and clean-install checks passed. The new audible reconnect,
physical title-clock display and remote quick-group hardware checks are deferred,
not passed. Firmware can change volume on selection/group creation; publication
was approved with this limitation. Reconnect remains off by default.

## 2.5.1 - 2026-08-29

### Easy Mode and browser fixes

- Unified Setup and Radios discovery on the same explicit, bounded scan path;
  a visible Easy Mode click now discovers, identity-verifies and renders the
  same radios as Standard and LAB mode.
- Replaced the clipped desktop radio table with responsive cards so **Remove
  from BASSWIESN** remains reachable at desktop and mobile widths.
- Added About BASSWIESN to Easy Mode and completed English/German runtime
  translation coverage across Easy, Standard and LAB workflows.
- Restored Radio Browser station logos with a clean missing/broken fallback.
  Remote catalogue artwork now passes through the guarded, DNS-pinned raster
  cache instead of being requested directly by the browser.

### Presets, display and Multiroom

- Added **No station logo** as a third radio-display mode. Artwork sync takes a
  live preset snapshot, previews affected slots, backs up the radio, changes
  only `containerArt`, verifies read-back and preserves selection identity.
- Canonicalized stale `sourceAccount` values for local Internet radio and made
  the checker distinguish a matching station on another BASSWIESN origin from
  a genuinely different preset.
- Moved firmware-dependent single-member removal out of Easy and Standard into
  LAB while retaining safe complete-zone start/stop controls.

### LAB and release safety

- Added an exact-profile, backup-first LAB Factory Reset workflow using the
  confirmed CLI 17000 `sys factorydefault` command. It requires checkbox, typed
  confirmation and final browser confirmation, excludes protected devices and
  starts no automatic follow-up probe after the radio leaves the network.
- Made the package source version authoritative so an older preserved `.env`
  cannot make an upgraded server advertise an obsolete release number.
- Retained the validated Radio Browser dual-stack IPv4 preference and all
  protected-device, preset read-back and circuit-breaker recovery behavior.

## 2.5.0 - 2026-08-26

### Stability and recovery

- Added bounded SSDP rediscovery after connectivity failures. A stored IP is
  changed only after device-ID read-back confirms the new endpoint; a verified
  migration resets stale circuit-breaker state.
- Kept the validated dual-stack Radio Browser fix: a reachable IPv4 address is
  preferred when dual-stack DNS exposes an unusable IPv6 route, without
  weakening private/protected-target checks.
- Replaced the unbounded repeated BMX audio-stream response with one confirmed
  stream candidate and fail-closed malformed Orion descriptor handling.

### Presets and playback

- Preset Checker now classifies each slot as `VALID`, `WARNING`, `BROKEN` or
  `UNKNOWN` using radio, account, provider, stream and local-mapping evidence.
- A verified preset write clears stale `sourceAccount` data and leaves a
  persistent human-readable result in Easy Mode.
- Hardware evidence distinguishes unavailable streams from radio/provider
  state that can be recovered by a controlled reboot; no fake success is
  reported.

### Easy Mode and Multiroom

- Easy Mode is the default for new installations and exposes only Setup,
  Radios, Remote Control, Presets, Multiroom, Alarm & Timer and Device Settings.
- Safe start volume is optional; when disabled, playback sends no preliminary
  volume command.
- Added optional per-radio Multiroom start volumes, verified before zone
  creation. Firmware normalization after `/setZone` is reported without a
  hidden correction.
- Single-member removal now polls both master and member topology with a bounded
  deadline and fails closed if distributed read-back does not confirm removal.
- Protected devices are excluded from all network-active UI selectors.

### Packaging and documentation

- Added copy-paste release installation, Docker, update, backup and
  troubleshooting instructions.
- Public `SHA256SUMS` verifies exactly the downloadable versioned archive.

## 2.0.0 - 2026-08-23

### Safety and honest contracts

- Device protection is evaluated centrally before HTTP, discovery follow-up,
  CLI, SSH, Telnet, Setup, Presets, Multiroom and background transports.
  Public builds contain no installation-specific protected identity.
- A passive Web UI load performs no setup port probe or automatic discovery.
  SSDP starts only after a visible user action and rejects identity-free or
  protected replies before unicast follow-up.
- Duplicate method/path contracts are tested; Telnet reboot has one canonical
  handler. Unknown cloud writes return a diagnosable unsupported response
  instead of fake success.
- Radio writes are recorded in an append-only ledger. Preset transactions
  commit locally only after radio read-back; divergence remains visible for
  reconciliation.

### Setup

- Factory-reset radios are connected to the home network by the user;
  BASSWIESN never changes host or radio Wi-Fi settings.
- One visible multi-device job coordinates identity, exact profile, backup,
  preview, routing/account work, reconnect and read-back independently per
  radio. A single failure cannot produce an all-success result.
- Discovery accepts a legitimate DHCP address change only after multicast
  identity and guarded `/info` read-back agree.
- A failed current identity read-back leaves setup fail-closed even when old
  profile data remains stored.
- The normal path uses HTTP plus profile-bound CLI 17000 without hidden SSH
  credentials. Unknown firmware/product/variant/platform combinations remain
  read-only.
- Rollback reports its proven scope and does not call a routing-only restore a
  full account/environment rollback.

### Playback, providers and recovery

- Reporting, restrictions, provider, playback, metadata, session and stream
  health are separate persisted contracts.
- `BMX.Restrictions.inactivityTimeout` is an optional unsigned 64-bit value in
  seconds; missing or zero disables the timer and no six-hour default is
  invented.
- Reporting uses POST, the dynamic reporting link, `nextReportIn`, persisted
  due time, queue limit 20 and bounded retries. Reporting failure does not stop
  playback or reboot a radio.
- Automatic recovery is limited to read-back, metadata refresh, provider
  refresh and stream URL re-resolution. Higher stages require explicit action.
- `INVALID_SOURCE` and `STALLED` are evidence-based and remain `UNKNOWN` when
  evidence is insufficient.

### Presets, metadata and Multiroom

- Preset write/delete/clone operations use revision, backup, radio read-back,
  verification, local commit, divergence and reconciliation states.
- Track, artist, album and image URL can update during playback without source
  reselection, `SetURL` or forced rebuffer.
- Browser artwork uses provider image, station logo, source icon and fallback
  independently from radio-display capabilities.
- Multiroom topology, source, clock, output latency and volume are modeled
  separately. Preserve-volume sends no BASSWIESN `SetVolume` and reports
  firmware-induced changes.
- Clock-as-metadata remains LAB, default off and limited to 60-second updates.

### Diagnostics and user interface

- AirPlayReadiness records time-bounded evidence for product, authentication,
  STS, source, mDNS, pairing, PTP and audio without an MFi bypass or firmware
  patch.
- Redacted support bundles include a manifest and SHA-256 checksums.
- Per-radio timelines correlate setup, provider, reporting, metadata, playback,
  preset, Multiroom and recovery events.
- Desktop and mobile Web UI flows are covered by real Chromium automation.

### Validation boundaries

- Home-LAN validation covered visible four-device factory-fresh onboarding,
  supported setup/routing, preset write/read-back/reboot, three-radio
  Multiroom, live metadata, LAB clock metadata, browser artwork and read-only
  AirPlay diagnostics.
- A physical preset-button press and complete Internet/Bose-service outage
  scenarios may remain documented manual/open tests.
- Log duration is not reported as a 7-hour or 24-hour stability pass.
