#!/usr/bin/env python3
"""Build or verify the explicit timed AirPlay LAB Python code manifest.

The tool is offline-only.  It hashes a compiled-in source allowlist and never
imports Python from ``--root``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from basswiesn.app.services.airplay_bridge.runtime_code_bundle import (
    RuntimeCodeBundleError,
    build_runtime_code_manifest,
    load_and_verify_runtime_code_manifest,
    write_runtime_code_manifest,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="create a new canonical manifest")
    build.add_argument("--root", required=True, type=Path)
    build.add_argument("--output", required=True, type=Path)
    verify = commands.add_parser("verify", help="verify manifest and source readback")
    verify.add_argument("--root", required=True, type=Path)
    verify.add_argument("--manifest", required=True, type=Path)
    verify.add_argument("--expected-sha256")
    return parser


def _result(status: str, **fields: object) -> None:
    print(json.dumps({"status": status, **fields}, sort_keys=True))


def main() -> int:
    args = _parser().parse_args()
    try:
        root = args.root.resolve(strict=True)
        if args.command == "build":
            manifest = build_runtime_code_manifest(root)
            output = args.output.absolute()
            write_runtime_code_manifest(output, manifest)
            _result(
                "CREATED",
                document_sha256=manifest.document_sha256,
                file_count=len(manifest.files),
                manifest_sha256=manifest.manifest_sha256,
            )
            return 0
        manifest_path = args.manifest.absolute()
        manifest = load_and_verify_runtime_code_manifest(
            root,
            manifest_path,
            expected_document_sha256=args.expected_sha256,
        )
        _result(
            "VERIFIED",
            document_sha256=manifest.document_sha256,
            file_count=len(manifest.files),
            manifest_sha256=manifest.manifest_sha256,
        )
        return 0
    except (OSError, RuntimeCodeBundleError):
        _result("FAILED", error="TIMED_RUNTIME_CODE_BUNDLE_REJECTED")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
