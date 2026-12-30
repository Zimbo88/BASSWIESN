# Reproducible offline performance measurements

Run in the locked development environment:

```sh
python tools/benchmark_offline.py --samples 100 --history-rows 10000
```

The program creates and removes its own temporary directory and SQLite database.
It changes no installation state. Socket connection, UDP send and DNS resolution
are blocked during the workload. No application server or background scheduler
starts. The fixture contains one synthetic device, six preset slots, 100 stations
and the requested number of generated listening-history rows.

For the full listening report, add `--stats`:

```sh
python tools/benchmark_offline.py --samples 10 --history-rows 30000 --stats
```

`history_100` measures a bounded page. `playback_statistics` must read
the entire history and match both the fixture count and sixty seconds
per play on every run. Setup inserts rows in small batches to avoid
allocating a second in-memory history. The reported process peak still
includes fixture setup, other workloads and warmups; it is not the memory
cost of a single request.

The optional LAB workload is independent of the installation:

```sh
python tools/benchmark_offline.py --radio-hub --samples 10 --history-rows 10000
```

With this flag the diary accepts up to 20,000 synthetic sessions. It checks
the session count and elapsed time before timing the report. The network
workload adds 3,000 synthetic interactions, including cache hits, timeouts
and HTTP errors. It verifies that the overview agrees with the detailed view
on samples, failures and mean response time for the 2,000 most recent
eligible reads. Compare the JSON sizes under `radio_hub.response_bytes`.

To compare installations of different sizes, add `--fleet`:

```sh
python tools/benchmark_offline.py --samples 10 --history-rows 10000 --fleet
```

The database grows from 4 to 10, 25 and 50 simulated rooms. Each room has
100 confirmed one-minute sessions in the selected day and 2,400 transport
events. The measurement covers the per-room SQL summaries and the shared
diary, not concurrent audio playback. A distinct latency per room detects
mixed measurements. The harness also requires exactly 100 failed requests
among each room's latest 2,000 events. The original catalogue fixture lies
outside the measured period. The last stage exercises 120,000 fleet events
and 5,000 sessions; it need not run for every interactive edit.

Measurements cover the real cached-preset, station and history router handlers
plus JSON serialization, and the actual schema inspection function. Each workload
gets five warmups; the report contains median and nearest-rank p95 milliseconds.
The empty database migration is a separately labelled single sample. Peak RSS is
the whole benchmark process in KiB, not idle application memory. On Linux,
`peak_process_rss_source` identifies the current image's `VmHWM` from
`/proc/self/status`. A parent launcher can otherwise distort the peak across
exec. On macOS, the program converts the process peak from bytes to KiB.
Missing or unsupported measurements are `null`, never zero. Compare like
sources only.

These numbers do **not** measure HTTP middleware, dashboard rendering, full service
startup, Pi memory under playback, multiroom timing or radio performance. Those
remain explicit additional measurements. A fast synthetic benchmark is not a
performance certification for the Raspberry Pi.

For comparisons, use the same host, interpreter, locked dependencies, fixture size,
sample count and background load. Save the JSON privately with its exact source
fingerprint. Repeat an apparent regression before acting; changes above 10% in a
comparable critical workload require investigation rather than a silently weakened
threshold. Do not compare a laptop result against a Pi or a loaded CI runner.

The offline test verifies the harness's isolation and output contract. It does not
assert arbitrary timing thresholds on shared CI hardware. No optimization is
justified solely by these timings without identifying the actual slow path.
