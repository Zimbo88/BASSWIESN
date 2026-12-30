# Where the timed receiver spends its startup budget

The private app receipt breaks down each target's preparation in
`preparation_ms`. These are **durations**, not the cumulative times in
`since_producer_ms`. They measure snapshot/backup, staging the level,
station selection (including the Orion response), waiting for the
playing state, and setting/verifying the listening level. The sum can be
smaller than `radio_prepared` because acquiring the device lock and other
setup are outside those intervals. Failed runs include completed intervals
only. Timing is not evidence that the speaker produced sound.

Run the two offline experiments from the repository root:

```sh
python -m pytest -q -s tests/test_airplay_timed_control_budget.py tests/test_ip_write_guard_projection.py
```

The first drives the real single-room source, settings, station transaction,
gate verification, output observation and restoration against an XML fixture
via HTTPX MockTransport. There is no Apple sender, network, speaker or live
callback. It prices each request, diagnostic flush, database commit and
polling sleep on a virtual clock. It counts SQL reads but assigns them no
duration. It prices concurrent reads individually, so the sum represents
work, not elapsed time. It does not simulate real deadline expiry. The last milestone is
the verified output observation, **not** PCM release or audible sound.

At 35 ms per exchange, ignoring storage and initial buffering, a level of
5 needed 91 exchanges. A simulated receiver that changed both volume and
mute on selection needed 119. A stale standby observation then brought
the count to 125 and incurred one 500 ms poll. These are possible control
paths, not a reconstruction of a particular speaker's internal state.

With that volume/mute correction, no stale standby, 5 ms per diagnostic
flush, 10 ms per commit and an assumed 1,508 ms to play readiness from
the verified gate, the model produced:

| XML cost per request | XML calls | Selection response to verified gate | Start to final observation |
| ---: | ---: | ---: | ---: |
| 10 ms | 134 | 465 ms | 2,985 ms |
| 35 ms | 128 | 1,315 ms | 5,370 ms |
| 60 ms | 126 | 2,165 ms | 8,195 ms |

Faster requests allow more readiness polls. Buffering overlaps checks;
do not sum independently measured intervals. A single additional second
on the first post-selection volume read moved both the gate and the last
observation back by one second in the middle scenario.

The second experiment isolates a local database cost. With 256 unrelated
1 KiB settings, 30 IP guard checks loaded 7,680 unrelated ORM objects
before the two-key filter and zero after. One development machine sample
was 98.1 ms versus 13.1 ms for those 30 checks. In the middle scenario,
unfiltered settings reads dropped from 133 to zero. The current model
counts 1,349 SELECTs and 128 XML exchanges. No decision is cached. Existing
session semantics remain: do not mix policy edits and device operations
in the same transaction. This is not a Pi speedup measurement.

For elapsed time, run the two-room socket fixture:

```sh
python -m pytest -q -s tests/test_airplay_timed_startup_latency.py -k slow_first
```

In one local comparison with 40 ms per request on one simulated radio,
that room reached output release in 5.050 s with serial reads and 3.905 s
with paired reads. Both runs issued 116 startup requests. After verifying
identity, the timed owner reads source and volume together, then zone and
presets together. It drains both tasks on failure before attempting recovery.
Writes, intent commits and final verification remain separate. Only a
fresh, matching selection readback may cover the **pre-intent** observation
for an immediate level or mute correction. The actual dispatch always
requires a new snapshot after the intent has been persisted.

The simulation does not establish that a physical radio processes HTTP
requests concurrently. Sum of request durations can now exceed wall time.
For real observations and timing boundaries, see the
[latency budget](../../docs/AIRPLAY_LATENCY_BUDGET.md).

## One observed SoundTouch 30 startup, 2026-12-30

The private, single-room held-descriptor trial accepted one Apple Music
session. The listener confirmed playback and title display, pause/resume
and the subsequent track change. The station endpoint sent one 200
response in 267 ms and no 503. Restoration and cleanup were verified.
This is **one** observation, not an all-model claim or a multiroom test.

| Event | ms since first producer observation |
| --- | ---: |
| Receiver held silent | 0 |
| Radio preparation complete | 9,533 |
| Silent pull verified by the owner | 9,534 |
| Final device readback confirmed | 9,704 |
| PCM released | 9,705 |
| First non-quiet PCM block sent | 9,724 |

The preparation stage recorded 148 reads and 10 writes (six key requests,
three volume requests and one selection). A single volume read took
1,046 ms. Five further reads verified the final state. The guard checks
and paired reads overlap; the sum of individual HTTP durations is not wall
time. The 19 ms from release to first signal excludes discovery, sender
startup, preparation and acoustic buffering. Phone-to-ear time was not
measured. An independent laptop-only cold-start probe can distinguish
initial silence from an intact excerpt; see the [fixture procedure](../../docs/airplay-timed-runtime.md).
