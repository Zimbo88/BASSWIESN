# BASSWIESN 5.0.1

This maintenance release improves existing playback, setup and diagnostics
without changing radio firmware or the MIT license. It does not activate
experimental features in normal installations.

## What changed

- **Playback recovery:** Opt-in recovery recognizes physical preset-button
  releases and late stop reports without discarding the replacement playback
  session. It makes one guarded recovery attempt when supported. This does
  not claim gapless playback or a universal fix for long-running streams.
- **Setup and playback verification:** Reaching the radio is no longer
  enough; setup waits for the required control routes after a reboot, and
  playback allows a bounded settling interval before declaring failure.
  No blind retry follows a lost write response.
- **Diagnostics:** Provider, radio reachability, playback, clock, metadata
  and reporting stay separate. Repeated successful reports consume less log
  and database space without suppressing failures or state changes. The host
  observer warns based on available RAM rather than unused RAM alone.

## Known limitations

AirPlay 2, DLNA audio and automatic update installation remain in LAB and
require separate acceptance. The timed AirPlay experiment did not pass
audible hardware verification. No receiver is started by default.

## Install or upgrade

For installation use the [README](../../../README.md). If you are upgrading an
existing installation, follow the [upgrade instructions](../../../SETUP_READ_HERE.md)
and keep your existing data separate from a fresh install.

## Deutsch

5.0.1 ist ein Wartungsrelease. Die optionale Wiederverbindung erkennt
verspätete Stopps und das Loslassen einer Presettaste besser. Beim Setup und
bei der Wiedergabe wartet BASSWIESN auf den tatsächlich zurückgelesenen
Gerätezustand. Ein unklarer Befehl wird nicht blind wiederholt.

Diagnosen unterscheiden jetzt genauer, ob Radio, Quelle, Metadaten oder nur
Reporting betroffen sind. Wiederholte erfolgreiche Meldungen belegen weniger
Speicherplatz. AirPlay 2, DLNA-Audio und die automatische Updateinstallation
bleiben im LAB; die neue AirPlay-Teststrecke gilt nicht als abgenommen.
