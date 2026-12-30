# Offline administration: basswiesnctl

`basswiesnctl` provides local, bounded inspection and explicit private backup
creation. It never starts the application, imports its settings/ORM lifecycle,
discovers devices, resolves hosts, opens network sockets, calls Docker, runs
subprocesses, migrates, repairs, restores, or writes to a radio. There is no
`--url`, token, playback, reboot, setup, update or other remote-operation mode.
Local filesystem access is the authority; this is not a bypass around browser
authentication or scoped API-token permissions.

Use Python 3.11+ on Linux from the installation's hash-locked environment, from the
source installation directory:

```sh
python tools/basswiesnctl --help
python -m basswiesn.cli version --json
python tools/basswiesnctl doctor --data-dir /path/to/offline-data --config /path/to/resolved.env
python tools/basswiesnctl status --database /path/to/checkpointed-snapshot.db --json
python tools/basswiesnctl devices --database /path/to/checkpointed-snapshot.db --limit 50
python tools/basswiesnctl health --database /path/to/checkpointed-snapshot.db --json
python tools/basswiesnctl providers --json
```

The executable source launcher is `tools/basswiesnctl`; the Python module is
equivalent. A container distribution may expose the launcher on `PATH`.
`--data-dir`, `--database`, `--config` and `--json` work before or after the
subcommand. Defaults are `./data` and `DATA_DIR/basswiesn.db`, relative to the
current working directory, not the launcher directory. Paths are explicit
offline inputs, not changes to application configuration.

## Offline audio experiment

The separate LAB module below is **not** a `basswiesnctl` subcommand. It
creates a real listening sample on a Linux workstation. Direct, untagged MP3
does not require FFmpeg. For conversion, have FFmpeg with `libmp3lame`
installed locally. Nothing is installed on the server or in the container.
Use only trusted local files: input restrictions are not a decoder sandbox.

From the source directory, with your own `recording.flac`:

```sh
mkdir -m 700 listening-test
python3 -m basswiesn.cli_media --input recording.flac --output listening-test/listen.mp3 --readers 3 --json
```

Choose a **new filename** on every run. Use a private destination directory
you own, regular input files and no links. One source feeds all readers.
In `TRANSCODE` mode only bytes go through pipes, not paths or playlists to
the decoder. Output is 128 kbit/s MP3, 44.1 kHz stereo. Before publishing the file
the tool checks the output frames, compares a digest on readback and checks
that the inputs did not change. With three simulated readers, look for
`complete: 3` and `delivered_bytes` equal to three times `output_bytes`.
This verifies the byte path, not perceived quality or speaker synchrony.

In `PASSTHROUGH` mode the tool parses raw MPEG-1 Layer III frames and
compares the output against the original file byte for byte. It preserves
variable bitrates. Use stable sample rate (32, 44.1 or 48 kHz) and mono,
stereo or joint stereo. Tagged files, CRC, dual channel, free bitrate,
emphasis and recognized Xing/Info/VBRI headers are outside the profile.
There is no heuristic search for a different frame start or automatic
retry as another format. Structural validation is not audio decoding.

Conversion inputs: PCM WAV, native FLAC, ADTS AAC, or a narrow local HLS subset.
A single list requires a version 3 media playlist, target duration, sequence
zero, VOD, then pairs of EXTINF and unique neighbouring `.ts` basenames
followed by ENDLIST. Only unencrypted 188-byte MPEG-TS packets with one AAC
audio stream are intended. No URLs, keys, master lists or live playlists.
Limits: 64 KiB playlist, 1–100 segments, ten minutes declared, 128 MiB
of source audio, 32 MiB of output, one to eight readers. The playlist's total
duration, or the FLAC sample count and rate when the count is known, are
checked against MP3 frames. Differences above 150 ms reject the result. A
zero FLAC sample count means no duration is available; matching bytes alone
cannot detect a recording already cut short at a valid frame boundary.

### Joining a running stream

```sh
python3 -m basswiesn.cli_media --input recording.flac --output listening-test/join.mp3 --readers 3 --join-after-frames 39 --json
```

