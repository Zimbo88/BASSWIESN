# Timed AirPlay runtime code bundle

The optional timed AirPlay path is a **LAB sidecar**, not part of the normal
BASSWIESN process. Its Python payload is pinned with a deterministic manifest
before the sidecar may start. This is software verification only; it does not
claim hardware validation and does not contact a radio.

## Contract

`runtime_code_bundle.py` contains an explicit allowlist of the Python files
needed by `tools/run_timed_airplay_runtime.py`. It never discovers files with a
glob and never imports code from the directory being checked. Each manifest
entry records the canonical relative path, byte size and SHA-256 digest.

The manifest has this exact shape:

```json
{
  "files": [
    {
      "path": "basswiesn/app/services/airplay_bridge/lifecycle.py",
      "sha256": "<64 lowercase hex characters>",
      "size": 1234
    }
  ],
  "kind": "BASSWIESN_TIMED_AIRPLAY_PYTHON_BUNDLE",
  "manifest_sha256": "<digest of the four other fields>",
  "schema": 1,
  "status": "LAB_NOT_HARDWARE_VALIDATED"
}
```

Entries are sorted by path. JSON uses sorted keys and compact separators and
ends with one LF. `manifest_sha256` covers the canonical document without the
digest field. The launch specification separately pins the SHA-256 of the
complete serialized file as `code_manifest_sha256`; this prevents replacement
of either the manifest or its representation after review.

Verification is fail-closed for missing or additional entries, duplicates,
non-canonical/traversing paths, symlinks, world-writable files, size changes,
content drift, malformed JSON and digest mismatch. The runtime supervisor also
requires the installed tree and manifest to be owned by root.

## Offline build and verification

Run these commands from the trusted BASSWIESN source or extracted release
root, where `tools/` and `basswiesn/` are siblings. The module invocation
uses that directory for imports without relying on `PYTHONPATH` or installed
packages. Pass the staged code tree separately via `--root`:

```bash
python -E -B -S -m tools.build_timed_airplay_code_manifest build \
  --root /absolute/path/to/staged/root \
  --output /absolute/path/to/timed-python-code-manifest.json
```

Record the printed `document_sha256` in the owner-only launch specification,
then verify the immutable staged tree:

```bash
python -E -B -S -m tools.build_timed_airplay_code_manifest verify \
  --root /absolute/path/to/staged/root \
  --manifest /absolute/path/to/timed-python-code-manifest.json \
  --expected-sha256 '<document_sha256>'
```

The tool only reads local files. It opens no listener, performs no discovery,
starts no receiver and has no radio-write capability. Changing the allowlist
requires review, regeneration and a new pinned launch digest.

## Receiver-only image layer

`python -E -B -S -m tools.stage_timed_airplay_image --output <new-private-directory>`
creates a minimal Docker context: source allowlist, code manifest, and build
instructions. It does not include `.env`, the database, private launch
profiles, keys, or the Git tree. It does not start Docker. The printed
`code_manifest_sha256` belongs to this exact staged code.

The operator must verify the cached base image ID against the architecture
catalog before building. Supply that checked local image to the
`BASSWIESN_TIMED_BASE` build argument and keep the build network disabled.
The layer installs no packages. The new image must itself be recorded by
its immutable ID; the base pin is not a pin for the derived image. The
default entry point only verifies, under UID/GID `10001:10001`; it does not
activate the receiver. The [runtime guide](airplay-timed-runtime.md) describes
the different, explicit activation boundary.
