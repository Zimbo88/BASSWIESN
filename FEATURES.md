# BASSWIESN 6.0.0 Feature Status

This document separates production features from limited, experimental and
unsupported behavior. A feature is not called complete solely because a unit
test exists.

## At a glance

| What you want to do | Where | Status |
|---|---|---|
| Set alarms, fade to sleep, switch to a backup station or manage saved groups | [LAB → Radio hub](docs/LAB_RADIO_TOOLS.md) | Opt-in rules per room; active rules can control real radios even with the browser closed |
| Preview alarms for the next seven days | LAB → Radio hub | See possible overlaps with classic schedules and running sleep timers without changing any rule |
| Filter the music diary or compare connection history | LAB → Radio hub | Compare radio-hours with simultaneous playback, or check other rooms’ recorded replies within 90 seconds of a failure |
| Investigate interrupted playback | LAB → Radio hub | Compare station session lengths and offline endings. Inspect reported pauses, stops and buffer events separately from recovery attempts and saved device logs |
| Play stations, use presets, control radios and create a SoundTouch group | Easy / Standard | Existing core, with identity and readback checks |
| See the last observation for each room | Home in all three modes | Saved playback and observation time, not live audio. A matching local station is required before showing its song details |
| Diagnose a radio | Status | Saved network, provider, stream, playback, metadata and reporting checks. Opening the summary does not probe the radio |
| Review server storage | LAB → Diagnostics → Storage & Cleanup | Check space and preview cleanup. The preview expires after 60 seconds. Confirm separately; older support bundles may be deleted |
| Review a setup run | Setup | Per-radio checks for server settings, language, supported clocks and optional patches. File verification does not replace checking the display |
| Make the interface easier to read | Reading and keyboard, at the bottom of each page | Larger text, high contrast, keyboard skip link; browser-local |
| See how long a station was selected today | Listening statistics | Uses configured timezone; estimates, not a microphone measurement |
| Understand a saved warning | LAB listening workbench | Observation, meaning and safe next step; not an automatic repair |
| Compare recurring notices | LAB → Listening workbench → Event window | Compares first notices by elapsed playback time, not evidence of audible dropouts |
| Separate control and service problems | LAB → Listening workbench → Connection and service checks | Uses saved observations for identity, changed address, control, reporting, provider and stream. Does not detect a Wi-Fi channel change |
| Preview moving playback | LAB → Listening workbench | Compares two saved radio states. No transfer, stop or volume command |
| Replay a recent station | LAB → Listening workbench → Recently listened | Turn on the radio yourself, check the volume and confirm the station. Start limit at most 1. Return from standby is disabled |
| Distinguish an expired timer from a stream error | LAB → [Radio inspector](docs/firmware-lab.md) | Reads current signals and separates radio errors from recent server refusals |
| Inspect Bluetooth, stereo channel and balance | LAB → Radio inspector | Reported values only; balance preview does not adjust the device |
| Identify a preset, an ad or a position in a track | [Both remotes](docs/smart-player.md) | Reported slot checked against content, otherwise a unique match. Explicit ad flag hides song details. Seeking is a LAB preview only |
| Read setup, clock brightness, mono mode and last station | LAB → [Radio tools](docs/smart-lab.md) | Explicit status read only. A matching last station is shown for reference. No wake or source change |
| Investigate silence, dropouts and group timing | LAB → Radio tools | Inspect saved battery and amplifier XML or compare Wi-Fi, clock and buffer reports for up to four radios. No live acoustic measurement |
| Test stream deadlines and metadata policy | LAB → Stations | One direct MP3/AAC start without a backup stream. Firmware behavior needs verification |
| Browse a radio library or save local favorites | LAB → [Radio library](docs/native-media.md) | Explicit catalog queries on supported radios; favorites change only the BASSWIESN index |
| Find another version of a station | LAB → Stations | Same-name MP3/AAC candidates in the loaded catalogue. No stream probes or automatic changes |
| Choose a backup stream | LAB → Stations | Use an alternative on HTTP 404 or 410, or explicitly offer both checked streams for one start. No preset changes or guaranteed mid-stream switching |
| Avoid increasing a quiet room on start | LAB → Remote → [Evening limit](docs/lab-workbench.md#evening-limit) | Optional per radio, for supported single-room station and preset starts. Not a permanent or group volume cap |
| Inspect podcast episodes | LAB → Stations → Preview podcast episodes from RSS | Paste RSS text locally; no download, playback or progress tracking |
| Arrange indexed music | LAB → Media/NAS → Local queue | Browser-only ordering of stored catalogue entries. No automatic track changes or file access |
| Play local episodes or audiobooks | LAB → Media/NAS → [Audio shelf](docs/media-shelf.md) | Browser playback, optional progress, favorites, ratings and next file |
| Check music services and a mapped Music Assistant player | [Media LAB](docs/media-lab.md) | Stored service evidence, local catalog search, separately confirmed single-track trial; hardware acceptance pending |
| Reuse stations and rooms | [LAB presets and multiroom](docs/room-favorites.md) | Six extra web shortcuts and saved room selections; manual activation |
| Test one source with several readers | LAB → One source, multiple receivers | Simulate a stalled reader or a late join. No live relay or speaker synchronization |
| Compare readers against one public station | [Separate opt-in LAB command](docs/CLI.md#opt-in-https-sample-lab) | Internet access only on request, up to eight simulated readers. No radio endpoint |
| Check a changing playlist | LAB → Check a live playlist | Four synthetic cases: progress, stall, missing segment and conflict. No network request to a station |
| Convert an audio sample | [Offline LAB module](docs/CLI.md#offline-audio-experiment) | Checked, tag-free raw MP3 passes through unchanged. WAV/FLAC/AAC and limited local HLS (VOD or saved windows) to MP3 require FFmpeg. Optional join at a chosen frame |
| Practise diagnosis without devices | LAB fault simulator | Seven synthetic scenarios, no radio communication |
| Reuse a display layout | LAB display profiles | Up to 30 named layouts; copy to a remote editor and save explicitly |
| Understand why a title may be missing | LAB → Listening workbench → Metadata | Compare saved display preferences with the station cache. Does not read the screen |
| Preview alerts, volume restoration and stereo output | LAB → Radio tools | Browser tones, simulated volume and local draft checks |
| [Start an eligible NAS album](docs/native-media.md) | LAB → Radio library | Checks a playing track against the album. No claim of uninterrupted playback through its final track |
| [Interrupt a station with a short MP3](docs/smart-announcement.md) | LAB → Announcements, opt-in | Controlled local stream with guarded return, not native notifications or speech synthesis |
| [Listen to left and right on separate radios](docs/stereo-trial.md) | LAB → Stereo and announcements | Short calibration with two independent streams, not a persistent pair or proof of acoustic synchrony |
| Pick a station from a local list | LAB → Stations → M3U / PLS | Browser-only preview; one selection fills an empty form. Saving is a separate step. |
| Learn an unfamiliar function | Question mark → Tutorial | Ten illustrated workflows in 28 languages; no actions executed |
| Language and standby clock | Setup | Normal setup verifies the language and, on equipped models, the native standby clock. No display patch required |
| Display layout and startup logo | Setup | Both preselected on compatible profiles; uncheck either or both per radio. Normal keeps existing firmware. Restoring the original is a separate action. LAB plans do not install patches |
| Review a Wi-Fi channel change | [Local log reader](modules/radio-patches/wifi/README.md#correlate-an-outage-without-contacting-a-router) | Checks an existing router export. No router connection, automatic repair or change to a radio |
| Receive AirPlay through BASSWIESN | LAB | Explicit bounded sessions for prepared receivers; permanent deployment unfinished |
| Add single tracks from a NAS | Standard or LAB → [Media/NAS](docs/dlna-library.md) | Off by default. Enter a server description URL or start an IPv4 search, then connect and import explicitly |
| Play imported DLNA tracks | Stations in Easy, Standard or LAB | Requires an enabled library and the original media server. No automatic replay at the end of a file |
| Use radio-side NAS diagnostics or install updates automatically | LAB | Separate from single-track playback; production updater acceptance remains open |

Software checks do not certify AirPlay, DLNA audio or a production updater
installation. The [presentation patches](docs/RADIO_PATCHES.md) are now part of
the setup implementation. Firmware bytes are read from the approved target and
checked locally; no proprietary firmware image is distributed. Existing battery
patches must be preserved, never silently replaced or enabled. The owner
confirmed earlier combined installations and restorations. Single-component
installs, mixed jobs and their recovery still need attended hardware checks.

## Engineering baseline from 5.0.0

Version metadata drives the API, UI and Docker label, and the distributed
environment is checked against it. Hash-locked runtime and development
dependencies replace unconstrained release resolution. Local software gates and
GitHub workflow definitions cover quality, integration, browser flows, security
and reproducible source packages. A workflow file is not a hosted CI result.

Backend and frontend responsibilities are split into focused modules without a
framework rewrite. Critical operations retain identity, protection, capability,
previous-state and readback checks. Administrative authentication is opt-in:
Argon2id passwords, server-side sessions, CSRF and scoped tokens are separate
from device-facing compatibility traffic. Legacy LAN mode is not authenticated;
see [the security model](docs/SECURITY_MODEL.md) before deployment.

The local CLI/doctor, redacted diagnostics, migration checks and recovery
records support troubleshooting without inventing hardware success. Release
acceptance remains feature-specific; a stable core does not promote LAB functions.
See the [6.0.0 release notes](docs/releases/6.0.0/RELEASE_NOTES_6.0.0.md).

## Help, language coverage and LAB workbench

Question-mark help and ten illustrated three-step guides cover setup, remote,
presets, multiroom, display, workbench, AirPlay, DLNA, updater and recovery.
These guides and 87 new help/control terms have entries in all 28 UI locales.
Compact remotes and restart pages now retain the chosen locale too. Untranslated
specialist text uses English, not German. See [language scope](docs/languages-and-help.md).
The personal German About statement is unchanged.

The [listening workbench](docs/lab-workbench.md) adds cached playback diagnosis,
metadata provenance/freshness, recent-station replay with explicit volume-1
confirmation, local QR remote links, bounded snapshot comparison/export,
listening CSV and saved stream-format inventory. Every new API requires LAB;
opening the workbench does not contact radios. These changes are included in
3.0.2, including the previously unpublished 3.0.1 work. Radio acceptance
remains feature-specific. AirPlay, DLNA and production updater acceptance remain separate.

## Core functionality and explicit LAB boundary

The existing core is retained with the following boundaries. Unfinished functions
are LAB-only or disabled. Software checks do not replace real-radio acceptance.

| Area | Implemented in this tree | Remaining boundary |
|---|---|---|
| Mobile navigation | Height-bounded More menu, touch/click tests in Chromium and WebKit; user-confirmed iPhone UI acceptance | UI acceptance is not an audio test |
| Appearance | Shared system/light/dark preference for the main UI and compact remote | Full visual and translation review continues |
| Languages | DE/EN interface checks; 28 selectable UI locales, including Korean, Thai and Traditional Chinese core navigation and safety prompts; aliases for all device-language catalogue entries | Other locales remain partial, with an explicit English fallback notice. This is not a claim of complete native translation or radio-language modification |
| Remote control | Main controls first, command followed by current-state readback, collapsed technical output; display and compact-remote shortcuts | Readback is not proof of audible output |
| Display metadata | Distinguish missing, stale, unavailable and artist/title-bearing station metadata in the display editor without starting a probe | Stored upstream evidence is not physical display verification; absent cache does not prove absent station metadata |
| Preset checker | Actual sourceItem parsing, separate configuration/provider/stream results | Physical buttons and audible playback remain separate checks |
| Listening statistics | Today in the configured timezone (including daylight-saving boundaries), rolling 7/30 days and all-time summaries; by-radio/station totals, recorded endings and open intervals | Estimated intervals; ending reasons are observations, not proof of audible interruption or cause |
| Device readiness | Explicit identity-guarded read-only SSH/marker check, cached with expiry; concise request/retry summary and last response, technical details in LAB | Marker presence does not prove boot persistence or the redirect destination; allowed requests are not a current connectivity check |
| Updates | Stable official release check; experimental LAB installation with explicit enrollment, HTTPS administrator action, root-sealed Unix service, backup/cutover/rollback and durable reconnect status. See [setup and limits](docs/update-helper.md) | Production updater acceptance remains open. Rootful Linux Docker/systemd and administrator setup required. No unattended updates, arbitrary archives or host commands. Checksums are not publisher signatures |
| About | Project facts, acknowledgements and the full project story in 28 languages. Switch the story language independently of the interface. | The development date is separate from the verified release date. A missing translation falls back to English. |
| AirPlay bridge | Explicit LAB session control, native receiver experiments, guarded relay/group ownership and bounded playback observations | Permanent receiver provisioning, session rearming and coordinator handoff are unfinished. Bounded Apple trials are not production acceptance; no automatic receiver start |
| DLNA library | Opt-in ContentDirectory browsing, selection and import; same-origin relay for MP3/AAC, FLAC, PCM WAV, M4A (AAC/ALAC), Ogg Vorbis and standard WMA. Manual IPv4 search only; permitted literal IPv6 addresses can be entered directly | [SoundTouch 30 tests](docs/dlna-library.md#verification): 79 of 84 variants played; five 24-bit FLAC/WAV profiles blocked on the tested build. Four additional controls rejected before import. No general NAS or model certification, NAS credentials, transcoding, playlists or generic AVTransport control |

Presentation setup requires explicitly configured, pinned radio SSH and exact
firmware/profile eligibility. Other controls do not silently enable SSH.
Protected-device checks remain mandatory, including in LAB. Deferred work is
not advertised as production-ready.

## Production path

### Web interface

- Easy Mode is the default for new installations and exposes only Setup,
  Radios, Remote Control, Presets, Multiroom, Alarm & Timer and Device Settings
- responsive dashboard and device views
- guided Setup 2.0 with visible preview and job progress
- presets, stations, playback remote and Multiroom controls
- provider/playback/metadata/reporting health and timeline
- settings, diagnostics and clearly separated LAB navigation
- Chromium coverage for desktop and 390–430 px mobile viewports

### Discovery and identity

- no automatic discovery on normal page load
- user-triggered, bounded SSDP discovery
- protected IP and advertised device-ID filtering before unicast follow-up
- `/info` identity read-back for devices found by the current action only
- stable device ID with safe DHCP-address rebinding
- bounded rediscovery after transport failure, with verified IP migration and
  circuit-breaker recovery instead of extended stale-address backoff
- exact model, firmware, product, variant and platform evidence
- failed current identity read-back makes setup ineligible even when historic
  data remains stored

### Setup

- one or more radios in a `MultiDeviceSetupJob`
- independent per-radio phases and partial-failure reporting
- identity and exact write-profile preflight
- backup and SHA-256 evidence before critical writes
- explicit server target and common preview
- per-radio comparison of the last saved Marge host and port with the selected
  setup target. Shown before routing confirmation even if the separate preview
  was skipped. Missing or ambiguous evidence is marked unknown. Different
  addresses need not mean different machines; this is not a live check of all
  service routes. Restoring the original display does not change routing.
- profile-bound HTTP/CLI-17000 operations
- reconnect and final read-back
- persistent progress across navigation/reload
- accurate routing-rollback scope
- optional volume-1 playback verification
- separate display and startup-logo choices per compatible radio, including
  jobs with a mix of patched and unpatched targets; no patches on display-less
  models. Choose **No patches** for no firmware changes across the job
- selecting only the logo leaves display preferences intact. Language and the
  native standby clock are still checked where supported
- original-display/bootlogo restoration followed by verified off-device archival and targeted cleanup of the inactive patch package; battery modifications and unrelated radio data are preserved
- configured, pinned root SSH required for presentation; no browser-supplied credentials
- original batteries and existing battery/application modifications preserved
- setup checks exact firmware images and reads back the selected components
  after reboot. A different installed combination requires a separate restore
  before a new installation; there is no silent upgrade

The user connects factory-reset radios to the home network before setup.
BASSWIESN does not configure computer or radio Wi-Fi.

### Protected devices

- configurable protected IPs and stable device IDs
- centralized guard before HTTP, URL redirects, DNS-pinned targets, CLI, SSH,
  Telnet, Setup, Presets, Multiroom and background transports
- protected SSDP replies discarded before descriptor fetch
- public builds contain no private installation identity

### Cloud/provider contracts

- confirmed Marge/BMX/Orion/station/source/account compatibility paths
- unknown writes fail closed with diagnostics rather than fake success
- provider and playback state modeled separately
- ReportingScheduler with POST, dynamic URL, `nextReportIn`, persisted due
  time, queue limit 20 and bounded retries
- restrictions parser for optional unsigned 64-bit `inactivityTimeout`
- missing or zero inactivity timeout means disabled; no local six-hour default

### Playback and health

- Pause, stop and buffering break the position-stall observation window. A
  missing position is not evidence that a station stopped playing.
- When resolving a station on submission, the server reads at most a 4 KiB
  preview into the playlist parser, even when the station ignores HTTP Range.
  An incomplete last URL is not selected. This is not a playback test.
- The LAB list picker accepts UTF-8 `.m3u` or `.pls` files (64 KiB, up to 100
  stations) with simple HTTP(S) host names and paths. No file upload, bulk
  write, playback, HLS conversion or preset change. Lists with IP literals,
  credentials, query strings, unsupported paths or invalid entries are rejected.
- Play, source and preset selection with radio read-back
- Pause/Stop report failure when firmware ignores the command
- PlaybackHealth: stopped, starting, buffering, playing, paused, stalled,
  recovering and failed
- ProviderHealth, MetadataHealth, ReportingHealth, SessionHealth and
  StreamHealth remain separate
- evidence-based `INVALID_SOURCE` classification with `UNKNOWN` fallback
- automatic recovery limited to read-back, metadata refresh, provider refresh
  and stream URL re-resolution
- separate per-radio opt-in for one-shot recovery after a confirmed local
  live-radio FINISH: fresh identity, hashed backup, public-only stream probe,
  no standby wakeup, no zone changes, no volume/preset write and verified playback
- explicit commands invalidate queued reconnects; finite retry budget and no
  replay of pending work after process restart
- no automatic reboot or factory-reset recovery

### Presets

- read, write, delete, clone, sync and compare
- revision and expected previous state
- backup and SHA-256 reference
- radio write followed by radio read-back before local commit
- divergence marker, reconciliation and rollback states
- station logo/source icon data where supported by the normal preset contract
- explicit no-station-logo mode with artwork-only preview, backup and read-back
- distinct BASSWIESN Multiroom presets
- per-slot checker states `VALID`, `WARNING`, `BROKEN` and `UNKNOWN`, based on
  radio read-back, source/account, provider, stream and local mapping evidence

### Metadata and artwork

- station, track, artist, album and `imageUrl`
- provenance, confidence, update time and stale state
- runtime metadata changes without source reselect, `SetURL` or rebuffer
- scheduler floor/coalescing based on confirmed research behavior
- browser artwork cache with provider image, station logo, source icon and
  fallback
- radio display capability kept separate from browser artwork
- optional local time in the playback title, enabled for new preferences,
  preserving existing opt-outs and canonical song metadata; no preset rewrite
- track/artist availability depends on supplied metadata; no universal live
  song metadata is guaranteed
- opt-in, bounded ICY extraction for compatible public streams with guarded
  DNS/redirect handling, per-station caching and backoff
- any combination of station, artist, title, local time and other station
  information, ordered individually in the radio's title line
- preview/edit/save/read-back; missing information omitted and long fields
  shortened without removing a selected clock
- no separator dot before the clock; native header/font/scrolling remain
  firmware-controlled

### Explicit radio restarts

- one or multiple selected radios; never the protected devices
- current identity and exact model/firmware profile, full required readbacks,
  routing backup and verified SHA256 before any command in the batch
- fixed researched reboot command, maximum four concurrent dispatches
- per-radio return/read-back, explicit differences and no fake all-green state
- firmware may change boot volume or the source registry; before/after values
  are shown, not silently overwritten
- missing sources alone trigger bounded read-only checks and a second full
  snapshot before confirmation; a changed account, volume or group cannot
  be cleared by a late source
- no playback resume, volume write or factory reset
- optional weekdays/time/timezone schedule, off by default, standby-only,
  no active group, no catch-up and no duplicate/replayed occurrence
- missing required backup or an unavailable device blocks the whole batch
- reboot backups remain private; a full 512 MiB budget blocks new jobs until
  the operator exports/reviews existing backups

### Multiroom

- create, join, leave and reconnect
- master/member topology and source observation
- clock, output latency and volume treated as separate contracts
- preserve-volume option sends no BASSWIESN `SetVolume`
- volumes recorded before and after so firmware changes remain visible
- optional per-radio start volumes, verified before zone creation
- BASSWIESN Multiroom preset reconstruction

### Diagnostics and persistence

- additive database migrations
- per-radio diagnostics timeline
- redacted support bundle with manifest and checksums
- append-only write ledger
- request and master logs with secret redaction
- firmware/capability profiles and AirPlayReadiness evidence
- retention and cleanup jobs
- parent-only schema initialization before child services start
- a failed required service terminates its siblings so Docker can restart the
  whole application; readiness checks WebGUI, cloud and diagnostics separately
- optional systemd host observer: minute samples, CPU/RAM/process/container/log
  evidence, fourteen-day rolling retention, 1 GiB budget and 512 MiB free reserve
- observer is host-only, does not query radios and never repairs/reboots services

## Diagnostic only

### AirPlayReadiness

BASSWIESN evaluates time-bounded evidence for:

- product
- authentication hardware
- STS registration
- source visibility
- `_airplay._tcp` and `_raop._tcp` mDNS
- pairing
- PTP
- audio

The normal UI reports Ready, Partially ready, Not supported, Blocked or
Unknown. It does not implement MFi bypasses or firmware patches.

## Limited or model-dependent

- Write-enabled setup is restricted to exact researched firmware profiles.
- Pause and Stop behavior varies by source/firmware.
- Multiroom firmware may alter a member volume even when BASSWIESN sends no
  volume command; the change is reported, not silently reversed.
- Radio-button preset verification may require a manual physical press.
- Routing rollback does not imply a full restoration of every internal account
  or environment value.
- Offline capability is reported per dependency; “fully offline” is not a
  blanket product claim.
- Browser artwork does not prove arbitrary OLED bitmap support.

## LAB / experimental

- Telnet reboot with explicit confirmation
- Standby Clock recovery
- BatteryMonitor patch and rollback for specifically validated binaries
- local media catalog, local queue and radio-side NAS diagnostics
- announcements/TTS experiments
- advanced SSH/profile diagnostics
- manual recovery stages above stream re-resolution
- firmware-dependent single-member Multiroom removal with bounded distributed
  read-back
- exact-profile, backup-first Factory Reset with explicit typed confirmation;
  manual Wi-Fi reconnection may be required afterward

LAB functions are never silently promoted into normal setup or automatic
recovery.

## Not implemented or deliberately excluded

- automatic Wi-Fi provisioning or setup-access-point joining
- factory reset as a normal product button
- arbitrary firmware flashing or patching, NAND or bootloader modification
- AirPlay/MFi authentication bypass
- arbitrary SSH/Telnet shell console
- fake-success catch-all provider writes
- automatic radio reboot loops
- a guarantee for all SoundTouch models or firmware versions
- complete replacements for every discontinued third-party music provider

## Validation commands

```bash
make test-fast
make test-integration
make test-ui
make test-hardware
make test-release
```

Hardware results are reported separately by exact model and firmware. Long-run
stability is never inferred from short software tests or log duration alone.
