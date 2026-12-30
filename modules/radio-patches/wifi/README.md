# SCM Wi-Fi recovery trial (LAB)

**No unattended installation. No hardware acceptance.** This is a ten-minute
radio-local experiment, not a WLAN driver, an automatic reboot or a change to
BoseApp. Normal setup, boot and the LAB page do not launch it. A Raspberry Pi
cannot initiate a repair on a radio that has already lost its wireless link.

## What qualifies as a lost link?

The SoundTouch 30 **mojo / SCM / 27.0.6.46330.5043500** has a separate radio
controller. Linux can retain an Ethernet address and route while the radio is
no longer associated. The experiment asks the on-device controller over the
radio's own loopback CLI, not a public stream, the router or the Pi. The CLI
uses an `airplay` command prefix even for these SCM diagnostics. This feature
does not start an AirPlay receiver.

| Observation | Result |
| --- | --- |
| First sample is incomplete, not connected, or not Wi-Fi | Refuse to arm. |
| Connected Wi-Fi with assigned DHCP/static address, 1–4 stored profiles, setup inactive, connection PDO 2 | Baseline; no repair. |
| No reply, command ACK only, malformed or duplicate evidence | No repair. A failed probe checks the remaining fields and a diagnostic-only RSSI response. |
| Wired, setup, credentials error, Wi-Fi off, association in progress or unknown state | Abort or invalidate the baseline. A fresh connected state is required. |
| Disconnected with no connection or Wi-Fi, no IP or SSID not found | Allow at least 120 seconds for native recovery. Require continuous qualified samples, then repeat device and link checks. |
| Rejoined before the command | Do nothing. |
| Still eligible during a separately authorized trial | Consume the local one-shot ledger **before** dispatch. Ask the profile manager to stop, then enable it once. |
| After dispatch | Require two consecutive fresh connected samples within 90 seconds. A new association attempt breaks the pair. Timeouts, interrupted checks and single good samples do not prove recovery. |

Two short disconnections separated by a verified connection do not add up
to one 120-second outage. A connecting state or a disconnected state with
a stale assigned IP cannot authorize a cycle. The agent has no channel or
access-point identifier: it observes link state, not the cause of the loss.

The six replies of a single observation must fit within 30 seconds in
total. An interruption during the last reply invalidates the probe. If the
last precondition check goes stale while the one-shot marker is being
flushed to storage, the trial ends **without** stopping the manager. The
marker intentionally stays consumed. Do not retry with the old evidence.

A process guardian attempts to restore diagnostic output to OFF and to
re-enable the manager on an ambiguous stop or unexpected worker exit. A late
stop acknowledgement is not accepted as an enable acknowledgement. Loss of
power, loss of both processes or an unavailable CLI can still require manual
recovery. There is no second stop, profile deletion, firmware flash, automatic
reboot or factory reset. A count of profiles does not prove that the profile
contents have not changed. Do not edit network settings during a trial.

**Open questions:** earlier SCM captures returned just `OK` for some link
queries. The firmware's `Network Connnection` tags (three n's) are intentional.
The exact live return format of `WiFiSetupActive` still needs verification.
There may be a stale "connected" status even on the coprocessor, and a
profile-manager cycle may not cause a new association. In all these cases
prefer no action to an unsupported guess. No automatic fallback to cycling
eth0, restarting BoseApp or forcing a channel. Neither Portable SCM nor SM2
inherits the authorization from this model.

The manual LAB Wi-Fi inspection compares the module profile before and
after the two network reads. A changed profile discards the sample. The
SoundTouch 30 SCM bench, Portable SCM and SoundTouch 20 SM2 have distinct
read-only guidance for the exact build above. None of these hints enables a
trial. Portable still needs independent power-source and suspend/resume
observations. SM2 requires its own association and recovery evidence; an
SCM controller response is not a substitute. A reported Ethernet row on a
shared interface does not prove that the radio uses a cable.

## Offline build and simulation

The standard server archive includes this documentation and the offline
event reader, not the experimental builder, tests, credentials or a
target-bound package. For the commands below
use a full development checkout with project dependencies. Native tests
require GCC and an AF_UNIX socket in a temporary directory. The ARM variant
also requires an arm-linux-gnueabihf compiler and qemu-arm. The default fixture
uses shortened times. Its socket wrapper rejects non-Unix sockets.

```sh
python -m pytest -q tests/test_wifi_recovery_agent.py tests/test_wifi_recovery_controller.py tests/test_wifi_trial_builder.py tests/test_wifi_incident.py
BASSWIESN_WIFI_QEMU=1 python -m pytest -q tests/test_wifi_recovery_agent.py
# Optional: two simultaneous scenarios with the full 120-second grace period.
BASSWIESN_WIFI_QEMU=1 BASSWIESN_WIFI_FULL_TIMING=1 python -m pytest -q -n 2 tests/test_wifi_recovery_agent.py -k loss_timing_from_worker_events
```

