# Timed AirPlay LAB: who owns what?

Status: **receiver runtime under software validation; supervised listening tests only;
no general production or multiroom sign-off.** This is not a production installation guide.

There are three separate responsibilities. An external host owner prepares one
reserved IPv4 address and an isolated sidecar. The `TimedRuntimeSupervisor`
starts and stops receiver components within that environment. A radio-control
owner in the [explicit source-checkout trial](airplay-timed-runtime.md#foreground-trials-and-their-limits)
performs any device changes under the safety and restoration rules. The normal
BASSWIESN service does not start the sidecar, run network discovery, or gain
container privileges.

## The sidecar boundary

Provider listeners and metadata workers run inside the supervisor process.
Its child processes are the private D-Bus, Avahi, and NQPTP daemons and one
Shairport process per selected radio. All use the same unprivileged service
UID/GID (`10001:10001`). They share the dedicated sidecar namespace and its
one address, with distinct RTSP and provider ports and a separate NQPTP SMI
per receiver. The host Avahi, interface and address are not supervisor-owned.

The host must verify the image being launched, the mount boundaries and the
network lease. The supervisor checks supported binary hashes, config/code
bindings, the observed runtime address and owned listeners. A deployment
digest names a configuration; it is not permission to stop a process. A
fresh private activation value separates successive runs. Only derived
correlation IDs are included in receipts and metadata observations.

## What runtime readiness means

The supervisor starts providers and private FIFO readers before the children
that depend on them, then checks the local service endpoints and the
receiver's named timing interface and matched AirPlay and RAOP registrations. A
process being alive is not equivalent to an advertisement. An advertisement
is not an Apple connection. A provider receiving decoded data is not a radio
pull, and a radio pull does not prove sound from a speaker.

Metadata and playback observations never authorize a radio write. The
metadata reader can retire a session on `pend`, but a later FIFO marker alone
cannot rearm it. A new accepted BWAP generation from the matching provider is
required for a fresh observation. The input/output boundaries remain
separate even when both layers report healthy.

## Stopping and recovery

Stopping the receiver runtime retires its children, FIFO readers and
providers. It may remove only the runtime paths it owned; if a process or
inode no longer matches, the correct result is `RECOVERY_REQUIRED`. Do not
delete the owner lock or private receipt just to force a new activation.
Container and lease cleanup are external responsibilities. A receiver stop
receipt must never be treated as proof that a radio was restored.

Before the timed LAB controller writes a radio source, it must prove exact
device identity, protection, capabilities, captured previous state and
ownership. It then needs a fresh per-target source, write/readback and an
explicit audio release at a verified safe volume. On exit it must restore
and read back the prior source, mute and volume or retain the divergence for
reconciliation. Tests of the receiver runtime cannot substitute for that
transaction or for manual Apple/radio acceptance.
