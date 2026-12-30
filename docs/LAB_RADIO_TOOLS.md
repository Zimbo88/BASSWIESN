# Radio hub · LAB

Open **LAB → Radio hub**, choose a saved radio and a section. These are working
controls for your installation. No demonstration devices are added. Opening a
section reads the local database; it never discovers or changes a speaker.
LAB visibility is not an authentication mechanism.

The hub loads the selected language when you open it. A language change keeps
the selected radio and section, but rebuilds the form. Save any edits first.
If the radio disappears from the saved list, select a radio again; BASSWIESN
does not silently switch to another room. Station names, device names and
protocol values remain as reported.

## Starting and stopping playback

**Alarms & automation** stores per-radio rules in SQLite. They run in the WebGUI
service with LAB enabled, even if the browser is closed. Review the target, station
and level before confirming. To stop a rule, disable it here. Deleting the rule
also removes its local history; neither action restores a previous volume or
sends an extra playback command.

- **Alarm:** choose local days and time, station, start and target levels and
  ramp duration. Each alarm runs at most once in its local minute. An already
  playing, muted or grouped radio skips the occurrence. A repeated hour on a
  clock change does not replay the same minute. Missed alarms are not
  replayed. Each alarm remembers the last 64 handled local minutes.
  Correcting a clock that was far ahead does not block unhandled dates.
  A change of configured time zone requires fresh approval; a normal
  daylight saving change in the same zone does not.
  The next time shown is a schedule in the server's time zone, not proof the
  worker or radio is available. If a station changes its stream under the same
  name, review it and save again. Before waking a louder radio, the alarm
  lowers the standby level and checks it. If wake changes that confirmed
  level, the alarm stops before selecting the station. A radio may still play
  its own wake sound or resume its last source. Test in person during the day.
  The seven-day preview starts today in server time. It flags classic
  start/stop schedules and other approved alarms that fall during a wake-up
  or its volume ramp, and active sleep timers that may not have finished.
  Warnings do not move an alarm. When Sleep ends in the alarm minute,
  the alarm checks the radio **before** Sleep can put it into standby.
  This prevents a just-finished sleep timer from immediately waking it again.
- **Sleep:** start during playback. Blank means use the current volume; the
  initial level cannot increase it. Gradual changes are checked against the
  previous level. Choose Stop or Standby. A different source, manual level
  change or unconfirmed result interrupts the timer.
- **Station fallback:** start while the selected primary station plays alone.
  Choose up to four alternate direct streams in order. Two station entries
  pointing to the same resolved address count as one stream. This opts into regular
  public stream availability checks, normally once per minute. Repeated
  404/410 responses count as an outage. A 500/502/503/504 also requires
  the radio to report buffering. A timeout does not suffice. The first
  alternative must supply audio data; empty responses are skipped. A stable
  primary stream permits return. The wait is a minimum, not a deadline.
  A stopped speaker is not restarted. When an alarm observes standby, it
  ends the old monitor before waking the radio, even on the same station.
  Start monitoring again if you want it for the new playback.

Changing stations in BASSWIESN ends the old fade or monitor even if you
switch back before the next check. A volume adjustment in BASSWIESN also
ends a fade. Physical changes that leave no record and return to the same
state between checks cannot be detected. A large clock correction outside
the polling window suspends an active fade or monitor for review. Seasonal
clock changes do not interrupt elapsed timers.

Refresh to see current results. A pending claim after a restart is not
automatically retried. This also pauses the room's other LAB automations.
Check the actual radio, then disable or delete the interrupted rule before
rearming it. Overlapping LAB alarms are rejected; normal schedules take
priority. Save and enable check weekly slots and elapsed ramp time across
clock changes in the following year. For example, on the spring clock change
in Berlin a two-minute ramp at 01:59 conflicts with a 03:00 alarm.
Authentication, device protection and hardware profiles still apply.
Successful readback does not establish audible output.

### Classic Alarm & Timer

The start day determines the end date, including an end after midnight.
An **end** is not a separate command to silence a room. It requires the
matching scheduled start, confirmed playback on every target, and the same
open playback session, radio action, source, volume and unmuted state.
Changing the plan or switching playback can therefore leave a radio playing.
A group start confirms the group, not playback by every member. A **live
Multiroom plan with an end time is blocked before playback**. Use one radio
or remove the end time. A group preview sends nothing and remains available.