The last reader subscribes after 39 complete MP3 frames. The other two
receive the whole stream. This is a deterministic frame position, not a
wall-clock delay. The optional argument accepts 1–100000 with 2–8 readers.
MP3 frames can refer to earlier audio bytes. Converted audio in this mode
uses one encoder with its bit reservoir disabled. Unmodified MP3 can require
waiting for a frame with no such reference. If none appears among the next
96 frames, or the file ends first, the rehearsal fails without publishing.

`skipped_frames` counts **additional** dependent frames, not the initial
39. `late_frames` and `late_bytes` describe the verified remainder. For
three readers, `delivered_bytes` must equal twice `output_bytes` plus
`late_bytes`. The output file itself always contains the entire programme.
No live Internet relay, audio synchronization or device support is implied.

### Replay a sequence of saved HLS windows

Use the first local playlist as input, followed by up to 31 distinct snapshot
filenames in capture order. The later names must be plain basenames in the
first file's directory. Nothing is downloaded or watched for changes.

```sh
python3 -m basswiesn.cli_media --input samples/first.m3u8 --next-window middle.m3u8 --next-window last.m3u8 --output listening-test/windows.mp3 --readers 3 --join-after-frames 39 --json
```

In this mode, each snapshot starts with EXTM3U, version 3, the same target
duration, then an explicit nonnegative media sequence. Omit PLAYLIST-TYPE.
Use the same simple local EXTINF and TS pairs as above. Only the last list
must carry ENDLIST. The first sequence need not be zero. For example:

| First sequence | Entries | New audio |
|---|---|---|
| 220 | A, B | A, B |
| 220 | A, B | None |
| 221 | B, C | C |
| 222 | C, D, ENDLIST | D |

This yields four unique segments, four repeated entries and one unchanged
window. A sequence number must keep its exact filename and duration.
Missing ranges, rewinds, reused filenames for new segments, changes to
the target duration or four consecutive non-final updates without fresh
segments stop the run. Never repair a gap by renumbering the next file.
The limits of 100 distinct segments and 600 declared seconds apply to
the whole capture, not separately to each new window. The CLI verifies
the entire plan before opening audio, then processes the unique segments
in order. All manifests and inputs must remain unchanged until publication.

## Opt-in HTTPS sample (LAB)

Unlike the offline tools above, **this separate Python module can contact a
public station**. It is not a web endpoint, radio source or background job.
Use it only for a station you are allowed to access. Start in the installed
environment with its normal configuration and existing SQLite database:
the offline policy and protected-device inventory must be available.

~~~sh
python -m basswiesn.cli_live --allow-public-stream --format mp3 --readers 2 --frames 400
~~~

Paste one public HTTPS URL at the prompt. No credentials, URL parameters,
fragments, escaped paths, IP literals or nonstandard ports. The address does
not belong on the command line. The broadcaster and DNS service can see
ordinary network traffic. A station that needs a sign-in, a CDN redirect to
another host or ICY metadata interleaving is outside this test. Never disable
the network policy to make a source pass.

| Format | Input | What the readers receive |
|---|---|---|
| `mp3` | MPEG-1 Layer III without CRC or leading ID3; an independent frame must start within the first 32 KiB and be followed by a compatible frame | Original MP3 frames, no encoder |
| `mp3-recode` | MP3 without reliable entry points | New MP3 frames after 250 ms of decoder warm-up; lossy, explicit choice only |
| `aac` | ADTS AAC | Shared MP3, not native AAC |
| `hls` | Sliding version 3 media playlist with 1–3 s target, plain adjacent TS filenames, one AAC audio stream | One shared MP3 encoder, not native HLS |

Conversion requires a non-root Linux host with `/usr/bin/prlimit`,
`/usr/bin/bwrap`, supported namespaces and `/usr/bin/ffmpeg` with libmp3lame.
No decoder runs outside isolation as a fallback. This does not install those
tools or grant extra container privileges. HLS starts near the tail of the
window. It can retry one timed-out manifest or segment read once before
releasing that object's bytes. A broken continuous connection is not spliced
to a new session. The initial fetch may follow up to three same-origin
redirects to absolute HTTPS URLs or paths starting with a single slash.
Plain relative targets such as `next.mp3` are rejected.
Each fetch checks the destination again, including the connected
peer. Segment redirects and unbounded playlists are rejected.

