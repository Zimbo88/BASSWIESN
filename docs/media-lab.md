# Music, rooms and firmware evidence · LAB

## Pick the playback path first

| What you have | Where to go | What continues with the browser closed? |
| --- | --- | --- |
| Your downloaded episodes, audiobook chapters or songs | [Media/NAS → Audio shelf](media-shelf.md) | Only saved progress if opted in. Audio plays in the browser. |
| A library reported by the radio itself | [Radio library → Open album](native-media.md) | A confirmed native album is handled by the radio. Check the next track and the end manually. |
| A file indexed by your Music Assistant server | Music Assistant → Play a local track on a radio | The optional server controls its player. BASSWIESN does not stream the file or continue a playlist. |
| A saved station | [Web presets 7–12](room-favorites.md) | A separately started station does not need the editor open. The six physical buttons are unchanged. |
| A saved source response, descriptor or log | [Provider status](provider-observation.md), [BMX](media-shelf.md) or [QPlay](qplay-lab.md) | No playback. Offline inspections never follow links in the file. |

## Search several catalogs

In **LAB → Catalog search**, open **Choose and order sources**. The panel
asks the server for its configured catalogs, not for radio or NAS discovery.
Use the arrows to order the three sections. The order belongs to this
browser, not the radio's source menu. No search text or result list is
saved by the panel.

The local station catalog and existing media index are independent.
The index never scans a drive during a search. The provider API requires
[administrator mode and a login](ADMIN_AUTH.md). If configured, Music
Assistant can search its own connected services. Select it explicitly
before submitting a query: this may send the text beyond BASSWIESN.
Closing the panel clears that selection.

Results appear independently in the chosen order, up to 25 per source.
An unavailable source is not an empty catalog. If the query changes,
previous matches are discarded. Results do not grant playback rights,
write presets or change the current room. Use the station controls or
the separate local-track check below for playback.

## One local Music Assistant track

This is an experimental **real dispatch path** with mock-server tests only.
Enabling the catalog does not authorize playback. Configure the [catalog
connection and required administrator mode](PROVIDER_ARCHITECTURE.md) first.
Use the explicitly supported 2.7.4 contract only. Do not downgrade a server
to enable the experiment. Choose a trusted operator-managed server and an
isolated test player, not a shared queue. The server must already know the
radio via DLNA and be allowed to play your own file.

Add a one-to-one mapping to the service environment, then restart BASSWIESN.
Replace `DEVICE_ID` (12 hexadecimal digits, no separators) and the example
player ID with your own values:

```dotenv
MUSIC_ASSISTANT_DLNA_TARGETS=DEVICE_ID=uuid:BO5EBO5E-F00D-F00D-FEED-DEVICE_ID
```

The left value is the stable SoundTouch ID. The right value is the exact MA
DLNA player ID (UDN), **not** a room name or address. Copy it from MA;
do not synthesize it. Its decoded identity must equal the left value.
Separate pairs with
commas. Duplicates invalidate the map. Leave it empty for catalog only.

1. Choose **LAB → Music Assistant**. Search by track or artist. This sends
   the query to your configured server, not to the radios. Only library
   tracks are offered, up to 25; search hits alone do not guarantee that a
   file is local. A single available `filesystem_local` mapping is required.
2. Select a room and track. The room must be awake but stopped, on its own,
   unmuted, with actual and target volume settled at 1–5 and not above the
   configured safety limit. BASSWIESN will not turn the volume down for you.
   The radio has to report exactly one ready `STORED_MUSIC_MEDIA_RENDERER`
   row in `/sources`. A saved NAS or a library source does not qualify.
   The player must be idle and the queue empty; turn off continuous play,
   shuffle, repeat and flow. Do not edit the queue from another client.
3. **Check radio and track** makes live reads. Compare the room, title and
   volume. A 60-second, session-bound approval applies to this snapshot
   only. Check the box and confirm separately to start the file.
4. Look for independent queue **and** radio confirmation. Verify the sound
   yourself. A different track, unexpected zone or volume, unconfirmed
   queue, timeout without confirmation, or ambiguous source is not success.
   If a result is uncertain, check the radio and MA before another attempt.
   Stop playback at the radio or in MA. Closing the browser does **not**
   guarantee that a dispatched command was cancelled.

### Contract and limits

Both endpoints require an authenticated administrator session, same-origin
CSRF protection and LAB. No automation token can approve playback.

