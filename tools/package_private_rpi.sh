#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# A private build changes only the destination, never the Docker context,
# test gate or checksum contract. The staging script does not publish.
if (( $# == 0 )); then
  if [[ -L dist ]]; then
    echo "Refusing a symlinked dist directory." >&2
    exit 2
  fi
  mkdir -p -- dist
  set -- --output-dir "$ROOT_DIR/dist/basswiesn-private-rpi-$(date -u +%Y%m%d-%H%M%S)"
fi
exec bash "$ROOT_DIR/tools/package_release.sh" "$@"
