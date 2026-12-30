# Your audio shelf · LAB

Open **Media/NAS → Audiobooks, podcasts and your music** in LAB mode.
The shelf plays your files **on the device running the browser**. It is
separate from the server index (**Local queue**), [NAS playback on the
radio](native-media.md), and station or podcast feed previews. A feed URL
is not an audio file. No radio, account or media-server connection is made
by the shelf.

1. Optionally enter an album or series name, then select your own downloaded
   episodes, audiobook chapters or songs. For an album, numbered filenames
   are sorted naturally (chapter 2 before chapter 10). Add other batches
   with a different name. The limit is 100 files. Supported input families
   are MP3, AAC, M4A/M4B, WAVE, FLAC, Ogg and Opus; actual decoding depends
   on your browser. Embedded chapters are not parsed.
2. Select **All tracks** to reorder the list. Choose an album or
   **My favorites** to limit playback. Stars and favorites apply only
   here. No rating goes to a music provider.
3. Check this device's volume. Choose **Play here**, **Resume** or
   **From start**. Pause or seek on the player, jump 15 seconds, or use
   previous/next within the current list. **Start the next item** is off
   by default. It runs only after a normal end, not on decoder failure.
   Stop playback before changing the queue. Closing the panel or leaving
   this view clears the file handles. Hiding the tab stops playback.
4. To retain order, ratings, favorites and the last position in whole
   seconds, enable **Remember**. On a later visit, name the series again
   and reselect the files together. No item reopens automatically. A
   completed file returns to the beginning. A changed or renamed file may
   appear as a new item. List order takes precedence over filename order
   on reselection.

## My collections · local library

1. In **My collections**, give the current list a unique name and choose
   **Podcast** or **Audiobook**. **Save new collection locally** includes the
   entire list, even if a filter hides some entries. You can also start
   empty. Choose **Append new files** to add episodes or chapters. Each
   batch is sorted by numbered filenames; use **Move up/down** to correct
   the order. One file represents one chapter or episode.
2. **Continue** resumes the last unfinished item, or suggests the next
   unfinished one after completion. If necessary it wraps to an earlier
   gap. **Continue** uses the entire collection, not a favorites filter.
   The summary shows how many items you completed and how many selected
   files match. A normal end marks the item completed. Marking an item
   completed or unplayed by hand clears its position.
3. Use **Stop** before switching. Select **Temporary list** to start a
   different collection. When returning, open the collection and select
   the original files with **Match saved files again**. Missing chapters
   remain in place. If the suggested file is missing, **Continue** waits
   for that file; other matched items can still be started individually.
   There is no automatic downloading, reopening or playback.
4. **Save changes** renames the collection or changes its type. **Release
   files** drops the current file selection but keeps progress. **Remove**
   forgets that entry; **Delete collection** and **Delete all collections**
   erase the corresponding library data, not the original files.

The limit is 25 collections, 100 entries each and 500 entries in total.
Positions up to 31 days are supported. Each collection has independent
positions, completion flags, favorites and ratings even for the same file.
If another tab changes the library, reopen the shelf before continuing.

## Privacy and limits

The default is memory only. Both storage options use local storage at this
browser origin, shared by users of this browser profile. Saving a collection
explicitly stores its chosen name, type, ordered file fingerprints, listening
progress, duration where known, stars and favorites. Avoid personal details
in names. The library is separate from **Remember** on the temporary list;
clearing one does not erase the other.

**Remember** on the temporary list keeps up to 500 records
of numeric settings and non-cryptographic checksums of name, size and
sampled file bytes. These are selection hints, not proof of identity.
They do not contain the filenames, series names, audio, URLs or file handles.
Collisions are possible. Check the chapter and time before resuming.
Progress is checkpointed about every five seconds and at pause, seek or stop.
Switch **Remember** off to erase saved records; removing a file or clearing
the current list does not erase its stored position. If site storage is
unavailable, playback remains local and forgetting may require clearing site
data in browser settings.

## BMX field preview

The expandable preview projects the selected queue into the documented
`tracks`, `name`, `isSelected` and `_embedded.bmx_track.name` fields of the
reconstructed track-list descriptor. Selection describes the browser player,
not a radio readback. File handles cannot supply native audio locations.
The preview has neither stream links nor provider permissions; it is **not**
a complete response, a radio command or evidence that a radio accepts lists
from the local station service. No URL or fabricated media locator is sent.

## Check an existing BMX file

In the same LAB view open **BMX · Inspect a track list**. Select one local
UTF-8 JSON file (up to 256 KiB). Two inputs are recognized:

- A decoded `BMXTrackList.proto` FileDescriptorProto, with the original
  snake-case field names and symbolic labels. The inspector compares
  twelve key fields against the observed profile, including field numbers,
  cardinalities and nested types. This is not a full protobuf validator.
- A top-level `tracks` array inside a JSON object (up to 500 entries).
  Each entry is checked for an embedded `_embedded.bmx_track` object
  and/or an `_links.bmx_track.href` string. Without either, the known
  lookup path has no target. A name alone is not playable. The audio count
  covers non-empty `streamUrl` fields in an embedded track's `audio` and
  `audio.streams`, **not** unique URLs or additional songs. Multiple
  selections, page links, provider errors and a numeric inactivity timeout
  are reported separately. A value of zero is not omitted.

For example, saving this synthetic sample as JSON gives an embedded item
with no audio address, a link-only item and one unresolved item:

```json
{"tracks":[
  {"isSelected":true,"_embedded":{"bmx_track":{"name":"One"}}},
  {"_links":{"bmx_track":{"href":"https://example.invalid/two"}}},
  {"name":"Three"}
]}
```

Only structural summaries are shown. No URL is opened, checked for
reachability or displayed. Closing the inspector discards its report.
These checks do not establish native on-demand playback through the
live-radio adapter. Its alternative streams are not a track list.
Tests: `node --test tests/js/bmx-lab.test.mjs` and
`.venv/bin/python -m pytest -q tests/test_qplay_browser.py`.

Offline tests: `node --test tests/js/*shelf*.test.mjs` and
`.venv/bin/python -m pytest -q tests/test_media_shelf_browser.py tests/test_local_media_queue_browser.py`.
Browser tests use synthetic silence only.
