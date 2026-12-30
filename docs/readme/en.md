# BASSWIESN 6.0.0 · 🇬🇧 English

[🌐 All 28 languages](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

Control your Bose SoundTouch radios from a phone or computer. BASSWIESN runs on your home network. Leave the server on; you can close the browser. This is an independent project, not a Bose product.

## New installation

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

Connect the server and radios to the same private network. Do not expose ports to the Internet. You need Internet access to download the package and build the image. Paste the whole block into Bash. It checks the download before unpacking and leaves the experimental updater off.

**[Already installed?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** Do not start a second instance. Stop the existing service, back up `.env` + `data/` and follow the linked upgrade instructions.

```bash
(
set -eu
release=https://github.com/Zimbo88/BASSWIESN/releases/download/v6.0.0
archive=basswiesn-docker-release-6.0.0.tar.gz
mkdir "$HOME/basswiesn-6.0.0"
cd "$HOME/basswiesn-6.0.0"
curl -fL --retry 3 -o "$archive" "$release/$archive"
curl -fL --retry 3 -o SHA256SUMS "$release/SHA256SUMS"
sha256sum -c SHA256SUMS
tar -xzf "$archive"
cd basswiesn-release
./install.sh --no-updater
)
```

## Set up your first radio

1. Open the web interface after startup, for example `http://192.168.1.50:1328`. Replace the example IP with your server’s address, not the radio’s.
2. Open Setup and start the search yourself. Check the room and exact profile. Critical changes require a match: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. Unknown combinations are read-only.
3. Display and startup logo are optional but preselected on compatible models. Choose **No patches** to keep the firmware as it is. This does not undo earlier changes.
4. Review the preview, confirm and wait for each radio’s result. Sending a command alone does not confirm the change.

## Play music

**Easy:** Choose a room in the remote, check the volume and play a station. Assign stations to the six preset buttons or use Multiroom to group rooms. Check levels again after grouping.

**Standard → Media/NAS:** Enable the [DLNA](../DLNA_GUIDE.md) library, connect a media server and add a track to Stations. Play it from there, even in Easy, while the library is enabled. The file stays on the NAS.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) runs in time-limited test sessions. It does not create a permanent receiver. Installing updates from the browser is also experimental.

Missing a radio? Check that it is on the same network and search again. If a station is silent, check volume and source first. Select **?** for help with the current screen.

[Changes](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
