# Where a command runs

BASSWIESN is one application with several listeners, not one HTTP surface.
Choose the caller and the evidence it needs before adding a route. The
[device transaction contract](DEVICE_TRANSACTIONS.md) and
[security boundaries](SECURITY_MODEL.md) apply in LAB too.

## Lifecycle

`basswiesn/app/main.py` composes applications. A listener's role is explicit;
changing its display title must not change its responsibilities.

| Listener | Responsibilities |
| --- | --- |
| Web | Browser, API, local startup reconciliation. Only the primary worker owner starts scheduled work. |
| HTTPS companion | Same administration surface; no duplicate schedulers or startup history closure. |
| Cloud | Device requests and request-driven provider work; no inventory polling on startup. |
| Diagnostics | Diagnostic routes, not playback ownership. |

The primary-worker guard is process-local. Device transactions and durable
claims are still needed across workers. An exit stack unwinds resources on
partial startup and shutdown. A worker that dies unexpectedly degrades local
health; it does not trigger an automatic device retry. Update validation must
not start live work. Keep DB bootstrap and worker startup separate: the DB
profile catalog updates only changed catalog-owned fields.

Signal all owners before waiting for any one of them to stop. A slow
metadata cleanup must not leave time for a pending reconnect to select a
station. A reboot interrupted after dispatch is different from a cancelled
preflight: the device may already be restarting. Retain the operation's
leases and evidence instead of making it eligible for another command.

Both administration listeners own their accepted setup jobs. The standard
and single-device entry points share admission checks and a
`setup_rebuild/job_runner.py` instance per listener. The runner is not
a replacement for the database lease: a second process must still acquire it.
Shutdown closes admission, requests a stop at a checkpoint and gives the
running step time to finish. An interrupted write needs review, not a second
dispatch. The retired preview service separately drains its read-only probes.
All primary schedulers receive a stop signal before the first is awaited.
An in-flight radio command may still complete its read-back during that
grace period. A timer must check the signal before claiming another start
or stop. A queued LAB routine checks it again after acquiring the room
slot and the device lock, before claiming the next rule.

Each listener logs its own lifetime. Only the live web listener advances
the shared start count and accumulated runtime; HTTPS, cloud, diagnostics
and update validation must not inflate either. This measures application
uptime, not the host's boot time. Older totals may include overlapping
listener lifetimes; they are preserved because the stored aggregate does
not identify those overlaps.

## Persistence and command flow

Routers supply a session and own the existing transaction boundary. Queries
belong to repositories, including conditional updates that must execute as
one SQL statement. Use `db/repositories.py` for device identity, the domain
repositories under `repositories/` for catalogues, observations, media,
diagnostics, runtime state and rooms, and `setup_rebuild/repository.py` for
setup progress. Reading an inventory is not permission to contact its devices.

For system preferences, `system_settings.py` validates the complete partial
update first. `db/settings.py` stages only the requested keys and never
commits on its own. UI language and device language are separate settings.
Selecting LAB does not grant authorization or disable write guards.

1. A route or scheduler resolves a specific target and validates the input.
   The caller provides a database session, never a global current radio.
2. `services/write_guard.py` checks the protected identity and address policy.
   `services/radio_client_factory.py` forwards the target, purpose, trigger
   and policy. A constructor failure is not permission to retry by IP alone.
3. `services/station_activation.py` prepares station starts.
   `services/radio_commands.py` handles key and power requests. The existing
   operation-specific services still own transaction checks, backups, actual
   reads, comparison and reconciliation. Participants come from the trusted
   caller, not from a browser-supplied ownership list.
4. `radio_snapshot.py` owns the shared interpretation of device XML and
   comparison of observed playback, volume, zone and preset state. This is
   not a reusable authorization: operation-specific checks must still use
   fresh evidence. Where an audio ceiling applies, volume is sampled last
   and an unsettled ramp is not accepted. Restart commands and their audit
   records stay in the maintenance service.
5. The caller interprets evidence, not just transport status. A pending
   standby result stays a structured result for a timer; only the HTTP
   handler maps it to 202. An uncertain STOP does not authorize standby.
   Confirmed topology is not proof of audible playback on every member.