`SAMPLE_VERIFIED` means 1–8 simulated readers received the requested
1–1,500,000 complete frames each, byte for byte, and closed cleanly.
`first_frame_ms` includes the upstream connection and any decoder start;
`elapsed_ms` includes paced delivery. `requests` counts HTTP attempts,
not subscribers. More than one request is normal with playlists and
redirects. `NO_INDEPENDENT_ENTRY` is a reason to consider a separate
`mp3-recode` trial, not an automatic switch. No audio is saved, no port
is opened for listeners, and neither audibility nor speaker synchronization
is tested. For a test with no Internet traffic use `cli_media` instead.

## Command contract

| Command | Evidence / allowed local writes |
|---|---|
| `version` | Canonical source version and output schema version; no database needed |
| `status` | Application SQLite integrity/core structure and cached device counts; no writes |
| `doctor` | Offline preflight checks, constant diagnostic codes and remediation; no writes |
| `devices` | Up to 500 cached records, hashed references by default; no discovery or probes |
| `health` | Stored health-run metadata and provider-state counts, not a new health check |
| `providers` | Static Bose-compatible registry contracts, not fresh optional-adapter health |
| `backup` | New private verified system archive, only with explicit offline confirmation |
| `storage` | Reusable SQLite pages; optional verified compact copy, never an in-place replacement |
| `verify-backup` | Bounded temporary verification copy only; never prepares or performs restore |
| `diagnostics` | Allowlisted offline report to stdout; optional new private JSON file |

Exit codes are `0` PASS, `1` WARN and `2` FAIL/usage error; an interrupt returns
`130`. Warnings are not failures, but automated preflight should review them
instead of ignoring nonzero exit codes. `doctor` deliberately warns that live
runtime readiness is **NOT_PROBED**, even when every local structural check
passes. Legacy unauthenticated mode is another warning. A PASS status query
means its snapshot is readable, not that any service or device is online.

`--json` emits one JSON document to stdout with this stable envelope:

```json
{
  "schema_version": 1,
  "version": "3.0.2",
  "command": "status",
  "offline": true,
  "status": "PASS",
  "checks": [
    {"code": "status.snapshot", "status": "PASS", "message": "...", "remediation": ""}
  ],
  "data": {"live_runtime": "NOT_PROBED", "evidence": "offline_snapshot_only"}
}
```

Consumers should branch on `schema_version`, `command`, `status` and check
`code`, not message text. Ordinary operational failures use this envelope;
argument syntax errors use argparse's stderr/help and exit 2. Raw filesystem,
SQLite and configuration exceptions are not printed. Source version is read
from `basswiesn.__version__`, never a preserved environment override.

## Offline database boundary

Read a stopped installation or an isolated, checkpointed application snapshot.
The CLI uses SQLite `mode=ro&immutable=1` to avoid creating or updating the
database, WAL, SHM, journals, migration records or locks. Nonempty WAL/rollback
journals are refused, not deleted or checkpointed. Symlinked paths (including
ancestors), hardlinked files and special files are refused. Except for the
explicit `storage` operation, databases above 128 MiB are refused.
Ordinary SQLite reads have a five-second progress budget; backup copying
has its own five-second budget. An observed database identity/size/mtime/ctime
change discards the result.

Immutable reads are **not a live-database consistency protocol**. The metadata
checks cannot prove that a writer is stopped or prevent a trusted local process
from racing them. Do not use a successful read to certify a running database.
Use the application's existing live-backup workflow for a running installation,
or stop writers through a separately authorized operating procedure. The CLI
never stops a service. A read-only query can update filesystem access times;
“no writes” here means no application/source-file or SQLite-sidecar mutation.

