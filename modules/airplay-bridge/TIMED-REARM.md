# Between timed sessions

The foreground LAB host can prepare **two to four separately approved
trials**. A trial still ends when the sender leaves. No service starts
at boot, keeps the old AirPlay entry alive or reconnects a radio on its
own. The supervisor never grants, extends or releases an audio lease.

## Preparing the comparison

Use the existing private scope composer with one `--scope-out` and one
`--followup-out` per additional trial. Each destination is a different
empty, private directory (UID/GID 10001, mode 0700) containing only
`scope.json` after preparation. Keep the existing in-container trial mount.
Supply one reviewed owner configuration per trial: use a fresh trial ID and
run directory, the same network and exact receiver image, and at least 360
seconds of host lifetime. Do not copy a previous scope or authorization.

Add `--next-trial OWNER_CONFIG SCOPE` for each follow-up to the existing
`timed_lab_host.py` invocation. A series requires a terminal and the initial
`--confirm EXPLICIT_TIMED_RADIO_TRIAL`. It preserves the current level of
each speaker. The optional slider and buffer comparisons apply to the
whole series; quiet mode and a fixed master volume are not accepted.
Without `--next-trial`, the single-trial interface is unchanged.

Wait for `READY_FOR_IPHONE` and select only names ending in its
`test_label_suffix`. After listening, switch output back to the phone.
Only a clean `NATIVE_END` for **every** speaker, with restoration, station
cleanup and verified receiver teardown, permits the host to ask again.
Type the new `START` challenge shown at `CONFIRM_NEXT_TRIAL` within 90
seconds. Wrong input, timeout, a changed installation, or an incomplete
receipt ends the series. No receiver is listening during the prompt.

## What survives a disconnect?

Only the foreground review series. Each actual listener remains one-use.
For example, after a sender disconnects, a delayed “play” event or a stale
Bonjour listing must not reopen audio on a previous radio. The application
owner verifies producer generation, closes output, restores the radio and
removes the exact temporary station. Only then can the host retire its
receiver, check the STOPPED receipt against the original owner, and remove
the owned namespace. Merely seeing an inactive process is not enough.

The host checks the entire planned inventory before the first lease and
revalidates each scope when used. It matches the loaded manifest, radio
fingerprints, ports and label suffix to the reviewed selection. The private
receiver's READY digest identifies its running owner; the host process
stop marker is separate. The review object lives outside the application:

1. Check `TimedRearmSupervisor.review()` before provisioning. Only
   `AWAITING_CONFIRMATION` permits asking the operator for another trial.
2. After normal readiness checks, enter `watch(owner, ready=ready_receipt,
   controller_nonce=validated_scope_nonce, confirm=confirmation)`. On
   rejected entry the caller retains cleanup responsibility. Once entered,
   the context owns **receiver** teardown, not the application subprocess.
3. Keep the existing guarded app wait/terminate/readback flow inside the
   context. Once the app has exited and restored the radio, call
   `observation.record(receipt, returncode=code, host_stop_reason=reason)`
   with the private, ownership-checked final app receipt, never the public
   host report or progress. A missing result or exception blocks rearm.
4. On exit the context requests receiver stop, verifies the result and runs
   the namespace owner's cleanup even if stop failed. Do not repeat cleanup
   outside an entered context. A successful review is not proof of audible
   output, metadata visibility or real hardware acceptance.

## Review results

| Reason | Next step |
| --- | --- |
| `NATIVE_END` | All selected targets reported terminal generation END after release and restoration. Allow a new decision after two seconds plus jitter. |
| `NO_PRODUCER`, `PARTIAL_END` | Some or all targets had no authenticated producer. Count this as a miss, never as full playback. |
| `DISCONNECTED` | Only a recognized post-release peer failure with the matching owner cancellation and proven cleanup permits a later fresh attempt. Never replay a radio write. |
| `STOPPED` | Respect operator stop and lifetime limits. Do not reopen this series. |
| `UNSETTLED` | Stop for manual reconciliation. Inspect private radio backups, source ledger, retained catalog rows and runtime receipts as applicable. |

The foreground command ends on **any** reason other than `NATIVE_END`.
The lower-level supervisor also models a bounded backoff policy for
simulations. Misses and recognized disconnects impose five then ten seconds of backoff
plus jitter below one second. Three consecutive misses open the circuit.
Only a fully observed native END resets the counter. Each series ends
after at most 32 attempts in that model, not in the four-trial command.
No authorization is persisted across process restarts.
A crash or missing cleanup evidence still requires manual review.

## Offline verification

```sh
python -m pytest -q tests/test_airplay_timed_{rearm,scope_series,followup}.py
BASSWIESN_AP2_REPEAT_SESSIONS=12 python -m pytest -q tests/test_airplay_timed_repeat_sessions.py
```

The first group checks the launcher with simulated processes and local
configuration files. The second runs the SQLite-backed application with
local sockets, synthetic Apple events and simulated radios. Neither proves
that iOS refreshed its picker, that a speaker produced sound or that a
second real connection works after the first one closes.
