# Display, boot lettering and patch recovery (LAB)

In **Setup → Radio firmware and display**, the web interface preselects
**Display** and **BASSWIESN startup logo** for each matching radio profile.
Both are optional. A checkmark is a request, not evidence that a patch is
installed. Opening the page or starting BASSWIESN does not inspect a radio,
install a patch or upgrade existing firmware.

| Selection on one radio | What a fresh installation activates | What stays unchanged |
| --- | --- | --- |
| Display and startup logo | Song layout, dedicated clock and BASSWIESN lettering while booting | Battery and Wi-Fi |
| Display only | Song layout and dedicated clock | Original boot writers, battery and Wi-Fi |
| Startup logo only | BASSWIESN lettering while booting | Application, display preferences, battery and Wi-Fi |
| Neither | Normal setup for this radio | Firmware, display preferences and any existing patches |

You can mix these choices in one job. For example, leave both boxes checked
in the kitchen and clear both in the office. If no radio should receive a
patch, choose **No patches** for the job. A radio without a display is never a
patch target. No option here installs a replacement-battery or Wi-Fi patch.

For an existing installation, **No patches** and two unchecked boxes mean
**keep what is there**, not remove it. A known installation matching the
requested components is verified without replacing it. A different nonempty
selection stops with `PRESENTATION_DIFFERENT_SELECTION_RESTORE_ORIGINAL_FIRST`.
Use **Restore original** for that radio separately,
verify restoration and cleanup, then start a new setup. Never use a factory
reset to switch combinations.

The owner reports continued correct operation of the installed display,
boot lettering, language and standby clock, including normal display actions.
Setup and restoration were also reported successful on the private fleet.
These observations apply to the earlier combined installations. Display-only,
logo-only, mixed jobs and their recovery still require attended hardware
checks. Previous observations do not qualify other models or firmware images.

The LAB patch selector saves independent **plans**, not installation receipts.
New plans default all components to **Keep unchanged**. Previously saved choices remain intact,
including removal plans needed for recovery. This independent selector remains
plan-only; the standard setup owns the actual presentation installation and
its explicit recovery action. A saved selection is never
reported as installed, hardware-tested or production-ready.

## App prompts and error history

Open **Problems & help** in Easy, Standard or LAB. This is the most recent
stored history (up to 100 entries over seven days), not a live check. Select a
room to narrow the list. Refresh rereads the local database without sending a
command to a speaker. Expand a card for its diagnostic code. An empty history
does not establish that playback works.

For example, a source mismatch during AirPlay means that the radio did not
confirm the requested source. It does **not** identify the underlying cause.
Return output to the Apple device and compare an ordinary preset before
troubleshooting the bridge. A reporting problem does not imply silence.
The history cannot see a screen that has no corresponding server event.

**Optional private OLED package (LAB).** The existing playback layout and boot logo
do not replace the original app prompts. For the reviewed 128×100 SCM images,
the separate candidate replaces eight download graphics with one language-neutral
setup illustration and updates 15 records per language in 24 catalogues. It
retains service errors, keeps hardware and controller terminology neutral, and
leaves update and recovery messages, web resources and manufacturer artwork
unchanged. No credentials, original firmware data or modified firmware files
belong in this repository.

The source checkout includes a private preparation tool. Run
`python -m tools.prepare_display_resources --help` for the two local paths.
It requires a copy of the exact reviewed radio files, the project Python
environment and Node 22. Use a new destination under a private directory
outside the project. Nonmatching inputs are rejected. The result is a pair
of data archives and a digest manifest, **not an installer**. Keep the printed
manifest hash separately. Do not unpack the archives over a live radio.

The private setup adapter can take an explicit per-device `private_oled`
mapping of stable ID to (private directory, expected manifest SHA-256).
This is not a browser-supplied path, a default, or an upgrade switch. It
requires an explicit display selection and a fresh, reviewed SoundTouch 30
(mojo/SCM) or Portable (taigan/SCM) baseline. The server rebuilds the two
archives from the verified originals and compares them byte for byte.
An existing installation without this option must first go through the
separate original-presentation restore and verification flow. Do not edit
its controller or receipt in place. A radio factory reset is not that flow.