For a group timer, the composition root and the manual trigger supply the
same checked zone starter. The scheduler has no fallback transport.
`services/zone_request.py` resolves a plan without contacting radios.
`services/zone_start.py` coordinates that plan with `zone_creation.py`
and `zone_changes.py`, collects the actual topology and volume evidence,
and records the outcome. An omitted volume choice preserves the levels
of individual rooms. A preview never authorizes a subsequent write.

`services/alarm_plan.py` normalizes classic schedule edits and supplies
the weekday rules used by the workers. For independent rooms, validate
the complete target list before dispatch and keep the result per room.
A later failure must not discard an earlier confirmed start or authorize
a stop in a room that never started. A group start cannot supply that
per-room evidence: a scheduled group end remains unsupported.

For manual maintenance, the reboot service records intent before dispatch.
On return it observes identity, playback and volume again. If controls
change during restoration, stop instead of overwriting a user's new
selection. A successful reconnect alone does not confirm restoration.

For presets, `preset_writer.py` freezes intent, persists a START snapshot
and rechecks the target and revision. It sends at most one POST per changed
slot. A lost reply stops the rest of the batch. Verification checks the
entire radio, including untouched slots, followed by two stability reads.
Only a confirmed result may update local slots. A partial write needs
reconciliation; a missing reply is never an instruction to retry.

## Playback observations and reports

The public provider and isolated AirPlay test listener both pass a byte
stream to `orion_reporting.py`. The parser stops at the first chunk over
the 64 KiB budget before metadata or reporting side effects. Invalid fields
and oversized messages map to HTTP 400 and 413 at the listener boundary.

`playback_keepalive.py` coordinates a poll. `playback_heartbeat.py` checks
progress in the context of a source; `playback_projection.py` updates the
state visible to readers. `playback_incidents.py` handles incident evidence.
Do not treat a local persistence failure as loss of radio connectivity,
or a successful transport response as proof that playback recovered.

Each poll pins a database row, stable device ID and address, plus the
connectivity and runtime revisions. Collect optional provider evidence
before reserving the SQLite writer. A newer selection invalidates the
old result, but cannot resolve a contradictory device ID. Block only
the binding that returned the conflict, never a replacement at a new IP.

An unreadable runtime snapshot is different from a new room without a
snapshot. The room remains listed with automatic actions paused. A delayed
rediscovery miss cannot close a new session, even on the same station. It
must still own the revision of the receipt it committed.

If SQLite cannot decode an inventory timestamp or text column, the local
directory retries by stable ID. A record it still cannot read has no
actionable address. Bulk live refresh stops before contacting any room.
This is not database repair: missing tables, lock failures and unreadable
IDs are not treated as an empty fleet. Startup history reconciliation
requires only the last contact of rooms with open history; a broken
timestamp provides no evidence of extra listening time.

For manual status reads and device support exports, `DiagnosticTarget`
checks the binding after each reply. A changed target ends the request
with a conflict. The snapshot doesn't own the playback session. Only
provider health records unchanged since the read started can be updated.
The device comparison is cache-only: a missing ID is not a match and
not proof that an address is being used by another radio.

The committed heartbeat is independent of later recovery. In
`playback_recovery_store.py`, conditional updates check the revision
again at write time. Re-resolving a shared station must also match its
original URL and analysis fields. Roll back a failed write before the
coordinator opens its separate session to record the outcome. A missing
summary is not permission to run the operation again.

Recent history and statistics run in a worker using the request's DB
session exclusively until the call returns. `history_read.py` applies
the visible limit to eligible plays, not to background probes.
`playback_statistics.py` consumes one newest-first history cursor in
batches of 256. Two open rows for one known device already establish
ambiguity; preserving more such rows cannot resolve it. Reports still
grow with the number of distinct rooms, labels and sources. A failed
start contributes no listening time; a pending read-back is not a failure.

