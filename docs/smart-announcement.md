# LAB · Announcements and alerts

Choose between a **browser rehearsal** and an **opt-in MP3 interruption** on
one radio. Only the latter can interrupt an existing station. Neither feature
calls Bose's native notification route, synthesizes speech or changes a radio's
volume. A firmware route name alone is not evidence of an authorized native
notification contract.

## Rehearse without contacting a radio

1. **Check the volume of the device running the browser.** Choose **Preview
   notification** for one quiet pulse or **Preview doorbell** for two. Only
   these buttons produce sound. The browser generates the pulses with Web Audio;
   no recording, download or external service is involved. Signal gain is limited,
   but actual sound depends on your output device. Hiding the tab stops the test.
2. **Simulate interruption** silently. Enter an example initial level and a
   temporary level between 0 and 30. The second cannot exceed the first. Choose
   **Readback available** and enter a simulated observation after the interruption.
   The sequence is *before → temporary target → reported level*; `?` means unknown.
   For example, 12 → 3 → 3 allows a separate **Simulate restore** to 12.
   A missing, invalid or different level, interruption failure or manual change
   blocks that step, even if a person chose the same level. Editing a level
   invalidates the previous result. These are not measurements of a real room.
3. **Optional: check an announcement for a saved radio.** Loading saved targets
   reads the LAB inventory only. Select the radio, enter up to 300 characters
   and choose **Check draft**. Only this action sends text, language, target
   and the temporary level to the local BASSWIESN announcement preview API.
   It checks stored device eligibility, protection and level restrictions.
   Zero remains zero. A valid draft neither queues playback nor saves the text.
   See [announcement planning](lab-workbench.md#announcements-are-plans-not-playback).

The preview needs browser support for Web Audio. An unavailable audio device
or a blocked browser context does not trigger a retry or a radio fallback.
Tests use offline audio buffers and simulated reports, not hardware acceptance.

## Play your own MP3 on a radio · LAB

This is a manual pilot, off by default. It temporarily replaces a live station
via `/select`, then starts that station again **at its live edge**. It cannot
recover missed audio. It does not write presets, wake a device, unmute it,
change volume, create a group or change firmware.

Enable `BASSWIESN_EXPERIMENTAL_ANNOUNCEMENTS=true` on both the web and local
cloud processes at startup. Select LAB in BASSWIESN. Use one Linux host, the
same user and network namespace for both processes, and a single web worker.
The radio must reach the configured local cloud listener directly. The
announcement does not accept a URL or use an external service.

1. Start a saved BASSWIESN station on **one** approved, ungrouped radio.
   Set a comfortable low level from 1 to 5, respecting any lower configured
   startup ceiling. The radio must be playing, unmuted and at a settled level.
2. Use a short recording you own, without tags: MPEG-1 Layer III stereo,
   48 kHz, constant 128 kbit/s, 10–416 complete frames (0.24–9.984 s).
   One example conversion with FFmpeg, leaving room for encoder padding:

   ```sh
   ffmpeg -i voice.wav -map_metadata -1 -vn -ac 2 -ar 48000 -codec:a libmp3lame -b:a 128k -write_xing 0 -id3v2_version 0 -write_id3v1 0 -t 9 voice.mp3
   ```

3. In **Radio tools → Announcements and doorbell → Play an MP3 announcement
   on a radio**, load saved rooms, select a target and file, then choose
   **Check MP3 and radio**. This sends the clip to the local server and reads
   the radio. It does not start playback. A check is valid once, for 45 seconds.
   A newer check for that radio supersedes the earlier one.
4. Confirm **Play once and return to station** only if room and level are
   correct. The radio's identity, exact profile, station, zone and level are
   checked again. The relay starts with silence. It releases the clip only
   after a matching radio connection and independent playing-state readback.
   Expect buffering before and after the message. Keep the page open.
5. Listen at the radio. Confirm the whole message was audible, then that the
   previous station is audible at the unchanged level. A successful response
   cannot establish either acoustic result.

### Results and recovery

- **RETURN_VERIFIED**: the relay sent the frames, and the previous station
  and level were read back with playback active. This does not prove that the
  radio decoded the clip or that the speaker produced sound.
- **CLIP_UNCONFIRMED**: the previous station is verified; the clip transfer
  is not. Do not infer a delivery from station recovery.
- **RECONCILE** or a timeout: inspect the radio before another action.
  If the user changes source, level or grouping, or the radio becomes
  unreadable, automatic return can be unsafe and is withheld. If necessary,
  reselect the saved station yourself. Neither command is blindly repeated.

Only the selected radio's observed peer can open the one-use local stream.
The app keeps the clip in memory; unused checks expire and the relay closes
after the attempt. A local station URL can remain in device history or
transaction evidence, but it does not contain the recording. Local HTTP is
not confidential: do not send sensitive recordings. Browser and simulated
radio tests are software evidence only. Real device acceptance is pending.