At cold start the controller checks the originals and uses read-only file
mounts from RAM before the application starts. The flash copies of the 32
assets are not overwritten. The controller checks the source inode, mount
flags and content of every file. The server independently checks them again
and requires a new healthy boot before recording success. On rollback it
requires the 32 originals without mounts before archiving the inactive package,
then verifies its absence. An interrupted or unrecognised state requires
review, not a second write.

Isolated RAM copies passed mount and rollback checks on both SCM profiles.
This did **not** change what the radio displayed. Cold activation on the
live paths, first-frame rendering, visual acceptance and full on-device
rollback remain manual tests. Keep the manufacturer update and recovery
paths out of this package.

## Radio display in the remote

Open **Remote → Radio display** for the selected room. Opening the editor
reads the saved setup evidence. **Check display patch on radio** explicitly
requests a read-only inspection using the existing protected-device and pinned
setup connection. It does not reboot the radio or install anything. Only that
response is a live check. A saved selection is never installation evidence.

| Last verified display | Editor |
| --- | --- |
| BASSWIESN layout | Separate song fields and a sample of the playing screen |
| Original display or boot logo only | Existing title-line editor, including field order |
| No record | Classic editor; a supported earlier installation can be checked explicitly |
| Conflicting evidence | Editing blocked; check the device and setup record |
| SoundTouch 10 | No display editor |

The **BASSWIESN standard** keeps the existing station, title, artist and clock.
Select **Title only**, **Artist only** or **Station and large clock** to filter
the song fields BASSWIESN sends to this radio. The example without song data
only changes the preview. Choose **Use BASSWIESN standard** and then **Save**
to return to the default. Neither opening the editor nor changing the preview
saves a selection. The server verifies each save by reading it back. A stale
editor cannot overwrite a more recent selection. Reload if a change is
unconfirmed.

These settings affect metadata supplied by BASSWIESN, not independent sources
such as AUX or Bluetooth. The radio still draws the station, local zone label
(on supported versions), clock and large-clock fallback. The clock must have a
valid time and nonzero brightness. There is no second clock in the title.
The preview is illustrative, not a screenshot. The standby clock link opens
the selected radio in device settings; reload its values before changing them.
Clock brightness is not playback panel brightness.

The optional per-radio profile is separate from the original setup/rollback
preferences. A verified return to the original display stops applying this
profile. The mobile UI and provider paths are software-tested. The optional
layouts still need a visual check on the physical displays.

## Multiroom station prefix

The new display revision prefixes the station header with `[M] ` for the local
Bose Zone master and `[G] ` for a member. Standalone and not-yet-observed roles
have no prefix. Sender metadata, presets, track/artist fields and the centred,
raised clock are not rewritten. Moderation still shows the station once and a
large clock. Long station labels repeat the prefix on each display page.

Role comes from the existing local `ZoneStateInfo` display callback, not a
provider string shared by all group members. Invalid role bytes clear the
indicator. There is no new polling thread, file injector or networking. Apple
AirPlay grouping alone does not establish a Bose Zone role.

The authored ARM hook, state transitions, text paging and raster comparisons
are software-tested; the callback completion and final raster backend are
explicit emulator doubles. **This revision needs real-radio visual and
join/leave acceptance.** Boot-logo code and BatteryMonitor remain unchanged;
the separate known 28-byte application modification is preserved by composition.

Updating BASSWIESN or choosing Normal does not upgrade a radio's display.
The patched setup preserves a known older installation, too. Check
`presentation_zone_labels` in the verification result:

- `NOT_INSTALLED_EXISTING_LAYOUT_PRESERVED`: no new zone labels were verified.
  This is expected for a logo-only installation or a retained older layout.