Opening another database session does not end playback ownership. **Restarting
the web service does**: startup closes the old history entries. The old timer
will not stop a radio after that restart, even if a new observation shows the
same station. Check the radio and stop it manually if necessary.
A physical change that leaves no observation or journal entry and returns to
identical playback cannot be distinguished from continuous playback.

A one-shot is consumed when its start is claimed, even if a reply is lost.
The entry may stay enabled while an end is pending. A missed end, including
a skipped clock minute, or correcting the server date to before the claimed
start date, expires the timer without a late stop or a new start the next
day. Re-enable the disabled entry to schedule it again. A missed start does
not authorize a stop; without a date, an unclaimed one-shot is still waiting
for its first matching start minute.

When the clock moves back, a missed end in the first occurrence of an hour
is **not** retried in the second. In Berlin, for example, a timer started
at the first 02:10 cannot stop the radio at the second 02:15. A timer that
first starts at the second 02:10 can still end five minutes later.

For simultaneous classic actions the lowest schedule ID has priority in
each room, including group members. A conflicting action is skipped in full
for that minute, not queued for a retry. Dry runs reserve no rooms. Starts,
ends and room reservations each remember their last 64 local minutes. This
also covers a repeated hour with several different timers. The history is
bounded: after a long clock correction, check your saved schedules.

## What is playing?

Choose **Now playing & display → Read radio now**. An absent title, cover or
sample rate is unknown. A stored station format is not proof of the codec
playing now. Only cached artwork is used. Inspecting MP3, AAC or FLAC headers
in a local sample stays in the browser. The result describes that sample,
not the radio. The clock uses server time. A manually entered outdoor reading
expires after one hour. The next local retention pass (normally every six
hours while the server is running) removes the expired reading. It keeps
a revision counter so older tabs cannot restore it. No weather service,
location sharing or firmware installation is involved.

Only a radio source can substitute its selection name for a missing station.
On other sources the selection may be an album, playlist or track. A player
report explicitly marking an advertisement hides the previous song, its
position and cover. The title archive skips the ad; the underlying station
session still counts as time listening to that station.

**Music diary** groups local playback sessions by day, week or month. Filter
by room and station or search for a title. Enable the title archive separately
for each radio to keep explicit playback readings. **Include playback
monitoring** also saves eligible observations from existing monitoring without
starting another poller. First and last sightings are not exact song boundaries;
a single reading cannot establish listening time. Up to 300 entries per radio
are kept in a 62-day window. Clearing this archive also disables collection,
but does not erase the normal session history. If the displayed room name
changes, choose **Show** and check the new name before changing the archive.

Select **All radios** to compare total radio time with the time covered by
at least one session. If two rooms played from 08:00 to 09:00, that is two
radio-hours but one hour of coverage, one hour of overlap and a peak of two
radios. These figures use all matching sessions, not just the visible page.
Overlap alone says nothing about audible sound or multiroom synchronisation.

**Station history · Top 12** groups matching internet-radio sessions by
displayed station name. Each session is clipped to the selected period and
the next session on that radio. Offline endings come first, then total time.
An offline ending means monitoring stopped trusting contact with the radio.
The history may end at the last confirmed playback, before the fault was
detected. Manual stops, timer stops and clipped ends do not count as offline.
These are not station availability percentages or counts of start attempts.

## Rooms and sound

**Rooms & sync** saves a coordinator and its members without changing a
speaker. Review the room list before activation. Activation uses the existing
multiroom checks and does not request new volume levels. Reload the group
after a partial or conflicting result. Agreement about group membership is
not a measurement of acoustic synchronisation.

The classic Multiroom menu and LAB can edit the same saved scene. After a
change in another window, review the new preview instead of retrying.
Clients of `POST /api/multiroom/scenarios/{id}/preview` must check `blocked`
and display the returned rooms, station and volume policy. Only after explicit
approval, send `{"confirm":true,"revision":"…"}` to the corresponding
`/activate` route, using the revision from that preview. A missing or stale
confirmation is rejected before dispatch (409). A conflict after a command
was sent can leave a partial group: read its actual state before continuing.

In **Button actions**, hold a web key for 1.5 seconds or hold two together,
release, then review. Keyboard controls offer the same choices. A scene opens
for review. A station start or one-time night volume reduction needs explicit
confirmation. Physical preset keys and their long-press behaviour stay intact.

