# Timed AirPlay provider boundary (LAB)

Status: **explicit guarded LAB implementation; no production activation or hardware acceptance**

The separately staged Python closure is pinned by the
[timed runtime code-bundle contract](AIRPLAY_RUNTIME_CODE_BUNDLE.md). A valid
manifest proves exact local source bytes; it does not prove Apple compatibility
or hardware playback.

This is the alternative audio path for the timed AirPlay LAB receiver. Normal
application startup does not activate it. The provider cannot discover a radio,
select a source or perform a radio write. The separate supervisor can start a
receiver only through an explicit, preflighted LAB activation.

The intended path is:

```text
Shairport Sync / NQPTP
  -> timed 44.1 kHz S16LE stereo PCM records
  -> owner-only Unix SOCK_SEQPACKET endpoint
  -> generation-fenced bounded provider
  -> peer-restricted TCP endpoint
  -> stock SoundTouch APServer pull connection
  -> existing Bose player / DSP / speaker
```

The earlier HTTP/MP3 pilot remains the hardware-tested compatibility path.
It loses the Apple presentation timestamps at the encoder and HTTP buffer.
The timed provider retains the receiver's RTP timestamp and local presentation
time through the local boundary, then releases PCM inside a bounded scheduling
window. It does not claim that the final acoustic output is phase-aligned;
model-specific player and DSP latency still require measurement.

## Safety properties

- importing or constructing the provider opens no socket;
- a trusted LAB session owner must call `start()` explicitly;
- the producer socket lives in an owner-only directory and has mode `0600`;
- the runtime and Shairport backend deliberately run under the same effective
  service UID; construction fails closed for a different configured UID, and
  Linux `SO_PEERCRED` verifies that UID again on every accepted connection;
- the Bose-facing listener uses numeric addresses and an exact peer allowlist;
- only one APServer connection owns a provider generation;
- process, session, queue and record generations reject stale audio;
- the first APServer pull must begin at offset zero; later implicit pulls use a
  connection-scoped cursor;
- ordinary producer jitter waits for more data and is never reported as a
  false terminal underflow;
- a waiting pull wakes on the next eligible presentation time even if the
  producer sent a burst and no further packet wakes the condition variable;
- if a new block would exceed the pending PCM limit, the provider first
  moves already-due blocks to the active connection and rechecks capacity.
  Future blocks stay fenced. If the connection fills during that move,
  the failure is attributed to the connection, not the pending PCM queue;
- reserving a response does not consume any audio. The first successful
  socket write commits the cursor. If the socket is blocked before byte
  zero, the next attempt prepares a fresh reply from the current queue.
  Once a prefix has escaped, a conflicting queue change terminates the
  connection rather than splicing two different replies;
- flush, pause and release drop queued samples, including unneeded held
  silence. If a TCP reply already split an APRT record, the committed header
  and any remaining WAV header bytes are preserved. The remainder of that
  record's PCM is silent, so the next record stays aligned;
- bounded-buffer exhaustion becomes one explicit terminal state. The local
  counters `peak_preroll_bytes` (pending PCM) and `peak_connection_bytes`
  (serialized APRT including headers) survive a terminal discard until a
  new generation. Neither counts a rejected packet. They are byte counts,
  not an estimate of speaker latency;
- cleanup removes only the exact Unix-socket inode created by the owner;
- runtime status always reports hardware validation as `NOT_RUN`.

These checks do not replace the existing target identity, protected-device,
backup, write/readback and restoration gates. The guarded LAB owner verifies
these separately. Its temporary station has a distinct safety record. The
normal radio provider neither consults that private record nor serves the
private reference. A failed trial therefore cannot leave ordinary presets
blocked by its failed or expired provider gate.

The TCP source address is an allowlist input, not cryptographic device
identity. An address can be reused after a radio disconnects. A future pilot
must therefore allocate a fresh ephemeral endpoint for a bounded run, read the
selected radio's stable identity immediately before source selection, enforce
a short initial-connect deadline, and repeat identity/source/play-state
readback after connection. An unexpected peer, endpoint change or identity
mismatch is divergence and requires restoration; it is never permission to
weaken the peer policy or retry a write blindly.