- `INSTALLED_VISUAL_ACCEPTANCE_REQUIRED`: the expected image was detected.
  With the radio standalone, confirm there is no prefix; create a Bose Zone,
  check the master and member labels, then leave the group and check that
  the indicators disappear. A hash cannot prove what is on the panel.

## Integrated standard setup

Each requested patch requires identity and protection checks, exact image
compatibility, verified off-device backups and post-reboot verification.
Success changing the server addresses does not prove that the patch is active.
Unknown images block installation. **SoundTouch 10 has no display:** neither display nor
boot lettering is offered. Normal routing setup remains subject to its own exact
write-profile gate; omitting patches does not authorize an unsupported model.
The current setup profile catalogue has no ST10 write profile, so ST10 remains
blocked for setup until that independent path is qualified. Playback support or
an old feature-list statement is not a substitute for setup qualification.

The coordinator now executes this contract. The catalogue reports
`IMPLEMENTED_HARDWARE_ACCEPTANCE_REQUIRED`, not universal production support.
Previously supervised installs qualify the patch images, not this new complete
setup orchestration. The UI requires an explicit firmware-change/reboot
acknowledgement. Pinned root SSH must already be configured; there is no default
password, automatic host-key trust or generic command accepted from the browser.

Before routing changes, setup checks the radio, backs up its settings and
verifies a private firmware backup. For a fresh install, even when you select
one component, setup prepares and checks candidates for **both**. Keeping the original
files and candidates together makes it possible to verify what was changed
and what was preserved. An extra file in this package is not an active patch.
The installer activates only the requested components after checking that the
radio is in standby and not grouped. A full reboot and readback follow.

Select **No patches** to skip presentation firmware operations and SSH access.
Normal still backs up state, configures local routing, reboots and verifies
language and the native standby clock on display-equipped models. It preserves
provider display preferences and all existing firmware patches; it is **not** an
uninstaller. When a patch is requested, an unsupported model, image or startup
hook, or missing pinned SSH, stops setup for that radio before route writes.

With **Display** selected, setup keeps the original BoseApp and binds a
verified image read-only before application startup. It checks the boot guard
on the new boot. Without Display, the original application and startup path
must remain in place. With **Startup logo** selected, setup replaces both boot
writers using verified temporary files and returns the root filesystem to
read-only mode. Without the logo, both writers must still match the original.
Kernel, bootloader and BatteryMonitor are not written.

The native clock is enabled without replacing timezone/brightness attributes.
Both normal and patched setup set the radio language to the configured
BASSWIESN system language (`web_language`). Only established firmware language
IDs are used; unsupported UI languages fall back to English. The previous radio
language, including the uninitialized factory value, is backed up privately.
After the final settings write, both language and standby-clock state are read
back on display-equipped models, even if only one changed. A lost reply is
never retried blindly. A mismatch blocks setup completion.
Names, presets, volume and existing battery modifications are not reset to
generic defaults. This is not a factory reset or an automatic startup action.
Only the display selection changes provider preferences to separate title and
artist without a duplicate clock. A logo-only installation preserves them.

Receipts and private firmware backups live under the configured data directory,
`setup-rebuild/<run>/<device>/baseline/presentation/`. They must remain private.
The distributed recipe contains authored payloads and short owned patch ranges,
not a complete vendor executable. No firmware compiler is needed on the Pi.
Every remote mutation has durable intent; a timeout never triggers a replay.
The offline backup is verified before the radio receives its backup receipt.

### API selection

The web interface sends its selection explicitly. For compatibility, omitting
`presentation_mode` from an API request still means `normal`. In a
`patched` request, omitting `presentation_by_device` requests **both** patches
on **every** selected radio. The API does not silently drop unsupported targets.

Example selection fields for a preview, not a complete start request.
Replace the example IDs with the IDs returned by the device list:

