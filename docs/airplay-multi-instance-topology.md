# AirPlay multi-instance topology (LAB preparation)

Status: **offline planning only — no hardware validation**

BASSWIESN models one visible AirPlay 2 receiver per explicitly selected radio.
The planner does not reserve addresses, advertise services, start containers or
contact a radio. It only rejects ambiguous input and produces a secret-free
preview that a later, separately approved LAB owner can use.

The pinned component model is:

```text
one shared NQPTP 1.2.9 process (SMI revision 11)
  ├─ one private clock interface for AP2 Sound Big
  └─ one private clock interface for AP2 Sideboard

one shared Avahi responder
  ├─ Shairport Sync 5.6.3 instance: AP2 Sound Big
  └─ Shairport Sync 5.6.3 instance: AP2 Sideboard
```

Each receiver has a distinct numeric IPv4 endpoint, DNS-SD name, locally
administered AirPlay identity, C-backend instance ID and NQPTP shared-memory
name. All planning layers use one `ReceiverRuntimeIdentity` derived from a
BASSWIESN-owned 32-byte seed, so the Shairport C record and the timed provider
cannot silently disagree about their instance ID. It is not a radio MAC
address, Bose device ID or cloned identity from a supported product. Seeds
never appear in the generated manifest.

The seed is persistent identity material. It must survive upgrades and
reinstallation in an owner-only or encrypted backup. Deliberate rotation is a
pairing-breaking operation and therefore requires explicit user approval and
new Apple pairing. The public `identity_key_id` is only a one-way correlation
identifier; it is not the seed.

The explicit shared-memory names matter. Sharing one NQPTP clock record between
independent receivers allows one receiver's stop-timing event to affect another
receiver. BASSWIESN therefore plans one SMI name per receiver while retaining
exactly one multi-client NQPTP process. Likewise, every receiver registers with
one shared Avahi responder; starting one responder per receiver in the same
network namespace is not part of this design.

## Fail-closed inputs

The planner requires:

- one to sixteen explicitly listed devices;
- a stable device ID and printable display name;
- a pre-reserved RFC1918 IPv4 address and explicit interface;
- a non-privileged port;
- a unique BASSWIESN-owned identity seed;
- an image reference pinned by SHA-256 digest.

An endpoint is the address/port pair. Multiple receivers may intentionally use
one runtime address when their ports are unique; this is the preferred first
sidecar topology. It does not scan for or allocate a free address. Every
address is explicitly owned by an external address manager and is preserved
during teardown.
Availability, interface ownership and bindability are runtime observations and
must be verified immediately before activation. A stored plan is not
continuing permission to bind an endpoint. RFC 5737 documentation addresses
are accepted only under the explicit `DOCUMENTATION_TEST_ONLY` unit-test scope;
that scope cannot be composed into an activatable provider plan.

Name, endpoint, stable identity, backend instance or clock-interface collisions
reject the complete plan. Receiver order does not affect the topology digest.

## Teardown contract

`topology_id` is a deterministic configuration digest, not a process owner.
A later executor must bind a fresh activation nonce and verify PID or cgroup,
socket inode, listening endpoint and interface/address ownership before it may
stop anything. Two identical configurations therefore cannot mistake an old
process for the current run merely because their topology digests match.

The generated manifest orders teardown as follows:

1. stop every owned Shairport receiver and verify its endpoint is closed;
2. stop the one owned NQPTP process only after every receiver has exited;
3. verify that all owned shared-memory interfaces are gone;
4. preserve every externally managed listening address and verify its owner is
   unchanged.

Avahi ownership is deliberately not decided by this topology manifest. The
runtime supervisor starts and owns a private D-Bus and Avahi for the timed
sidecar. It must not stop a host responder that it did not start.

This is a plan, not an executor. Process ownership, PID/readback, endpoint
closure and orphan reconciliation remain mandatory in the later LAB runtime.
Neither a successful offline plan nor a running receiver proves audible radio
output, Apple grouping, latency or long-run synchronization.