Schema inspection projects all declared table/column names from the installed
source without executing model imports. A parity test compares this projection
with SQLAlchemy metadata. It detects historical/missing tables and columns;
it does not prove column types, indexes, constraints, migration history, semantic
compatibility or a future successful restore. Those remain installation/restore
acceptance responsibilities. Missing or unsupported source metadata fails
closed, so use a complete matching source distribution.

## Storage planning and compact copies

Use only a **stopped, checkpointed** application database or an isolated cold
copy. Stop all writers and automatic restart mechanisms first. Keep a separate
verified backup of the installation, including any secrets. This command never
stops services, removes journals, prunes history or swaps files. Do not select
an authentication database.

```sh
python tools/basswiesnctl storage --offline-confirmed --database /offline/basswiesn.db
python tools/basswiesnctl storage --offline-confirmed --database /offline/basswiesn.db --compact-to /private/compact.sqlite
```

The first form reads the page counts. Free SQLite pages can be reused as the
database grows; they are not lost data or a guarantee of savings. The estimate
reserves twice the occupied page bytes plus 128 MiB on the output filesystem.
Allow additional headroom for the operating system. The second form requires
a new filename under an owned 0700 directory on Linux. It uses SQLite
`VACUUM INTO`, checks integrity and schema and compares all rows including
their row IDs before publishing a private 0600 file and reporting its SHA-256.
An interrupted or rejected operation does not authorize cutover. The original
stays authoritative; keep it even after successful verification.

This is a raw SQLite copy, not a v1 backup ZIP. It may contain private data.
The dedicated operation accepts up to 16 GiB with a 30-minute SQLite progress
budget. Use a matching installation for any separately approved offline
cutover. Check file ownership, uncommitted changes, migration status, service
readiness and cached device/preset state before retiring the rollback copy.

## Doctor checks

Doctor inspects Python compatibility, SQLite integrity and declared structural
schema, data/database permissions, free disk against a conservative backup
reserve, explicit secret/configuration path permissions, administrator
bootstrap/schema metadata, auth/TLS/origin configuration, protected-device
policy and configured listener numbers. It reads only known runtime timestamps
and a bounded restart count from the snapshot. It performs no port bind,
reachability, certificate handshake, service-manager or executable probe.

Secret contents, administrator/password hashes, session/token rows, environment
values and free-text errors are not collected. Secret inspection covers the
known auth store and explicitly configured secret files, not an exhaustive
recursive secret scanner. Paths are not echoed in reports. Run under the
appropriate service account: auth and output ownership checks use the current
local UID, with exact 0700 directories and 0600 secret files. Doctor reports
problems; it never chmods/chowns, bootstraps or resets credentials.

There is no implicit `.env` load. `--config FILE` parses a bounded UTF-8 literal
dotenv file, with environment values taking precedence for the relevant
allowlisted keys. No shell sourcing, interpolation, command substitution,
multiline values or escape processing is performed. Docker Compose profile
overrides and container-to-host secret path remappings cannot be inferred:
provide resolved configuration and the correct local paths/account explicitly.
HTTPS port metadata is configurable; web/cloud/debug listener defaults are
1328/1516/1860. Port availability and actual deployed exposure remain unknown.

Protected-device evaluation includes literal immutable build constants and the
persisted snapshot policy. It mirrors runtime alias precedence:
`PROTECTED_DEVICE_IPS`/`PROTECTED_DEVICE_IDS` override their nonempty
`BASSWIESN_` aliases; doctor warns when both differ so shadowed entries are not
silently mistaken for protection. Persisted entries are unioned, mapped IPv6
addresses are normalized, and malformed entries fail closed. Protection counts
are **not permission grants** or evidence that the currently running service
loaded this configuration. No operation is authorized from these counts.

## Private backups and verification

Choose an existing private output directory owned by the current user (0700),
and a new filename. Once the source is a stopped/checkpointed snapshot:

```sh
python tools/basswiesnctl backup \
  --database /path/to/checkpointed-snapshot.db \
  --output /path/to/private-backups/new-snapshot.zip \
  --offline-confirmed --json
python tools/basswiesnctl verify-backup /path/to/private-backups/new-snapshot.zip --json
```