[Sound & alerts](LAB_AUDIO.md) separates browser-only profiles, real
capability-checked bass control, and one-shot MP3 playback. Drafting a notice
does not synthesize speech. [Local radio](LAB_SDR.md) manages tuners, services
and links to existing LAN stations; it does not install a tuner driver.

## Reading diagnostics

**LAB → Diagnostics → Server storage** lists migration backups separately
from the live SQLite database. This figure includes the migration journal
and snapshot files, not a second copy of the running server or free space.
An incomplete directory measurement shows a dash instead of a misleading
total. Cleanup does not delete these backups. Space that SQLite can reuse
inside its database is not free space on the SD card.

**Network & diagnostics** compares up to 2,000 recent transport records per
radio. An HTTP error is still a reply. Optional ICMP readings measure echo
response, not missing audio packets; unavailable echo support gives no result.
Wireless data needs a radio report. The status pages are previews; opt in to
showing an IP address on them. A successful outbound check does not establish
whether the radio can reach BASSWIESN.

Background playback checks contribute their existing `/now_playing` and
`/volume` GETs. No extra poll is scheduled. A timeout counts as a transport
error; an HTTP 503 counts as a reply with an error. Neither establishes
whether music was audible. A skipped check or a conflicting device identity
contributes nothing. If the database is busy the sample is dropped.
For fast polling the history stores the first check and up to two changes
between failure and success in a rolling minute, **not** every request.
These are samples, not uptime percentages. Older logs are not backfilled.

Under **All radios**, select a failure on the current radio and choose
**Compare saved data**. The newest failure is selected first, with up to 25
distinct failure times available. Each room shows requests started within
90 seconds either side of that time, limited to the selected history period.
**No requests** means there was nothing to compare. **Partial history** means
the time window was clipped or more than 2,000 records matched. To compare
the full period instead, choose **Time range**. Neither comparison polls radios.

**Playback reports** adds a second group of selectable times. Compare up
to 25 recent messages with saved HTTP replies, including when there was no
HTTP error. The counts cover up to 3,200 recent accepted reports for this
radio and period. User pauses, system pauses, user stops, system stops,
errors, stream ends and starts after a buffer underrun are separate events.
Reports can repeat. The six-hour count includes only reported stream ends
with a media position between 05:59:00 and 06:01:00, not six hours of wall
time. It does not indicate a timer, a specific station or a successful retry.
Reconnect decisions and readbacks remain in **Playback watchdog**.

**Firmware messages** appears when the latest saved log contains recognized
standby clock, preset key, charging, Wi-Fi reconnect or clock synchronization
messages. It counts matching lines,
not independent actions. The timestamp is the log capture time. The display
may not have lit up, a held key need not have stored a preset, and a charging
message does not measure battery health. An ongoing Wi-Fi reconnection
is neither a confirmed disconnect nor a confirmed return. A converged
timing model is not a listening test. This view never requests a log.

**Save readings locally** keeps at most 500 verified samples per radio in a
31-day window. Select **Refresh history** to review them. Missing ICMP or
wireless observations are excluded from the respective counts. The sample
archive contains no IP, SSID, audio URL, station or title. Clearing it leaves
the normal request history alone. The server checks both sample and title
archives for expired entries every six hours, including inactive archives.
Removing a radio locally revokes its automations, saved web gestures and
recording consent and removes its two archives.
This does not rewrite other rooms' ordinary listening history. Their earlier
group sessions can still include the former room ID.
When discovery, identity reconciliation or an ID correction retires an old
room ID, its LAB automations, recording consent and web gestures are disabled.
They do not follow the address to another radio. Existing archives remain
under their original ID with their normal retention limits. If that ID
returns, review and enable its settings again.

**Observe for 5 minutes** requests at most 20 samples. Changing room,
leaving the section or hiding the tab stops observation. A connectivity
failure can trigger two bounded rechecks in diagnostics, not a reboot. The
watchdog also shows existing playback recovery evidence. There is no
six-hour restart rule. Uptime, battery and amplifier readings need available
evidence; check the timestamp before relying on them.

Software tests use isolated databases, browser automation and simulated
radio replies. Verify physical audio, group timing, display output, recovered
connections and tuner reception separately before relying on them.
