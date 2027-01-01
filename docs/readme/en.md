# BASSWIESN 6.0.0 · 🇬🇧 English

[🌐 All 28 languages](../../README.md#languages) · [Home](../../README.md) · [Download](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**What would you like to hear when you press button 1?** With BASSWIESN you can choose a station for each of the six buttons on your Bose SoundTouch. Once you've set them up, leave your phone in your pocket and use the radio as usual.

Open BASSWIESN in a browser on your phone, tablet or computer. There's no phone app to install. This is an independent project, not a Bose product.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="Room overview with three example radios"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="Phone remote with six saved stations"></a>
</p>

## Everyday listening

- **Easy:** Open a room's remote. Check the volume, listen to a station and save it to a button in **Presets**.
- **Multiroom:** Group the kitchen and living room to listen together. Check the volume in each room after grouping. Separate the radios when you want to hear different stations again.
- **Radio display:** On supported models you can choose to see the station, clock and, if available, the song and artist.
- **Your music:** In **Standard → Media/NAS**, turn on the [DLNA library](../DLNA_GUIDE.md), connect your home music server and add a track to **Stations**. You can play it in Easy while the library is on. The file stays on your server.

## Before you start

Leave a Raspberry Pi or Linux computer running on the same home network as your radio. You can close the browser while you listen. You'll need internet access to install BASSWIESN and listen to online stations. Don't expose the service to the internet.

Setup supports specific versions of the **SoundTouch 20, SoundTouch 30 and SoundTouch Portable**. The name on the front isn't enough: BASSWIESN checks the exact model and software before making changes. You can view information for other models, including SoundTouch 10, but BASSWIESN won't change their setup.

<details>
<summary>Check the supported versions</summary>

SoundTouch 20 and 30 (SCM or SM2) and SoundTouch Portable (SCM) need firmware `27.0.6.46330.5043500`. Setup also checks the hardware variant. [More about compatibility](../REFERENCE.md#supported-hardware)

</details>

**Already using BASSWIESN?** [Update your existing installation](../../SETUP_READ_HERE.md#updating-an-existing-installation) before installing. Back up `.env` and `data/` with BASSWIESN stopped and do not start a second copy.

<details>
<summary><strong>First installation: show the commands for the Pi or Linux computer</strong></summary>

You need 64-bit Linux (ARM64 or x86-64), Docker Engine with Docker Compose v2, at least 2 GiB free, Bash, curl, tar and sha256sum. [Full installation guide](../../SETUP_READ_HERE.md#installation)

Open a terminal on that computer and paste the whole block. It downloads the [official release](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0), checks it and starts BASSWIESN. If the check fails, stop. The experimental updater stays off.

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

</details>

## First setup and adding a radio

1. Open the address shown after installation. For example, `http://192.168.1.50:1328` works if **192.168.1.50 is your Pi's address**, not the radio's.
2. Open **Setup**, start the search and select your radio. Check the room name before you continue.
3. On compatible models, the display layout and startup logo are preselected. To keep the current firmware on all selected radios, choose **No patches**. This keeps any changes you made earlier.
4. Review the preview, confirm and wait for the result for each radio. Then open **Easy → Remote**, check the volume and choose a station.

**No sound?** Check the room, volume and mute button. Try another station. If a radio is missing, check that it's on the same network and start the search again. The **?** button explains the current screen.

**LAB** is for experiments. [AirPlay 2](../airplay-timed-runtime.md) is a temporary test, not a permanent receiver. Installing updates from the browser is also experimental.

[What's new](../../CHANGELOG.md) · [Setup guide](../../SETUP_READ_HERE.md) · [MIT License](../../LICENSE)
