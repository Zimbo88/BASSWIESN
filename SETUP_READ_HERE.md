# BASSWIESN Setup Guide

**BASSWIESN 6.0.0.** This guide covers installation,
safe upgrades and integrated radio setup. Opening the
web interface does not automatically upgrade or patch existing radios.

This guide describes the normal end-user setup flow. BASSWIESN is an
independent, unofficial project and is not affiliated with Bose.

## Requirements

- Docker Engine and Docker Compose v2
- a trusted private LAN
- a Linux host (x86-64 or ARM64) that stays on while the radios use BASSWIESN
- at least 2 GiB free in the installation directory, more for large databases
- internet access on the host to build the Docker image
- SoundTouch radios already connected to that LAN by the user

**No patches** leaves firmware and existing patches unchanged. With patches
selected, display and boot-lettering changes require an exact supported
firmware image and pinned root SSH. If either check fails, setup stops for
that radio before it changes the server addresses. Both paths require an
approved write profile, reboot the radio and verify its language and native
standby clock where supported. Review the firmware-change acknowledgement
and backup/recovery scope before confirming a patch installation.
See [radio presentation and recovery](docs/RADIO_PATCHES.md).

## Installation

Use the official Docker release archive and [verify it before unpacking](docs/releases/6.0.0/RELEASE_NOTES_6.0.0.md#check-the-package).
GitHub's automatic “Source code” archive is not the installation package.
For an existing installation, follow the upgrade instructions below.

From a freshly unpacked release directory, run:

```bash
./install.sh
```

If asked whether to enable the update service, press Enter to leave it off.
The experimental LAB updater requires separate host setup. You can also run
`./install.sh --no-updater` to skip this prompt.

The installer creates the required local directories, creates `.env` from
`.env.example` when necessary, detects usable physical host addresses, builds
the container and starts BASSWIESN. It never replaces an existing `.env`.

Once the installer confirms the container is healthy, open the Web UI at:

```text
http://<BASSWIESN-host>:1328
```

The local SoundTouch compatibility service uses port `1516`; diagnostics use
port `1860`.

## Updating an existing installation

Do not run the new-install block on top of a running installation. Do not delete
the old folder or use `docker compose down -v`. The database, presets managed
by BASSWIESN, preferences and `.env` belong to your installation, not the release.

**Already using the LAB update service?** Do not move that installation.
The service is tied to its original directory and container. Follow the
[administrator setup and rollback guide](docs/update-helper.md) instead.

For a manual update on a single Docker host **without** the update service:

1. Note the exact old installation directory and running version. Download the
   approved target version's archive and `SHA256SUMS` into a new directory; verify the checksum and
   unpack it, but do not start it yet.
2. Plan a short interruption. In the **old** installation directory run
   `docker compose stop`. This closes the application before the database copy.
3. Make a private backup of the complete old directory, including hidden `.env`
   and `data/`. Preserve file ownership and permissions. Check that the backup
   can be read. Do not post it in an issue.
4. Copy the stopped installation's `.env` and complete `data/` into the unpacked
   new release. Use the host administrator if permissions require it. Do not
   use a sample database or overwrite a backup with a fresh empty database.
5. Run `./install.sh --no-updater` in the new release directory. Verify the
   **approved target version** in About, then check your radio list, presets
   and settings. Only then test normal playback.
6. Keep the old installation and its matched data backup. If the update fails,
   stop the new instance before starting the old version with the **old data**.
   Do not run two instances or downgrade using a database changed by a newer version.

Installation layouts differ, so these steps deliberately do not guess paths or
automatically copy/delete your data. If unsure, stop before step 2 and ask for
help with the non-secret layout information. Checking for a new release does
not install it.

## Important Wi-Fi boundary

The user must connect every factory-reset radio to the home Wi-Fi or wired LAN
before BASSWIESN setup begins. Use the normal device/vendor procedure for this
step.

BASSWIESN does not:

- switch or reconfigure the host computer's Wi-Fi;
- provision radio SSIDs or Wi-Fi passwords;
- store household Wi-Fi credentials;
- join a radio setup access point;
- run discovery automatically when the Web UI opens.

## Choosing display and startup options

After you select radios, look under **Radio firmware and display**.
**Choose patches** preselects both options for each compatible radio.
The checkboxes describe what you want to install, not what is already
installed. Open **Requirements and differences** for the three modes.

| What you want on a new installation | Display | BASSWIESN startup logo |
| --- | --- | --- |
| Song details, dedicated clock and startup logo | Checked | Checked |
| Song details and clock, original startup screen | Checked | Unchecked |
| Startup logo, no change to display preferences | Unchecked | Checked |
| No firmware change for this radio in a mixed job | Unchecked | Unchecked |

You can choose differently for each room. For **no firmware changes anywhere**,
choose **No patches** instead of clearing every box. A radio without a display
gets neither option. Normal setup still checks the exact device profile:
SoundTouch 10 has no qualified setup write profile yet. Replacement battery and
Wi-Fi tools are separate LAB features, never part of these checkboxes.

Unchecking a box does not uninstall a patch. To change an existing combination,
run **Restore original** for that radio separately. Adding an incompatible
radio pauses this operation instead of switching modes. Check restoration
and cleanup, then start a new setup with the desired choices. The new
single-patch and mixed paths still require attended hardware acceptance.

## Factory-fresh onboarding in the Web UI

1. Connect each reset radio to the home network yourself.
2. Open **Setup** in BASSWIESN.
3. Press **Search connected radios now**. This explicit action sends bounded
   SSDP multicast and reads `/info` only from the unprotected identities found
   in that invocation.
4. Review the device ID, address, model, exact firmware/build, variant,
   platform and matched write profile for every radio.
5. Select one or more radios and choose the BASSWIESN LAN address reachable by
   them.
6. If you want to test playback, select the optional check **before starting
   setup**. It is unavailable when restoring the original display and logo.
7. Review the choices above, then open the preview. Check each radio's server
   target, selected patches, access requirements and recovery information.
   The separate LAB patch selector saves plans; it is not an installer.
8. Start setup and confirm the selected firmware changes and automatic reboot
   when prompted. Follow each radio's progress. One radio can fail while
   others succeed.
9. Wait for backups, routing, reboot, reconnection and the final checks for
   language, standby clock, account and presets. Where a patch is requested,
   setup also verifies the firmware backup and the active components after
   reboot. A matching installation is verified without reinstalling it.
   If selected, the playback check runs automatically after the preset check.
   It verifies volume `1` before starting audio.
10. Review the final result and the exact rollback scope.

Reloading or navigating away does not stop a persistent setup job. Only one
setup job may write at a time.

## Device protection

Public releases contain no private device identities. Configure devices that
must never be contacted by both IP address and stable device ID:

```env
PROTECTED_DEVICE_IPS=192.0.2.25
PROTECTED_DEVICE_IDS=EXAMPLE-PROTECTED-ID
```

Replace the example values with the installation's own values. Protection is
checked before HTTP, DNS-pinned redirects, CLI, SSH, Telnet, Setup, Presets,
Multiroom and background transports. SSDP replies carrying a protected
identity are discarded before unicast follow-up.

## Server address selection

The UI offers physical LAN addresses only. It excludes loopback, unspecified,
link-local and common container bridge interfaces. If more than one usable
address exists, select the network shared with the radios.

The installer may persist detected host addresses when it first creates
`.env`; it does not alter the operating system's network configuration.

## CLI 17000 and SSH

Setup uses the regular SoundTouch HTTP API, a profile-bound subset of CLI port
`17000`, and pinned root SSH for the integrated presentation work. Port `17000`
is not exposed as a general shell. The wizard does not assume a default password
or trust a new SSH host key automatically. Configure the supported SSH path
before the presentation preflight; do not disable verification to make setup pass.

SSH is required for either patch and for restoring the original, not for
**No patches** setup or ordinary HTTP playback. Its operations are fixed,
profile-bound and backed up; the browser cannot submit arbitrary shell commands.
Read [the complete patch contract](docs/RADIO_PATCHES.md) before use.

## Backups and rollback

Before critical writes, setup records the reachable routing/provider state,
device identity, exact firmware and checksums. A rollback preview shows which
values can be restored and verifies the result after writing.

The UI uses precise terms such as **routing rollback** when account,
environment or other firmware state cannot be proven fully restorable. It does
not call a limited restore a full rollback.

Setup rollback removes only the new installation owned by the selected job,
restores its saved preferences and verifies original hashes after reboot.
An adopted pre-existing patch remains installed. Existing battery modifications,
names, presets and volume must not be reset as generic defaults. Keep private
firmware backups off GitHub even when their hashes have been verified.

## What setup never performs

Neither setup mode performs:

- factory reset;
- arbitrary firmware flashing or patching of unknown images;
- installation of battery or Wi-Fi patches;
- MFi or AirPlay authentication bypass;
- NAND or bootloader modification;
- arbitrary shell commands;
- automatic reboot loops.

Only the selected, compatible display and boot-lettering patches are activated.
Language follows the configured BASSWIESN system language where the radio mapping
is established, otherwise English. The native standby clock is enabled and read back where
supported. A software test or saved plan is never an installation receipt.

## Troubleshooting

### No radio is found

- Confirm that the user has already connected the radio to the same LAN.
- Wait until the radio has completed its own network startup.
- Press the explicit discovery button again.
- Check whether SSDP multicast is allowed inside the trusted LAN.
- Do not disable device protection to make a radio appear.

### A radio is visible but cannot be selected

The card states the missing evidence. Common causes are an incomplete `/info`
read-back, an unreachable radio, or an exact firmware/product/variant/platform
combination that has no approved critical-write profile.

### Setup fails for one radio

Open that radio's error details. Other selected radios continue independently.
Use rollback only when a backup checkpoint and a documented restore scope are
available.

### Playback verification is blocked

Run the visible audio-safety check or leave the optional playback test off.
Audio validation is intentionally fail-closed and limited to volume `1`.

If a previous safe start was interrupted, an expired hold can also block
manual presets. Once the radio is out of any group and no one is listening,
open **Setup**, reload the saved list and choose the audio safety check on
that radio. Confirm the named target: the check sets level 1, stops playback,
checks standby and clears mute only after verifying the stopped state.
It never starts a station. A newer successful verification retires the matching
hold; the old job remains in history. If the check fails, inspect the reported
identity, group or volume discrepancy. Do not retry setup or reset the radio
just to clear the message.

## Security profile

BASSWIESN supports operation on a trusted private LAN. Do not expose its ports
directly to the public Internet. Use a separately managed authenticated reverse
proxy if remote access is required.

Local administrator authentication is opt-in. Configure it explicitly using the
[administrator guide](docs/ADMIN_AUTH.md); an unchanged legacy LAN deployment is
not protected by a login merely because authentication code is installed.

For release-specific behavior and known limitations, see
[the 6.0.0 release notes](docs/releases/6.0.0/RELEASE_NOTES_6.0.0.md). Advanced diagnostics and LAB
features are documented directly in the corresponding Web UI sections.