```json
{
  "device_ids": ["EXAMPLE-RADIO-A", "EXAMPLE-RADIO-B"],
  "presentation_mode": "patched",
  "presentation_by_device": {
    "EXAMPLE-RADIO-A": ["display"],
    "EXAMPLE-RADIO-B": []
  }
}
```

The first radio gets only the display, the second gets normal setup. Supply
exactly the selected device IDs as keys in their canonical uppercase form.
Allowed lists are `["display"]`, `["bootlogo"]`, both entries once each, or
`[]`. An all-empty map, an unknown or duplicate component, a missing or extra
ID, or a map in any other mode is invalid. The preview's
`presentation_required` is the union across the job. Check each
`devices[].presentation_required` against the requested list for that
device ID before confirming.
Starting a real patched job additionally requires `presentation_acknowledged: true`.
The separate `original` action requires `restore_acknowledged: true` and no
component map. Neither a preview nor an acknowledgement is proof of installation.

### If power, storage or the connection fails

Stop and read the last recorded setup phase **before starting another job**.
Keep the private setup backup on the server. An archive without a completed
receipt may be the only copy of the previous state. BASSWIESN will not replace
it in the same job. Do not remove pending markers, temporary copies or locks
by hand to force setup through.

| Last observation | Consequence |
| --- | --- |
| Insufficient or unreadable free space | No new installation is approved. Check both radio filesystems and the backup destination on the server. |
| `STAGE_INTENT` or `RECEIPT_INTENT` | Transfer or backup acknowledgement may have stopped partway through. Preserve both copies; manual inspection is required. |
| `ACTIVATION_INTENT` or `ROLLBACK_INTENT` | A command may already have taken effect. Read back the owned package, startup hook and **both** boot writers. Never repeat the command just because the reply was lost. |
| `CONFIGURED_REBOOT_REQUIRED` | Files were configured, not verified in use. Check for a different boot ID and expected hashes. Display needs a healthy guard and a read-only application mount; logo-only must have no such mount. |
| Original verified, cleanup unconfirmed | The display was restored. Review the separately retained archive and cleanup receipt before reclaiming storage. |

Fresh installation requires at least 24,000 KiB free on the radio data volume
and 1,024 KiB on the root filesystem. The data requirement increases if the
upload, unpacked contents, original files and reserve require more. Space is
checked again before transfer. A server disk filling up while recording an
intent also stops the next operation.

When the startup logo is selected, the controller prepares and checks both
boot writers before replacing either.
The two renames are **not** one atomic filesystem operation. A power cut
between them can leave a mixed pair. Incomplete selections, unfinished writes
and mismatched writers block a new display bind. When both components are
selected, the display is enabled last.
After a failed guard, an explicit setup rollback may preserve the previous
boot marker as evidence only once the original app is back on a later boot
with the display disabled and no application mount. Missing or contradictory
evidence requires manual review.

These are software safeguards, not certification against physical power loss.
Existing installations keep their original controllers. Do not interrupt
power on a household radio to test recovery.

### Two distinct recovery operations

**Setup rollback** restores preferences and removes **only this job's** new
display/boot installation, then verifies original hashes after a full reboot.
It preserves adopted installations. After a successful rollback of a new
installation, the job checks the disabled controller, backups, exact components
and reboot again before moving its own inactive package out of the installation
path. It does not delete the archive. If `presentation_archive.archive_verified`
is not true, or an older job lacks these receipts, inspect the package before
reinstalling. Do not retry a move after an uncertain response. Routing/account recovery retains
its partial-restoration limitations; this is not a factory reset.

**Restore original** removes the installed presentation
combination, not server settings or unrelated battery changes. After reboot,
BASSWIESN checks the application, battery, splash pair and startup file,
the private backup and the identity of the inactive package before archiving
it. Cleanup is separate:
if `presentation_cleanup.cleanup_verified` is false, review the retained
package before reinstalling. Keep the off-device backup in either case.

