# Which library can the radio see? (LAB)

Open **LAB → NAS: compare BASSWIESN and radio**. These views answer
different questions. They do not have a shared server identifier.

- **Count saved servers only** reads BASSWIESN’s DLNA configuration. A
  saved record is not a recent connectivity test. Turning off the library
  does not necessarily remove saved records.
- Choose one radio in the inspector and use **Compare with selected radio**
  to read its media sources and refresh the saved count. The radio checks
  use the existing protected, identity-checked media inspector. The comparison
  neither scans for servers nor opens a library, starts playback or writes
  settings.

For example, one configured DLNA server and two source rows marked ready
do **not** show that the radio found two servers, or even that it found the
one you configured. A renderer entry is not a browsable catalogue. A source
with unknown status is counted separately, not treated as offline. Missing or
malformed source replies leave that side unconfirmed; they do not prove
an outage. If the player alone times out or reports an HTTP error, the
verified source counts stay visible beside **Playback status unavailable**.
An identity mismatch discards all radio results, never the independent
count of saved servers.

To check the server path, open the DLNA library explicitly. For the native
path, a ready `STORED_MUSIC` row suggests trying **Read root folder from
radio**. These are separate requests. Neither proves playback or audible
sound.

A target change discards the result. A reported library or source change
marks the comparison stale, without an automatic query. An interrupted
[radio library observation](native-media.md#browse-the-radios-music-library)
also clears a live comparison for that radio. Compare again when ready.
This is a snapshot, not a continuous monitor.

Tested with simulated server and radio responses in Chromium and WebKit
(`tests/test_nas_compare_browser.py`). A real NAS/radio comparison still
requires manual verification.
