# BASSWIESN 6.0.0

**Keep listening to your favourite stations on your Bose SoundTouch radio.** Pick a station on your phone, save it to button **1** in the kitchen and press **1** tomorrow morning. Your phone can stay in the bedroom.

BASSWIESN runs on a Raspberry Pi or Linux computer at home. Open it in a browser on your phone, tablet or computer. You don't need to install an app on your phone.

[Choose your language](#languages) · [Check your radio](#will-it-work-with-my-radio) · [Get started](#quick-install) · [Already installed?](#updating)

<p align="center">
  <a href="docs/screenshots/rooms.png"><img src="docs/screenshots/rooms.png" width="74%" alt="Room overview with three example radios"></a>
  <a href="docs/screenshots/remote.png"><img src="docs/screenshots/remote.png" width="20%" alt="Phone remote with six saved stations"></a>
</p>

*The room overview and phone remote above use sample stations. Select either image to enlarge it.*

## What can I do with it?

- **Listen to internet radio.** Search for a station and start it in the room you choose.
- **Set the six buttons on each radio.** Give the kitchen and bedroom their own favourites, or copy a set between radios.
- **Use your phone as a remote.** Change the volume, switch stations, mute the radio or put it in standby.
- **Listen in several rooms.** Group radios in **Multiroom** to play the same music, then separate them again.
- **See what's playing.** On compatible displays, show the station and clock, plus the song and artist when the station sends them.
- **Play music you own.** Add individual tracks from a [home music library](docs/DLNA_GUIDE.md). Your files stay where they are.

## Languages

**BASSWIESN and its getting-started guides are available in 28 languages.** Choose a flag for instructions. Some advanced controls use English when a translation is missing.

[🇩🇪 Deutsch](docs/readme/de.md) ·
[🇬🇧 English](docs/readme/en.md) ·
[🇫🇷 Français](docs/readme/fr.md) ·
[🇪🇸 Español](docs/readme/es.md) ·
[🇮🇹 Italiano](docs/readme/it.md) ·
[🇵🇹 Português](docs/readme/pt.md) ·
[🇳🇱 Nederlands](docs/readme/nl.md)

[🇩🇰 Dansk](docs/readme/da.md) ·
[🇸🇪 Svenska](docs/readme/sv.md) ·
[🇳🇴 Norsk bokmål](docs/readme/no.md) ·
[🇫🇮 Suomi](docs/readme/fi.md) ·
[🇵🇱 Polski](docs/readme/pl.md) ·
[🇨🇿 Čeština](docs/readme/cs.md) ·
[🇸🇰 Slovenčina](docs/readme/sk.md)

[🇭🇺 Magyar](docs/readme/hu.md) ·
[🇷🇴 Română](docs/readme/ro.md) ·
[🇧🇬 Български](docs/readme/bg.md) ·
[🇭🇷 Hrvatski](docs/readme/hr.md) ·
[🇸🇮 Slovenščina](docs/readme/sl.md) ·
[🇬🇷 Ελληνικά](docs/readme/el.md) ·
[🇹🇷 Türkçe](docs/readme/tr.md)

[🇷🇺 Русский](docs/readme/ru.md) ·
[🇺🇦 Українська](docs/readme/uk.md) ·
[🇯🇵 日本語](docs/readme/ja.md) ·
[🇨🇳 简体中文](docs/readme/zh.md) ·
[🇰🇷 한국어](docs/readme/ko.md) ·
[🇹🇭 ไทย](docs/readme/th.md) ·
[🇹🇼 繁體中文](docs/readme/zh-Hant.md)

## Will it work with my radio?

Setup supports specific versions of the **SoundTouch 20, SoundTouch 30 and SoundTouch Portable**. The name on the front isn't enough: BASSWIESN checks the exact model and software before making changes. You can view information for other models, including SoundTouch 10, but BASSWIESN won't change their setup.

<details>
<summary>Check the supported versions</summary>

SoundTouch 20 and 30 (SCM or SM2) and SoundTouch Portable (SCM) need firmware `27.0.6.46330.5043500`. Setup also checks the hardware variant. [More about compatibility](docs/REFERENCE.md#supported-hardware)

</details>

## Quick Install

Put your radio and a Raspberry Pi or Linux computer on the same home network. **Leave the Pi or computer on while you listen.** You can close the browser. Internet access is needed for installation and internet radio. Keep BASSWIESN on your private network.

**Already using BASSWIESN?** [Update your existing installation](#updating) instead of starting another copy.

<details>
<summary><strong>First installation: show the commands for the Pi or Linux computer</strong></summary>

You need 64-bit Linux (ARM64 or x86-64), Docker Engine with Docker Compose v2, at least 2 GiB free, Bash, curl, tar and sha256sum. [Full installation guide](SETUP_READ_HERE.md#installation)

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

## Updating

Stop the old installation and back up `.env` and `data/` before switching versions. [Follow the update guide](SETUP_READ_HERE.md#updating-an-existing-installation) to keep your stations and settings.

## Where to go next

- **Easy** covers everyday listening. **Standard** adds options such as [playing music from a home server](docs/DLNA_GUIDE.md).
- **LAB** is for experiments. [AirPlay 2](docs/airplay-timed-runtime.md) is a temporary test, not a permanent receiver. Installing updates from the browser is also experimental.
- [What's new in 6.0.0](docs/releases/6.0.0/RELEASE_NOTES_6.0.0.md) · [All features](FEATURES.md) · [Technical reference](docs/REFERENCE.md) · [Troubleshooting](SETUP_READ_HERE.md#troubleshooting)

BASSWIESN is an independent project under the [MIT License](LICENSE). Bose and SoundTouch are trademarks of their respective owners. Bose does not sponsor or support this project.