An invalid boot ID, a second reboot during verification, an unexpected
controller or a changed backup requires review. Do not retry a write to
resolve uncertain state. Read the radio and the job receipt first.

Optional presentation does not enable the battery patch and does not
remove the recovery path. Display, boot writers and battery firmware still own
separate files and must remain independently reversible. The setup preview must
disclose firmware changes before explicit execution; ordinary discovery or
first page load must never trigger them.

## Components and ownership

| Option | Changes | Must preserve | Status |
| --- | --- | --- | --- |
| Display | Owned BoseApp display hooks, separate read-only cold-boot image | Existing non-display BoseApp changes, BatteryMonitor, presets, routing | LAB; private SCM/SM2 trials, with human acceptance and screenshot limitations recorded separately |
| Boot lettering | Both native `splash-write` executables | Native progress handling, battery/display choices, kernel and bootloader | LAB; lettering observed partway through boot, not confirmed on the earliest frame |
| Replacement battery | Existing exact-image BatteryMonitor patch | BoseApp and splash writers | Separate Portable-only LAB option; unnecessary for original batteries |
| [Wi-Fi recovery](../modules/radio-patches/wifi/README.md) | Private, attended trial only | Saved profiles, radio firmware and router settings | SoundTouch 30 SCM candidate; no automatic installation or hardware qualification |
| Long-press reboot | Not enabled | Existing power-button behavior | Experimental; not qualified |

LAB is a maturity label, not permission to bypass identity, protection, backup,
readback or firmware checks. Protected devices remain excluded by both address
and stable identity. A similar version number is insufficient for eligibility.

## Display behavior

During music playback the intended layout is station name, song title, artist,
and a centred clock. The accepted footer clock remains raised by five pixels
with its larger font. A new moderation layout handles absent song information:
when title repeats the station and no distinct artist exists, the station is
shown once and the real clock is larger in the middle. The bottom row is empty.
A real artist/title restores the normal music layout. No time or song is
invented when its source is missing. The native standby path is not changed by
this moderation rule.

The renderer operates only on recognized native display objects. It delegates
unsupported states/overlays to the existing renderer. Offline ARM instruction
tests use explicit raster/driver doubles: they are not full-device emulation,
audible-output evidence or a guarantee for every source/model.

### Current private acceptance

Cold-start application/API, exact installed hashes and unchanged presets/zone
were checked on one SoundTouch 30 SCM, two Portable SCM units and one
SoundTouch 20 SM2. The original BatteryMonitor remained unchanged on the
original-battery unit; existing custom battery/application changes remained
unchanged on the previously modified Portable. This verifies preservation,
not a new qualification of the historical battery modification.

The operator accepted the real music layout and the larger moderation clock,
including an ANTENNE BAYERN interval without song data. The feedback about
Portable displays did not identify each individual unit, so it must not be
turned into four independent visual approvals. The SM2 screenshot observation
remains inconclusive. No all-source, long-duration or first-boot-frame approval
is implied by these short checks.

For this layout, separate title/artist metadata is supplied rather than a single
composed title string. BASSWIESN's additional title-line clock is disabled to
avoid duplicating the native clock. The device clock configuration remains
enabled. Save these server-side preferences too: restoring firmware alone does
not restore the previous BASSWIESN metadata presentation.

### Screenshot interpretation

A 128-by-100, 8-bit framebuffer is not sufficient evidence that its bytes are
linear grayscale. Some raw conversions produced apparently missing text while
the operator could see a correct physical display. The inspected firmware's
native screenshot utility obtains the framebuffer color map and produced useful
captures on SCM devices. Some SM2 captures remain incomplete or ambiguous.
Do not infer a broken renderer, or claim visual acceptance, from those captures
alone. Physical observation and reproducible model-specific capture validation
remain separate checks; experimental nibble conversions are not verified screen
images.

## Battery compatibility is preservation, not an extra installation