The request path can project stored evidence through `airplay_projection.py`
without constructing a reporting scheduler or probing a radio. In
`research_runtime.py`, an invalid restart contract must not cancel the
current provider session. `report_delivery.py` checks the origin and all
resolved addresses before sending to a pinned non-radio endpoint.
`recovery_execution.py` limits automatic recovery and stores the result
and diagnostic event together. A local recovery record is not proof of
audible playback.

## Setup, preset and display boundaries

`setup_rebuild/http_baseline.py` captures validated evidence before a
change. `setup_rebuild/reconnect.py` distinguishes a temporarily unavailable
endpoint from an identity conflict. Returning to the same IP is not enough
to accept a different model or continue a write.

For radio-facing reads, `cloud_accounts.py` and `cloud_presets.py` assemble
account and preset XML from batched data. `station_artwork.py` decides
artwork references. Keep the protocol-specific ordering, escaping and
ETags independent of how many SQL statements load the account.
The single-device route selects the requested device within its account;
it must never concatenate sibling devices. Only the outermost document
owns the XML declaration. Embed a preset element, not a standalone document.

Only Setup 2.0 (`/api/setup/rebuild`) performs hardware setup. The older
setup endpoints remain for stored plans, diagnostics and previews. Requests
to perform retired changes return HTTP 410, not a simulated success.
`legacy_setup_jobs.py` tracks preview jobs and their cancellation;
`legacy_setup_preview.py` orchestrates optional checks. A preview is not
necessarily offline: the API inventory distinguishes local operations
from those that can probe devices or store a snapshot.

The UI renders only the current assistant. The **Setup** and **Radios**
search buttons share a single discovery controller (`radio-discovery.mjs`).
Setup uses the visible LAN selection; Radios uses the server configuration,
never a hidden setup selection. The server derives the subnet. Changing
the selection discards late results, not the already submitted scan.
If refreshing the inventory fails, show the number found but do not
count them as verified. Likewise, setup progress measures work completed,
not success; the last step depends on the radio's verified final state.

- `core/lan_interfaces.py` reads local OS interface records. A known bridge
  must not reappear as a server suggestion through a different lookup
  or be accepted as an explicit target. A matching physical interface
  takes precedence. A host outside a container's view is not a known bridge.
  Interface names matter: a real Wi-Fi LAN can also use 172.16.0.0/12.
- `setup_planning.py` computes targets and differences. A diagnostic path
  ending in `/info` is not a setup backup. `setup_inspection.py` keeps
  cached routes separate from live reads. Check identity before the next
  transport and stage backup rows only after checking all received replies.
- `preset_bindings.py` supplies the same guarded write dependencies to
  profiles and individual presets. `preset_status.py` reads stored data by
  default. An explicit probe can read the radio, save a verified snapshot
  and check remote streams. When `/presets` omits its device ID, that
  probe also checks `/info`. A conflicting provider identity invalidates
  the pending snapshot without replacing the last good one.
  `preset_checks.py` compares evidence per slot;
  neither a configured preset nor an HTTP response proves audible sound.
- `display_preview.py` parses metadata without issuing playback commands.
  Only an explicit JSON boolean enables device reads. A network response
  may omit the device ID, so live data is bracketed by identity reads.
  Starting playback still belongs to `direct_selection.py`.

## API and browser ownership

Use `core/rejections.py` for expected failures in setup inspection, display
previews, identity checks and room planning. The web adapter in
`core/errors.py` maps each category to a status and keeps the existing
`detail` payload. `X-BASSWIESN-Error` gives the category; `X-Request-ID`
identifies the individual request. Never pass a raw exception as a detail.
Timer history retains the reason for a missing room, coordinator or station
without recording the list of missing device IDs from the request.

The entry script binds shared state to browser controllers:

