# Timed AirPlay LAB runtime ownership

## Status and scope

The timed runtime is a separate, explicitly activated LAB path. It does not
replace the existing MP3 pilot and is not started by the BASSWIESN application,
normal page loads, Compose startup, health checks or CI. In the first two
successful SoundTouch 30 trials the listener reported audible music, about
five seconds of pause/resume lag with the realtime profile and about two
with the alternative. The initial title was missing in the latter trial.
In a subsequent Apple Music test, the optional command-aware receiver
displayed the first title and artist and updated both after a skip.
[Measurements and limitations](AIRPLAY_LATENCY_BUDGET.md#single-radio-observation)
are specific to one radio. This is not a production or multiroom sign-off.
Automated results still cannot certify audibility or the physical display.

The host test provisions one temporary macvlan namespace. The router assigns
its address via DHCP; the owner checks the lease, the link and IP binding, the
private firewall, and the unchanged host routes. It never picks an address out
of a user-supplied range. Neither sidecar mounts a Docker socket or runs as
root in its container. This is not a permanent install or a Compose service.

Inside the sidecar, all owned components run numerically as UID and GID 10001:

```text
explicit owner-only launch bundle
                |
                v
        timed runtime supervisor
                |
      +---------+----------+
      |                    |
timed provider(s)    metadata FIFO reader(s)
      |                    |
      +---------+----------+
                |
        private D-Bus -> private Avahi
                |
          one shared NQPTP
                |
      Shairport Sync instance(s)
                |
       one sidecar IPv4 address
       unique RTSP/provider ports
```

The provider, receiver and event-reader ownership model is deliberately inside
one process boundary and one private runtime mount. The default launcher is
receiver-only: it decodes bounded input but does not forward PCM or grant any
device access. Guarded output is a separate explicit test mode. Its private
Unix control socket accepts only the configured UID and deployment. The
application process owns the radio transaction; it shares only the local
control socket with the receiver, not the radio database with it.

## Explicit activation contract

The private launch bundle is a create-only, owner-readable plan. It binds:

- the reviewed architecture-specific runtime artifact;
- one exact sidecar interface and numeric RFC 1918 address;
- one deployment digest and deployment-bound Python code-manifest hash;
- each derived receiver identity, RTSP port and NQPTP SMI;
- each owner-only BWAP socket and metadata FIFO;
- each provider endpoint and exact radio peer fingerprint.

The raw activation nonce is never serialized. The explicit runner creates it in
memory and derives independent owner and event correlation identifiers. Only
those domain-separated digests may appear in the owner lock or private receipt.

Run both commands from the trusted sidecar Python root
(`/opt/basswiesn-ap2/python`), where `tools/` and `basswiesn/` are siblings.
The bundle must be an owner-only file belonging to root or the service UID
and readable by the caller. The safe command only validates it and starts
nothing:

```bash
python -E -B -S -m tools.run_timed_airplay_runtime verify \
  --bundle /run/basswiesn-ap2-private/activation.json
```

Listener activation additionally requires the literal LAB command and
acknowledgement:

```bash
python -E -B -S -m tools.run_timed_airplay_runtime activate-lab \
  --confirm EXPLICIT_TIMED_AIRPLAY_LAB \
  --bundle /run/basswiesn-ap2-private/activation.json
```

This command is not a host installer. It succeeds only inside an already
prepared sidecar whose fixed identity, dropped capabilities, read-only root and
config mounts, private runtime directories, network lease and exact interface
address all read back correctly. The host must also attest the pinned image
digest before invoking the in-container owner.

Interface ownership does not depend on iproute2 JSON support. The runtime reads
all local IPv4 rows for the exact interface through Linux `getifaddrs(3)` and
requires the resulting set to equal the leased address. This is a local kernel
readback: it invokes no BusyBox command, sends no packet and scans no network.

## Startup and readiness

Startup is ordered and bounded:

1. claim a fresh owner lock and verify artifact, binary, code and configuration
   hashes;
2. verify the dedicated namespace, fixed UID/GID and network lease;
3. reject stale shared-memory names, sockets, FIFOs or owner resources;
4. create one private metadata FIFO per receiver;
5. start and read back every timed provider;
6. start one bounded receiver-event reader per FIFO;
7. start private D-Bus and prove its Unix socket exists;
8. start private Avahi and prove that `org.freedesktop.Avahi` owns its name on
   the private D-Bus;
9. start shared NQPTP and prove its UDP 319, 320 and loopback UDP 9000 sockets;
10. start each rendered Shairport process and prove its RTSP listener and
    uniquely named SMI;
11. resolve both `_airplay._tcp` and `_raop._tcp` through private Avahi and
    verify service names, identity, interface, address, ports and pairing
    information for the exact receivers;
12. recheck all listeners, processes, providers and clock mappings before
    writing `READY`. Two independent rooms must not share a receiver identity.

A process merely remaining alive is not readiness. Missing probe tools,
malformed Avahi output, a renamed service, a wrong address, a stale SMI or any
timeout fails closed.

Shairport writes its allowlisted event stream into the private FIFO. The reader
starts before Shairport and feeds `TimedReceiverEventAdapter`. It may create a
new one-use projection only after the independently owned BWAP provider reports
a changed, active `(process_epoch, session_generation)`. A FIFO `pbeg` event
alone can never rearm a terminal session. Event session identifiers are also
domain-separated per receiver, so equal provider generations on two receivers
cannot share a correlation identity. Metadata does not trigger a radio write
and does not prove speaker output. A reader failure first changes the runtime
to `RECOVERY_REQUIRED` and starts the bounded reverse teardown. If its thread,
file descriptor and FIFO inode remain provably owned, that teardown may finish
and retain the failure as `FAILED`; ambiguous ownership remains
`RECOVERY_REQUIRED` for reconciliation.

FIFO bytes have no session number. On a producer change the reader drops
unbound bytes and incomplete batches and requires an empty boundary before
binding new text. A sender that delivers a title only before the authenticated
audio session may therefore show no title until the next metadata update.
During a quiet song only an already observed text session gets heartbeats.

The optional **LAB startup title** takes a separate route. A prototype
native writer can send one `BWMD` version 1 packet immediately after the
accepted `BEGIN`, `CONFIG` pair on the same private sequenced socket.
The existing pinned binary does not send this packet. No message is
required; the normal audio sequence and FIFO continue without it.
The frame carries a big-endian process epoch and session generation (two
uint64 values), a one-byte receiver ID length, the ASCII ID, then four
uint16-length-prefixed UTF-8 fields (title, artist, album and genre,
at most 1,024 bytes each). It cannot carry commands, volume or artwork.

The reader takes this snapshot once, within three seconds of configuration,
only for the matching active generation after draining the anonymous FIFO.
Newer track data, even an empty batch, wins. The normal control and radio
readback checks still precede publication; a title never opens the audio
gate. The original DMAP-only implementation worked with the buffered test
sender but did not show the first Apple Music song in the iPhone trial.

The AP2 command path can deliver a now-playing update differently:
the metadata hub can put a picture (`PICT`) **inside** the text batch,
before the title and artist. A large opaque item used to abort the
pending batch, even when both text fields were present. In a synthetic
replay, the next batch without a picture then appeared to fix the display.
The reader now streams past strictly framed large `ssnc:PICT` and
`ssnc:copl` items without decoding their contents. The declared length
is capped at 4 MiB; the XML buffer remains 16 KiB. Invalid framing aborts
the affected batch. This fixed the observed skip in a follow-up trial;
the first track still arrived before the anonymous FIFO could be bound.

The private runtime receipt counts complete FIFO tag markers before and
after binding, accepted native startup hints, rejected items and current
text visibility. Marker counts are lower bounds (a read can split a tag),
not proof that a field was decoded. No text or picture data is recorded
there. The application projection and the physical display are separate
checks; neither is implied by receiver counters.

The [optional native patch](../modules/airplay-bridge/native/timed-first-title.patch)
is a **supplement** to the reviewed Shairport Sync 5.6.3 timed backend
and relative-volume patches, not a patch for the radio. It captures the
latest complete, bounded DMAP track from the principal connection while
its player is bound. For AP2 it also accepts the title and optional artist
from a single `updateMRNowPlayingInfo` / `npi-text` command. It never
borrows fields from the global metadata hub. Between encrypted PTP setup
and player preparation a candidate belongs only to its RTSP connection.
It must pass a matching principal, player and stream-type check before
handoff. Failed binding, teardown and a new setup retire pending data;
the original capture time survives handoff.
On successful CONFIG transmission the writer checks
the player and generation again and makes at most one nonblocking send.
A replaced player, unavailable lock, stale snapshot (over five seconds)
or absent fields must not stall audio. Anonymous pre-binding FIFO items
and remote-control-only sessions cannot supply the startup hint.

For private evaluation, apply the supplement last in a fresh pinned
build tree, with no fuzz. Its SHA-256 is
`a71c92a27ced4e329cdb7e1d5f799c0970a478f57ce30828f4b0cbac643018f1`.
Both the sender and reader must be built together; the older reader
does not recognize the extension. Recompute and review the combined
patch, native binary, build manifest, image and Python code identities
before an explicitly armed trial. Do not reuse the previous identities.
Start with an already selected song, check for title and artist **before**
pause, change track, and disconnect. Check the physical display separately
from the projection and confirm that the next session has no previous title.

The private `display` request cannot activate or renew output. It requires the
same owned receiver and released generation on both sides of the lookup.
The foreground owner verifies the device and temporary station again before
publishing text. A slow metadata request or busy SQLite catalog skips the
update without extending stale text or holding up other rooms. After the
ten-second text lease lapses, verified fresh text can replace it in one
compare-and-swap, preserving the receiver's replay cursor. Neither receipts
nor the public radio catalog expose the private text. This is not a physical
display test.

## Shutdown and recovery

The foreground LAB app stages all temporary stations in one SQLite
transaction. It reads back each row's ID and exact contents before commit.
If either readback fails or the app observes a stop before commit, the
entire transaction rolls back (`NOT_CREATED`, no radio writes). The app
checks for a stop again before opening the listener. After commit, a stop
or listener startup failure goes through per-room cleanup: only an unchanged
row without preset references and with a clean restore or no radio write
can be removed.

SIGTERM and SIGINT request a reverse, ownership-checked teardown:

```text
Shairport instances
  -> NQPTP
  -> Avahi
  -> D-Bus
  -> event readers
  -> timed providers
  -> exact owned FIFOs/configs/SMIs/lock
```

Each process receipt contains PID start ticks, cgroup and argv digests. Cleanup
removes only the inode created by this activation. An already exited, still
identifiable child or already exited, still-owned event reader is treated as an
observed failure but can be cleaned. A live unowned/reused PID, changed inode,
provider stop failure or event reader that cannot be stopped never causes broad
cleanup: the final state is `RECOVERY_REQUIRED`.
The diagnostic activation also has a hard ten-minute lifetime ceiling; it is
not a persistent unattended receiver service.

## Isolated binary-level test

In a source checkout, `bash tools/ap2_run_timed_fixture.sh --run-isolated-fixture`
uses only the exact cached AMD64 base. Pass `linux/arm64` after the opt-in flag
to test the ARM64 base if the local Docker host can execute it. The fixture
builds the same receiver-only image with synthetic target records, provisions
an internal IPv4-only Docker network, then starts and stops two real receiver
processes and their common D-Bus, Avahi and NQPTP. No host ports or household
network interfaces are used. A passing run proves the container startup,
registration and teardown path, not Apple sender acceptance or audible sound.

### Sending audio to the simulated pull clients

The optional audio test additionally needs a locally cached `python:3.12-slim`
image and a separately obtained Linux `cliairplay` executable matching the
**sender image's** architecture. See [third-party notices](../THIRD_PARTY_NOTICES.md).
The shell wrapper takes the **receiver's** architecture. It requires the
reviewed cached receiver base and builds locally with the build network off.
It never pulls missing sender dependencies. Use a disposable development
host with a local Docker daemon and a free fixture subnet. No receiver
addresses, real identity files, router settings or radio credentials are
accepted. The test uses an isolated internal bridge, no published ports,
read-only mounts and unprivileged processes. The printed staging directory
is retained locally for review.

```bash
# Point to the independently obtained sender; do not run it on the LAN.
sender=/path/to/cliairplay-linux-x86_64
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/amd64 "$sender" buffered 1
# Optional: add six seconds of a local FLAC that you have permission to play.
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/amd64 "$sender" buffered 1 --sample /absolute/path/test.flac
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/amd64 "$sender" realtime 2
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/arm64 "$sender" group 2
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/arm64 "$sender" join 2
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/arm64 "$sender" mix 2
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/arm64 "$sender" pause 2
bash tools/ap2_run_timed_fixture.sh --run-isolated-audio linux/amd64 "$sender" soak 2
```

With `--sample`, host FFmpeg feeds seconds 30–36 of one regular FLAC
through a temporary RAM-backed file. The sender sees neither the path nor
the library. A pass requires the excerpt on both decoded channels and a
return to the calibration signal. `min_channel_correlation` compares level
envelopes, not sample identity. `sample_to_pull_ms` includes queued test
audio and is **not** iPhone-to-speaker latency. The isolated fixture tests
neither Apple Music nor a physical loudspeaker.

To test a cold start, replace `--sample` with `--cold-sample`. The first
input is the excerpt, not a calibration tone. Use material that has a
clear signal at the start of the excerpt. The unmodified probe can fail
with `COLD_SAMPLE_START_UNCONFIRMED` even if the middle sounds correct:
a held receiver can substitute silence for the beginning. It never counts
a partial excerpt as evidence of a complete start. Compare against a
separate control with `BASSWIESN_AP2_FIXTURE_LEAD_MS=400` (or `800`).
This adds **sender-side silence in the fixture only**. Never use a
passing control to mark a failed immediate start as passed.

`start_to_first_signal_ms` is measured from the sender command to the
first non-quiet decoded block. `alignment_ms` locates the middle of the
music relative to the captured stream. `first_signal_source_position_ms`
is the approximate position within the excerpt at the first non-silent
window (10 ms resolution). A weak match leaves this unmeasured.

The sender sets a distinct initial title per room **before** START, then
issues a separate calibration title during playback. Inspect each room's
`initial_title` independently: a baseline binary can pass the regular
audio and in-session metadata checks without the optional startup hint.
For a startup-title acceptance run, require `initial_title: true` and
`metadata: true` on each selected room and `second_title: true` in
`mix` mode. None of these synthetic values verifies a physical display.

The audio fixture defaults to a 512 MiB receiver without a CPU quota. To
repeat a measurement under the holder's CPU and memory limits, set
`BASSWIESN_AP2_FIXTURE_BUDGET=holder` (one CPU's time, 192 MiB). This
does not model Pi performance: emulation also counts against the quota.
Optionally set `BASSWIESN_AP2_FIXTURE_CPUS` to one available logical CPU
or one contiguous range on the local Linux host. Affinity alone does not
keep competing tasks off those cores. The fixture checks the Docker
configuration before accepting results. Neither setting changes the
installed service; they apply only to the isolated receiver.

When diagnosing a sudden stop, compare `guarded_backend_eof_count` before
and after the session. An increment means the active audio path closed
after an empty backend read, not a clean END packet. It does not identify
why the sender stopped delivering packets. Check receiver liveness and
generation separately; a live process alone cannot prove healthy audio.

Before any audio, a third, disposable client with an empty discovery cache
asks for the two service types on the isolated bridge. It learns the names
only from multicast replies. Each room must have a matching AirPlay/RAOP
pair, the pinned receiver's distinct SRV host alias, port, address and
consistent public key. The rooms must have different identities. Expired
or withdrawn records do not count. A host-local lookup alone cannot pass
this step. This client never runs in the user-facing discovery process or
on the host LAN. It cannot test the Wi-Fi access point or the iOS picker.

`buffered` and `realtime` exercise independent starts, synthetic stereo
signals, text, gain reduction, mute, unmute, a ten-second pause and resume.
`group` uses one sender clock and two independent buffered sessions.
`join` starts the second timeline five seconds later, adds a 4.2-second
simulated verification delay and checks subsequent common tone edges.
`mix` starts with unequal sender controls (80 and 30), silences and restores
only room two, attenuates and restores only room one, raises the second
slider above its starting value and switches titles. Both channels are
checked in each steady measurement window. The fixture injects tones
directly: these numbers are **not** physical radio volume settings.
For an incomplete window, compare frames timestamped at packet formation,
at full reply reception and at sample analysis. A later PCM target time
distinguishes delayed delivery from an unreached sample count. Missing or
inconsistent timestamps mean no attribution (`null`), not zero delay.
The observation cannot distinguish CPU contention from network latency
on its own. It never relaxes the frame or group timing thresholds.
If a lease renewal races with END, only a control rejection and a clean
terminal readback for that same released generation permit the fixture
to continue its remaining checks. A timeout, owner loss or backend EOF
without END is not an orderly stop.
`pause` freezes both inputs for ten seconds and checks the corresponding
quiet PCM, the resume and two subsequent common timeline markers. It
reports separate action-to-audio times for each endpoint.
`soak` extends the simultaneous group by ten minutes. In all five group
cases the first stream must survive the second leaving. The tests use real
native receivers, not Apple devices. Radio selection, firmware buffering and
speakers are not present. See the [latency measurements](AIRPLAY_LATENCY_BUDGET.md).

The test client checks the two channels separately using opposite 440 and
660 Hz tones per room. A sustained weak channel cannot pass on the other
channel's peak. A shared clock must keep advancing for both receivers while
they are active, including after a deliberate pause. Even a matching clock
does not override a failed audio or timing check.

## Foreground trials and their limits

The separate host and application owners are invoked manually from the
source checkout, not from the standard release archive or the existing
browser relay. The trial inherits the installation's protected IPs and
stable IDs. If a protected peer is selected, the installed scope changes
or the lease exclusions are incomplete, the trial must not start. There is no
one-click setup, router configuration, application-lifespan integration or
automatic device write. `--verify-dhcp`, the host receiver verification and
`--verify-guarded` have no device-write authority. In the guarded verification,
the app container has no network and its production data mount is read-only.
The optional radio preflight reads only the two exact, identified targets.

To compare repeated connections without reusing a receiver, the LAB
host accepts up to three `--next-trial OWNER_CONFIG SCOPE` pairs. Use
the [foreground series procedure](../modules/airplay-bridge/TIMED-REARM.md)
to prepare them. Each trial has a fresh picker suffix and re-reads both
the installation policy and the radio levels. The next one requires a new
terminal decision after verified shutdown. Partial playback, a missing
receipt or an unexpected disconnect ends the series. This does not install
a persistent AirPlay receiver or reconnect an unattended speaker.

In a separately armed trial a new authenticated producer generation can hold
the output at silence. The app verifies the radio identity, backs up its
state, selects the private source, then checks the exact source, volume,
topology and preset readback. The provider also needs a framed silent PCM pull
from the expected radio before releasing audio. A local TCP send is not proof
that the speaker produced sound. The short output lease expires if the app
stops, loses the producer or cannot keep ownership. Restore closes output
first and either confirms the prior state or retains evidence for reconciliation.

This trial uses independent receiver streams, not a Bose Zone. By default,
the first identity-verified state read-back under each radio's device lock
sets its own starting level (0–100). A radio already muted or at zero stays
silent. Muted targets are refused before writes. For levels 1–5 the verified
level itself is the staging level. An unexpected change before selection
aborts instead of overwriting the user's setting. For higher levels the
low staged volume is used only while the output is silent and the radio
changes source. Full source and volume read-back is required before
audio is released. The iPhone adjusts PCM gain once in Shairport; its cached
slider does not set the radio's starting level, and later slider movements
do not rewrite the radio amplifier. Use `--quiet-test` to opt into configured
quiet levels. `--preserve-existing-levels` is an explicit alias for the
default; `--preserve-volume 1` through `--preserve-volume 5` still select
the legacy pinned-master test mode.

### Physical level control: separate, opt-in LAB build

The standard receiver above applies sender gain to PCM. **Do not combine it
with radio-level forwarding.** The separate prototype uses the same timed
transport but moves level changes to the verified amplifier. The old MP3
profiles and the normal receiver pins are unchanged. The example slider
under Status & Diagnostics in LAB mode is a local simulation, not an
activation control.

The app and sidecar must both use the same separately staged, verified
candidate: native backend, relative-volume patch, startup-title patch, then
`modules/airplay-bridge/native/timed-radio-volume.patch` and finally
`modules/airplay-bridge/native/timed-radio-feedback.patch`. Verify the combined
patch fingerprint, per-architecture binaries, base image, manifest and Python
bundle together. A patch filename or a matching version string is not
sufficient. The existing pinned artifacts **do not** enable this prototype.
The host forwards `--trial-radio-volume` only for an explicitly armed trial
with current levels. Using it with a quiet test, a fixed test level or a
different receiver is rejected; the volume build also refuses an owner
without this explicit opt-in.

1. Identify and protect each target. Before advertising, the explicit
   radio-volume trial reads each selected room's current level. The host
   sends the exact ID-to-level map privately to the offline planner. The
   receiver suggests that room's level to the sender via Shairport's
   `default_airplay_volume` (0–100 maps to −30…0 dB). This is a startup
   suggestion, not a radio command or a live update of the iPhone UI.
   The sender can ignore it or retain a previous position. The later
   playback readback takes priority over this snapshot. Muted staging,
   backup and full radio verification still apply independently per room.
2. On the authenticated local producer socket, BEGIN and CONFIG bind a
   generation. Optional first-title metadata precedes BWVL, which carries
   a bounded sender position, not a radio command. Display events, FIFO
   contents and Bonjour names have no write authority. The first non-muted
   position observed by the released owner is the reference, even if several
   positions arrived before startup completed.
3. Compare **individual** AirPlay sliders, not the group control, with
   radio readback. A matching start follows the slider directly. If a
   sender starts at 20% in a room at 51, moving up to 30% holds 51;
   moving down to 20% then requests 20, not 41. This avoids adding a
   hidden offset. If the phone starts at 50% and the room at 18, moving
   to 60% requests 28; returning to 50% requests 18. Below 50%, that
   quieter room scales down proportionally (25% gives 9). A louder phone
   setting must never cause a jump on connect. These are control steps,
   **not** calibrated acoustic levels.
4. The owner polls only its private socket on short ticks. Each changed
   position must pass the device lock, backup, exact previous level and
   full content, topology, identity and preset checks. A newer position
   supersedes an unsent intent. A physical level change observed first
   resets the reference. An ambiguous write requires actual readback;
   never resend it automatically. After a successful stop, preserve the
   last verified operator level rather than restoring an old volume.
5. Apple mute (-144 dB) silences the stream, discards buffered PCM and
   does not send a Bose MUTE toggle or set the amplifier to zero. A new
   position only reopens the stream on a fresh, matching sequence after
   radio readback. After a mute during playback, a lower requested level
   is applied and verified before reopening a louder room. A physical
   change during that check keeps audio blocked until a fresh gesture.
   A physical mute is not reversed. Data already beyond
   the receiver may still be audible until the speaker buffer drains.

### When someone turns a physical volume knob

The initial offer and a running session use different paths. During playback
the owner reuses its periodic, verified radio snapshots. Two equal readings
of a changed, nonzero level with the same unmuted slider sequence permit
one feedback attempt. A newer phone gesture cancels an unsent observation.
Neither a passive page load nor a receiver without an active room can
start these checks.

The local return record (`BWRL`) travels back over the same producer socket.
The receiver checks its process epoch, session generation, last delivered
slider sequence and a monotonic deadline of at most 700 ms. Only the active
player's event thread can suggest the level to the sender (`dvlc`). A
successful protocol response returns a separate receipt (`BWRA`). Some
senders move their slider without echoing the new level. Only the next
genuine slider movement can use this receipt, and only if the physical
level still agrees. For example, after a manual move from 22 to 9, a
subsequent request for 16 must not be scaled down to 7 using the old 22.
A matching echo updates the reference, not the radio. An echo overlapping
mute is not permission to resume.

In the private receipt, `feedback_attempts` counts attempted suggestions,
`feedback_queued` local socket submissions, `feedback_matches` matching
sender levels and `feedback_references` the use of an accepted reference
on a subsequent gesture. None proves the phone moved its slider. For acceptance,
check both individual sliders at startup, turn just one room down at
the device, then compare the phone, both radio readbacks and the write
journal. Verify the last manual levels after disconnect.

### Slow room during a group volume change

Each receiver has its own two-second freshness window, measured from the
local slider observation. A slow radio can finish its safety checks after
the requested position has expired, even while the other room is playing
normally. The last check **before** the volume POST can prove that nothing
was sent. In this case discard that position, keep the same reference
level and continue the session. Do not retry the old request or use it
to release muted audio. The next fresh movement is a separate intent.
A lost response **after** dispatch still requires radio readback. An
invalid lease, failed identity check or unverified resume is not a slow
slider and must not be treated as one.

For private trial diagnostics, compare `expired_before_write` (too old)
with `superseded_before_write` (a newer observation arrived). Neither is
a confirmed volume change. `expired_before_resume` means the stream stayed
muted because the authorization expired before the owner sent a release.
Move the slider again to supply a fresh position. A missing reply after a
release is different: output is uncertain and the session must stop.
`slider_floor_events` counts observations at
the bottom of the normal slider range (−30 dB); `stream_mutes` counts
explicit mute observations (−144 dB). The owner can miss intermediate
positions during a burst. Zero counted events do not prove that the phone
sent none. Check audible silence and return to music independently.

The private room report exports only control counters. It cannot certify
acoustic output, Apple multi-selection or synchronization. See the
[startup cost simulation](../modules/airplay-bridge/TIMED-START-COSTS.md)
and [rearm policy](../modules/airplay-bridge/TIMED-REARM.md). There is no
unattended reactivation or automatic promotion to production.

#### Acceptance order for the level-control candidate

| Gate | What must be established | Stop condition |
|---|---|---|
| Offline | Both architectures pass artifact verification. Exercise the real sender in an isolated network with two mock pull clients in both buffer modes. Run application tests with SQLite, radio mocks and dropped responses. | Any pin mismatch, identity drift, stale command, duplicate write or false success. |
| Single speaker | Take fresh identity, protection, standby, source, volume, mute, zone and preset readbacks. Start with a comfortable locally chosen nonzero level. Verify the first title, skip without pausing, then move the phone slightly down and up, mute and resume. Confirm both the actual readback and the audible result. | Unexpected gain jump, stale title, drop, physical mute toggle, loss of ownership, or a reply without matching readback. |
| Operator and disconnect | Adjust the physical level once. Check that the bridge does not fight it. Pause for ten seconds, resume and return audio to the phone. Check the original idle selection, final chosen level, unchanged presets and topology, closed lease and verified cleanup. | An unresolved action requires reconciliation, never another blind attempt. |
| Fresh connection | Use a newly authorized session. Verify there is no previous title, level, grant or stream. Measure cold start and pause/resume separately. | Reusing a terminal provider or a stale scope. |
| Two speakers | Only with separate permission, select both from one Apple device. Check audible sync, distinct baselines, single-room and group sliders, dropping and rejoining one room, and restoration of both devices. | One speaker disturbs the other, silent member, drift, or incomplete cleanup. |
| Product integration | Reconcile the host lifecycle, opt-in installation, persistent receiver visibility, disable/uninstall, app restarts and status reporting with real hardware. Review every supported profile before any non-LAB exposure. | A one-shot trial, browser demo, or a pair of simulated senders alone cannot approve this gate. |

Apple visibility, audible playback, synchrony, pause behavior, iPhone
volume controls and metadata on the actual display need separate
hardware observations for the build being tested. None is inferred from a ready listener, a radio
`PLAY_STATE` or a passing simulator.

## Reading the host result

If selection fails, open **Problems & help → Technical details** for the
affected room. For new `AIRPLAY_SOURCE_MISMATCH` records, the app shows
the failed check (initial normalization, correction or selection poll)
and the observed state: standby, invalid source, another source, missing
content identifier or conflicting content. This describes the radio's
response, not the cause. It does not imply a failed Apple connection.
Older entries without both observations retain the general message.
Opening the report reads the local journal only; it never restarts audio.

### A local source is not necessarily the requested station

The timed owner sends one selection. While a different, non-playing
local item remains visible under the same account, it can take up to
three further snapshots (up to 200 ms between samples). Each rechecks
identity, topology, presets, level and mute. This is observation only:
no repeat selection, no volume correction on the conflicting item.
After such a conflict even a sparse update is insufficient. A change of
level or mute during the handoff stops the attempt.

The private failure record can include `item_state`, `handoff_reads` and
`item_conflict`. For example, `PRESET_LOCATION` matches a unique stored
preset, `SAME_ORION_ENDPOINT` has different station data on the same
endpoint, and `PRIVATE_REFERENCE` matches the opaque station reference
instead of the requested item. These are comparisons, not alternate
ways to validate a selection. No item URL is included in these fields.

The foreground host keeps the verified station gate available until
the local HTTP server finishes sending the private station response.
It waits at most two additional seconds at this step, not a fixed two
seconds per start. `AIRPLAY_STATION_RESPONSE_UNCONFIRMED` means that
handoff was not confirmed. HTTP response headers alone do not count.
The separate silent stream pull and radio playback check are still
required before live audio. Neither proves audible music.

**Per-room LAB exception: `--trial-held-station`.** One observed
SoundTouch 30 kept reporting its previous item as playing until the Orion
reply arrived. The normal order could therefore deadlock: the server
waited for the new item and the radio for its descriptor. This flag
requires radio-first volume and the matching private receiver. It allows
one descriptor after the acknowledged selection, for the same armed
station, radio and lease only. The receiver must independently confirm
that its output is held silent. No music or volume correction is allowed
based on the previous station or an invalid source.

The host then checks up to four fresh snapshots for the exact new
item. An unrelated source, a changed level or a missing confirmation
blocks release. The verified volume/mute gate and a second check that
the receiver is still held precede unmute. The actual silent pull,
playback readback and listening level still gate music independently.
This path is disabled by default; it does not change ordinary stations.

With two targets it additionally requires an explicit pair profile:
`--trial-pair-buffer` (short) or `--trial-pair-realtime` (normal realtime
buffer, only with `--trial-joint-start`). These are mutually exclusive.
The realtime comparison keeps the existing radio levels, volume feedback
and guarded handoff. Its receipt records `requested_is_realtime: true`,
not the buffer actually selected by radio firmware. Both
profiles preserve the radio's own starting level. The pair is not a
SoundTouch zone. Each peer has a separate station, ownership check,
silent pull and release. A successful response for one room never
authorizes audio in the other. A partial release is not a successful
two-room test. The single-room result is not proof of synchronization.

For a **simultaneous two-room start experiment only**, add
`--trial-joint-start` to that held pair profile. Select both rooms together.
Starting with the first verified silent pull, the two owners have a shared
five-second budget to rendezvous and refresh their held-pull proofs.
Each must still check its own radio immediately before release. A missing
partner, stop or invalidated proof aborts the pending start; release is
not atomic. After both acknowledgements, removing one room leaves the
other independent. The private receipt's `pair_release_ack_delta_ms` is
the difference between the two local control acknowledgements, **not**
a measurement of speaker timing. It is null without two acknowledgements.
Leave the flag off for single rooms, late joins and independent starts.

On teardown, the decoder may switch from playing to buffering while the
final standby check is in progress. Only after confirmed closure of the
same output generation in the held, radio-level-preserving trial may the
final check accept this transition on the exact owned item. A changed
source, volume, mute, group or preset still blocks dispatch. A missing
reply after actual dispatch is an unknown outcome, not permission to retry.

For a separately authorized **single-room** comparison, the private host's
`--trial-nonrealtime` flag requests `isRealtime=false` on both the audio
object and its sole stream. The normal profile remains realtime. This
changes only the private station response after the same checks; the
receipt records the request, not the profile actually selected by the
player. Check the radio's buffer log, audio stability and pause/resume
before drawing conclusions. Do not apply this flag to a group or to
normal Internet radio.

For **two independent receivers**, the separate `--trial-pair-buffer`
comparison requests the same non-realtime profile on both rooms. It
requires two targets and live starting levels; a quiet or fixed-level
trial is not eligible. It cannot be combined with the single-room flag.
The host does not pass either option to a control-only verification.
These are separate per-room station responses, not a SoundTouch Zone.
Compare cold start, pause, recovery and audible synchrony; matching hints
do not guarantee matching buffering on different hardware.

The generated scope allows 75 seconds for a producer and a 180-second
application trial. The host subtracts elapsed waiting time and reserves time
for restoration. Use `select_within_seconds` in the fresh `READY_FOR_IPHONE`
message. Neither discovery nor opening the iPhone picker starts an audio
generation. The test is one-use and the receiver may disappear after timeout.

While the application is running, the local host prints `TRIAL_PROGRESS`
when the private snapshot changes. The first room can be streaming while
the second is still waiting. These are sampled milestones, not a log of
every transition. A quick stage can pass between polls.

| Last observed stage | What has and has not happened |
| --- | --- |
| `WAITING_FOR_PRODUCER` | No generation acquired yet. A visible receiver in the picker is not a stream. |
| `HOLDING_OUTPUT` / `PREPARING_RADIO` | The producer is present. The client must still bind the radio, record its state and prepare the source. |
| `WAITING_FOR_SILENT_PULL` | Look for a real APServer request and delivery of silent PCM, not just an accepted source selection. |
| `VERIFYING_RADIO` / `RELEASING_AUDIO` | Check the readback and release milestones independently. |
| `STREAMING` | The output gate opened. Check the PCM observation and listen; there is no acoustic sensor. |
| `CLOSING` / `ENDED` | This owner is winding down or has stopped. Read the final result for restoration. |

These updates use the existing private status file. They do not poll a
radio, grant a lease, change a volume or count as a successful test.

If both rooms stop at `WAITING_FOR_PRODUCER`, check the final room report
for `startup_status_timeouts`. Both rooms use the same local control worker.
A delayed reply is not proof that the phone disconnected. Before acquiring
a producer generation, each owner can re-read the local status once after
100 ms if the original selection window still allows a full command. The
counter is omitted when zero. One timeout followed by a confirmed start
means the control path recovered. A second timeout or insufficient time
aborts that room with `AIRPLAY_TIMED_CONTROL_READBACK_TIMEOUT`.

This never repeats a rejected request, a malformed reply, a radio command
or a lease operation. Preflight and all checks after acquiring a generation
remain separate. No extra wait is added to a normal start.

A second room can join after the first has started. If it stays idle, it
gets no radio transport or backup. When the first room ends normally, the
rearm supervisor reports `PARTIAL_END`, not a successful two-room trial.
Missing status evidence is different from confirmed idle. A lost release
acknowledgement is also ambiguous: the output may have opened, so the owner
closes or expires its lease before restoring the radio, without repeating
the release. A supervisor result of `UNSETTLED` requires manual review.

Run `python -m pytest -q tests/test_airplay_timed_pair_admission.py` to
exercise the two owners, per-room cleanup and rearm decisions offline.
The surviving room must accept fresh PCM after pause, never data from the
old queue. The simulated radio and receiver do not establish iPhone
compatibility, actual sound or acoustic synchronisation.

If a title was missing, check `targets[i].display_issues` in the private
final receipt. This optional field counts timeouts, database contention
or errors, missing policy, rejected guards, failed exchanges, unverified
sessions and close failures. It contains no title, artist or raw error.
A rejected guard during teardown can coincide with a correctly displayed
title. Check the actual screen separately; the counters do not measure it.

When selection fails, check `orion[i]` in the final private application
receipt alongside `targets[i]`. A missing field on an old build is not
a zero count. The counters cover only GETs from that room's peer to the
private station path. No URL, headers or query values are recorded.

- No request: check whether the radio reached the private listener. The
  Apple connection counters cover a different link.
- HTTP 403 or 429: inspect scope or rate limiting before blaming the player.
- HTTP 503: compare `gate_started`, `gate_timeout` and `gate_failed` with
  `gate_max_ms`. A timeout means the response could not be released in
  time. Do not retry selection automatically or skip the volume checks.
- HTTP 200: the app started a response. Check for the subsequent silent
  pull, radio readback and output release separately. A response alone
  does not establish delivery or playback.

| Host result | What to check |
| --- | --- |
| `TRIAL_NO_AUDIO_RELEASE` | `NO_PRODUCER` means no authenticated audio generation was observed. `NO_RELEASE` means at least one began, but none passed all gates. |
| `TRIAL_PARTIAL` | Some planned rooms did not reach release. Inspect their stage and the last completed milestone. |
| `TRIAL_FAILED` | Inspect application status, close reason, restoration and cleanup independently. A recovered radio does not prove a healthy session. |
| `TRIAL_FINISHED` | All planned rooms reached release and the application finished. Still check host cleanup and perform separate listening and display checks. |
| `CONFIRM_NEXT_TRIAL` | The previous trial closed cleanly. The next one is not active. Wait for its own readiness report after confirmation. |
| `SERIES_CANCELLED` / `SERIES_STOPPED` | No automatic retry. Check the last completed trial and any manual restoration requirement. |

For a return to the phone, check each room's `close_reason` separately.
`PRODUCER_END_RECEIVED` means the backend delivered END for the owned
generation. A lost socket, an operator stop or the trial deadline is not
equivalent, even if restoration succeeds. Pause, FLUSH, a zero slider and
silent samples never constitute END. The physical-level LAB receiver
also handles a bodyless TEARDOWN from its active principal audio connection.
It requests normal RTSP cleanup; only the player's stop callback emits END.
A local writer fault closes the failed socket instead of fabricating END.
Check station removal, restoration and host cleanup independently.

Rooms are numbered in activation order. The host checks the deployment
digest and exact set of unique target IDs before summarizing a private
receipt. It never echoes device IDs, addresses, free-form messages or
song text into that summary.

On a provider failure the owner can distinguish two terminal conditions:
`PRODUCER_BUFFER_FULL` means pending PCM exceeded its pre-roll budget;
`APSERVER_BUFFER_FULL` means serialized audio exceeded the unread
connection budget. Neither identifies the cause of the backlog. Compare
the scheduling clock with the pull stream before drawing conclusions.
An older sidecar may report only `PROVIDER_FAILED`. No buffer condition
is a clean end or authorizes restarting the radio.

`APSERVER_PULL_TIMEOUT` indicates that an outstanding request could not
be filled in time. This differs from a send timeout or peer disconnect:
check whether enough new PCM arrived before treating it as a radio fault.

`startup_pcm_band` is a coarse absolute peak across the two decoded S16LE
channels, not volume control telemetry. It examines at most 132,300 accepted
frames (three seconds of 44.1 kHz PCM) **after** the output gate opens.
`startup_pcm_frames` distinguishes a short sample from a full window.
Input discarded during pause or before the scheduled resume is not a
start sample. Generated pause silence does not count as a music start.
No sample is retained by this diagnostic. Null means no evidence. Digital
zero and ±1 count as silence or dither; the remaining ranges are split at
−60, −36, −18 and −6 dBFS. A quiet intro can legitimately fall into the
lowest band. A loud peak does not prove that the radio pulled that block
or produced sound. These observations cannot raise gain or grant a lease.

Two further **local send** milestones are measured from release, not
from the iPhone tap. `first_pcm_sent_ms` is the first completed response
containing a whole S16 sample. `first_signal_sent_ms` additionally requires
a sample with magnitude at least 33 (about −60 dBFS), in the first three
seconds of inspected stereo data. Header bytes, pre-release tails and
partial samples at request boundaries are excluded. A partially transmitted
response does not qualify. A null value means no qualifying observation,
including on an older sidecar. A delayed or quiet intro can be legitimate.

Read the input band and send times together. If the receiver reports a
healthy input level but there is no completed PCM response, inspect the
APServer pull path first. PCM without signal calls for checking mute,
pause and the source. If both appear promptly but the speaker starts
late, measure the downstream delay separately. The kernel accepting the
response is not an acknowledgement from the physical speaker.
