#!/usr/bin/env python3
"""Prepare a minimal, offline build context for the receiver-only LAB image."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

from basswiesn.app.services.airplay_bridge.runtime_code_bundle import (
    RuntimeCodeBundleError,
    RuntimeCodeManifest,
    build_runtime_code_manifest,
    write_runtime_code_manifest,
)


def stage_image_context(source: Path, destination: Path) -> RuntimeCodeManifest:
    """Copy the exact reviewed closure to a new private build directory."""
    manifest = build_runtime_code_manifest(source)
    dockerfile = source / "modules/airplay-bridge/Dockerfile.timed"
    if not dockerfile.is_file() or dockerfile.resolve() != dockerfile:
        raise RuntimeCodeBundleError("timed runtime Dockerfile missing or linked")
    # Never overwrite output, browse the source tree, or include local profiles.
    destination.mkdir(mode=0o700)
    code = destination / "python"
    code.mkdir()
    for entry in manifest.files:
        target = code / entry.path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / entry.path, target)
        target.chmod(0o644)
    if build_runtime_code_manifest(code) != manifest:
        raise RuntimeCodeBundleError("source changed while staging the image context")
    write_runtime_code_manifest(destination / "timed-python-code-manifest.json", manifest)
    shutil.copyfile(dockerfile, destination / "Dockerfile")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = stage_image_context(args.source.resolve(strict=True), args.output.absolute())
    except (OSError, RuntimeCodeBundleError):
        print(json.dumps({"status": "FAILED", "error": "TIMED_RUNTIME_CONTEXT_REJECTED"}))
        return 1
    print(json.dumps({
        "status": "STAGED_NOT_STARTED",
        "file_count": len(manifest.files),
        "code_manifest_sha256": manifest.document_sha256,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