| Owner | Invariant |
| --- | --- |
| `device-targets.mjs`, `device-directory.mjs`, `factory-reset.mjs` | A confirmation belongs to one target. A sent command does not prove a reset. |
| `station-catalogue.mjs`, `station-start.mjs`, `preset-panel.mjs`, `preset-actions.mjs` | A late response cannot authorize a different selection. |
| `multiroom-plan.mjs`, `multiroom-view.mjs`, `multiroom-controller.mjs` | Revalidate the chosen rooms, host mapping and level policy before sending. |
| `setup-job-monitor.mjs`, `setup-job-view.mjs` | One pending poll per active monitor. A stale cancellation or poll cannot replace the current receipt. |
| `setup-controller.mjs`, `setup-selection.mjs` | A changed selection invalidates confirmation. An uncertain job must be resolved before another start. |
| `schedule-panel.mjs`, `schedule-actions.mjs` | Keep rendering and target selection separate from timer and alarm commands. |

These are presentation safeguards. Every write still needs independent
authorization, target verification and read-back on the server.

A listener owns its preview tasks. A scheduler failure or cancellation
before the first coroutine turn must finalize the persisted job, without
replacing a newer job's latest pointer. The web and HTTPS listeners drain
their own jobs independently.

## Extending the application

- Put HTTP input and response mapping in routers. Use `station_requests.py`
  for web station starts, `provider_access.py` for provider access and
  `lab_dependencies.py` for LAB prerequisites. The latter's `reserve_rooms`
  admits all addresses or none and releases them on cancellation. It is
  process-local and never holds a mutex during I/O. It cannot replace a
  write transaction keyed by stable device identity.
- No feature router imports another feature router. Mount them in
  `main.py`; keep the system routes under the existing `/api` prefix.
  Import system handlers from `routers.system_api` in internal tests.
  Python handler locations are not the public HTTP contract.
- Core, services, repositories, adapters, DB code and models must not import
  the application entry points. Pass operations at composition time.
  Some older helpers still raise HTTP exceptions; the import check is not
  a claim of full framework independence.
- Add a browser panel in the `home` subdirectory of `views`. Keep shell rendering in
  `core/web_views.py`; provide only the settings fields needed. Use
  `?{{ assets }}` for local static URLs, not a substitution on rendered HTML.
  Reserve an overview section before awaiting its response. A lost
  inventory is not an empty inventory. Keep unrelated reads out of focused
  refreshes; never retry mutations on a stale response. The main remote
  and dashboard health controllers own their request lifetimes.
  `radio-health-panel.mjs` binds actions to the selected device;
  `radio-health-view.mjs` renders observations. Changing the selected
  identity or IP invalidates old responses immediately; a hidden status
  panel waits until it is opened before reloading. `listening-view.mjs`
  owns statistics navigation and preserves focus on refresh. Battery
  confirmation belongs to a single operation on the displayed target,
  not to a browser session. Keep rendering separate from dispatch.
- Native log patterns, sequence detection and final interpretation live in
  `services/native_log_catalog.py`, `native_log_sequences.py` and
  `native_log_analysis.py` respectively. Record observations separately
  from explanations.
- The timed AirPlay supervisor owns lifecycle; its Linux adapter handles
  host-specific operations. A new runtime module must also be reviewed
  against the runtime code bundle. Simulation does not confer hardware
  approval.

## Verify from a development checkout

Run these checks in an isolated development environment, not against an
installed server or a user database:

```bash
python -m pytest -q tests/test_architecture_layers.py tests/test_alarm_zone_port.py tests/test_web_views.py
python -m pytest -q tests/test_history_projection.py tests/test_keepalive_boundaries.py tests/test_maintenance_reboot_safety.py
python -m pytest -q tests/test_setup_lan_consistency.py tests/test_setup_inspection.py tests/test_legacy_setup_preview.py
python -m pytest -q tests/test_preset_status_contract.py tests/test_direct_select_transaction.py tests/test_phase4a_contracts.py
node --test tests/js/*.test.mjs
make quality
```

The structural tests inspect local imports inside functions as well as
module-level imports. They also import shared helpers in a fresh interpreter.
`make check-js` links static imports and checks literal dynamic imports
without running the UI. Use browser tests for interactive code and
computed module paths.
When changing delegation, review the hardware, policy and persistence flags
in `tools/generate_phase4a_contracts.py` before regenerating the inventories
with `python tools/generate_phase4a_contracts.py --write`. Inspect the diff.
Then run the relevant failure-path tests and the [software suites](testing.md).
