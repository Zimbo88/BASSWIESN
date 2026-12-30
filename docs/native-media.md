# Radio library · LAB

The LAB page separates what a radio reports, which files BASSWIESN has
indexed, and what is in a saved catalog response. None of these observations
demonstrates that a track is playable. Opening the page does not contact a
radio, scan a directory or discover media servers.

## Check a radio

In **LAB → Radio inspector**, load the saved radios and select one. In
**Radio library**, choose **Read sources and favorite status**. This uses
the inspector’s existing protected-device and identity checks. One click
authorizes only the following GET requests to the selected radio:

1. `/info` confirms the expected device.
2. `/sources` counts ready library entries and distinguishes unknown states.
3. `/supportedURLs` checks for the exact media routes. A listed route is
   **not** a working service. A radio can list `/navigate` and `/search`
   while its UPnP source is unavailable. `/searchStation` is separate.
4. `/now_playing` supplies the current selection and any explicit favorite
   or rating indicators. Missing indicators do not mean “disliked” or “not
   a favorite”. If this request times out or returns an HTTP error, the
   verified source counts remain visible. Playback and feedback are marked
   unavailable (`selection: UNAVAILABLE`), not inferred from the previous
   title. An invalid XML response or a missing or conflicting radio identity
   invalidates the radio report. Changing the selected radio discards late results.

No commands are sent to add a favorite or rate an item at the provider.
Setting a local favorite does not change any radio preset.

## Browse the radio’s music library

Open **Browse the radio’s music library** in the same panel and request the
first page. The radio must match the saved device and firmware profile, list
`/navigate` in `/supportedURLs`, and report at least one ready
`STORED_MUSIC` account. With several ready libraries the first request
only lists choices. Select a numbered library to read its root; switch
libraries by selecting another number. Numbers refer to this list, not to
permanent server names. The browser receives temporary radio-bound handles
instead of account identifiers. The server checks the selection against the
live source list and rechecks it after every catalog response. It refuses
duplicate accounts and never silently falls back to another library.
Reload the root after a server restart or a library change. This is separate
from the BASSWIESN file index and DLNA scanner.

**Watch for 6 s and reload root on change** opens a single observation
window. A completed window with a library or catalog hint can trigger one
root read, not a playback command. A quiet window means that no library
change was observed in those seconds; it does not prove that the server
is healthy. If the event channel closes early, reaches its frame limit,
reports a connection or device fault, or cannot be read, the folder and
album handles are discarded. Check the radio and reload the root manually.
There is no background retry.

Open a folder to search by **track**, **artist** or **album** if the radio
also advertises `/search`. Pages contain up to 20 items. You can descend
four folders. Each click rechecks the radio and follows the selected path
again, using the radio's current folder data. If a folder moved or the
account changed, reopen the library from the top.

The firmware uses HTTP POST for catalog queries. Each step requests one
parent page per folder and one results page. The browser sends page numbers
and folder identifiers, never a media URL or arbitrary XML. There is no
playback selection, rating or subscription change. Search terms go to the
selected radio; use the local index below for a database-only search.

## Open an album and listen in this browser

Select **Open album** in a folder or in results from an **Album** search.
Only albums with an unambiguous navigation item for the current library
offer the button. BASSWIESN reads the parent or repeats the album search,
then collects the album in catalog order (at most five pages of 20 items
under one 12-second request deadline). A `playall` entry is a marker, not
an audio track. The preview refuses incomplete lists, restricted entries,
mixed item types and duplicate track titles.

For a complete list, **Choose your audio files** matches one local file to
each track title, ignoring case and optional track numbers such as
`01 - Morning.wav`. Check the listed titles and select **Play album here**.
The browser plays those files in catalog order, not file selection order.
The files are not uploaded. The format must be supported by this browser;
if it blocks automatic continuation, tap play in the audio controls.
Changing radio, folder or language, leaving LAB or closing the panel stops
the preview and releases the active file.

This local preview is **not native playback on the radio**. Missing
availability is not proof of provider access, even if a local copy plays.

## Start or stop a native album on the radio

This is a separate **LAB** operation. It sends a real command only after a
second, explicit confirmation. No local files or external URLs are supplied.
The radio retrieves its own media from the selected server. Nothing creates
an account, overwrites a preset or sends one command per track.

