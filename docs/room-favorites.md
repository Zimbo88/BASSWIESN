# Web presets and saved room selections (LAB)

A web preset remembers a station for one radio. A room selection remembers
which radios to group. Neither preference changes a radio when saved, opened
or restored from the database. Both need the BASSWIESN server. They do not
install firmware or enable any new hardware buttons.

## Six additional station shortcuts

1. Switch to LAB and open **Presets**. Select a radio and an existing station.
2. Open **Web buttons 7–12**. Choose **Save selected station** next to one of
   the numbers and check the radio and station in the confirmation.
3. Choose **Play** to request playback separately. Confirm the named radio,
   station and volume policy. The station command still needs fresh device
   checks and playback readback. A command in transit is not proof of audio.
4. Use **Clear** to remove a web assignment. Clearing does not stop audio.

Buttons 1–6 are still the six native presets. Buttons 7–12 are extra
BASSWIESN shortcuts per stable radio ID. There is no long-press gesture,
physical button overwrite or automatic mirroring. Each extra slot stores a
station ID and a fingerprint of its catalogue entry. If a station changes or
disappears, review it and reassign the button. Reload after another tab edits
the same slot: an old revision stays invalid even after clearing and reassigning
the same station.

## Rejoin a familiar group on demand

In **Multiroom**, choose the main radio and at least one other room. Open
**Remember rooms**, enter a unique name and save. Only the main radio and
members are stored. No stream, volume, address or hardware trigger is saved.

Choose **Compare status** to read each saved radio's identity and current
SoundTouch Zone. Nothing is sent to radios merely because you opened the
page. Reading a group does not start music, set the volume or change rooms.

| Result | What the radios reported | Next step |
|---|---|---|
| Complete | The main radio lists all rooms and each member confirms the same main radio. | Nothing to restore. |
| Separate | Every radio reports standalone operation. | Open a preview to rebuild the group. |
| Partial | A subset already uses the saved main radio; the remaining rooms are standalone. | Check the missing rooms, then open a preview. |
| Conflict | A different coordinator, an outside participant or an address mismatch was observed. | Check the existing group and device inventory; no takeover. |
| Inconsistent | The radios disagree on who belongs to the group. | Allow the group to settle and compare again. |
| Unknown | At least one profile or room status could not be verified. | Check connectivity and identity, then compare again. |

For example, if Kitchen lists Hall but Hall reports standalone operation,
that is not a missing room that can be safely added. The reports disagree.
If Kitchen and Hall both agree and Office is separate, a three-room
selection can be previewed. This checks membership, not audible sync.

**Open preview** loads the saved main radio and rooms in the ordinary zone
form, resets source and volume overrides, and selects zone synchronization.
It may read current levels but does not create a group. Confirm separately
to apply the full selected topology. The ordinary backup, identity checks
and per-radio verification still apply. No volume command is sent; if
firmware normalizes a level, inspect the reported change.

A changed or protected target blocks reuse. If a result is uncertain, read
the group status before trying again. A saved group never forces rooms to
rejoin after startup, disconnect or manual removal. Delete a selection in
saved multiroom scenes. A scene with extra settings belongs to the scene
editor; the shortcut does not discard its settings.

## Storage and verification

LAB-only preferences use GET and POST under `/api/lab/room-favorites`:
`/slots/{device_id}` uses per-slot compare-and-set in `RuntimeState`;
`/groups` uses compatible `MultiroomScenario` rows. Only an explicit
`POST /groups/status` with the saved `id` and `revision` reads `/info` and
`/getZone` on each participant for this comparison. It never follows a
reported address to another radio. Only separate and partial selections
receive an `observed_revision` for the preview and confirmation. This is
an expected previous state, not permission to write.

Under device ownership, the zone transaction independently compares live
membership and inventory addresses with the reviewed state before each
command, including initial latency changes. A mismatch before dispatch
blocks the operation. A change after a latency command can leave a partial
result: inspect the recorded operation and compare again, with no automatic
retry. If the browser was closed during confirmation, reopen the saved
group and **Compare status** first. A completed group is not created again.

The server checks the saved revision again after acquiring radio ownership
and immediately before the first command, including an initial mute, volume
or latency change. If another tab edited or removed the selection during
preparation, the operation is blocked without sending a command. Reload and
review the new selection. Editing a shortcut after dispatch does not cancel
the operation in progress: its original safety checks and readback continue.

Offline verification: `tests/test_room_favorites.py` and
`tests/test_room_favorites_browser.py` use simulated radio responses.
`node --test tests/js/room-favorites.test.mjs` checks how the browser handles
incomplete or contradictory reports.

**Hardware acceptance required:** compare the six native presets before
and after assigning a web button, verify selected audio at the named radio,
and confirm room membership and individual levels after manual rejoin.
