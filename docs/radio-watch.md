# Device changes and firmware messages · LAB

Use **LAB → Device changes** to tell a radio notification from a measured change.
The panel does not discover radios, edit the saved inventory or send control commands.

## Look up a code without contacting a radio

Open **Look up errors and status codes → Load message catalogue**. Enter a number
for an exact match, or search for a word in the identifier, German description or
English description. The catalogue comes from the local application. This does
not require a room selection or start an observation.

The SoundTouch 27.0.6 error vocabulary has 337 names for 333 numbers. Names
retain the firmware spelling. Descriptions are human-readable interpretations,
not service availability checks or a list of supported features. A plain HTTP
status, a log timestamp or an arbitrary number is **not** an error event.

| Number | Why the name matters |
| --- | --- |
| 0 | General success or no error from the music library |
| 1003 | Client JSON error or account service authorization failure |
| 1004 | Server JSON error or account service password rejection |
| 3908 | SiriusXM presets or favorites request failure |

Only an exact number/name pair resolves these aliases. An unnamed ambiguous
number stays ambiguous; a mismatched name is not guessed from its number.
For instance, number 1004 alone is **not** a reason to change a password.
Some entries describe normal progress. The existing 45 curated operational
reasons remain separate: looking up a code never changes health or retry policy.

## Observe one room

1. **Load radio list** reads the saved inventory only. Choose the room deliberately.
2. **Watch changes** starts up to four windows within one minute. Each window
   listens for up to six seconds or 24 notification frames, closes the stream,
   then reads actual state. The browser waits three seconds between completed
   samples. It stops on error or a closed event channel; there is no daemon.
3. Read the newest sample first. Times are local browser receipt times. An arrow
   compares consecutive known values, not the moment of a physical change.
   “Name changed” compares the two identity reads within a window. A name
   differing from the saved one can simply reflect an older inventory label.
4. **Stop**, switching rooms, leaving LAB or hiding the tab prevents further
   samples. A request already in flight is bounded on the server (12 seconds);
   late responses do not update a new selection.

The radio must identify itself through `/info` before the event connection
and again after reading state. Its supported route list is identity-checked.
Language and configuration are read only if advertised exactly once. An
unavailable value remains unknown. An update event can indicate that software
status changed, but does not confirm an update, the presence of new firmware,
or even a change in a particular setting. Playback state does not establish
audible output. Events and short-lived changes in gaps can be missed.

## Scope and verification

- The catalogue and samples require LAB access. Only the sample endpoint
  contacts a radio, with explicit confirmation, a stored room and protection
  checks. It shares the foreground lock with the radio inspector.
- Samples return allowlisted state, status hints, up to 32 distinct decoded
  messages and ambiguity flags. They omit raw XML, titles, addresses and
  device names. This is not a continuous log export.
- Software tests use simulated HTTP and event responses and mobile browsers.
  Hardware acceptance remains **manual**: confirm language, rename and
  standby changes against the selected device and check the last state in
  the [radio inspector](firmware-lab.md). Do not trigger an update or a
  factory reset to test the observer.