1. Select the radio, choose the library, then open an album. For servers
   presenting albums as directories, open the folder and choose **Check
   folder as an album** on the first page.
2. Look for **Album on the radio**. This option needs a playable container,
   an ordered, complete set of explicitly playable tracks linked back to it,
   and advertised selection and key endpoints. Incomplete, ambiguous or
   restricted lists and unknown location formats stay browser-only.
3. Use an already awake, ungrouped radio playing or paused on a local audio
   input, Internet radio or music library. Set volume 1–5, unmuted, yourself.
   A lower start limit takes precedence. The radio must report matching
   actual and target levels. A pending playback safety check blocks a start.
   Changing the limit does not prevent a targeted stop.
   The command neither wakes the radio from standby nor sets a volume.
   A NAS streams directly to the speaker: the server cannot enforce a
   physical output limit. Start at a safe level and stay near the device.
4. Choose **Check radio and volume**. Verify the selected room, current
   volume and displayed track list. Cancel or confirm **Start album on
   radio** within 60 seconds. This replaces the previous selection.
5. To stop, check the same album again. Choose **Stop album on radio** if
   the radio still reports that container playing. If the library is no
   longer available, use the normal remote control or the physical buttons.

The selection uses the container reference returned by the radio through
`/navigate`, not a guessed object ID or a `playall` marker. The server
revalidates the device, profile, account, path, track sequence, playback
state, presets, level and topology. It records a local START backup and
verifies its checksum before selection. A selection command is sent only
once, including when its response is lost. For confirmation, `/now_playing`
must report the same source, library and container in `PLAY_STATE`, and the
track must belong to the approved list. This establishes current player
state only, not audible sound, track order at playback or album completion.

An unconfirmed result requires manual inspection: check the remote control,
source and volume before deciding how to proceed. No blind retry or
automatic restoration of the previous station takes place. Selection
details can be present in the protected local START backup; the browser
does not receive raw content descriptors or account identifiers.

## Find the track in your own library

If a title was reported, **Find track in local index** searches by that title.
The results are candidates, not an automatic match. Check artist, album and
entry number before saving a favorite. You can also search the local index
directly without selecting a radio.

Local search requires `BASSWIESN_MEDIA_ENABLED=true` and an already indexed,
enabled library folder. Each page contains at most 50 entries. The search
uses the stored title, artist and album; these may be incomplete, especially
when the indexer only knows a filename. It does not open files or check
whether a network mount is online.

**Add favorite** and **Remove favorite** change only the existing local
library flag for that entry, shared by BASSWIESN users. A rescan or another
user’s change can invalidate a result. If the change is not confirmed, reload
the index and inspect the flag before clicking again.

## Search a saved catalog page

This tool accepts a **sanitized** XML file, sent to your BASSWIESN server
for parsing. Remove account data, URLs, credentials and identifiers first.
The file is not put into the library. Filtering and bookmarking the returned
entries happen in this view only; clearing the file discards the bookmarks.

Example for testing the parser, **synthetic**, not a captured radio response:

```xml
<searchResponse source="UPNP">
  <totalItems>1</totalItems>
  <items>
    <item>
      <type>track</type>
      <name>Morning</name>
      <artistName>Example artist</artistName>
      <albumName>Example album</albumName>
    </item>
  </items>
</searchResponse>
```

The parser accepts flat and sectioned `navigateResponse` and `searchResponse`
pages (UTF-8, up to 64 KiB and 250 entries). The total reported by a service
can exceed the number of items on this page. No links or tokens from the file
are used to retrieve more results.

**Hardware acceptance still required:** compare the reported source, title
and feedback flags with an actual device. Verify folder navigation, a second
page and a known track search on a radio with an active library. Check a
second library, the album search and track order against a known catalog.
Disconnect a server before re-opening its album and verify that no other
library is used as a fallback. Confirm the
original playback selection is unchanged during catalog browsing. For native
playback, use your own known files on a test server and confirm the first
audible track, a natural track transition, volume, stop and unchanged
presets. The saved XML example above does not demonstrate live library
support on any particular model.