- `POST /api/lab/music-assistant/tracks` with `{"query":"Example"}`
  requests library tracks only. No stream URL or device action.
- `POST /api/lab/music-assistant/audition` with
  `{"operation":"check","item_id":"library://track/12","device_id":"DEVICE_ID","confirm":true}`
  returns a preview. The play request replaces `check` with `play` and
  supplies the returned `approval`. Do not log or persist that field.
- BASSWIESN rechecks the exact hardware profile, account-independent target,
  protection rules, current playback, volume, presets and zone. It stores a
  local pre-action snapshot and journal reference with SHA-256. These can
  contain private media and network data: keep the database private.
  After the last provider check, BASSWIESN reads the radio again, ending
  with its zone and volume. A changed level (even within the permitted
  range) or missing target invalidates the start. There
  is no automatic command replay, clearing of other queues, or restoration
  of an external player session.

The [pinned queue controller](https://github.com/music-assistant/server/blob/00fa04213156b5a2825bf4f83bcd05370a4b1bee/music_assistant/controllers/player_queues.py#L379-L433)
receives `player_queues/play_media` once with `option=play`. The external
server owns playback. Its queue and a physical radio cannot be locked
atomically. MA's [DLNA player](https://github.com/music-assistant/server/blob/00fa04213156b5a2825bf4f83bcd05370a4b1bee/music_assistant/providers/dlna/player.py#L244-L258)
can report playing during a transition. A queue URI alone is insufficient:
the radio has to identify a matching renderer source, exact title and
`PLAY_STATE`, without a volume, zone or preset change. If the title has not
arrived, BASSWIESN takes up to five readings in total. A contradictory
title or artist ends the check without sending another start.
[Flow mode](https://github.com/music-assistant/server/blob/00fa04213156b5a2825bf4f83bcd05370a4b1bee/music_assistant/controllers/player_queues.py#L1462-L1475)
does not provide this title guarantee. The radio title alone is not unique
either. Never interpret either signal as proof of audible sound.

## What else to test

| Item | What exists | Remaining evidence |
| --- | --- | --- |
| 1. BMX | Local TrackList and descriptor inspection | The local live-radio provider has no demonstrated track-list entry path. Stream variants are not a queue. |
| 2–3. Books and podcasts | File order, chapters, optional progress, previous/next and resume in the browser | No unsupported podcast account or radio-side bookmark writes |
| 4–5. Seek and rating | Actual local seeking and ratings; [remote controls](smart-player.md) reflect supplied capability markers | Native second-based seek and rating commands still require a verified write method and readback |
| 6. Albums | Separate radio-library album trial with track checks | Confirm transitions after closing the browser on each target |
| 7–9. Groups and NAS | [Bounded event processing](firmware-lab.md), stale preview invalidation and [NAS comparison](nas-compare.md) | Compare actual envelopes, not just firmware field names. Check each group member separately. |
| 10–13. Timers, latency, gain and quality | [Profile comparison, saved responses and MP3 sample measurement](provider-observation.md) | Static values are not measured speaker delays, active input gain or account quality |
| 14. QPlay | Local service-description inspection | Advertisement alone cannot authorize a session |
| 15–18. Errors, restrictions, favorites and refresh | System alerts, source-sensitive controls, provider vs local markers, one-shot root reload | Confirm delivery during a watch window. No continuous background monitor. |

[Saved groups](room-favorites.md) preserve each user's chosen volume policy
by reusing the normal preview and confirmation. A zone is not a stereo
pair. Use the [stereo trial](stereo-trial.md) to compare channels and
measure offsets, not to assert native pairing on unsupported models.
[AirPlay](airplay-bridge.md) remains LAB: exercise both selection orders,
mute, pause, secondary loss and release of the main room with a real sender.

## Optional service decisions

- **Spotify Connect:** compare saved source, service and playback reports
  per room first. A visible Connect device and audible output need a real
  sender. [Spotify Soloist](https://developer.spotify.com/personal/documentation/soloist)
  is a separately provisioned endpoint with its own local audio output
  and personal credentials. It does not by itself establish a renderer
  path to each SoundTouch. Do not bundle keys or advertise it as native
  Connect. No service is installed by these tools.
- **Apple Music:** [MusicKit](https://developer.apple.com/musickit/) could
  provide an optional, explicitly authorized web player. A browser session
  is not a direct SoundTouch playback URL. Keep the existing Apple-sender
  route separate. No embedded sign-in, developer key or background SDK
  load is included in this build.