`--offline-confirmed` is an operator assertion, not an automatic service-stop
command. Creation requires the complete current declared structural schema
before labeling the manifest with the source's supported baseline. It uses
SQLite's backup API, verifies the copied database and final archive, writes mode
0600, fsyncs and publishes atomically with exclusive no-overwrite semantics.
All output directory components are opened without following symlinks and
retained as directory descriptors. JSON/ZIP writing and archive verification
use the retained staging-file descriptor, never a reopened staging pathname.
Publication links that exact inode through Linux `/proc/self/fd` into the pinned
private directory. A missing/unsupported procfs link fails closed; there is no
path-based fallback. Parent traversal (`..`) in artifact paths is refused.
Directory bindings, ownership and mode are rechecked before/after publication;
an ancestor substitution cannot redirect writes or cleanup into its replacement.
Cleanup removes only inode-matching entries under the retained directory.
Failed prepublication work removes only its own temporary files. A crash after
publication may leave a completed archive even if no success was printed; do
not retry by overwriting it. In a storage/fsync failure, inspect the selected
filename before retrying with a new one.

The archive uses the existing `basswiesn-backup-v1` manifest and the shared
manifest/archive security validators. It contains `database.sqlite`,
`settings.json` and `manifest.json`; existing system-backup preview accepts it.
`settings.json` is deliberately `{}`: application settings remain in SQLite,
not duplicated in a falsely “redacted” textual sidecar. The SQLite snapshot can
contain **sensitive settings, URLs and device configuration**. This is not a
support export, is not encrypted, and must remain private. The separate
administrator authentication database, host environment, secret directory and
media assets are not included: this is not a complete installation backup.

Verification refuses unknown/missing/duplicate/traversing/symlink/special-file
members, unsupported manifests, excessive expansion, hash mismatches, malformed
settings and unusable SQLite. The compressed and expanded size limits are
128 MiB; manifest/settings metadata is limited to 1 MiB each. It does not
extract into the installation. Current source-version equality and declared
schema compatibility are reported separately from integrity: a valid archive
from another version or incomplete schema yields WARN `NOT_CONFIRMED`, not a
claim of restore compatibility. Even `STRUCTURAL_MATCH` is only structural
evidence, not migration/index/constraint or application-level validation.

SHA-256 detects corruption, **not authenticity**. No archive verification
authorizes restore, account changes, startup, migrations or device operations.
There is intentionally no restore command; see the existing backup/restore and
installation procedures for separately reviewed, authorized recovery.

## Privacy and diagnostics

```sh
python tools/basswiesnctl diagnostics \
  --data-dir /path/to/offline-data \
  --output /path/to/private-reports/new-report.json --json
```

This combines doctor with bounded cached-device/health summaries and static
provider metadata. A report can be exported even when checks fail, so the
operator can review constant diagnostic codes. It does not include logs,
settings values, raw exceptions, arbitrary state JSON, device names, addresses,
free-text provider errors or any authentication database. Hashed device
references are pseudonyms, not cryptographic anonymity: known identifiers can
be correlated. Share reports deliberately. Export is opt-in, private and
no-overwrite; stdout is the default.

`devices --include-identifiers` is a separate explicit local-inspection opt-in
for validated 12-hex device IDs and parsed IP addresses. Names and arbitrary
identifiers remain excluded, and diagnostic exports never enable this flag.
`providers` shows the static compatibility registry only: it does not instantiate
optional adapters or claim fresh Music Assistant/provider authentication or
health. AirPlay remains in LAB. The CLI does not establish server compatibility
or audible [DLNA playback](dlna-library.md#verification).

Software tests cover offline reads, no startup imports/transports, real WAL
refusal, schema projection parity, auth metadata, privacy, atomic no-overwrite
publication, archive adversaries and compatibility with the system-backup
preview. Live runtime, filesystem-crash durability, real-device/Pi/container
deployment, full restore and hardware acceptance are not certified by these
CLI tests.
