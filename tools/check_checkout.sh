#!/usr/bin/env bash
# Only for a final source checkout. Never stage, discard or print local files.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export GIT_OPTIONAL_LOCKS=0

git rev-parse --verify HEAD >/dev/null
changes=$(git status --porcelain=v1 --untracked-files=all --no-renames)
if [[ -n "$changes" ]]; then
  echo "Source differs from HEAD. Review git status; use a clean checkout for release verification." >&2
  exit 1
fi

# package_release.sh copies the entire application directory, including files
# hidden from git status by local ignore rules. Exclude only bytecode caches.
extra=$(git ls-files --others --ignored --exclude-standard -- basswiesn \
  ':(exclude)basswiesn/**/__pycache__/**' ':(exclude)*.pyc' ':(exclude)*.pyo')
if [[ -n "$extra" ]]; then
  echo "Ignored files under basswiesn/ would enter staging. Review in a fresh checkout." >&2
  exit 1
fi
echo "PASS: clean source checkout"