`END` closes the producer generation immediately. An APServer connection that
already owns the generation may drain its eligible tail and receives explicit
end-of-stream. If `END` arrives before the first APServer connection, or after
that connection was lost, the runtime refuses a new connection. This
conservative behavior discards availability rather than serving an ambiguous
old tail; integration must establish the APServer connection before accepting
`END` and must treat a post-`END` disconnect as a stopped LAB session.
The guarded owner is stricter: on a matching `END` it closes output and
discards unsent data, including any uncommitted pull. The
[two-room pressure probe](AIRPLAY_LATENCY_BUDGET.md#two-room-provider-pressure)
models that discard explicitly.

## Implemented modules

- `timed_provider_contract.py`: bounded BWAP, Bose envelope, pull-response and
  APRT/WAV contracts;
- `timed_provider.py`: timing eligibility, generation fences, cursor,
  reconnect and bounded-buffer state;
- `timed_provider_runtime.py`: authenticated local producer listener and
  selected-radio provider listener;
- `runtime_contract.py`: one shared receiver identity derivation, strict LAN
  address policy and the exact reviewed AMD64/ARM64 artifact catalog;
- `timed_provider_plan.py`: side-effect-free binding of one exact pilot
  configuration, topology, pinned runtime identity and one endpoint per
  selected radio;
- `shairport_runtime_config.py`: deterministic, injection-safe Shairport 5.6.3
  config and argv rendering without file, process or network I/O;
- `timed_runtime_preparation.py`: combines the exact topology and provider plan
  into one launch specification and the corresponding receiver configs;
- `timed_runtime_supervisor.py`: owns receiver-side startup, readback and
  teardown in a prepared namespace, separate from the radio controller;
- `timed_runtime_linux.py`: implements the supervisor's Linux-specific
  process and namespace operations. It is included in the audited runtime
  code bundle, not imported from the WebUI.

The offline tests verify strict field wire types and integer bounds, framing,
duplicate-field rejection, explicit and implicit cursors, conflicting-offset
rejection, timing-clock separation, flush fencing, stale-session accounting,
short-tail end-of-stream, conservative pre-connect `END`, terminal overflow,
same-UID enforcement, socket ownership, startup rollback, connection shutdown,
malformed-peer containment and a complete local producer-to-provider response.

## Integration seam

The compatibility `PilotRunner` creates a temporary `LOCAL_INTERNET_RADIO`
station whose media URL points to the MP3 relay. The separate `TimedLabApp`
uses the following guarded transaction for each independent room:

1. retain exact device ownership and the `PilotSource` backup/readback
   contract through `TimedPilotSource`;
2. start one `TimedProviderRuntime` per selected radio under a fresh private
   runtime directory;
3. prove the BWAP producer and provider listener are ready before source
   selection;
4. provide an internal station response whose media URL is the exact
   per-radio `stream://<host>:<port>?no_delay&nonblocking&id=airplay2audio`
   endpoint;
5. require the expected peer to pull actual framed silent samples. Read back
   identity, source, presets, topology, volume, mute and play state before
   releasing the matching producer generation. An optional text projection
   is bound to this session and is not an output grant;
6. on any uncertainty, stop input, close the provider, restore captured state
   and preserve reconciliation evidence;
7. keep the timed mode in LAB until one-radio audibility, transport response,
   two-radio skew/drift and long-session behavior pass on real hardware.

No native-AirPlay, MFi or firmware-unlock claim follows from this bridge.

## Offline composition boundary

`prepare_timed_provider_plan()` validates the exact `PilotConfig`, hashes the
private configuration, and binds it to the matching multi-instance topology.
The topology and provider use the same `ReceiverRuntimeIdentity`. The planner
rejects an address or interface split and an RTSP/provider port collision
before it hands a deployment to the supervisor.

The runtime catalog records the reviewed AMD64 and ARM64 images and the
architecture-specific build-manifest and binary hashes, including Shairport,
NQPTP, D-Bus, Avahi and Python. It also names the source commits, source
archives, backend patch, base image and SMI revision. The base image pin does
not identify a later sidecar layer: the host must verify the image actually
launched and the supervisor must check its runtime files. A caller-provided
digest or a successful plan is not evidence that the sidecar is ready.
See the [runtime launch and readiness guide](airplay-timed-runtime.md) for the
receiver-only operator boundary.

The plan allocates a unique provider port, Unix socket and metadata FIFO name
for every selected radio and copies each stable device fingerprint into the
immutable binding. The FIFO path participates in the deployment digest. It
opens no file, socket or process and performs no database or radio operation.

The renderer binds the advertised name, explicit interface, numeric address,
unique RTSP port, stable locally administered AirPlay ID, private NQPTP SMI,
`airplay2` service type, Avahi backend and `basswiesn` PCM backend into a
single configuration digest. Backend argv is returned as an argument tuple,
never as a shell command, and contains exactly the planned BWAP socket and
instance ID after `--`. Each timed receiver starts at its radio's current
physical volume, verified again before the first audible frame. The first
valid, non-muted sender value (−30 to 0 dB) sets the reference for that
session without attenuating the start. Later slider changes apply relative
attenuation once, in PCM: lowering the slider makes the radio quieter and
raising it can return it to its original level, but cannot amplify beyond
that level. The receiver neither reuses an old slider value nor turns up the
radio's physical volume to match the sender. There is a significant edge
case: a sequence of −6 and then −21 dB before the first sample starts at
−15 dB relative gain. The pinned player test reproduced that result both
before and after the connection became principal. Repeating −21 dB does
not compound the attenuation. Starting a new connection resets the anchor;
pausing or flushing it does not. Which commands an actual Apple controller
sends in that interval remains unknown. Re-anchoring automatically on play
could undo a deliberate volume reduction. The −144 dB mute request still
produces silence, including at startup; a radio already at volume zero is
not raised. Text metadata uses one private FIFO per receiver.
Cover-art transfer is disabled until a separately bounded binary-artwork path
exists. The actual audibility and slider response still require a listening
test on hardware.

`compose_timed_runtime()` may then construct an unopened runtime for exactly
one planned target. The runtime accepts only that target's numeric IP as its
APServer peer. Construction grants no source-write authority and retains
`hardware_validation=NOT_RUN`. The plan itself remains `LAB` and
`MANUAL_REQUIRED`.

The existing pilot cannot be reused by replacing its MP3 URL in place. It
owns one shared temporary station and one shared `ContentItem`; timed delivery
requires a distinct `stream://` endpoint for every radio. The explicit guarded
launcher uses per-device station ownership, backup, expected previous state,
write/readback and reconciliation. The app binds first non-silent PCM to a
fresh signed pull plus the latest exact source and physical-level readback.
An observed new physical level before release is not overwritten to force
acceptance. A failed or interrupted timed session fences only the exact
private station; an unresolved restore must not disable normal presets.
Root-owned activation and the private runtime manifest are
independently checked. There is deliberately no normal router or application
startup hook that can activate the timed path. The guarded implementation is
not yet proof of audible output on hardware.

A pause indication from the native buffered receiver keeps only its existing
authenticated pull alive with paced silence. Old buffered audio cannot leak
into that interval or be replayed on resume. The first fresh timed audio
after a resume cannot substitute for the initial source and volume check if
the session has not yet been released. A pause or disconnect on one receiver
does not pause or terminate the other receiver's pull.

In the current receiver-only launcher, the provider validates and counts BWAP
audio records without queuing PCM. Its TCP listener refuses to serve audio
even to the configured peer. Loopback provider tests exercise framed PCM
delivery separately. Connecting an Apple device to that launcher is therefore
a receiver test, not a radio hearing test.

The deterministic topology and deployment digests describe configuration;
they do not own processes. The [runtime ownership guide](AIRPLAY_ACTIVATION_OWNERSHIP.md)
describes the separate supervisor and its lifecycle. The first timed pilot
uses one normally inactive sidecar namespace with one reserved runtime address
and distinct ports. It cannot authorize a radio source change.