Display and boot lettering never patch BatteryMonitor. The known stock,
BASSWIESN replacement-battery and previously observed custom BatteryMonitor
hashes are separate compatibility states. An original battery must not receive
the replacement-battery option merely because display or boot lettering was
selected.

Some radios already have a modified BoseApp as well as a modified BatteryMonitor.
These are distinct facts. A display candidate must be derived from the exact
existing application, changing only owned ranges. Existing changes outside
those ranges are retained byte-for-byte. Overlap, unknown hashes, a partial
boot-writer pair, changed startup hooks or an unexpected framebuffer block the
operation. Never copy a whole stock BoseApp over a previously modified image.

Known compatibility does not certify the behavior of an unrelated historical
patch. No identity cloning, authentication bypass or additional AirPlay unlock
is introduced by the display composition.

## Install and recovery contract

1. Identify the exact device, model, variant, platform, firmware and panel.
2. Capture current application, BatteryMonitor, both splash writers, startup
   script and relevant configuration. Verify private off-device SHA-256 backups.
3. Build both candidates from the exact base; prove the owned byte ranges
   and preservation of unrelated changes. Inspect any existing startup script.
4. Require suitable power, standby, enough space, no concurrent mutation and
   a confirmed recovery path. Never kill or replace a running BoseApp inode.
5. Stage the package. Only a selected display needs the cold hook before the
   native service supervisor. Retain any approved existing nonblocking startup
   script. Only a selected logo needs replacement of the boot writers.
6. Activate with a complete device reboot, not a warm application restart.
7. Check stable identity/API/process, actual hashes, read-only root filesystem,
   unchanged battery hash, preserved logger, presets and zone; inspect the real
   framebuffer and request listening acceptance separately when relevant.

Display boot probation requires repeated stable API/PID observations. An incomplete
probation disables the next binding; a failed initial boot can request one
whole-device reset. This is not a permanent health watchdog and is not a promise
that every possible hardware failure can recover remotely.

Display removal disables its own hook and uses a full reboot to drop the bind.
The exact pre-patch application remains underneath, including earlier unrelated
modifications. Boot-logo removal restores only the two verified splash writers.
Battery rollback is a separate operation with its own verified backup.
The original recovery action is not a switch for removing just one half of
an installed pair. Restore the pair first, then choose the one to reinstall.
Existing logger startup must be restored byte-for-byte. Diverged files are
not silently overwritten.

Do not use factory reset as a substitute for patch rollback: it does not
necessarily restore root-filesystem executables. Keep all original backups.

## ANTENNE BAYERN and missing metadata

Observed main AAC and MP3 ICY feeds returned a station slogan rather than a
song. The station's [web player](https://www.antenne.de/webradio/live) uses a
separate programme metadata endpoint. The optional collector now recognizes
only the exact main-feed addresses and reads explicit artist/title fields from
that endpoint. Freshness, channel and programme class are checked; moderation
clears old song fields. Requests are public-address-validated, DNS-pinned,
time/size-limited, without credentials and without following redirects.

If that source fails, ordinary bounded ICY collection remains the fallback.
No preset URL is rewritten, no audio is proxied and metadata failure cannot
stop playback. Programme timestamps are not proof of sample-accurate alignment
with delayed or personalized stream audio. Other stations and subchannels are
not mapped by name or guessed from this feed.

In the private AAC trial, actual `now_playing` readback and a native display
capture contained separate track and artist fields. The operator also confirmed
the station/large-clock layout when no track or artist was provided. This is
not a claim that every ANTENNE stream variant or song transition is validated.

## Source and publication boundary

Authored renderer and boot payload sources are in `modules/radio-patches/`.
Firmware, full patched executables, local device identities, backups, SSH host
keys and private installation packages must remain outside version control.
There is no public firmware distribution or universal install script.

Software tests, exact-image inspection, on-radio runtime checks and human
display/audio acceptance are separate evidence classes. The LAB UI and this
document must not turn a saved plan or a simulator result into hardware proof.