The optional run takes about three minutes. The worker's own timestamps
must show at least 120 seconds of continuous loss before its only cycle.
The second case spans a longer interval but includes a successful rejoin:
neither a cycle nor an attempt marker is allowed. Both cases use synthetic
CLI responses, temporary files and a local Unix socket, never a radio.

The following file is a **synthetic** bench binding. Supply the actual
identity, exact application digest and complete protected-device exclusions
privately from trusted records. The builder requires nonempty IPv4 and stable
ID exclusions, and accepts only stock or already known display image digests.
Each package pins exactly one digest. Do not use this bench tool on a network
where the protection policy cannot be represented or independently verified.

```json
{
  "device_id": "REPLACE_WITH_APPROVED_ID",
  "ip": "192.0.2.42",
  "model": "SoundTouch 30",
  "variant": "mojo",
  "platform": "scm",
  "firmware": "27.0.6.46330.5043500",
  "app_sha256": "8b2b7d19dff149894369b72e106bb8a75d79a68424b7aa2f53bd673a0fce831b",
  "protected_device_ids": ["REPLACE_WITH_PROTECTED_ID"],
  "protected_device_ips": ["192.0.2.25"]
}
```

```sh
python -m tools.build_wifi_trial ../private/bench.json --build ../private/wifi-lab.tar
```

The build executes only the socket-free ARM self-test, then checks the shell
syntax. It refuses to overwrite a package or write inside the project. The tar
contains the bound controller, static worker and SHA-256 manifest. **Keep the
archive, snapshots and log private.** Verify its printed digest independently
before use. Integrity hashes are not proof of authenticity.

## Attended acceptance and rollback

1. Obtain fresh operator approval, recheck current protection by IP and
   stable ID **before any transport**, and verify the actual unit, profile,
   power, free storage and local recovery access. Start standalone in standby.
   Require exclusive access to the CLI: its async switch is global, and
   responses have no request identifiers. Stop if any condition is unknown.
2. Stage only in a new root-owned mode 0700 directory
   `/mnt/nv/basswiesn-wifi-v2`. Preserve previous evidence; never overwrite
   an existing trial. Do not edit startup files. Use the controller from
   this directory; the worker requires a live controller lease.
3. Run `sh control.sh prepare --ack-private-wifi-trial`. Securely copy the
   entire START folder to the bench. Run
   `python -m tools.build_wifi_trial ../private/bench.json --verify-start ../private/START`
   there. Save only its successful receipt as `offdevice-backup.receipt`
   on the unit. This is a workflow receipt, not a signature.
4. Run `sh control.sh probe --ack-private-wifi-trial`. Check the field timings,
   connected state and `ASYNC_RESTORED_OFF`. **Stop on any missing evidence.**
   Probe and observation temporarily change diagnostic output, not the
   wireless profile manager. `observe` uses the same acknowledgement.
   Once observation starts, its completion and cleanup must also be verified
   in this boot. A previous successful probe cannot override an interrupted
   observation. `WORKER_EXIT` only describes the last worker, not approval.
5. Only after reviewing a successful probe in this boot, and with separate
   approval for the network experiment, use
   `sh control.sh recover-once --ack-private-wifi-trial --attended-exclusive-channel-change-test`.
   Use an isolated test access point and a local console that survives a
   lost connection. No code here changes an access point. The package is
   single-use; do not remove its ledger or replay a failed operation.
6. Use `sh control.sh stop` to request cancellation and `sh control.sh status`
   to inspect progress. Wait for worker and guardian cleanup. A stale lock,
   uncertain enable, missing cleanup readback or interrupted write requires
   local inspection. Do not kill BoseApp, wipe settings or silently retry.
7. Check the router association, independently verify network reachability
   and identity, and check playback separately at an operator-approved
   level. Restore standby, original volume and zone. Use
   `sh control.sh verify-end`, compare START and END including sources,
   and save the trial evidence off device. Only after confirmed cleanup
   retire the dedicated trial directory. There is no startup hook to undo.
   Link recovery alone is **not** audio, long-run or hardware acceptance.

## Correlate an outage without contacting a router

`python tools/wifi_incident.py router.json --mac-file interface.txt` reads an
existing local FRITZ!Box JSON export with `data.log` events and one Wi-Fi MAC
(not necessarily the radio's stable ID). It correlates 2.4 GHz changes with
disconnects within 120 seconds and reports router-local registration times
without printing names, messages or identifiers. UNKNOWN means incomplete
or ambiguous evidence; OPEN means no later registration in the log. A time
correlation does not prove a firmware defect.

The reader accepts day-month-year dates with dots and either a two- or
four-digit year. It sorts events and drops exact duplicates. If the channel
changes again before the radio rejoins, the first switch cannot be credited
with a recovery. A registration logged in the same second as a second
disconnect cannot close the earlier interruption as well. Ambiguous rows
retain the observed disconnection but report no invented duration.
If another disconnect for the same interface appears before a registration,
the earlier attribution is unknown even if the export ends there. Only the
last unresolved disconnect can remain open.
