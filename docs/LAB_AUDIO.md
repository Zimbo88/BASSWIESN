# Sound & alerts · LAB

Open **LAB → Radio hub → Sound & alerts**. Opening this panel does not
probe a radio. Browser audio, a real bass setting and a one-shot announcement
are separate operations. A successful preview never grants permission to
change a device.

## Compare two sounds

Open **Compare tone in this browser**. Start at a low playback level on
your computer or phone. Adjust the three sliders, then choose **Play neutral**
and **Play adjusted** in turn. Each click plays the same 1.5 seconds of
quiet, generated noise through the current browser output. Changing a
slider, leaving the view or choosing **Stop preview** ends the comparison.

The three scales (−9…+9) are not decibels. They illustrate relative changes
to bass, midrange and treble; they do not model a Bose equalizer. No audio
is recorded or streamed. **Save** records just the three slider numbers in
one of six browser-local slots. **Load** changes the sliders without playing
anything. The slots are shared by users of this browser profile on this
origin. They contain no room identifier and do not follow a radio to another
browser. Use **Delete** to clear a slot.

## Read and change bass on one radio

1. Check the selected radio, then choose **Read radio bass**. This explicitly
   contacts the radio. The server checks its identity and reads the reported
   bass limits and current value. Missing limits are not replaced with defaults.
2. Select a different value within both the reported limits and the
   [settings contract](../basswiesn/app/services/settings_contract.py)
   (−9…0). This control is independent of the browser sliders.
3. Choose **Change and verify bass**. Check the name, device ID, previous
   value and proposed value before confirming. The existing
   [settings transaction](../basswiesn/app/services/device_settings_writer.py)
   rechecks the previous state, saves the starting state and verifies the
   result against the radio. If unconfirmed, read the current value again.
   Do not assume the previous command failed or repeat it blindly.

No physical midrange or treble write is offered. A model name or an
advertised tone control is not evidence that such a change is supported.

## Prepare an event and review your own MP3

Choose **Doorbell**, **Timer**, **Reminder**, **System message**, **Important
warning** or **Custom message**. These are manual categories, not monitoring,
timers or emergency alerts. Edit the text and choose the expected radio
level (1–5). **Check draft** sends the draft to your local server
to check the selected target and planned level. It does not store the text,
create a job, contact the radio, synthesize speech or configure an automatic
trigger. Do not enter sensitive information.

After a successful check, choose **Review event with MP3**. Only the event
category, device ID and expected level carry over in this tab. The review
starts without a selected radio, file or playback approval. Choose **Load
saved rooms** and explicitly select the matching ID. A missing or ambiguous
ID blocks the check. Editing the draft or switching rooms discards the
pending review. Opening the [MP3 panel](smart-announcement.md) directly
still allows an independent manual announcement.

The [announcement pilot](../basswiesn/app/routers/announcement_lab.py)
requires server opt-in, an unmuted standalone receiver playing a supported
BASSWIESN station at level 1–5, and your own untagged stereo MP3 (48 kHz,
128 kbps constant, at most 10 seconds). Checking transfers the clip to the
local server for a short-lived review and reads the radio. If the measured
level differs from the event's expected level, the review blocks playback
without changing the volume. Verify the category, room, device ID and level
before confirming playback separately. The live station restarts afterwards, not at a
saved song position. Verify audible output yourself. If return cannot be
confirmed, inspect the radio before another action.

## Verification scope

Automated tests use synthetic device replies and silent browser output.
They verify controls, bounded samples, consent, target binding, and failure
handling. Physical bass changes, audible output and station restoration
require separate hardware checks.
